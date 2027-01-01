"""Numbered faces and edges across an edit (LANGUAGE-0.11.md section 6).

``plate.side_3`` is what the third line of a sketch makes, and ``plate.side_edge_3`` the corner where that line starts. Add a line before
it, and the same text is another face: it compiles, and the shell opens another side. This module compares two versions of a design and finds every such number that was left as written and
stands for another line now. It reads syntax trees and works nothing out.

``stale_references(before, after)`` lists them. ``follow(before, after, lines)`` rewrites them where the caller knows which line is
which, as an editor does.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .diagnostics import ReverieError
from .expressions import expression_text
from .syntax import (ExportDecl, Field, LetDecl, ListV2, NameDecl, ProgramV2, Ref, RequireDecl, StepDecl, String, UseDecl)

__all__ = ['Stale', 'same_lines', 'stale_references', 'follow']

_NUMBERED = re.compile(r'(side|start_edge|end_edge|side_edge)_([1-9][0-9]{0,4})')
LINE_GROUPS = ('side', 'start_edge', 'end_edge', 'side_edge')  # what a line makes: plate.side_3, or plate.side.back in 0.11
_ANY = re.compile(rb'\.(?:side|start_edge|end_edge|side_edge)(?:_[1-9]|\.)')
_HOPS = 64  # aliases, copies and moves between a name and the step that made the face


@dataclass(frozen=True)
class Stale:
    path: str  # the field that holds the reference: cup.remove, or the name of a name or an export
    where: str  # 'field' | 'name' | 'export'
    text: str  # the reference as written: plate.side_3
    line: str  # the line that it stood for, as written
    now: str | None  # the same line's selector now, or None: gone, or it cannot be told
    span: object  # of the reference in the new source

    def message(self) -> str:
        head = self.text.split('.')[0]
        went = f'which is {head}.{self.now} now' if self.now else 'and which line that is now cannot be told'
        corner = 'the corner at the start of ' if '.side_edge' in self.text else ''
        return f'{self.path} says {self.text}, which was {corner}the line {self.line}, {went}'

    def as_dict(self) -> dict:
        return {'path': self.path, 'reference': self.text, 'line': self.line, 'now': self.now,
                'at': {'line': self.span.start.line, 'column': self.span.start.column}}


@dataclass(frozen=True)
class _Line:
    tag: str
    text: str
    name: str | None


# ---------------------------------------------------------------- which line is which

def same_lines(old: list, new: list) -> dict:
    """{number in ``old``: number in ``new``, or None when it is gone or cannot be told}, both from 1."""
    if [x.tag for x in old] == [x.tag for x in new]:
        differ = [k for k, (a, b) in enumerate(zip(old, new)) if a.text != b.text]
        was, came = {old[k].text for k in differ}, {new[k].text for k in differ}
        out = {k + 1: k + 1 for k in range(len(old))}
        for k in differ:  # another size in the same place is the same line; an entry that stands elsewhere now has moved
            if old[k].text in came:
                places = [j for j in differ if new[j].text == old[k].text]
                alone = len(places) == 1 and sum(old[j].text == old[k].text for j in differ) == 1
                out[k + 1] = places[0] + 1 if alone else None
            elif new[k].text in was:
                out[k + 1] = None
    else:
        front = 0
        while front < min(len(old), len(new)) and old[front].text == new[front].text:
            front += 1
        back = 0
        while back < min(len(old), len(new)) - front and old[-1 - back].text == new[-1 - back].text:
            back += 1
        shift = len(new) - len(old)
        out = {k + 1: k + 1 if k < front else k + 1 + shift if k >= len(old) - back else None for k in range(len(old))}
    names = {x.name: k for k, x in enumerate(new, 1) if x.name is not None}
    for k, x in enumerate(old, 1):
        if x.name in names:
            out[k] = names[x.name]
        elif out[k] is not None and new[out[k] - 1].name is not None and any(o.name == new[out[k] - 1].name for o in old):
            out[k] = None  # that place has the name of another line
    return out


def _now(made: str, number: int, old: list, new: list, lines: dict) -> int | None:
    """The number of the same face, edge or corner. ``lines``: which line is which. A corner is where the line before it ends, so a line
    that is split keeps its corner at the first half and everything else at the second."""
    if made != 'side_edge':
        return lines.get(number)
    if number > 1:
        before = lines.get(number - 1)
        return None if before is None else before + 1 if before < len(new) else 1
    return 1 if len(new) > 1 and len(old) > 1 else None  # the start of the outline; a circle and a loop have none


# ---------------------------------------------------------------- what a reference stands for

class _Tree:
    def __init__(self, program: ProgramV2):
        self.program = program
        self.items = {i.name: i for i in program.items if hasattr(i, 'name') and not isinstance(i, Field)}
        self.components: dict[str, list] = {}
        for c in program.components:
            self.components.setdefault(c.name, []).append(c)

    def scope_of(self, use: UseDecl):
        found = [c for c in self.components.get(use.component, ()) if {p.name for p in c.params} == {a.name for a in use.args}]
        return {i.name: i for i in found[0].items if hasattr(i, 'name')} if len(found) == 1 else None

    def line(self, ref: Ref, items: dict) -> tuple | None:
        """(what a line makes, its number, the step kind, the lines of the sketch, the sketch) of a reference to what one line makes, or
        None for any other. The number is None when the outline has no such line."""
        parts = ref.parts
        for _ in range(_HOPS):
            item = items.get(parts[0])
            if isinstance(item, UseDecl) and len(parts) > 1:
                items, parts = self.scope_of(item), parts[1:]
                if items is None:
                    return None
            elif isinstance(item, NameDecl):
                parts = item.target.parts + parts[1:]
            elif isinstance(item, StepDecl) and item.kind in ('copy', 'move') and isinstance(
                    held := self._field(item, 'source' if item.kind == 'copy' else 'target'), Ref):
                parts = held.parts + parts[1:]
            else:
                break
        named = len(parts) == 3 and parts[1] in LINE_GROUPS
        found = _NUMBERED.fullmatch(parts[1]) if len(parts) == 2 else None
        if not (found or named) or not isinstance(item, StepDecl):
            return None
        sketch, lines = self.lines(self._field(item, 'profile'), items)
        if lines is None:
            return None
        if named:
            number = next((k for k, x in enumerate(lines, 1) if x.name == parts[2]), None)
            return parts[1], number, item.kind, lines, sketch
        number = int(found.group(2))
        return found.group(1), number if number <= len(lines) else None, item.kind, lines, sketch

    @staticmethod
    def _field(step: StepDecl, name: str):
        held = step.get(name)
        return None if held is None else held.value

    def lines(self, value, items: dict) -> tuple:
        """(the sketch that a profile names, its lines with ``close`` as the last one), or (None, None)."""
        sketch = None
        for _ in range(_HOPS):
            if not isinstance(value, Ref):
                break
            item = items.get(value.parts[0])
            sketch = item if isinstance(item, StepDecl) else sketch
            value = (item.target if isinstance(item, NameDecl) else item.value if isinstance(item, LetDecl)
                     else self._field(item, 'profile') if isinstance(item, StepDecl) and item.kind == 'sketch' else None)
        if not isinstance(value, ListV2):
            return None, None
        out = []
        for entry in value.items:
            if not isinstance(entry, ListV2) or not entry.items or not isinstance(entry.items[0], String):
                return None, None
            out.append(_Line(entry.items[0].value, expression_text(entry), entry.label))
        return sketch, out[1:] if out and out[0].tag == 'start' else out

    def references(self):
        """(path, where, reference, the items that it reads) of every reference in a field, a name or an export. What a component
        body says of a solid that it is given is not here: a component does not know that solid's outline."""
        for component in self.program.components:
            yield from self._of(component.items, f'{component.name}.', {i.name: i for i in component.items if hasattr(i, 'name')})
        yield from self._of(self.program.items, '', self.items)
        for h in self.program.header:
            if isinstance(h, ExportDecl):
                for ref in _refs(h.value):
                    yield h.name, 'export', ref, self.items

    @staticmethod
    def _of(items, prefix: str, scope: dict):
        for item in items:
            if isinstance(item, NameDecl):
                yield prefix + item.name, 'name', item.target, scope
            elif isinstance(item, (StepDecl, UseDecl, RequireDecl)):
                name = 'require' if isinstance(item, RequireDecl) else item.name
                for f in item.args if isinstance(item, UseDecl) else item.fields:
                    for ref in _refs(f.value):
                        yield f'{prefix}{name}.{f.name}', 'field', ref, scope


