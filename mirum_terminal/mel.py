"""MEL designs in the terminal: a design's literal ``let`` values are its sizes.

MEL (Mirum Engineering Language) is data, not code: a file only names shape steps, and Mirum's compiler checks every
name, unit and limit before the CAD kernel sees anything. That is why a design a model wrote can be built here
without the sandbox that generated Python needs.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from . import use_backend
from .shapes import Shape, Size, SizeError, plain, words

DESIGNS = Path(__file__).with_name('designs')
MAX_SOURCE = 64 * 1024


class DesignError(SizeError):
    """A MEL source the compiler refused; ``facts`` is what a repair needs."""

    def __init__(self, message: str, facts: dict):
        super().__init__(message)
        self.facts = facts


def _lets(source: bytes):
    from engineering.language.parser import V0_2, V0_3, V0_4, V0_5, parse_construction, sniff_version
    from engineering.language.syntax import LetDecl, Quantity
    if sniff_version(source) not in (V0_2, V0_3, V0_4, V0_5):
        return []
    return [i for i in parse_construction(source).items if isinstance(i, LetDecl) and isinstance(i.value, Quantity)]


def sizes(source: bytes) -> tuple:
    out = []
    for let in _lets(source):
        number, unit = let.value.number, let.value.unit or ''
        value = int(number) if not unit and '.' not in number else float(number)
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
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters.occt import construct_supports
    if len(source) > MAX_SOURCE:
        raise SizeError('The design file is larger than 64 KB')
    try:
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
        source = path.read_bytes()
    except OSError as exc:
        raise SizeError(f'Cannot read {path}: {exc.strerror}') from None
    return shape(source, id=path.stem, title=path.stem.replace('-', ' ').replace('_', ' ').capitalize())
