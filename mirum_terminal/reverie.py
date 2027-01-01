"""Reverie designs in the terminal: a design's literal ``let`` values are its sizes.

Reverie is data, not code: a file only names shape steps, and Mirum's compiler checks every
name, unit and limit before the CAD kernel sees anything. That is why a design a model wrote can be built here
without the sandbox that generated Python needs.
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from . import use_backend
from .shapes import Shape, Size, SizeError, plain, slug, words

DESIGNS = Path(__file__).with_name('designs')
ANSWERS = 'answers.json'  # beside a part whose design asks for something: the table that answered
MAX_SOURCE = 64 * 1024
MAX_BITS = 8192  # of an exact number; ordinary designs stay under a few hundred


class DesignError(SizeError):
    """A Reverie source the compiler refused; ``facts`` is what a repair needs."""

    def __init__(self, message: str, facts: dict):
        super().__init__(message)
        self.facts = facts


def _lets(source: bytes):
    from engineering.language.parser import parse_construction
    from engineering.language.syntax import LetDecl, Quantity
    return [i for i in parse_construction(source).items if isinstance(i, LetDecl) and isinstance(i.value, Quantity)]


def _check_growth(items, header=(), unit: str = '', components=()) -> None:
    """Refuses numbers that would take minutes to work out. The compiler's arithmetic is exact, so squaring a value
    a few times over can make a number with millions of digits before its own deadline is looked at. This bounds the
    size of every value from the text alone. ``header`` is what a part exports, and ``unit`` whose text it is.
    ``components``: a number goes into one by its arguments and never comes out, so each is looked at after everything that can use it."""
    from engineering.language.syntax import AskDecl, BinOp, Compare, LetDecl, ListV2, Measured, Neg, Paren, Quantity, Ref, RequireDecl, Sqrt, UseDecl
    known: dict = {}
    given: dict = {}  # (component, parameter) -> the longest number that any use hands over; those that share a name count as one

    def bits(node) -> int:
        if isinstance(node, Quantity):
            exponent = abs(Decimal(node.number).as_tuple().exponent)
            size = 4 * (len(node.number) + min(exponent, MAX_BITS)) + 64  # 64 for the unit's own factor
        elif isinstance(node, Ref):
            size = known.get(node.parts if node.parts[0] == 'require' else node.parts[:1], 0)
        elif isinstance(node, BinOp):
            size = bits(node.left) + bits(node.right) + 1
        elif isinstance(node, Sqrt):
            size = 3 * bits(node.arg) + 1024
        elif isinstance(node, (Neg, Paren)):
            size = bits(node.operand if isinstance(node, Neg) else node.inner)
        elif isinstance(node, ListV2):
            size = max(map(bits, node.items), default=0)
        else:
            size = 0
        if size > MAX_BITS:
            raise SizeError(f'{unit and unit + ": "}The arithmetic on line {node.span.start.line} makes a number that is too long to work '
                            'out exactly. Use fewer multiplications, or write the number.')
        return size

    def body(of):
        for item in of:
            if isinstance(item, LetDecl):
                known[(item.name,)] = bits(item.value)
            elif isinstance(item, AskDecl):
                known[(item.name,)] = 4 * 64 + 64  # an answer has at most 32 characters
            elif isinstance(item, UseDecl):
                for a in item.args:
                    given[item.component, a.name] = max(bits(a.value), given.get((item.component, a.name), 0))
            else:
                yield item
    for item in body(items):
        for f in getattr(item, 'fields', ()):
            size = bits(f.value)
            if isinstance(item, RequireDecl):
                known[('require', f.name)] = size
        if limit := getattr(item, 'limit', None):  # of an assembly's check
            bits(limit)
    for item in header:
        bits(getattr(item, 'value', None) or getattr(item, 'limit', None))
    for component in reversed(components):
        known = {(p.name,): given.get((component.name, p.name), 0) for p in component.params}
        inside = list(body(component.items))
        for node in (*(f.value for item in inside for f in getattr(item, 'fields', ())),
                     *(side for p in component.params for c in p.where for side in (c.left, c.right)),
                     *(side for clause in component.clauses for c in getattr(clause, 'parts', ()) if isinstance(c, Compare) for side in (c.left, c.right)),
                     *(clause.limit for clause in component.clauses if isinstance(clause, Measured))):
            bits(node)


def _size(name: str, label: str, value) -> Size:
    number, unit = value.number, value.unit or ''
    exact = Decimal(number)
    return Size(name, label, unit, int(exact) if not unit and '.' not in number and exact == exact.to_integral_value() else float(exact))


def sizes(source: bytes) -> tuple:
    return tuple(_size(let.name, words(let.name)[0], let.value) for let in _lets(source))


def with_values(source: bytes, values: dict) -> bytes:
    """``source`` with new numbers in its lets, everything else byte for byte."""
    return _written(source, {let.name: let.value for let in _lets(source)}, values)


def _written(source: bytes, literals: dict, values: dict) -> bytes:
    edits = []
    for name, literal in literals.items():
        if name in values:
            number = format(Decimal(repr(values[name])), 'f')
            text = f'{number} {literal.unit}' if literal.unit else number
            edits.append((literal.span.start.offset, literal.span.end.offset + 1, text.encode()))
    for start, end, text in sorted(edits, reverse=True):
        source = source[:start] + text + source[end:]
    return source


# ------------------------------------------------------------------ circuit boards

def _board_values(items) -> dict:
    """{name: (what it is, its number)} of everything on a board that is a plain number with a name: its lets, and the values of its parts."""
    from engineering.language.syntax import BoardDecl, LetDecl, Quantity
    out = {}
    for item in items:
        if isinstance(item, LetDecl) and isinstance(item.value, Quantity):
            out[item.name] = (words(item.name)[0], item.value)
        elif isinstance(item, BoardDecl) and item.item == 'part':
            fields = {f.name: f.value for f in item.fields}
            if isinstance(fields.get('value'), Quantity):
                package = getattr(fields.get('package'), 'value', '')
                out[item.name] = (f'{item.name}, {item.kind.replace("_", " ")} {plain(package, 20)}'.strip(), fields['value'])
    return out


def board_shape(source: bytes, *, id: str, title: str) -> Shape:
    """A circuit board in Reverie 0.6 with its values as sizes. Compiled, not tried: that takes the circuit engine."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.language.parser import V0_6, parse_v0_6, sniff_version

    from .circuits.board import compile_source
    if len(source) > MAX_SOURCE:
        raise SizeError('The design file is larger than 64 KB')
    try:
        if sniff_version(source) != V0_6:
            raise SizeError('A circuit board starts with language mirum "0.6";')
        items = parse_v0_6(source).items
    except ReverieError as exc:
        raise _error(exc.diagnostic) from None
    _check_growth(items)
    compile_source(source)
    found = _board_values(items)

    def make(values):
        changed = _written(source, {n: v for n, (_, v) in found.items()}, {s.key: values[s.key] for s in listed if values[s.key] != s.default})
        compile_source(changed)
        return changed
    listed = tuple(_size(n, label, v) for n, (label, v) in found.items())
    return Shape(id, title, '', 'circuit board', 'about 1 min', listed, make)