def _refs(value) -> list:
    if isinstance(value, Ref):
        return [value]
    return [r for x in value.items for r in _refs(x)] if isinstance(value, ListV2) else []


def _tree(source: bytes) -> _Tree | None:
    from .parser import CONSTRUCTION_VERSIONS, parse_construction, sniff_version
    try:
        return _Tree(parse_construction(source)) if sniff_version(source) in CONSTRUCTION_VERSIONS else None
    except ReverieError:
        return None


# ---------------------------------------------------------------- comparing two versions

def _left_as_written(before: _Tree, after: _Tree, renames: dict):
    """(path, where, new reference, what it stood for, what it stands for) of every numbered reference in both versions. What says a
    ``name`` holds no number itself; the name does."""
    old: dict = {}
    for path, where, ref, items in before.references():
        head, _, field = path.partition('.')
        new_path = path if where == 'export' else '.'.join(p for p in (renames.get(head, head), field) if p)
        old[new_path, where, '.'.join((renames.get(ref.parts[0], ref.parts[0]), *ref.parts[1:]))] = (ref, items)
    for path, where, ref, items in after.references():
        found = old.get((path, where, ref.text))
        if found is None or not (_NUMBERED.fullmatch(ref.parts[-1]) or len(ref.parts) > 2 and ref.parts[-2] in LINE_GROUPS):
            continue
        was, now = before.line(*found), after.line(ref, items)
        if was is not None and was[1] is not None and now is not None:
            yield path, where, ref, was, now


