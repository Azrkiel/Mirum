"""Reverie v0.1 canonical formatter (F04).

Style: header line, `design <name> {`, one assignment per line indented two spaces as `name = value;`,
lists inline as `[a, b]`, a quantity as its number text exactly as written plus one space and the
unit, strings re-escaped as ASCII JSON (every non-ASCII, control and DEL character becomes \\uXXXX,
so the output always lexes), LF line endings, one trailing newline. Comments are dropped: the
formatted text is a new source with its own source hash; its syntax tree equals the original's.
"""
from __future__ import annotations

import json
from dataclasses import replace

from .parser import parse
from .syntax import ListValue, Program, Quantity, String, Value


def _value(value: Value) -> str:
    if isinstance(value, Quantity):
        return value.number if value.unit is None else f'{value.number} {value.unit}'
    if isinstance(value, String):
        return json.dumps(value.value, ensure_ascii=True)
    if isinstance(value, ListValue):
        return '[' + ', '.join(_value(item) for item in value.items) + ']'
    raise TypeError('unknown Reverie value')


def format_program(program: Program) -> str:
    lines = [f'language mirum {json.dumps(program.version, ensure_ascii=True)};',
             f'design {program.design} {{']
    lines += [f'  {a.name} = {_value(a.value)};' for a in program.assignments]
    lines.append('}')
    return '\n'.join(lines) + '\n'


def format_source(source: bytes | str) -> str:
    """Parse then format (raises the first ReverieError of the source). "0.2" sources use the 0.2
    formatter, which keeps comments; every other source takes the frozen v0.1 path above."""
    from .parser import V0_2, V0_3, V0_4, V0_5, V0_6, V0_7, V0_8, V0_10, V0_11, parse_v0_2, parse_v0_3, parse_v0_4, parse_v0_5, parse_v0_6, parse_v0_7, parse_v0_8, parse_v0_10, parse_v0_11, sniff_version
    version = sniff_version(source)
    if version == V0_2:
        return format_program_v0_2(parse_v0_2(source))
    if version == V0_3:  # Reverie 0.3: the 0.2 layout, expressions on one line with one space around operators
        return format_program_v0_2(parse_v0_3(source))
    if version == V0_4:  # Reverie 0.4: components before the design, then the 0.3 layout
        return format_program_v0_2(parse_v0_4(source))
    if version == V0_5:  # Reverie 0.5 (R4): the 0.4 layout
        return format_program_v0_2(parse_v0_5(source))
    if version == V0_6:  # Reverie 0.6: boards, in the 0.5 layout
        return format_program_v0_2(parse_v0_6(source))
    if version == V0_7:  # Reverie 0.7: assemblies with joints, in the 0.5 layout
        return format_program_v0_2(parse_v0_7(source))
    if version == V0_8:  # Reverie 0.8: devices, in the 0.5 layout
        return format_program_v0_2(parse_v0_8(source))
    if version == V0_10:  # Reverie 0.10: the 0.5 layout again
        return format_program_v0_2(parse_v0_10(source))
    if version == V0_11:  # Reverie 0.11: the same, with names before lines and questions on a line of their own
        return format_program_v0_2(parse_v0_11(source))
    if version == '0.9':  # Reverie 0.9: chips, whose formulas are their own
        from .chip import format_chip
        return format_chip(source)
    return format_program(parse(source))


# ---------------------------------------------------------------- Reverie 0.2 (LANGUAGE-0.2.md section 11)

def _comment_lines(texts, indent: str) -> list[str]:
    return [f'{indent}//{text}' for text in texts]


def _with_trailing(line: str, trailing) -> str:
    return line if trailing is None else f'{line} //{trailing}'


def _multiline(value) -> bool:
    from .syntax import ListV2
    if not isinstance(value, ListV2):
        return False
    if value.closing or any(n.leading or n.trailing is not None for n in value.item_notes):
        return True
    if any(_multiline(item) for item in value.items):
        return True
    return len(value.items) >= 2 and all(isinstance(item, ListV2) for item in value.items)


