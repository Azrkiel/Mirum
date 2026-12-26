"""Reverie 0.7: solids (LANGUAGE-0.7.md section 6).

A solid is the shape of a STEP file that somebody else made, such as a motor or a bearing. Its source names the file by what is in it, points
to attach by, and who makes it under what number. ``compile_solid`` reads no file: it lowers the source to its record
(``mirum_solid_ir_v0_1``), its interface and their hashes. The worker opens the file and measures it.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .diagnostics import make, snippet
from .syntax import ContentHash, Field, LetDecl, ListV2, String

__all__ = ['SOLID_RECORD_VERSION', 'CompiledSolid', 'compile_solid']

SOLID_RECORD_VERSION = 'mirum_solid_ir_v0_1'
MAX_TEXT = 200  # letters of a maker or a number; proposed, LANGUAGE-0.7.md section 6
FIELDS = ('file', 'maker', 'number')


@dataclass(frozen=True)
class _Design:
    design: str


@dataclass(frozen=True)
class CompiledSolid:
    """What units.py and the certificate need of a compiled solid (the counterpart of CompiledConstruction)."""
    record: dict
    ir_bytes: bytes
    ir_sha256: str
    interface: dict
    interface_sha256: str
    exports: tuple
    work_units: int
    ir: _Design
    file_sha256: str
    maker: str | None = None
    number: str | None = None
    imports: tuple = ()
    obligations: tuple = ()
    unit_kind: str = 'solid'


def _canonical(record) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def _field(f: Field, fields: dict) -> None:
    from .lower_construct import _HASH
    if f.name not in FIELDS:
        raise make('MEL-C003', f.name_span, 'a solid takes ' + ', '.join(FIELDS), field_name=f.name)
    if f.name in fields:
        raise make('MEL-C005', f.name_span, f'{f.name} is set twice', field_name=f.name)
    if f.name == 'file':
        if not isinstance(f.value, ContentHash) or not _HASH.fullmatch(f.value.text):
            raise make('MEL-C042', f.value.span, 'a solid names its STEP file by what is in it: sha256: and 64 lower-case hex digits', field_name='file')
        fields['file'] = f.value.text[7:]
        return
    if not isinstance(f.value, String):
        raise make('MEL-C009', f.value.span, f'{f.name} is a text in quotes', field_name=f.name)
    if not 1 <= len(f.value.value) <= MAX_TEXT:
        raise make('MEL-C012', f.value.span, f'{f.name} has from 1 to {MAX_TEXT} characters', field_name=f.name)
    fields[f.name] = f.value.value


def _points(program, values) -> list[dict]:
    from .expressions import dims_text
    from .lower_construct import _decimal_text
    out, seen = [], set()
    for h in program.header:
        values._check(h.span)
        if h.kind != 'export':
            raise make('MEL-C042', h.span, 'a solid states no measures: nothing says what the shape in the file should be')
        values._plain_name(h.name, h.name_span)
        if h.name in seen:
            raise make('MEL-C005', h.name_span, f'export {h.name!r} is declared twice')
        seen.add(h.name)
        values._cost(1, h.span)
        if not (isinstance(h.value, ListV2) and len(h.value.items) == 3):
            raise make('MEL-C042', h.value.span, 'a solid exports points [x, y, z]; the faces and edges of a file have no names that stay')
        point = []
        for node in h.value.items:
            val = values._evaluate(node)
            if tuple(val.dims) != (1, 0, 0, 0, 0):
                raise make('MEL-C010', node.span, f'a point export is three lengths, not {dims_text(val.dims)}')
            point.append(_decimal_text(val.exact, node.span))
        out.append({'name': h.name, 'point': point})
    return out


def compile_solid(program, source: bytes, *, source_id: str | None = None, deadline=lambda span: None) -> CompiledSolid:
    from .lower_construct import COMPILER_VERSION_V0_7, _Compiler
    values = _Compiler(program, source, source_id, deadline)  # lets and the arithmetic of points, as in a part
    if program.components:
        raise make('MEL-C042', program.components[0].span, 'a solid has no components: its shape comes from its file')
    fields: dict = {}
    for item in program.items:
        values._check(item.span)
        if isinstance(item, LetDecl):
            values._let(item)
        elif isinstance(item, Field):
            _field(item, fields)
        else:
            raise make('MEL-C042', item.span, f'{snippet(program.design)} is a solid: its shape comes from its file, so it has no steps')
    if 'file' not in fields:
        raise make('MEL-C042', program.design_span, 'a solid needs its STEP file: file = sha256:<64 hex digits>;')
    points = _points(program, values)
    interface = {'part': program.design, 'exports': [{'name': p['name'], 'kind': 'point', 'point': p['point']} for p in points], 'clauses': []}
    iface_sha = hashlib.sha256(_canonical(interface)).hexdigest()
    record = {'schema_version': SOLID_RECORD_VERSION, 'language_version': program.version, 'compiler_version': COMPILER_VERSION_V0_7, 'solid': program.design,
              'file_sha256': fields['file'], 'points': points, 'maker': fields.get('maker'), 'number': fields.get('number'), 'interface_sha256': iface_sha,
              'provenance': {'kind': 'language', 'source_sha256': hashlib.sha256(source).hexdigest(),
                             **({'source_id': source_id} if source_id is not None else {})}}
    data = _canonical(record)
    return CompiledSolid(record, data, hashlib.sha256(data).hexdigest(), interface, iface_sha, tuple(points), values.work, _Design(program.design),
                         fields['file'], fields.get('maker'), fields.get('number'))
