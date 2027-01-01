"""Things made of several parts in the terminal: a Reverie 0.5 assembly, with the design of every part it places.

The language names a part by the SHA-256 of its source (LANGUAGE-0.5.md section 3), which no person or model can write by
hand. So a ``Model`` holds its designs by their names, ``use part lid = lid;``, and the hashes are put in just before the
compiler sees them and in every file that is saved. Nothing else about the language changes. Pure: no CAD kernel.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from pathlib import Path

from . import reverie, solids, use_backend
from .shapes import Shape, Size, SizeError, plain, slug, words

MAX_DESIGNS = 400  # different parts and assemblies in one model: a complete racing engine has about 300
MAX_PLACED = 6000  # parts it places, every copy counted; the same engine has 3,400
MAX_FILE = 4 * 1024 * 1024  # of a file with several designs in it
PARTS = 'parts'  # the folder beside an assembly with the designs it places
OVERLAP = 'Parts take up the same space'  # how a refusal for that starts
MISFIT = 'A circuit board does not fit in its housing'  # the same for that
MAX_BUILT = 800, 12000  # the same two limits with everything on the circuit boards counted too
BOARDS = 'boards'  # the folder beside an assembly with its circuit boards: their solids, and what is known about them
KEPT = '// mirum board '  # how a line of a file with several designs starts that says what is known about a board
LOCK = 'mirum.lock'  # which hash is which design (the language's own lock file)


def label(name: str) -> str:
    return words(name)[0]


def head(source: bytes) -> tuple[str, str] | None:
    """('assembly' | 'part' | 'design' | 'solid', its name) of a Reverie source, or None when it cannot be read."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    try:
        program = _parse(source)
    except (ReverieError, SizeError):
        return None
    return program.unit_kind, program.design


def is_assembly(source: bytes) -> bool:
    return (head(source) or ('',))[0] == 'assembly' or bool(  # one with a mistake in it is still one
        re.search(rb'^\s*(?://[^\n]*\n\s*)*language mirum "0\.[57]";\s*(?://[^\n]*\n\s*)*assembly\b', source))


@lru_cache(512)
def _parse(source: bytes):
    from engineering.language.lexer import most_bytes
    from engineering.language.parser import CONSTRUCTION_VERSIONS, parse_construction, sniff_version
    if len(source) > most_bytes(source):
        raise SizeError('A design file is larger than 64 KB, or than 1 MB for Reverie 0.10')
    if sniff_version(source) not in CONSTRUCTION_VERSIONS:
        raise SizeError('It is not a Reverie design that Mirum in the terminal builds')
    return parse_construction(source)


def _imports(program) -> list:
    from engineering.language.syntax import ImportDecl
    return [i for i in program.items if isinstance(i, ImportDecl)]


def _targets(source: bytes, new) -> bytes:
    """``source`` with what each of its imports names replaced by ``new(import)``, or left when that is None."""
    for item in reversed(_imports(_parse(source))):
        text = new(item)
        if text is not None:
            span = item.target_span
            source = source[:span.start.offset] + text.encode() + source[span.end.offset + 1:]
    return source


# ------------------------------------------------------------------ a model

@dataclass(frozen=True)
class BoardRecord:
    """What Mirum found out about a circuit board when it made its solid (``circuits/mount.py``), as text, so that a model
    stays something that can be compared and kept."""
    text: str

    @staticmethod
    def of(record: dict) -> 'BoardRecord':
        checks = record.get('checks')
        if not isinstance(record.get('title'), str) or not isinstance(checks, list) or not all(
                isinstance(c, dict) and all(isinstance(c.get(k), str) for k in ('text', 'verdict', 'says')) for c in checks):
            raise ValueError('not what is known about a board')
        return BoardRecord(json.dumps(record, sort_keys=True, ensure_ascii=True))

    def record(self) -> dict:
        return json.loads(self.text)

    @property
    def good(self) -> bool:
        checks = self.record()['checks']
        return bool(checks) and all(c['verdict'] == 'passed' for c in checks)