def _value_v2(value, indent: str) -> str:
    from .syntax import EXPRESSION_NODES, ContentHash, ListV2, Ref
    if isinstance(value, (Ref, ContentHash)):
        return value.text
    if isinstance(value, EXPRESSION_NODES):
        from .expressions import expression_text
        return expression_text(value)
    if not isinstance(value, ListV2):
        return _value(value)
    if value.label is not None:  # Reverie 0.11
        return f'{value.label}: {_value_v2(replace(value, label=None), indent)}'
    if not _multiline(value):
        return '[' + ', '.join(_value_v2(item, indent) for item in value.items) + ']'
    inner = indent + '  '
    lines = ['[']
    count = len(value.items)
    for k, item in enumerate(value.items):
        notes = value.item_notes[k] if k < len(value.item_notes) else None
        if notes is not None:
            lines += _comment_lines(notes.leading, inner)
        text = inner + _value_v2(item, inner) + (',' if k < count - 1 else '')
        lines.append(_with_trailing(text, notes.trailing if notes is not None else None))
    lines += _comment_lines(value.closing, inner)
    lines.append(indent + ']')
    return '\n'.join(lines)


def _statement(lines: list, notes, indent: str, text: str) -> None:
    lines += _comment_lines(notes.leading, indent)
    lines.append(_with_trailing(text, notes.trailing))


def _block_v2(lines: list, head: str, notes, fields, close_notes, indent: str) -> None:
    _statement(lines, notes, indent, head + ' {')
    inner = indent + '  '
    for f in fields:
        _statement(lines, f.notes, inner, f'{inner}{f.name} = {_value_v2(f.value, inner)};')
    lines += _comment_lines(close_notes.leading, inner)  # comments before } stay inside the block
    lines.append(_with_trailing(indent + '}', close_notes.trailing))


def _items_v2(lines: list[str], items, ind: str) -> None:
    from .syntax import (AskDecl, BoardDecl, CheckDecl, ExportDecl, Field, ImportDecl, JointDecl, LetDecl, NameDecl, PlaceDecl,
                         RequireDecl, StepDecl, UseDecl)
    for item in items:
        if isinstance(item, StepDecl):
            _block_v2(lines, f'{ind}{item.kind} {item.name}', item.notes, item.fields, item.close_notes, ind)
        elif isinstance(item, ImportDecl):  # U2
            _statement(lines, item.notes, ind, f'{ind}use {item.unit} {item.name} = {import_target_text(item)};')
        elif isinstance(item, PlaceDecl):  # Reverie 0.5 (U3)
            if item.fields:
                _block_v2(lines, f'{ind}{item.kind} {item.name} = {item.child}', item.notes, item.fields,
                          item.close_notes, ind)
            else:
                _statement(lines, item.notes, ind, f'{ind}{item.kind} {item.name} = {item.child};')
        elif isinstance(item, ExportDecl):  # Reverie 0.5 (U3): an assembly's export
            _statement(lines, item.notes, ind, ind + header_text(item))
        elif isinstance(item, CheckDecl):  # Reverie 0.5 (U3)
            _statement(lines, item.notes, ind, ind + check_text(item))
        elif isinstance(item, JointDecl):  # Reverie 0.7
            _block_v2(lines, f'{ind}joint {item.name} = {item.motion}', item.notes, item.fields, item.close_notes, ind)
        elif isinstance(item, BoardDecl):  # Reverie 0.6
            head = ind + ' '.join([item.item, *([item.name] if item.name else []),
                                   *(['=', item.kind] if item.name and item.kind else [item.kind] if item.kind else [])])
            if item.item == 'net':
                _statement(lines, item.notes, ind, f'{head} = {_value_v2(item.value, ind)};')
            elif (item.item in ('simulate', 'automatic') or item.item == 'part' and item.value is not None) and not item.fields and not item.close_notes.leading:
                _statement(lines, item.notes, ind, f'{head};')
            else:
                _block_v2(lines, head, item.notes, item.fields, item.close_notes, ind)
        elif isinstance(item, UseDecl):
            _block_v2(lines, f'{ind}use {item.component} {item.name}', item.notes, item.args, item.close_notes, ind)
        elif isinstance(item, RequireDecl):
            _block_v2(lines, f'{ind}require', item.notes, item.fields, item.close_notes, ind)
        elif isinstance(item, LetDecl):
            _statement(lines, item.notes, ind, f'{ind}let {item.name} = {_value_v2(item.value, ind)};')
        elif isinstance(item, AskDecl):  # Reverie 0.11
            _statement(lines, item.notes, ind, f'{ind}ask {item.name}: {item.type} = {_value(item.value)};')
        elif isinstance(item, NameDecl):
            _statement(lines, item.notes, ind, f'{ind}name {item.name} = {item.target.text};')
        elif isinstance(item, Field):
            _statement(lines, item.notes, ind, f'{ind}{item.name} = {_value_v2(item.value, ind)};')
        else:  # pragma: no cover - the parser builds only these
            raise TypeError('unknown Reverie 0.2 item')


