"""The source map of a Reverie 0.2 construction design, ``mirum_mel_source_map_v0_1`` (Reverie R5).

The parser's syntax tree as plain JSON, for the independent rechecker (``mirum_recheck``), which may not import
the compiler. The lexer and parser are in the trusted base of the design certificate (guarantees doc, R5), so the
rechecker starts from this tree and redoes everything after it: names, units, dimensions, sketches, obligations,
requirements and the IR. This module imports the parser and nothing from lowering.

Values keep numbers exactly as written: ``{"kind": "quantity", "number": "10", "unit": "mm"}``.
"""
from __future__ import annotations

import hashlib

from engineering.language.diagnostics import Span
from engineering.language.parser import (CONSTRUCTION_VERSIONS, V0_3, V0_4, V0_5, V0_7, V0_10, V0_11, parse_v0_2, parse_v0_3,
                                         parse_v0_4, parse_v0_5, parse_v0_7, parse_v0_10, parse_v0_11, sniff_version)
from engineering.language.syntax import (BinOp, ContentHash, Field, LetDecl, ListV2, NameDecl, Neg, Paren, ProgramV2,
                                         Quantity, Ref, RequireDecl, Sqrt, StepDecl, String, UseDecl)
from engineering.language.syntax import AskDecl, CheckDecl, ExportDecl, ImportDecl, JointDecl, PlaceDecl

__all__ = ['SOURCE_MAP_VERSION', 'source_map', 'program_source_map']

SOURCE_MAP_VERSION = 'mirum_mel_source_map_v0_1'


def _span(span: Span) -> dict:
    return {'line': span.start.line, 'column': span.start.column, 'end_line': span.end.line,
            'end_column': span.end.column}


def _value(value) -> dict:
    if isinstance(value, Quantity):
        return {'kind': 'quantity', 'number': value.number, 'unit': value.unit, 'span': _span(value.span)}
    if isinstance(value, String):
        return {'kind': 'string', 'value': value.value, 'span': _span(value.span)}
    if isinstance(value, ListV2):
        out = {'kind': 'list', 'items': [_value(v) for v in value.items], 'span': _span(value.span)}
        if value.label is not None:  # Reverie 0.11
            out.update(label=value.label, label_span=_span(value.label_span))
        return out
    if isinstance(value, ContentHash):  # Reverie 0.7
        return {'kind': 'hash', 'value': value.text, 'span': _span(value.span)}
    if isinstance(value, Ref):
        return {'kind': 'ref', 'parts': list(value.parts), 'span': _span(value.span)}
    # Reverie 0.3 expressions (Reverie R1)
    if isinstance(value, BinOp):
        return {'kind': 'binary', 'op': value.op, 'left': _value(value.left), 'right': _value(value.right),
                'span': _span(value.span), 'op_span': _span(value.op_span)}
    if isinstance(value, Neg):
        return {'kind': 'neg', 'operand': _value(value.operand), 'span': _span(value.span)}
    if isinstance(value, Sqrt):
        return {'kind': 'sqrt', 'arg': _value(value.arg), 'span': _span(value.span), 'op_span': _span(value.op_span)}
    if isinstance(value, Paren):
        return {'kind': 'paren', 'inner': _value(value.inner), 'span': _span(value.span)}
    raise TypeError(f'not a Reverie 0.2 value: {type(value).__name__}')  # pragma: no cover - parser invariant


def _field(f: Field) -> dict:
    return {'name': f.name, 'value': _value(f.value), 'span': _span(f.span), 'name_span': _span(f.name_span)}