def stale_references(before: bytes, after: bytes, *, restated=frozenset(), renames: dict | None = None) -> list[Stale]:
    """Every numbered face or edge that both versions have in the same field, and that stands for another line in ``after``. ``restated``:
    fields and items that the edit says itself, as ``step.field`` or ``name``; what it says is meant. ``renames``: old name -> new."""
    if not _ANY.search(after):
        return []
    a, b = _tree(before), _tree(after)
    if a is None or b is None:
        return []
    out = []
    for path, where, ref, (made, number, kind, lines, _), (_, number_now, kind_now, lines_now, _) in _left_as_written(a, b, renames or {}):
        if where != 'export' and (path in restated or path.partition('.')[0] in restated):
            continue
        now = _now(made, number, lines, lines_now, same_lines(lines, lines_now)) if kind == kind_now else None
        if now != number_now:
            out.append(Stale(path, where, ref.text, lines[number - 1].text, None if now is None else f'{made}_{now}', ref.span))
    return out


def follow(before: bytes, after: bytes, sketch: str, lines: dict) -> tuple[bytes, list[Stale]]:
    """(``after`` with every number that was left as written moved along, those whose line is gone). ``lines`` says which line of
    ``sketch`` is which: old number -> new number, or None."""
    a, b = _tree(before), _tree(after)
    if a is None or b is None:
        return after, []
    edits, lost = [], []
    for path, where, ref, (made, number, _, of, drawn), (_, number_now, _, to, _) in _left_as_written(a, b, {}):
        if drawn is not a.items.get(sketch):
            continue
        now = _now(made, number, of, to, lines)
        if now is None:
            lost.append(Stale(path, where, ref.text, of[number - 1].text, None, ref.span))
        elif now != number_now:
            head = ref.parts[:-1] if _NUMBERED.fullmatch(ref.parts[-1]) else ref.parts[:-2]
            edits.append((ref.span.start.offset, ref.span.end.offset + 1, '.'.join((*head, f'{made}_{now}'))))
    for start, end, text in sorted(edits, reverse=True):
        after = after[:start] + text.encode() + after[end:]
    return after, lost