def _compares(parts) -> str:
    return ' and '.join(f'{_value_v2(c.left, "")} {c.op} {_value_v2(c.right, "")}' for c in parts)


def clause_text(c) -> str:
    """The canonical text of one R3 contract clause (also what the interface hash covers)."""
    if c.kind == 'requires':
        return f'requires {_compares(c.parts)};'
    if c.kind == 'ensures_value':
        return f'ensures value {_compares(c.parts)};'
    subjects = ', '.join(r.text for r in c.subjects)
    return f'ensures measured {c.measure}({subjects}) {c.op} {_value_v2(c.limit, "")};'


def header_text(h) -> str:
    """U2: the canonical text of one item of a part's header (an export or a measured clause)."""
    if h.kind == 'export':
        return f'export {h.name} = {_value_v2(h.value, "")};'
    return clause_text(h)


def check_text(c) -> str:
    """Reverie 0.5 (U3): the canonical text of an assembly check (also what the interface hash covers)."""
    subjects = ', '.join(r.text for r in c.subjects)
    if c.op is None:
        return f'check {c.check}({subjects});' if subjects else f'check {c.check};'
    if not subjects:  # Reverie 0.8: a limit on the whole device
        return f'check {c.check} {c.op} {_value_v2(c.limit, "")};'
    return f'check {c.check}({subjects}) {c.op} {_value_v2(c.limit, "")};'


def import_target_text(item) -> str:
    return json.dumps(item.target, ensure_ascii=True) if item.target_kind == 'string' else item.target


def where_text(param) -> str:
    return _compares(param.where)


def format_program_v0_2(program) -> str:
    lines: list[str] = []
    _statement(lines, program.header_notes, '', f'language mirum {json.dumps(program.version, ensure_ascii=True)};')
    for comp in program.components:  # Reverie 0.4: components before the design
        params = ', '.join(f'{p.name}: {p.type}' + (f' where {_compares(p.where)}' if p.where else '')
                           for p in comp.params)
        if comp.clauses:  # R3: contract clauses between the parameters and the body
            _statement(lines, comp.notes, '', f'component {comp.name}({params})')
            for c in comp.clauses:
                _statement(lines, c.notes, '  ', '  ' + clause_text(c))
            lines.append('{')
        else:
            _statement(lines, comp.notes, '', f'component {comp.name}({params}) {{')
        _items_v2(lines, comp.items, '  ')
        lines += _comment_lines(comp.close_notes.leading, '  ')
        lines.append(_with_trailing('}', comp.close_notes.trailing))
    if program.unit_kind in ('part', 'solid') and program.header:  # U2: exports and clauses between the name and the body
        _statement(lines, program.design_notes, '', f'{program.unit_kind} {program.design}')
        for h in program.header:
            _statement(lines, h.notes, '  ', '  ' + header_text(h))
        lines.append('{')
    else:
        _statement(lines, program.design_notes, '', f'{program.unit_kind} {program.design} {{')
    ind = '  '
    _items_v2(lines, program.items, ind)
    lines += _comment_lines(program.close_notes.leading, ind)
    lines.append(_with_trailing('}', program.close_notes.trailing))
    lines += _comment_lines(program.end_comments, '')
    return '\n'.join(lines) + '\n'