@dataclass(frozen=True)
class Model:
    """An assembly and every design it is made of. Imports name designs, not hashes."""
    units: tuple  # ((name, source), ...), the assembly itself first
    boards: tuple = ()  # ((name, BoardRecord), ...) of the assemblies among them that are the solid of a circuit board

    @property
    def root(self) -> str:
        return self.units[0][0]

    @cached_property
    def sources(self) -> dict:
        return dict(self.units)

    @cached_property
    def on_board(self) -> dict:
        """{design: the board whose solid it belongs to}, the solid itself included. No one changes these by hand."""
        out: dict = {}
        for board, _ in self.boards:
            todo = [board]
            while todo:
                if (name := todo.pop()) not in out and name in self.sources:
                    out[name] = board
                    todo += [i.target for i in _imports(_parse(self.sources[name])) if i.target_kind == 'name']
        return out

    @cached_property
    def own(self) -> tuple:
        """The designs that are not part of a board: the ones a person can change."""
        return tuple(u for u in self.units if u[0] not in self.on_board)

    def record(self) -> list | dict:
        """For a job: text, in order."""
        units = [[name, source.decode('utf-8')] for name, source in self.units]
        return {'units': units, 'boards': [[name, board.text] for name, board in self.boards]} if self.boards else units

    @staticmethod
    def of(record) -> 'Model':
        units, boards = (record['units'], record['boards']) if isinstance(record, dict) else (record, ())
        return Model(tuple((name, text.encode('utf-8')) for name, text in units), tuple((n, BoardRecord(t)) for n, t in boards))

    def changed(self, name: str, source: bytes) -> 'Model':
        return replace(self, units=tuple((n, source if n == name else s) for n, s in self.units))

    def only(self, names) -> 'Model':
        """The model with these designs and no others."""
        return Model(tuple(u for u in self.units if u[0] in names), tuple(b for b in self.boards if b[0] in names))

    def kind(self, name: str) -> str:
        return (head(self.sources[name]) or ('part',))[0]


def _renamed(name: str, source: bytes, new: dict) -> bytes:
    """A design with other names for what it places and for itself, ``new`` being {old: new}."""
    source = _targets(source, lambda i: new.get(i.target) if i.target_kind == 'name' else None)
    if new.get(name, name) == name:
        return source
    source, n = re.subn(rb'^((?:\s|//[^\n]*\n)*language[^;]*;(?:\s|//[^\n]*\n)*(?:part|assembly|solid)\s+)' + name.encode() + rb'\b',
                        lambda m: m[1] + new[name].encode(), source, count=1)
    if n != 1:
        raise SizeError(f'The design {label(name)} cannot get another name')
    return source


def joined(model: Model, other: Model, *, root: str | None = None) -> tuple[Model, str]:
    """(``model`` with every design of ``other`` in it too, what the first design of ``other`` is called there). A design that is there
    already with the same text is not there twice, and one with the same name and another text gets a name of its own. ``root``:
    what the first design is to be called."""
    have, said = model.sources, {n: b.record() | {'file': None} for n, b in model.boards}
    boards, new, units = dict(other.boards), {}, {}

    def one(name: str) -> None:
        if name in new or name not in other.sources:
            return
        for item in _imports(_parse(other.sources[name])):  # what it places comes first, because their names are in its text
            if item.target_kind == 'name':
                one(item.target)
        first, k = root if root is not None and name == other.root else name, 1
        record = boards[name].record() | {'file': None} if name in boards else None
        while True:
            new[name] = first if k == 1 else f'{first}_{k}'
            source = _renamed(name, other.sources[name], new)
            if new[name] in have:
                if have[new[name]].split() == source.split() and said.get(new[name]) == record:
                    return
            elif new[name] not in units and (k == 1 or new[name] not in other.sources):
                units[new[name]] = source
                return
            k += 1
    for name, _ in other.units:
        one(name)
    order = [new[n] for n, _ in other.units if new[n] in units]
    return Model((*model.units, *((n, units[n]) for n in order)),
                 (*model.boards, *((new[n], b) for n, b in other.boards if new[n] in units))), new[other.root]