# ------------------------------------------------------------------ what a design asks for (Reverie 0.11)

_given = None  # the table that answers now, or None for Mirum's own
_told = False  # whether the person named it for this run of Mirum, so that no other takes its place


def answers():
    """The table that the questions of a design are looked up in: the one that was given, or Mirum's own densities."""
    return _given or _own_answers()


def given_answers():
    return _given


@lru_cache(1)
def _own_answers():
    use_backend()
    from engineering.language.answers import Answers
    from verification.material import _ALIASES, _DENSITY_TABLE
    # A material that is not here has no answer. ``resolve_material`` would take aluminium for it.
    known = {**_DENSITY_TABLE, 'carbon_fibre': _DENSITY_TABLE[_ALIASES['carbon_fibre']]}
    return Answers('Mirum, typical densities', {'density': {
        name: f'{density:g} kg_per_m3' for key, density in known.items() for name in (key, key.replace('_', ' '))}})


def use_answers(table) -> None:
    """From now on ``table`` answers, an ``Answers`` or a record of one. None: Mirum's own again."""
    global _given
    use_backend()
    from engineering.language.answers import Answers
    _given = Answers.of(table) if isinstance(table, dict) else table


def read_answers(path: Path) -> None:
    """The person names this table: it answers for everything in this run of Mirum."""
    global _told
    use_answers(_table_in(path))
    _told = True


def _table_in(path: Path):
    use_backend()
    from engineering.language.answers import MAX_BYTES, Answers, AnswersError
    try:
        with open(path, 'rb') as handle:
            return Answers.read(handle.read(MAX_BYTES + 1))
    except OSError as exc:
        raise SizeError(f'Cannot read {path}: {exc.strerror}') from None
    except AnswersError as exc:
        raise SizeError(f'{plain(path.name, 80)}: {plain(str(exc), 300)}') from None


