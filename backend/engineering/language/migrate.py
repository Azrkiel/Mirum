"""``reverie migrate``: move a Reverie 0.2 construction design to Reverie 0.3 and show what changes (Reverie R2).

Reverie 0.2 stays frozen; a 0.2 file gains the 0.3 checks (operator obligations, linear solids) only through this
migration. The migration rewrites the header to ``"0.3"`` and nothing else, compiles the file under both versions
and reports:

* ``clean``: 0.3 accepts it and its IR equals the 0.2 IR apart from the version fields and the source hash
  (``semantic_diff`` is empty);
* ``refused``: 0.3 refuses it; ``refused_bodies`` names every solid that is used twice (MEL-C022) or never used
  (MEL-C023), each with its span, and ``diagnostic`` gives any other 0.3 refusal;
* ``changed``: 0.3 accepts it with a different IR (``semantic_diff`` lists the paths); this is never expected.

It never edits the file in place and never adds copy steps: fixing a refused body is a design decision.
"""
from __future__ import annotations

import json
import re

from .diagnostics import ReverieError

__all__ = ['migrate_v0_2_to_v0_3', 'migrate_v0_3_to_v0_4', 'semantic_ir']

_HEADER = re.compile(rb'((?:[ \t\r\n]|//[^\n]*(?:\n|$))*language[ \t\r\n]+mirum[ \t\r\n]+")0\.2(")')
_VERSION_FIELDS = ('language_version', 'compiler_version')


def semantic_ir(ir_bytes: bytes) -> dict:
    """The IR without what a header change alone must change: the version fields and the source hash."""
    ir = json.loads(ir_bytes)
    for k in _VERSION_FIELDS:
        ir.pop(k, None)
    ir.get('provenance', {}).pop('source_sha256', None)
    return ir


def _diff(a, b, path='') -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += _diff(a.get(k), b.get(k), f'{path}.{k}' if path else k)
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += _diff(x, y, f'{path}[{i}]')
        return out
    return [] if a == b else [path or '.']


def migrate_v0_2_to_v0_3(source: bytes | str) -> dict:
    from .lower_construct import compile_construction_program
    from .parser import parse_v0_3
    from .semantic import compile_construction
    data = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    match = _HEADER.match(data)
    if match is None:
        raise ValueError('not a Reverie 0.2 file: the header must be language mirum "0.2";')
    before = compile_construction(data)  # a 0.2 refusal propagates: only valid 0.2 files migrate
    migrated = data[:match.start(2) - 3] + b'0.3' + data[match.start(2):]
    out = {'source': migrated, 'status': None, 'semantic_diff': [], 'refused_bodies': [], 'diagnostic': None}
    faults: list = []
    try:
        program = parse_v0_3(migrated)
        after = compile_construction_program(program, migrated, linear_faults=faults)
    except ReverieError as exc:
        d = exc.diagnostic
        out['diagnostic'] = {'code': d.code, 'line': d.span.start.line, 'column': d.span.start.column,
                             'message': d.message}
        after = None
    out['refused_bodies'] = faults
    if faults or after is None:
        out['status'] = 'refused'
        return out
    out['semantic_diff'] = _diff(semantic_ir(before.ir_bytes), semantic_ir(after.ir_bytes))
    out['status'] = 'clean' if not out['semantic_diff'] else 'changed'
    return out


_HEADER_V0_3 = re.compile(rb'((?:[ \t\r\n]|//[^\n]*(?:\n|$))*language[ \t\r\n]+mirum[ \t\r\n]+")0\.3(")')


def migrate_v0_3_to_v0_4(source: bytes | str) -> dict:
    """Reverie M3: rewrite a 0.3 file's header to "0.4" and nothing else. 0.4 adds components and the keywords
    ``component`` and ``use``; a 0.3 file that uses either as a name is ``refused`` with that diagnostic, never
    rewritten. Otherwise the IR must be unchanged apart from the version fields and the source hash."""
    from .parser import parse_v0_4
    from .semantic import compile_construction
    data = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    match = _HEADER_V0_3.match(data)
    if match is None:
        raise ValueError('not a Reverie 0.3 file: the header must be language mirum "0.3";')
    before = compile_construction(data)  # a 0.3 refusal propagates: only valid 0.3 files migrate
    migrated = data[:match.start(2) - 3] + b'0.4' + data[match.start(2):]
    out = {'source': migrated, 'status': None, 'semantic_diff': [], 'refused_bodies': [], 'diagnostic': None}
    try:
        parse_v0_4(migrated)
        after = compile_construction(migrated)
    except ReverieError as exc:
        d = exc.diagnostic
        out['diagnostic'] = {'code': d.code, 'line': d.span.start.line, 'column': d.span.start.column,
                             'message': d.message}
        out['status'] = 'refused'
        return out
    out['semantic_diff'] = _diff(semantic_ir(before.ir_bytes), semantic_ir(after.ir_bytes))
    out['status'] = 'clean' if not out['semantic_diff'] else 'changed'
    return out
