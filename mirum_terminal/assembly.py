"""Things made of several parts in the terminal: a Reverie 0.5 assembly, with the design of every part it places.

The language names a part by the SHA-256 of its source (LANGUAGE-0.5.md section 3), which no person or model can write by
hand. So a ``Model`` holds its designs by their names, ``use part lid = lid;``, and the hashes are put in just before the
compiler sees them and in every file that is saved. Nothing else about the language changes. Pure: no CAD kernel.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path

from . import reverie, use_backend
from .shapes import Shape, Size, SizeError, plain, slug, words

MAX_DESIGNS = 100  # different parts and assemblies in one model
MAX_PLACED = 2000  # parts it places, every copy counted: more than a browser page and a parts list are good for
MAX_FILE = 4 * 1024 * 1024  # of a file with several designs in it
PARTS = 'parts'  # the folder beside an assembly with the designs it places
OVERLAP = 'Parts take up the same space'  # how a refusal for that starts
LOCK = 'mirum.lock'  # which hash is which design (the language's own lock file)


def label(name: str) -> str:
    return words(name)[0]


def head(source: bytes) -> tuple[str, str] | None:
    """('assembly' | 'part' | 'design', its name) of a Reverie source, or None when it cannot be read."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    try:
        program = _parse(source)
    except (ReverieError, SizeError):
        return None
    return program.unit_kind, program.design


def is_assembly(source: bytes) -> bool:
    return (head(source) or ('',))[0] == 'assembly' or bool(  # one with a mistake in it is still one
        re.search(rb'^\s*(?://[^\n]*\n\s*)*language mirum "0\.5";\s*(?://[^\n]*\n\s*)*assembly\b', source))


@lru_cache(512)
def _parse(source: bytes):
    from engineering.language.parser import V0_2, V0_3, V0_4, V0_5, parse_construction, sniff_version
    if len(source) > reverie.MAX_SOURCE:
        raise SizeError('A design file is larger than 64 KB')
    if sniff_version(source) not in (V0_2, V0_3, V0_4, V0_5):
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
class Model:
    """An assembly and every design it is made of. Imports name designs, not hashes."""
    units: tuple  # ((name, source), ...), the assembly itself first

    @property
    def root(self) -> str:
        return self.units[0][0]

    @cached_property
    def sources(self) -> dict:
        return dict(self.units)

    def record(self) -> list:
        """For a job: text, in order."""
        return [[name, source.decode('utf-8')] for name, source in self.units]

    @staticmethod
    def of(record) -> 'Model':
        return Model(tuple((name, text.encode('utf-8')) for name, text in record))

    def changed(self, name: str, source: bytes) -> 'Model':
        return Model(tuple((n, source if n == name else s) for n, s in self.units))

    def kind(self, name: str) -> str:
        return (head(self.sources[name]) or ('part',))[0]


