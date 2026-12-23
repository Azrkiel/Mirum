"""MEL designs in the terminal: a design's literal ``let`` values are its sizes.

MEL (Mirum Engineering Language) is data, not code: a file only names shape steps, and Mirum's compiler checks every
name, unit and limit before the CAD kernel sees anything. That is why a design a model wrote can be built here
without the sandbox that generated Python needs.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from . import use_backend
from .shapes import Shape, Size, SizeError, plain, slug, words

DESIGNS = Path(__file__).with_name('designs')
MAX_SOURCE = 64 * 1024
MAX_BITS = 8192  # of an exact number; ordinary designs stay under a few hundred


class DesignError(SizeError):
    """A MEL source the compiler refused; ``facts`` is what a repair needs."""

    def __init__(self, message: str, facts: dict):
        super().__init__(message)
        self.facts = facts


def _lets(source: bytes):
    from engineering.language.parser import parse_construction
    from engineering.language.syntax import LetDecl, Quantity
    return [i for i in parse_construction(source).items if isinstance(i, LetDecl) and isinstance(i.value, Quantity)]


def _check_growth(items) -> None:
    """Refuses numbers that would take minutes to work out. The compiler's arithmetic is exact, so squaring a value
    a few times over can make a number with millions of digits before its own deadline is looked at. This bounds the
    size of every value from the text alone."""
    from engineering.language.syntax import BinOp, LetDecl, ListV2, Neg, Paren, Quantity, Ref, RequireDecl, Sqrt
    known: dict = {}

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
            raise SizeError(f'The arithmetic on line {node.span.start.line} makes a number that is too long to work '
                            'out exactly. Use fewer multiplications, or write the number.')
        return size
    for item in items:
        if isinstance(item, LetDecl):
            known[(item.name,)] = bits(item.value)
            continue
        for f in getattr(item, 'fields', ()):
            size = bits(f.value)
            if isinstance(item, RequireDecl):
                known[('require', f.name)] = size


def sizes(source: bytes) -> tuple:
    out = []
    for let in _lets(source):
        number, unit = let.value.number, let.value.unit or ''
        exact = Decimal(number)
        value = int(exact) if not unit and '.' not in number and exact == exact.to_integral_value() else float(exact)
        out.append(Size(let.name, words(let.name)[0], unit, value))
    return tuple(out)


def with_values(source: bytes, values: dict) -> bytes:
    """``source`` with new numbers in its lets, everything else byte for byte."""
    edits = []
    for let in _lets(source):
        if let.name in values:
            number = format(Decimal(repr(values[let.name])), 'f')
            text = f'{number} {let.value.unit}' if let.value.unit else number
            edits.append((let.value.span.start.offset, let.value.span.end.offset + 1, text.encode()))
    for start, end, text in sorted(edits, reverse=True):
        source = source[:start] + text + source[end:]
    return source


def compile_design(source: bytes):
    """The compiled design (ProgramIR v0.2), or ``DesignError``. Pure: no CAD kernel."""
    use_backend()
    from engineering.language.diagnostics import MelError
    from engineering.language.parser import V0_2, V0_3, parse_construction, sniff_version
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters.occt import construct_supports
    if len(source) > MAX_SOURCE:
        raise SizeError('The design file is larger than 64 KB')
    try:
        # 0.4 and later add components and imports, which this app does not handle.
        if sniff_version(source) in (V0_2, V0_3):
            _check_growth(parse_construction(source).items)
        elif source.lstrip().startswith(b'language mirum'):
            raise SizeError('Mirum in the terminal builds MEL 0.2 and 0.3 designs')
        compiled = compile_construction(source)
    except MelError as exc:
        d = exc.diagnostic
        raise DesignError(f'{plain(d.message, 300)} (line {d.span.start.line}, {d.code})', {
            'code': d.code, 'message': d.message, 'hint': d.hint, 'line': d.span.start.line,
            'column': d.span.start.column}) from None
    support = construct_supports(compiled.ir, 'occt')
    if not support.supported:
        d = support.diagnostics[0]
        raise DesignError(f'{plain(d.message, 300)} ({d.code})', {'code': d.code, 'message': d.message, 'hint': d.hint})
    return compiled


def shape(source: bytes, *, id: str, title: str, about: str = '') -> Shape:
    """A design as a shape: change its sizes, build it like any other."""
    use_backend()
    compile_design(source)

    found = sizes(source)

    def make(values):
        changed = with_values(source, {s.key: values[s.key] for s in found if values[s.key] != s.default})
        compile_design(changed)
        return changed
    return Shape(id, title, about, 'STEP', 'under 1 min', found, make)


def from_file(path: Path) -> Shape:
    try:
        with open(path, 'rb') as handle:
            source = handle.read(MAX_SOURCE + 1)
    except OSError as exc:
        raise SizeError(f'Cannot read {plain(path, 200)}: {exc.strerror}') from None
    title = plain(path.stem.replace('-', ' ').replace('_', ' '), 60).capitalize() or 'Part'
    return shape(source, id=slug(path.stem), title=title)