def is_board(source: bytes) -> bool:
    """Whether a source is a circuit board in Reverie 0.6."""
    return bool(re.search(rb'^\s*(?://[^\n]*\n\s*)*language\s+mirum\s+"0\.6"', source))


def make_model(sources, *, say=None) -> Model:
    """The model of a list of sources. The assembly that no other one places is the whole thing. With ``say``, which hears how
    it goes, a circuit board among them is made into its solid first."""
    use_backend()
    from engineering.language.diagnostics import ReverieError

    from .electrical import component
    programs: dict = {}
    boards: tuple = ()
    sources = list(sources)
    for source in [s for s in sources if is_board(s)]:
        if say is None:
            raise SizeError('A circuit board cannot be written here. Make it with "mirum board" and place that')
        from .circuits import mount
        made, _ = mount.from_text(source, say)
        sources.remove(source)
        sources += [s for _, s in made.units if s not in sources]
        boards += made.boards
    for source in sources:  # grows while it is gone through: a component of Mirum brings its designs along
        try:
            program = _parse(source)
        except ReverieError as exc:
            name = re.search(rb'^\s*(?:part|assembly|design|solid)\s+([a-z]\w*)', source, re.M)
            raise _refused(exc.diagnostic, name.group(1).decode() if name else 'a design') from None
        if program.design in programs and programs[program.design][1] != source:
            raise SizeError(f'Two of the designs are called {program.design}. Give each its own name')
        programs[program.design] = (program, source)
        theirs = {(head(s) or ('', ''))[1] for s in sources}
        for i in _imports(program):
            if i.target_kind == 'name' and i.target not in theirs:
                sources += component.designs(i.target)
    used = {i.target for p, _ in programs.values() for i in _imports(p) if i.target_kind == 'name'}
    roots = [n for n, (p, _) in programs.items() if p.unit_kind == 'assembly' and n not in used]
    if len(roots) != 1:
        raise SizeError('There is no assembly that places the parts' if not roots else
                        f'There is more than one assembly at the top: {", ".join(roots)}')
    order: list = []

    def visit(name):
        if name not in order:
            order.append(name)
            for i in _imports(programs[name][0]):
                if i.target_kind == 'name' and i.target in programs:
                    visit(i.target)
    visit(roots[0])
    if idle := [n for n in programs if n not in order]:
        raise SizeError(f'The assembly does not use {", ".join(idle)}. Place it, or leave it out')
    return Model(tuple((n, programs[n][1]) for n in order), boards)


def _refused(diagnostic, unit: str) -> reverie.DesignError:
    d = diagnostic
    return reverie.DesignError(f'{label(unit)}: {plain(d.message, 300)} (line {d.span.start.line}, {d.code})', {
        'unit': unit, 'code': d.code, 'message': d.message, 'hint': d.hint, 'line': d.span.start.line,
        'column': d.span.start.column})


# ------------------------------------------------------------------ compiling it

@dataclass(frozen=True)
class Compiled:
    model: Model
    graph: object  # engineering.language.units.UnitGraph
    hashes: dict  # name -> SHA-256 of its linked source
    linked: dict = field(repr=False)  # name -> the source with hashes, as the language has it

    @cached_property
    def names(self) -> dict:
        return {h: n for n, h in self.hashes.items()}

    def unit(self, name: str):
        return self.graph.units[self.hashes[name]].compiled

    @property
    def parts(self) -> list:
        return [n for n, _ in self.model.units if self.unit(n).unit_kind != 'assembly']

    @cached_property
    def bought(self) -> dict:
        """{name: the compiled solid} of the parts that are STEP files somebody else made."""
        return {n: self.unit(n) for n in self.parts if self.unit(n).unit_kind == 'solid'}

    @property
    def placed(self) -> int:
        return self.unit(self.model.root).leaves

    @cached_property
    def things(self) -> int:
        """What it places, a circuit board counted as one."""
        return sum(n for _, n in parts_list(self))