def make_model(sources) -> Model:
    """The model of a list of sources. The assembly that no other one places is the whole thing."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    programs: dict = {}
    for source in sources:
        try:
            program = _parse(source)
        except ReverieError as exc:
            name = re.search(rb'^\s*(?:part|assembly|design)\s+([a-z]\w*)', source, re.M)
            raise _refused(exc.diagnostic, name.group(1).decode() if name else 'a design') from None
        if program.design in programs and programs[program.design][1] != source:
            raise SizeError(f'Two of the designs are called {program.design}. Give each its own name')
        programs[program.design] = (program, source)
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
    return Model(tuple((n, programs[n][1]) for n in order))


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

    @property
    def placed(self) -> int:
        return self.unit(self.model.root).leaves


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
    if len(model.units) > MAX_DESIGNS:
        raise SizeError(f'It is made of {len(model.units)} different designs. Mirum in the terminal takes up to {MAX_DESIGNS}')
    linked, hashes = {}, {}

    def link(name: str, above: tuple):
        if name in linked:
            return
        try:
            program = _parse(model.sources[name])
        except ReverieError as exc:
            raise _refused(exc.diagnostic, name) from None
        if program.version != '0.5' or program.unit_kind == 'design':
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
        support = construct_supports(out.unit(name).ir, 'occt')
        if not support.supported:
            raise _unsupported(support.diagnostics[0], name)
    if out.placed > MAX_PLACED:
        raise SizeError(f'It places {out.placed:,} parts. Mirum in the terminal takes up to {MAX_PLACED:,}')
    return out


def _unsupported(diagnostic, unit: str):
    d = diagnostic
    return reverie.DesignError(f'{label(unit)}: {plain(d.message, 300)} ({d.code})',
                               {'unit': unit, 'code': d.code, 'message': d.message, 'hint': d.hint})


def _one_part(program, name: str) -> None:
    from engineering.language.syntax import UseDecl
    if program.components or any(isinstance(i, UseDecl) for i in program.items):
        raise SizeError(f'{label(name)}: Mirum in the terminal does not build components yet. Write the steps out')
    if _imports(program):
        raise SizeError(f'{label(name)}: a part is built from its own steps here. Place both parts in the assembly instead')


# ------------------------------------------------------------------ its sizes

def _shared(model: Model) -> tuple[dict, dict]:
    """({size name: [designs that have it]} for a size with one value everywhere, {design: its sizes})."""
    own = {name: {s.key: s for s in reverie.sizes(source)} for name, source in model.units}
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
    compile_model(model)
    found = sizes(model)

    def make(values):
        changed = with_values(model, {s.key: values[s.key] for s in found if values[s.key] != s.default})
        compile_model(changed)
        return changed
    return Shape(id, title, about, 'STEP assembly', 'under 1 min', found, make, notes=notes, timeout_s=900)


# ------------------------------------------------------------------ on disk

def file_name(name: str) -> str:
    """The file of a design, without its ending. Two names never give the same one."""
    reserved = slug(name) == f'part-{name}'  # a name that Windows keeps for itself, such as aux
    return slug(name) if reserved else name.replace('_', '-')


def files(compiled: Compiled, stem: str) -> dict:
    """{path in the folder: contents} of the designs as they are saved: valid Reverie 0.5, with a lock file that says
    which hash is which design."""
    use_backend()
    from engineering.program.part_units import lock_bytes
    root = compiled.model.root
    out = {f'{stem}.mir': compiled.linked[root]}
    out |= {f'{PARTS}/{file_name(n)}.mir': compiled.linked[n] for n, _ in compiled.model.units if n != root}
    out[LOCK] = lock_bytes({n: f'sha256:{h}' for n, h in compiled.hashes.items()})
    return out


def one_file(model: Model) -> bytes:
    """All its designs one after the other, by name, for a file that is kept or sent on its own."""
    return b'\n'.join(source.rstrip() + b'\n' for _, source in model.units)


def split(text: bytes) -> list:
    """The designs in a file, which can hold several."""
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


def load(path: Path) -> tuple[Model, tuple]:
    """(the model of an assembly's file, what to say about it). The designs it names are looked for beside it and in its
    ``parts`` folder: by hash, and by name when the file was changed since Mirum saved it."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.program.part_units import read_lock
    root = _read(path)
    if len(several := split(root)) > 1:
        return make_model(several), ()
    try:
        locked = {h[7:]: n for n, h in read_lock((path.parent / LOCK).read_bytes()).items()}
    except (OSError, ValueError, RecursionError):
        locked = {}
    by_hash, by_name = {}, {}
    beside = [p for folder in (path.parent / PARTS, path.parent) if folder.is_dir()
              for p in sorted(folder.glob('*.mir'))[:500] if p.resolve() != path.resolve()]
    for p in beside:
        source = _read(p)
        by_hash.setdefault(hashlib.sha256(source).hexdigest(), source)
        if (found := head(source)) and found[0] != 'design':
            by_name.setdefault(found[1], []).append((p, source))
    out, notes = {}, []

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
        if len(out) >= MAX_DESIGNS:
            raise SizeError(f'It is made of more than {MAX_DESIGNS} different designs')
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
            raise SizeError(f'{plain(path.name, 80)} uses a {item.unit} called {wanted or item.name}, and there is no design of it '
                            f'in {PARTS} or beside it. Keep the whole folder together')
        if len(found) > 1:
            raise SizeError(f'There are {len(found)} designs called {wanted or item.name} beside {plain(path.name, 80)}. Keep one')
        (source, at), = found.items()
        if item.target_kind == 'hash':
            notes.append(f'{at.name} was changed after Mirum saved it, and is used as it is now.')
        return one(source, item.name)
    root_name = one(root, path.stem)
    return Model(((root_name, out[root_name][1]), *((n, s) for n, (_, s) in out.items() if n != root_name))), tuple(dict.fromkeys(notes))


def parts_in(folder: Path) -> list:
    """The STEP files of single parts, when ``folder`` is one that an assembly was saved in."""
    if not (folder / LOCK).is_file():
        return []
    return [str(Path(PARTS) / p.name) for p in sorted((folder / PARTS).glob('*.step'))]


def ready_made(name: str) -> tuple[Model, tuple]:
    return load(reverie.DESIGNS / name / f'{name}.mir')


def from_file(path: Path) -> Shape:
    model, notes = load(path)
    title = plain(path.stem.replace('-', ' ').replace('_', ' '), 60).capitalize() or 'Assembly'
    return shape(model, id=slug(path.stem), title=title, notes=notes)


# ------------------------------------------------------------------ what is in it

def parts_list(compiled: Compiled) -> list:
    """[(design, how many are placed)] of the parts, in the order they come up."""
    count = {name: 0 for name in compiled.parts}

    def walk(name: str, times: int):
        unit = compiled.unit(name)
        if unit.unit_kind != 'assembly':
            count[name] += times
            return
        child = {c['name']: compiled.names[c['content_sha256']] for c in unit.record['children']}
        for p in unit.record['placements'] + unit.record['arrays']:
            walk(child[p['child']], times * p.get('count', 1))
    walk(compiled.model.root, 1)
    return list(count.items())
