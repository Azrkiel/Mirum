"""``mirum compare``: two parts from their run records, in words for a person (``engineering.program.run_record``)."""
from __future__ import annotations

import re
from pathlib import Path

from . import use_backend
from .shapes import SizeError, plain

RECORD = 'run.json'
MOST_LINES = 40  # of what went in; a design that was drawn anew has hundreds
_UNITS = {'mm': ' mm', 'deg': ' deg', 'kg': ' kg', 'kg_per_mm3': ' kg/mm3', 'K': ' K', '1': '', 'mm3': ' mm3'}


def accepted(text: str) -> float:
    """'0.1%' as a part of a number."""
    found = re.fullmatch(r'\s*(\d+(?:\.\d+)?|\.\d+)\s*%?\s*', text)
    if found is None or not (share := float(found[1]) / 100) <= 1:
        raise SizeError(f'--accept takes a percentage from 0 to 100, like 0.1%, not "{plain(text, 40)}"')
    return share


def _record(where: Path) -> dict:
    from engineering.program import run_record
    path = where.expanduser().resolve()
    path = path / RECORD if path.is_dir() else path
    if not path.is_file():
        raise SizeError(f'There is no {RECORD} in {path.parent}. A part from one Reverie design has it, when this version of Mirum made it')
    try:
        with open(path, 'rb') as handle:
            return run_record.read(handle.read(run_record.MAX_BYTES + 1))
    except OSError as exc:
        raise SizeError(f'Cannot read {path}: {exc.strerror}') from None
    except run_record.RunRecordError as exc:
        raise SizeError(f'{path} cannot be used: {exc}') from None


def _number(value: float) -> str:
    return f'{value:,.6g}' if abs(value) < 1e6 else f'{value:,.0f}'


def _said(value) -> str:
    """One value of a record, short enough for a line."""
    if value is None:
        return 'nothing'
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], (int, float)) and value[1] in _UNITS:
        return f'{value[0]:.10g}{_UNITS[value[1]]}'
    if isinstance(value, dict) and set(value) == {'ref'}:
        return plain(str(value['ref']), 80)
    if isinstance(value, list):
        return plain(f'[{", ".join(map(_said, value))}]', 80)
    return plain(str(value), 80)


def _percent(part: float) -> str:
    return 'from nothing' if part == float('inf') else f'{part:.3g} of its size' if part > 10 else f'{100 * part:.3g}%'


def _line(group: str, what: str, before, after) -> str:
    if group == 'component':
        how = 'is new' if before is None else 'is gone' if after is None else 'is defined another way'
        return f'component {what} {how}'
    if group == 'step' and '.' not in what and (before is None or after is None):
        return f'step {what} ({after or before}) {"is new" if before is None else "is gone"}'
    if group == 'environment' and what == 'ocp_wheel_sha256':
        return 'the CAD kernel is another build'
    return f'{group} {what}: {_said(before)} -> {_said(after)}'


def compare(screen, first: Path, second: Path, accept: str) -> bool:
    """Says what differs. True when no result moved past what is accepted and no requirement changed its verdict."""
    use_backend()
    from engineering.program import run_record
    share = accepted(accept)
    a, b = _record(first), _record(second)
    found = run_record.compare(a, b, accept=share)
    screen.line()
    for what, before, after, part in found['moved']:
        screen.line(f'  {screen.bad("moved")}  {plain(what, 80)}: {_number(before)} -> {_number(after)}  ({_percent(part)})')
    for name, before, after in found['verdicts']:
        text = f'{plain(name, 80)}: {plain(before, 40)} -> {plain(after, 40)}'
        screen.line(f'  {screen.good("now") if after == "passed" else screen.bad("now")}    {text}')
    if not found['moved'] and not found['verdicts']:
        screen.line(f'  {screen.good("same")}  ' + ('The STEP files are the same, byte for byte' if found['same_file'] else
                                                  f'No result moved by more than {100 * share:.6g}%'))
    screen.line(screen.bold('\nWhat went in'))
    lines = [_line(*row) for row in found['changed']]
    for text in lines[:MOST_LINES]:
        screen.line(f'  {plain(text, 240)}')
    if len(lines) > MOST_LINES:
        screen.line(f'  and {len(lines) - MOST_LINES} more')
    if not lines:
        screen.line('  Nothing differs')
    if found['unexplained']:
        screen.line(screen.bad('  The results moved all the same, so the cause is not in these records.'))
    return not found['moved'] and not found['verdicts']