@lru_cache(512)
def _compile_part(source: bytes):
    from engineering.language.semantic import compile_construction
    return compile_construction(source)


def _compile(source: bytes, imports=None):
    """A part has no imports here, so the same text always gives the same result."""
    from engineering.language.semantic import compile_construction
    return compile_construction(source, imports=imports) if _parse(source).unit_kind == 'assembly' else _compile_part(source)


@lru_cache(8)
def compile_model(model: Model) -> Compiled:
    """Every design compiled and every placement checked, or ``DesignError`` that names the design."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.language.units import compile_units
    from engineering.program.adapters.occt import construct_supports
    if len(model.own) + len(model.boards) > MAX_DESIGNS:
        raise SizeError(f'It is made of {len(model.own) + len(model.boards)} different designs. Mirum in the terminal takes up to {MAX_DESIGNS}')
    if len(model.units) > MAX_BUILT[0]:
        raise SizeError(f'Its circuit boards have {len(model.units)} different bodies. Mirum in the terminal takes up to {MAX_BUILT[0]}')
    linked, hashes = {}, {}

    def link(name: str, above: tuple):
        if name in linked:
            return
        try:
            program = _parse(model.sources[name])
        except ReverieError as exc:
            raise _refused(exc.diagnostic, name) from None
        if program.version not in ('0.5', '0.7', '0.10', '0.11') or program.unit_kind == 'design':
            raise SizeError(f'{label(name)}: write it as language mirum "0.5"; with part {name} or assembly {name}')
        if program.design != name:
            raise SizeError(f'{label(name)}: the name of a design cannot change here')
        if program.unit_kind == 'part':
            _one_part(program, name)
        reverie._check_growth(program.items, program.header, label(name))
        for item in _imports(program):
            if item.target_kind != 'name':
                continue
            if item.target in (*above, name):
                raise SizeError(f'{label(name)} is inside {label(item.target)} already, so it cannot place it')
            if item.target not in model.sources:
                raise SizeError(f'{label(name)}: there is no design called {item.target} (line {item.span.start.line})')
            link(item.target, (*above, name))
        linked[name] = _targets(model.sources[name], lambda i: f'sha256:{hashes[i.target]}' if i.target_kind == 'name' else None)
        hashes[name] = hashlib.sha256(linked[name]).hexdigest()
    link(model.root, ())
    store = {hashes[n]: s for n, s in linked.items()}
    names = {h: n for n, h in hashes.items()}
    try:
        graph = compile_units(linked[model.root], store.get, compile_fn=_compile)
    except ReverieError as exc:
        raise _refused(exc.diagnostic, names.get(getattr(exc, 'unit', None), model.root)) from None
    out = Compiled(model, graph, hashes, linked)
    for name in out.parts:
        if name in out.bought:
            continue
        support = construct_supports(out.unit(name).ir, 'occt')
        if not support.supported:
            raise _unsupported(support.diagnostics[0], name)
    if out.things > MAX_PLACED:
        raise SizeError(f'It places {out.things:,} parts. Mirum in the terminal takes up to {MAX_PLACED:,}')
    if out.placed > MAX_BUILT[1]:
        raise SizeError(f'It places {out.placed:,} parts with everything on its circuit boards. Mirum in the terminal takes up to {MAX_BUILT[1]:,}')
    return out


def _unsupported(diagnostic, unit: str):
    d = diagnostic
    return reverie.DesignError(f'{label(unit)}: {plain(d.message, 300)} ({d.code})',
                               {'unit': unit, 'code': d.code, 'message': d.message, 'hint': d.hint})


def _one_part(program, name: str) -> None:
    from engineering.language.syntax import UseDecl
    if program.components or any(isinstance(i, UseDecl) for i in program.items):
        raise SizeError(f'{label(name)}: Mirum in the terminal does not build components in an assembly yet. Write the steps out')
    _alone(program, name)


def _alone(program, name: str) -> None:
    if _imports(program):
        raise SizeError(f'{label(name)}: a part is built from its own steps here. Place both parts in the assembly instead')


# ------------------------------------------------------------------ its sizes

def _shared(model: Model) -> tuple[dict, dict]:
    """({size name: [designs that have it]} for a size with one value everywhere, {design: its sizes})."""
    own = {name: {s.key: s for s in reverie.sizes(source)} for name, source in model.own if model.kind(name) != 'solid'}
    where: dict = {}
    for name, sizes in own.items():
        for key in sizes:
            where.setdefault(key, []).append(name)
    same = {k: at for k, at in where.items() if len({(own[n][k].default, own[n][k].unit) for n in at}) == 1}
    return same, own


def sizes(model: Model) -> tuple:
    """A size with the same name and value in several designs is one size: a lid stays as wide as its box. A size that
    only one design has, or that they disagree about, is called ``design.size``."""
    same, own = _shared(model)
    out, seen = [], set()
    for name, found in own.items():
        for key, s in found.items():
            if key in same and (len(same[key]) > 1 or name == model.root):
                if key not in seen:
                    seen.add(key)
                    out.append(s)
                continue
            said = s.label if s.label.lower().startswith(label(name).lower()) else f'{label(name)}: {s.label.lower()}'
            out.append(Size(f'{name}.{key}', said, s.unit, s.default))
    return tuple(out)


def disagreements(model: Model) -> list:
    """Sizes that several designs have with different values, which is often a slip: [(size, [designs])]."""
    same, own = _shared(model)
    where: dict = {}
    for name, found in own.items():
        for key in found:
            where.setdefault(key, []).append(name)
    return [(k, at) for k, at in where.items() if k not in same]


def with_values(model: Model, values: dict) -> Model:
    """``model`` with new numbers in its sizes, by the names that ``sizes`` gives them."""
    same, _ = _shared(model)
    edits: dict = {}
    for key, value in values.items():
        unit, dot, name = key.partition('.')
        for at in [unit] if dot else same[key]:
            edits.setdefault(at, {})[name if dot else key] = value
    for name, new in edits.items():
        model = model.changed(name, reverie.with_values(model.sources[name], new))
    return model


def shape(model: Model, *, id: str, title: str, about: str = '', notes: tuple = ()) -> Shape:
    """A model as a shape: change its sizes, build it like any other."""
    many = sum(n > 0 for _, n in parts_list(compile_model(model))) > 6  # each gets a drawing
    found = sizes(model)

    def make(values):
        changed = with_values(model, {s.key: values[s.key] for s in found if values[s.key] != s.default})
        compile_model(changed)
        return changed
    return Shape(id, title, about, 'STEP assembly', 'a few minutes' if many else 'about 1 min', found, make, notes=notes, timeout_s=900)


# ------------------------------------------------------------------ on disk

def file_name(name: str) -> str:
    """The file of a design, without its ending. Two names never give the same one."""
    reserved = slug(name) == f'part-{name}'  # a name that Windows keeps for itself, such as aux
    return slug(name) if reserved else name.replace('_', '-')


def files(compiled: Compiled, stem: str) -> dict:
    """{path in the folder: contents} of the designs as they are saved: valid Reverie 0.5, with a lock file that says
    which hash is which design. The STEP file of a bought part is there as it came."""
    use_backend()
    from engineering.program.part_units import lock_bytes
    root = compiled.model.root
    out = {f'{stem}.mir': compiled.linked[root]}
    out |= {f'{PARTS}/{file_name(n)}.mir': compiled.linked[n] for n, _ in compiled.model.own if n != root}
    for name, solid in compiled.bought.items():
        if (at := solids.file(solid.file_sha256)) is None:
            raise SizeError(f'The STEP file of {label(name)} is not there any more. Add it again from its file')
        out[f'{PARTS}/{file_name(name)}.step'] = at.read_bytes()
    for name, board in compiled.model.boards:
        folder = f'{BOARDS}/{file_name(name)}'
        inside = _closure(compiled.model, name)
        out |= {f'{folder}/{file_name(n)}.mir': compiled.linked[n] for n in inside}
        out[f'{folder}/board.json'] = kept_board(compiled.model, name, board)
        if (said := board.record()).get('source'):  # for a person, who can change it here
            out[f'{folder}/{file_name(name)}-source.mir'] = said['source'].encode()
    out[LOCK] = lock_bytes({n: f'sha256:{h}' for n, h in compiled.hashes.items()})
    return out


def as_made(model: Model, folder: Path) -> bool:
    """Whether the designs in the folder of an assembly are still the ones that its parts were made from."""
    from engineering.program.part_units import read_lock
    try:
        made = read_lock((folder / LOCK).read_bytes())
    except (OSError, ValueError, RecursionError):
        return False
    return made == {n: f'sha256:{h}' for n, h in compile_model(model).hashes.items()}


def kept_board(model: Model, name: str, board: BoardRecord) -> bytes:
    return (json.dumps({'design': name, 'solid': _own_hash(model, name), **board.record()}, indent=1) + '\n').encode()


def _closure(model: Model, name: str) -> list:
    out, todo = [], [name]
    while todo:
        if (n := todo.pop(0)) not in out and n in model.sources:
            out.append(n)
            todo += [i.target for i in _imports(_parse(model.sources[n])) if i.target_kind == 'name']
    return out


def one_file(model: Model) -> bytes:
    """All its designs one after the other, by name, for a file that is kept or sent on its own."""
    lines = [f'{KEPT}{json.dumps({"design": n, "solid": _own_hash(model, n), **b.record()})}\n'.encode() for n, b in model.boards]
    return b'\n'.join([*(source.rstrip() + b'\n' for _, source in model.units), *lines])


def _own_hash(model: Model, name: str) -> str:
    """What a board's solid is known by: the hash of its source with every design in it."""
    return hashlib.sha256(b'\0'.join(model.sources[n].rstrip() for n in _closure(model, name))).hexdigest()