def answers_beside(design: Path) -> None:
    """A part that Mirum made keeps the table that answered for it, and its design is read with that one, unless another was given."""
    if not _told:
        saved = design.with_name(ANSWERS)
        use_answers(_table_in(saved) if saved.is_file() else None)


def compile_design(source: bytes):
    """The compiled design (ProgramIR v0.2), or ``DesignError``. Pure: no CAD kernel."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.language.parser import V0_2, V0_3, V0_5, V0_7, V0_10, V0_11, parse_construction, sniff_version
    from engineering.language.semantic import compile_construction
    from engineering.language.lexer import most_bytes
    from engineering.program.adapters.occt import construct_supports
    if len(source) > most_bytes(source):
        raise SizeError('The design file is larger than 64 KB, or than 1 MB for Reverie 0.10')
    try:
        version = sniff_version(source)
        if version in (V0_2, V0_3):
            _check_growth(parse_construction(source).items)
        elif version in (V0_5, V0_7, V0_10, V0_11):  # one part of an assembly, on its own
            program = parse_construction(source)
            if program.unit_kind == 'assembly':
                raise SizeError('This is an assembly of several parts, not one part')
            if program.unit_kind == 'solid':
                raise SizeError('This is a bought part, the STEP file of its maker. Place it in an assembly')
            from .assembly import _alone
            _alone(program, program.design)
            _check_growth(program.items, program.header, components=program.components)
        elif version == '0.6':
            raise SizeError('This is a circuit board. `mirum board` with the same file makes it')
        elif source.lstrip().startswith(b'language mirum'):
            raise SizeError('Mirum in the terminal builds Reverie 0.2, 0.3, 0.5, 0.10 and 0.11 designs')
        compiled = compile_construction(source, answers=answers())
    except ReverieError as exc:
        raise _error(exc.diagnostic) from None
    support = construct_supports(compiled.ir, 'occt')
    if not support.supported:
        d = support.diagnostics[0]
        raise DesignError(f'{plain(d.message, 300)} ({d.code})', {'code': d.code, 'message': d.message, 'hint': d.hint})
    return compiled


def has_components(source: bytes) -> bool:
    """Whether some of its steps are inside components, where the editor and the SolidWorks script do not follow them."""
    use_backend()
    from engineering.language.parser import parse_construction
    return bool(parse_construction(source).components)


def compile_solid(source: bytes):
    """The compiled source of a bought part (``CompiledSolid``), or ``DesignError``. Pure: no CAD kernel."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.language.parser import parse_construction
    from engineering.language.semantic import compile_construction
    if len(source) > MAX_SOURCE:
        raise SizeError('The design file is larger than 64 KB')
    try:
        program = parse_construction(source)
        if program.unit_kind != 'solid':
            raise SizeError('A bought part stays one: solid, a name, its points and its file')
        _check_growth(program.items, program.header)
        return compile_construction(source)
    except ReverieError as exc:
        raise _error(exc.diagnostic) from None


def _error(d) -> DesignError:
    return DesignError(f'{plain(d.message, 300)} (line {d.span.start.line}, {d.code})', {
        'code': d.code, 'message': d.message, 'hint': d.hint, 'line': d.span.start.line, 'column': d.span.start.column})


def shape(source: bytes, *, id: str, title: str, about: str = '') -> Shape:
    """A design as a shape: change its sizes, build it like any other."""
    use_backend()
    compile_design(source)

    found, table = sizes(source), given_answers()

    def make(values):
        use_answers(table)  # whatever was opened in between
        changed = with_values(source, {s.key: values[s.key] for s in found if values[s.key] != s.default})
        compile_design(changed)
        return changed
    return Shape(id, title, about, 'STEP', 'under 1 min', found, make)


def from_file(path: Path, say=lambda text: None) -> Shape:
    """The design in a file: one part, or an assembly with the designs beside it or in the same file."""
    from . import assembly
    source = assembly._read(path)
    if len(assembly.split(source)) > 1 or assembly.is_assembly(source):
        return assembly.from_file(path, say)
    title = plain(path.stem.replace('-', ' ').replace('_', ' '), 60).capitalize() or 'Part'
    answers_beside(path)
    return shape(source, id=slug(path.stem), title=title)