def _item(item) -> dict:
    if isinstance(item, LetDecl):
        return {'item': 'let', 'name': item.name, 'value': _value(item.value), 'span': _span(item.span),
                'name_span': _span(item.name_span)}
    if isinstance(item, AskDecl):  # Reverie 0.11
        return {'item': 'ask', 'name': item.name, 'type': item.type, 'value': _value(item.value), 'span': _span(item.span),
                'name_span': _span(item.name_span), 'type_span': _span(item.type_span)}
    if isinstance(item, NameDecl):
        return {'item': 'name', 'name': item.name, 'target': _value(item.target), 'span': _span(item.span),
                'name_span': _span(item.name_span)}
    if isinstance(item, StepDecl):
        return {'item': 'step', 'kind': item.kind, 'name': item.name, 'fields': [_field(f) for f in item.fields],
                'span': _span(item.span), 'kind_span': _span(item.kind_span), 'name_span': _span(item.name_span)}
    if isinstance(item, RequireDecl):
        return {'item': 'require', 'fields': [_field(f) for f in item.fields], 'span': _span(item.span)}
    if isinstance(item, Field):
        return {'item': 'field', **_field(item)}
    if isinstance(item, UseDecl):  # Reverie 0.4
        return {'item': 'use', 'component': item.component, 'name': item.name, 'args': [_field(f) for f in item.args],
                'span': _span(item.span), 'component_span': _span(item.component_span),
                'name_span': _span(item.name_span)}
    if isinstance(item, ImportDecl):  # Reverie 0.4 (U2)
        out = {'item': 'import', 'name': item.name, 'target': item.target, 'target_kind': item.target_kind,
               'span': _span(item.span), 'name_span': _span(item.name_span),
               'target_span': _span(item.target_span)}
        if item.unit != 'part':  # Reverie 0.5 (U3): use assembly
            out['unit'] = item.unit
        return out
    if isinstance(item, PlaceDecl):  # Reverie 0.5 (U3)
        return {'item': item.kind, 'name': item.name, 'child': item.child, 'fields': [_field(f) for f in item.fields],
                'span': _span(item.span), 'name_span': _span(item.name_span), 'child_span': _span(item.child_span)}
    if isinstance(item, ExportDecl):  # Reverie 0.5 (U3): an assembly's export
        return {'item': 'export', 'name': item.name, 'value': _value(item.value), 'span': _span(item.span),
                'name_span': _span(item.name_span)}
    if isinstance(item, CheckDecl):  # Reverie 0.5 (U3)
        out = {'item': 'check', 'check': item.check, 'span': _span(item.span), 'check_span': _span(item.check_span)}
        if item.check == 'clearance':
            out.update(subjects=[_value(r) for r in item.subjects], op=item.op, limit=_value(item.limit))
        elif item.check == 'moves':  # Reverie 0.7
            out.update(subjects=[_value(r) for r in item.subjects])
        return out
    if isinstance(item, JointDecl):  # Reverie 0.7
        return {'item': 'joint', 'name': item.name, 'motion': item.motion, 'fields': [_field(f) for f in item.fields],
                'span': _span(item.span), 'name_span': _span(item.name_span), 'kind_span': _span(item.kind_span)}
    raise TypeError(f'not a Reverie 0.2 item: {type(item).__name__}')  # pragma: no cover - parser invariant


def _compares(parts) -> list:
    return [{'op': c.op, 'left': _value(c.left), 'right': _value(c.right), 'span': _span(c.span),
             'op_span': _span(c.op_span)} for c in parts]


def _clause(c) -> dict:
    if c.kind == 'ensures_measured':
        return {'kind': c.kind, 'measure': c.measure, 'subjects': [_value(r) for r in c.subjects], 'op': c.op,
                'limit': _value(c.limit), 'span': _span(c.span), 'measure_span': _span(c.measure_span),
                'op_span': _span(c.op_span)}
    return {'kind': c.kind, 'parts': _compares(c.parts), 'span': _span(c.span)}


def _component(c) -> dict:
    params = []
    for p in c.params:
        row = {'name': p.name, 'type': p.type, 'span': _span(p.span), 'name_span': _span(p.name_span),
               'type_span': _span(p.type_span)}
        if p.where:  # Reverie 0.4 (R3)
            row['where'] = _compares(p.where)
        params.append(row)
    out = {'name': c.name, 'params': params, 'items': [_item(i) for i in c.items], 'span': _span(c.span),
           'name_span': _span(c.name_span)}
    if c.clauses:  # Reverie 0.4 (R3)
        out['clauses'] = [_clause(k) for k in c.clauses]
    return out


def program_source_map(program: ProgramV2, source: bytes, *, source_id: str | None = None, answers=None) -> dict:
    out = {'schema_version': SOURCE_MAP_VERSION, 'version': program.version, 'design': program.design,
           'source_sha256': hashlib.sha256(source).hexdigest(), 'items': [_item(i) for i in program.items],
           'design_span': _span(program.design_span), 'block_span': _span(program.block_span)}
    if program.components:  # Reverie 0.4
        out['components'] = [_component(c) for c in program.components]
    if program.unit_kind == 'assembly':  # Reverie 0.5 (U3)
        out['unit_kind'] = 'assembly'
    if program.unit_kind in ('part', 'solid'):  # Reverie 0.4 (U2), 0.7
        out['unit_kind'] = program.unit_kind
        out['header'] = [_clause(h) if h.kind != 'export' else
                         {'kind': 'export', 'name': h.name, 'value': _value(h.value), 'span': _span(h.span),
                          'name_span': _span(h.name_span)} for h in program.header]
    if source_id is not None:
        out['source_id'] = source_id
    if answers is not None and any(isinstance(i, AskDecl) for i in program.items):  # Reverie 0.11: they went in like the source
        out['answers'] = answers.record()
    return out


def source_map(source: bytes | str, *, source_id: str | None = None, answers=None) -> dict:
    """Parse a Reverie 0.2 source and return its source map. Lexical and syntax errors raise ``ReverieError`` exactly as
    the compiler reports them (same lexer and parser); a 0.1 source is not a construction design and raises
    ``ValueError``. ``answers`` (Reverie 0.11): the table that the design was compiled with."""
    data = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    version = sniff_version(data)
    if version not in CONSTRUCTION_VERSIONS:
        raise ValueError('not a Reverie 0.2, 0.3 or 0.4 source')
    program = {V0_3: parse_v0_3, V0_4: parse_v0_4, V0_5: parse_v0_5, V0_7: parse_v0_7, V0_10: parse_v0_10, V0_11: parse_v0_11}.get(version, parse_v0_2)(data)
    return program_source_map(program, data, source_id=source_id, answers=answers)