def _with_boards(model: Model, said: list) -> tuple[Model, list]:
    """(``model`` with what is known about its circuit boards, notes). What was found out about a board counts for the solid
    that was made with it and for no other."""
    boards, notes = list(model.boards), []
    for text in said:
        try:
            record = json.loads(text)
            name, solid = record.pop('design'), record.pop('solid')
            board = BoardRecord.of(record)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            notes.append('What is known about one of its circuit boards cannot be read, so its checks are not shown.')
            continue
        if name not in model.sources or name in dict(boards):
            continue
        if _own_hash(model, name) != solid:
            notes.append(f'The solid of the board {label(name)} was changed after Mirum made it, so its checks no longer count.')
            continue
        boards.append((name, board))
    return replace(model, boards=tuple(boards)), notes


def _changed_source(known: bytes, source: bytes) -> str | None:
    """The name of a saved board when ``source`` is not the text it was made from."""
    try:
        said = json.loads(known)
        return said['design'] if isinstance(said['source'], str) and said['source'].split() != source.decode('utf-8', 'replace').split() else None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def split(text: bytes) -> list:
    """The designs in a file, which can hold several."""
    text = re.sub(rb'(?m)^' + re.escape(KEPT.encode()) + rb'.*\n?', b'', text)
    found = re.split(rb'(?m)^(?=language mirum )', text)
    if len(found) < 3:
        return [text]
    return [part.rstrip() + b'\n' for part in (found[0] + found[1], *found[2:])]  # comments above the first belong to it


