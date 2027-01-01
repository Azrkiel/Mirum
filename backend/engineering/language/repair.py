"""Repair facts for a Reverie diagnostic (Reverie roadmap M4).

``repair(source, diagnostic)`` adds what a repair needs, in machine-readable form, without changing the
diagnostic itself (frozen outputs never carry it):

- ``path``: the item and field the diagnostic is on (``plate.distance``), or the item name, or None;
- ``rule``: the code's short rule text;
- ``allowed``: for MEL-C012 and MEL-C013, the allowed values: ``{"choices": [...]}``, ``{"greater_than": 0}``,
  ``{"at_least": x}``, ``{"range": [lo, hi]}`` where the compiler's message states them, else ``{"text": message}``;
  for MEL-C002 the step kinds; else None;
- ``fix``: one suggested patch operation where it is safe to suggest one. A fix with every field set can be applied
  as is (a dead body is removed); a template has ``path`` only and needs a value. None for codes that need a person
  (a contract change, a store entry, an import, a requirement).
"""
from __future__ import annotations

import re

from .diagnostics import CONSTRUCTION, EXECUTION, LEXICAL, RESOURCE, SEMANTIC, SYNTAX, Diagnostic

__all__ = ['repair', 'STEP_KINDS']

STEP_KINDS = ('sketch', 'extrude', 'revolve', 'boolean', 'fillet', 'chamfer', 'shell', 'pattern', 'sweep', 'loft')
LATER_KINDS = {'0.10': ('move', 'coil', 'pipe', 'group'), '0.11': ('move', 'coil', 'pipe', 'group')}  # what a version has besides
_NO_FIX = frozenset({'MEL-C018', 'MEL-C019', 'MEL-C025', 'MEL-C028', 'MEL-C029', 'MEL-C030', 'MEL-C031',
                     'MEL-C032', 'MEL-C035', 'MEL-R009', 'MEL-R010', 'MEL-R011', 'MEL-R012', 'MEL-P002',
                     'MEL-P003', 'MEL-C046', 'MEL-C047', 'MEL-C048', 'MEL-C049'})
_SET_FIX = frozenset({'MEL-C009', 'MEL-C010', 'MEL-C011', 'MEL-C012', 'MEL-C013', 'MEL-C024', 'MEL-C026',
                      'MEL-S004', 'MEL-S005', 'MEL-S006', 'MEL-S007', 'MEL-S008'})


def _rule(code: str) -> str | None:
    for table in (LEXICAL, SYNTAX, SEMANTIC, CONSTRUCTION, RESOURCE, EXECUTION):
        if code in table:
            return table[code]
    return None


def _allowed(d: Diagnostic, version: str | None = None):
    msg = d.message
    if d.code == 'MEL-C013':
        m = re.search(r'must be one of (\[.*\])', msg)
        if m:
            choices = [a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", m.group(1))]
            if choices:
                return {'choices': choices}
        return {'text': msg}
    if d.code == 'MEL-C012':
        if re.search(r'greater than zero|> 0(?![.\d])', msg):
            return {'greater_than': 0}
        m = re.search(r'from (\d+) to (\d+)', msg)
        if m:
            return {'range': [int(m.group(1)), int(m.group(2))]}
        m = re.search(r'\(0, 360\] deg', msg)
        if m:
            return {'greater_than': 0, 'at_most': '360 deg'}
        m = re.search(r'at least (\d+(?:\.\d+)?)(?: ([a-z_]+))?', msg)
        if m:
            return {'at_least': m.group(1) + (' ' + m.group(2) if m.group(2) else '')}
        return {'text': msg}
    if d.code == 'MEL-C002':
        return {'choices': [*STEP_KINDS, *LATER_KINDS.get(version, ())]}
    return None


def _locate(source: bytes, offset: int):
    """(item name, field name) of the innermost design item and field around a byte offset, or (None, None)."""
    from .patch import _Source, _attr
    try:
        src = _Source(source)
    except Exception:  # noqa: BLE001 - a source that does not parse has no items to point at
        return None, None
    for it in src.items:
        if not it.span.start.offset <= offset <= it.span.end.offset:
            continue
        name = _attr(it, 'name', None)
        for f in (_attr(it, 'fields', None) or _attr(it, 'args', None) or ()):
            if f.span.start.offset <= offset <= f.span.end.offset:
                return name, f.name
        return name, None
    return None, None


def _version(raw: bytes) -> str | None:
    from .parser import sniff_version
    return sniff_version(raw)


def repair(source: bytes | str, d: Diagnostic) -> dict:
    raw = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    item, field = _locate(raw, d.span.start.offset)
    path = None if item is None else (f'{item}.{field}' if field else item)
    fix = None
    if d.code not in _NO_FIX and path is not None:
        if d.code == 'MEL-C023':
            fix = {'op': 'remove', 'name': item}
        elif d.code in _SET_FIX and field is not None:
            fix = {'op': 'set', 'path': path, 'value': None}  # a template: the value is the caller's
        elif d.code == 'MEL-C022':
            fix = {'op': 'insert', 'after': None, 'text': None, 'note': 'add a copy step before the second use'}
    return {'path': path, 'rule': _rule(d.code), 'allowed': _allowed(d, _version(raw)), 'fix': fix}