def _read(path: Path) -> bytes:
    try:
        with open(path, 'rb') as handle:
            return handle.read(MAX_FILE + 1)
    except OSError as exc:
        raise SizeError(f'Cannot read {plain(path, 200)}: {exc.strerror}') from None


def load(path: Path, say=lambda text: None, *, as_board: bool = False) -> tuple[Model, tuple]:
    """(the model of an assembly's file, what to say about it). The designs it names are looked for beside it and in its
    ``parts`` folder: by hash, and by name when the file was changed since Mirum saved it. A circuit board that it names
    is made into its solid, which ``say`` hears about, unless that was saved with it. ``as_board``: the file is itself the
    solid of a board, in the folder that Mirum made for the board."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.program.part_units import read_lock
    root = _read(path)
    if len(several := split(root)) > 1:
        model, notes = _with_boards(make_model(several, say=say), re.findall(rb'(?m)^' + re.escape(KEPT.encode()) + rb'(.*)$', root))
        model, more = _with_files(model, path.parent)
        return model, (*notes, *more)
    try:
        locked = {h[7:]: n for n, h in read_lock((path.parent / LOCK).read_bytes()).items()}
    except (OSError, ValueError, RecursionError):
        locked = {}
    by_hash, by_name = {}, {}
    solids, known, again = [], [], {}  # again: a board whose source someone changed since, to be made again
    for folder in sorted((path.parent / BOARDS).glob('*/'))[:MAX_DESIGNS]:
        try:
            text = (folder / 'board.json').read_bytes()[:MAX_FILE]
        except OSError:
            continue
        if (source := folder / f'{folder.name}-source.mir').is_file() and (name := _changed_source(text, _read(source))):
            again[name] = source
            continue
        solids.append(folder)
        known.append(text)
    beside = [p for folder in (path.parent / PARTS, path.parent, *solids) if folder.is_dir()
              for p in sorted(folder.glob('*.mir'))[:500] if p.resolve() != path.resolve()]
    for p in beside:
        source = _read(p)
        by_hash.setdefault(hashlib.sha256(source).hexdigest(), source)
        if (found := head(source)) and found[0] in ('part', 'assembly', 'solid'):
            by_name.setdefault(found[1], []).append((p, source))
    out, notes, boards = {}, [], []

    def board(wanted: str) -> str | None:
        """Makes the circuit board of that name, when there is one beside the assembly, and gives the name of its solid."""
        from .circuits import mount
        at = again.get(wanted) or next((p for folder in (path.parent, path.parent / PARTS, path.parent / BOARDS) if (p := mount.beside(folder, wanted))), None)
        if at is None:
            return None
        if wanted in again:
            notes.append(f'The source of the {board_title(wanted)} was changed after Mirum saved it, so its solid was made again.')
        made, _ = mount.from_file(at, say)
        for n, s in made.units:
            if n in out and out[n][1] != s:
                raise SizeError(f'Two of its designs are called {n}. Give each its own name')
            out[n] = (s, s)
        boards.extend(made.boards)
        return made.root

    def ours(wanted: str) -> bytes | None:
        """The electrical component of that name, in its usual sizes. A design of theirs with the same name comes first."""
        from .electrical import component
        first, *rest = component.designs(wanted) or (None,)
        for s in rest:
            by_name.setdefault(head(s)[1], []).append((path, s))
        return first

    def one(source: bytes, line: str) -> str:
        """Takes a design in, with everything it places, and gives its name."""
        try:
            program = _parse(source)
        except ReverieError as exc:
            raise _refused(exc.diagnostic, line) from None
        name = program.design
        if name in out:
            if out[name][0] != source:
                raise SizeError(f'Two of its designs are called {name}. Give each its own name')
            return name
        if len(out) >= MAX_BUILT[0]:
            raise SizeError(f'It is made of more than {MAX_BUILT[0]} different designs')
        out[name] = (source, b'')
        named = {i.name: find(i) for i in _imports(program)}
        out[name] = (source, _targets(source, lambda i: named[i.name]))
        return name

    def find(item) -> str | None:
        if item.target_kind == 'hash' and (source := by_hash.get(item.target[7:])) is not None:
            return one(source, item.name)
        wanted = item.target if item.target_kind == 'name' else locked.get(item.target[7:]) if item.target_kind == 'hash' else None
        found = {s: p for p, s in by_name.get(wanted or item.name, ())}
        if not found:
            if item.target_kind == 'string':
                return None  # the compiler says what is wrong with it
            if made := board(wanted or item.name):
                return made
            if spoilt := next((p for p in beside if re.search(rb'(?m)^\s*(part|assembly|solid)\s+' + (wanted or item.name).encode() + rb'\b', _read(p))), None):
                return one(_read(spoilt), item.name)  # it is theirs and has a mistake in it, which the compiler tells
            if ready := ours(wanted or item.name):
                return one(ready, item.name)
            raise SizeError(f'{plain(path.name, 80)} uses a {item.unit} called {wanted or item.name}, and there is no design of it '
                            f'in {PARTS} or beside it. Keep the whole folder together')
        if len(found) > 1:
            raise SizeError(f'There are {len(found)} designs called {wanted or item.name} beside {plain(path.name, 80)}. Keep one')
        (source, at), = found.items()
        if item.target_kind == 'hash':
            notes.append(f'{at.name} was changed after Mirum saved it, and is used as it is now.')
        return one(source, item.name)
    root_name = one(root, path.stem)
    model = Model(((root_name, out[root_name][1]), *((n, s) for n, (_, s) in out.items() if n != root_name)), tuple(boards))
    if as_board:
        with contextlib.suppress(OSError):
            known.append((path.parent / 'board.json').read_bytes()[:MAX_FILE])
    model, more = _with_boards(model, known)
    model, said = _with_files(model, path.parent)
    return model, tuple(dict.fromkeys([*notes, *more, *said]))


def _with_files(model: Model, folder: Path) -> tuple[Model, tuple]:
    """(``model`` with the STEP file of every bought part at hand, notes). The files are in ``folder`` or its ``parts``, or Mirum has kept
    a copy."""
    notes = []
    for name, source in model.units:
        if model.kind(name) != 'solid':
            continue
        was = _named_file(source)
        if was is None:
            continue  # the compiler says what is wrong with it
        now, note = solids.beside(name, was, [p for p in (folder / PARTS, folder) if p.is_dir()])
        if note:
            notes.append(note)
        if now != was:
            model = model.changed(name, source.replace(was.encode(), now.encode()))
    return model, tuple(notes)


def _named_file(source: bytes) -> str | None:
    from engineering.language.diagnostics import ReverieError
    from engineering.language.syntax import ContentHash, Field
    try:
        found = next((i.value.text for i in _parse(source).items if isinstance(i, Field) and i.name == 'file' and isinstance(i.value, ContentHash)), '')
    except ReverieError:
        return None
    return found[7:] if re.fullmatch('sha256:[0-9a-f]{64}', found) else None


def parts_in(folder: Path) -> list:
    """The STEP files of single parts, when ``folder`` is one that an assembly was saved in."""
    if not (folder / LOCK).is_file():
        return []
    return [str(Path(PARTS) / p.name) for p in sorted((folder / PARTS).glob('*.step'))]


def ready_made(name: str) -> tuple[Model, tuple]:
    return load(reverie.DESIGNS / name / f'{name}.mir')


def from_file(path: Path, say=lambda text: None) -> Shape:
    model, notes = load(path, say)
    title = plain(path.stem.replace('-', ' ').replace('_', ' '), 60).capitalize() or 'Assembly'
    return shape(model, id=slug(path.stem), title=title, notes=notes)


# ------------------------------------------------------------------ what is in it

def board_title(name: str) -> str:
    return f'{label(name)} circuit board'


def parts_list(compiled: Compiled, unit: str | None = None) -> list:
    """[(design, how many are placed)] of the parts of the whole, or of ``unit``, in the order they come up. A circuit board is one part."""
    on, boards = compiled.model.on_board, dict(compiled.model.boards)
    count = {name: 0 for name, _ in compiled.model.units if name in boards or name not in on and compiled.unit(name).unit_kind != 'assembly'}

    def walk(name: str, times: int):
        unit = compiled.unit(name)
        if name in boards or unit.unit_kind != 'assembly':
            count[name] += times
            return
        child = {c['name']: compiled.names[c['content_sha256']] for c in unit.record['children']}
        for p in unit.record['placements'] + unit.record['arrays']:
            walk(child[p['child']], times * p.get('count', 1))
    walk(unit or compiled.model.root, 1)
    return list(count.items())
