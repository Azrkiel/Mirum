"""An assembly as the things it places, and the changes a person can make to where they are. Pure: no CAD kernel.

What ``steps.py`` is for one part, this is for an assembly: ``Placing.record()`` is what the editor shows, and ``change()``
turns one edit into a new model and compiles all of it, so an edit gives an assembly that Mirum can build, or an
``EditError`` and no change at all.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from fractions import Fraction

from . import assembly, reverie, steps
from .assembly import Model, label
from .steps import EditError, Values, mm, nice, number

MOST_ROWS = 200  # places in one list; more belong in a grid


@dataclass(frozen=True)
class Change:
    model: Model
    what: str  # for the undo list
    show: str | None = None  # what to look at now
    unit: str | None = None  # the design to open now
    also: tuple = ()  # the other designs that a shared size was changed in


class Placing(Values):
    """One assembly of a model that compiles."""

    def __init__(self, model: Model, unit: str):
        self.compiled = assembly.compile_model(model)
        from engineering.language.lower_construct import _Compiler
        from engineering.language.syntax import CheckDecl, ImportDecl, JointDecl, LetDecl, PlaceDecl
        self.model, self.unit = model, unit
        self.source = model.sources[unit]
        self.program = assembly._parse(self.source)
        items = self.program.items
        self.placed = {i.name: i for i in items if isinstance(i, PlaceDecl)}
        self.lets = {i.name: i for i in items if isinstance(i, LetDecl)}
        self.joints = {i.name: i for i in items if isinstance(i, JointDecl)}
        self.imports = {i.name: i.target for i in items if isinstance(i, ImportDecl)}  # the name here -> the design
        self.checks = [i for i in items if isinstance(i, CheckDecl)]
        self.names = {i.name for i in items if hasattr(i, 'name')}
        self._values = _Compiler(self.program, self.source, None, lambda span: None)
        for let in self.lets.values():
            self._values._let(let)
        done = self.compiled.unit(unit).record
        self.found = {p['name']: p for p in done['placements'] + done['arrays']}
        self.moving = {j['name']: j for j in done.get('joints', ())}

    def design_of(self, name: str) -> str:
        return self.imports[self.placed[name].child]

    def points(self, unit: str) -> list:
        return [e['name'] for e in self.compiled.unit(unit).interface['exports'] if e['kind'] == 'point']

    def heights(self, unit: str) -> dict:
        """{point: how high it is in the part}, for choosing the ones that a flat board lies on."""
        return {e['name']: number(float(Fraction(e['point'][2]))) for e in self.compiled.unit(unit).interface['exports'] if e['kind'] == 'point'}

    def anchors(self, name: str) -> list:
        """The points that ``name`` can be attached to: those of the single placements above it, turned by whole
        quarter turns."""
        out = []
        for other in self.placed:
            if other == name:
                break
            if self.placed[other].kind == 'place' and 'orientation' in self.found[other]['transform']:
                out += [f'{other}.{p}' for p in self.points(self.design_of(other))]
        return out

    # -------------------------------------------------------------- for the page
    def record(self) -> dict:
        return {'sizes': self._sizes(), 'source': self.source.decode('utf-8'), 'placed': [self._item(i) for i in self.placed.values()],
                'checks': [_check(c) for c in self.checks], 'joints': [self._joint(j) for j in self.joints.values()]}

    def _joint(self, joint) -> dict:
        found, through, on = self.moving[joint.name], joint.get('through'), joint.get('on')
        line = None if through is None else {'point': through.value.text} if hasattr(through.value, 'parts') else {'at': [self._amount(n) for n in through.value.items]}
        ends = {k: self._amount(joint.get(k).value) for k in ('from', 'to') if joint.get(k)}
        at = self._amount(joint.get('at').value) if joint.get('at') else {'text': (t := f'{float(Fraction(found["at"])):g} {"deg" if joint.motion == "hinge" else "mm"}'), 'worth': t, 'let': None, 'reads': []}
        return {'name': joint.name, 'label': label(joint.name), 'kind': joint.motion, 'axis': 'XYZ'.index(found['axis']), 'through': [float(Fraction(v)) for v in found.get('through', '000')],
                'line': line, 'lines': [f'{p}.{e}' for p in self.placed if p not in found['moves'] and self.placed[p].kind == 'place' and 'orientation' in self.found[p]['transform']
                                        for e in self.points(self.design_of(p))] if joint.motion == 'hinge' else [],
                'ends': ends, 'set': at, 'from': float(Fraction(found['from'])), 'to': float(Fraction(found['to'])), 'at': float(Fraction(found['at'])), 'on': found['on'],
                'rides': on.value.text if on else None, 'names': [r.text for r in joint.get('moves').value.items], 'moves': found['moves'],
                'checked': any(c.check == 'moves' and joint.name in (s.parts[0] for s in c.subjects) for c in self.checks)}

    def _item(self, item) -> dict:
        from engineering.language.syntax import String
        found, unit = self.found[item.name], self.design_of(item.name)
        out = {'name': item.name, 'label': label(item.name), 'kind': item.kind, 'design': unit, 'design_label': label(unit),
               'assembly': self.model.kind(unit) == 'assembly', 'bought': self.model.kind(unit) == 'solid', 'count': found.get('count', 1), 'note': ' '.join(t.strip() for t in item.notes.leading)[:300],
               'at': [number(float(Fraction(v))) for v in found['transform']['move']], 'points': self.points(unit),
               'heights': self.heights(unit) if self.model.kind(unit) == 'part' and item.kind == 'place' else None,
               'anchors': self.anchors(item.name) if item.kind == 'place' else [], 'attach': None, 'move': None, 'turn': [], 'pattern': None}
        zero = {'text': '0 mm', 'worth': '0 mm', 'let': None, 'reads': []}
        if attach := item.get('attach'):
            out['attach'] = [r.text for r in attach.value.items]
        else:
            out['move'] = [self._amount(n) for n in item.get('move').value.items] if item.get('move') else [zero] * 3
        if turn := item.get('turn'):
            out['turn'] = [{'axis': pair.items[0].value, **self._amount(pair.items[1])} for pair in turn.value.items]
        for kind in ('grid', 'ring', 'at'):
            if f := item.get(kind):
                rows = [f.value] if kind == 'ring' else f.value.items
                out['pattern'] = {'kind': kind, 'rows': [[{'axis': v.value} if isinstance(v, String) else self._amount(v) for v in row.items]
                                                        for row in rows[:MOST_ROWS]], 'more': max(0, len(rows) - MOST_ROWS)}
        return out


def _check(c) -> str:
    from engineering.language.formatter import check_text
    if c.check == 'no_interference':
        return 'No two parts may overlap'
    named = ' and '.join(label(s.parts[0]) for s in c.subjects)
    if c.check == 'moves':
        return f'{named}: nothing in the way'
    return f'{named}: at least {check_text(c).rpartition(">=")[2].strip(" ;")} apart'


# ------------------------------------------------------------------ changing it

def _text(node) -> str:
    from engineering.language.formatter import _value_v2
    return ' '.join(_value_v2(node, '').split())


def _fields(item) -> dict:
    return {f.name: _text(f.value) for f in item.fields}


def _parsed(text: str, version: str = '0.5') -> list:
    return list(assembly._parse(f'language mirum "{version}";\nassembly a {{\n{text}\n}}\n'.encode()).items)


def _item(kind: str, name: str, child: str, fields: dict):
    inside = ' '.join(f'{k} = {v};' for k, v in fields.items())
    return _parsed(f'{kind} {name} = {child} {{ {inside} }}' if fields else f'{kind} {name} = {child};')[0]


def _written(placing: Placing, items) -> Model:
    return placing.model.changed(placing.unit, steps._write(placing.program, items))


def _swapped(placing: Placing, name: str, *, kind=None, rename=None, fields: dict) -> Model:
    """The model with the fields of one placement replaced. Its comments stay."""
    old = placing.placed[name]
    new = replace(_item(kind or old.kind, rename or name, old.child, fields), notes=old.notes, close_notes=old.close_notes)
    return _written(placing, [new if i is old else i for i in placing.program.items])


def _take(placing: Placing, edit: dict):
    item = placing.placed.get(edit['name'])
    if item is None:
        raise EditError('That is not in the assembly any more')
    return item


def _amount(placing: Placing, edit: dict, unit: str) -> str:
    return steps._amount_text(placing, edit['text'], unit)


def _set_node(placing: Placing, edit: dict, node, path: str, unit: str, what: str) -> Change:
    """A new value for one number of a placement, or for the size that it is written as."""
    item = placing.placed[edit['name']]
    text, let = _amount(placing, edit, unit), None if edit.get('own') or node is None else placing._let_of(node)
    if let:
        return Change(placing.model.changed(placing.unit, steps._patched(placing.source, steps._op(let, text))), what, item.name)
    fields = _fields(item)
    fields[path.partition('[')[0]] = _put(fields.get(path.partition('[')[0]), [int(k) for k in path.replace(']', '').split('[')[1:]], text)
    return Change(_swapped(placing, item.name, fields=fields), what, item.name)


def _put(text: str | None, at: list, new: str) -> str:
    """A list as text with the element at ``at`` replaced."""
    if text is None:
        text = '[0 mm, 0 mm, 0 mm]'
    node = _parsed(f'let x = {text};')[0].value
    rows = [[_text(v) for v in row.items] if hasattr(row, 'items') else _text(row) for row in node.items]
    target = rows
    for k in at[:-1]:
        target = target[k]
    target[at[-1]] = new
    return _list(rows)


def _list(rows) -> str:
    return rows if isinstance(rows, str) else '[' + ', '.join(_list(r) for r in rows) + ']'


def _move(placing: Placing, edit: dict) -> Change:
    item, k = _take(placing, edit), edit['along']
    if k not in (0, 1, 2) or item.get('attach'):
        raise EditError('It is attached to another part. Let it go first, then move it')
    node = item.get('move').value.items[k] if item.get('move') else None
    return _set_node(placing, edit, node, f'move[{k}]', 'mm', f'Moved {label(item.name)}')


def _turn(placing: Placing, edit: dict) -> Change:
    """One turn: a new angle, a new axis, one more (``k`` past the last) or, without an angle, one less."""
    item, k = _take(placing, edit), edit['k']
    old = [[_text(v) for v in pair.items] for pair in item.get('turn').value.items] if item.get('turn') else []
    if not isinstance(k, int) or not 0 <= k <= len(old):
        raise EditError('Mirum could not read that change')
    what = f'Turned {label(item.name)}'
    if edit.get('drop'):
        del old[k]
    elif 'axis' in edit:
        if edit['axis'] not in ('X', 'Y', 'Z'):
            raise EditError('Choose X, Y or Z')
        if k == len(old):
            if k == 3:
                raise EditError('Three turns are enough for every direction. Change one of them')
            old.append(['', '90 deg'])
        old[k][0] = f'"{edit["axis"]}"'
    else:
        return _set_node(placing, edit, item.get('turn').value.items[k].items[1], f'turn[{k}][1]', 'deg', what)
    fields = {**({'turn': _list(old)} if old else {}), **{f: v for f, v in _fields(item).items() if f != 'turn'}}
    return Change(_swapped(placing, item.name, fields=fields), what, item.name)


def _pattern(placing: Placing, edit: dict) -> Change:
    """One number of how an array repeats, a row more or less, or another layout."""
    item = _take(placing, edit)
    name, rest = item.name, {f: v for f, v in _fields(item).items() if f not in ('grid', 'ring', 'at')}
    now = next((k for k in ('grid', 'ring', 'at') if item.get(k)), None)
    what = f'Changed how {label(name)} repeats'
    if layout := edit.get('layout'):
        size = nice(steps._positive(edit, 'size', 20.0))
        if layout == 'single':
            return Change(_swapped(placing, name, kind='place', fields=rest), f'Made {label(name)} a single one', name)
        new = {'grid': f'[[{mm(2 * size)}, 0 mm, 0 mm, 2]]', 'ring': '["Z", 90 deg, 4]', 'at': f'[[0 mm, 0 mm, 0 mm], [{mm(2 * size)}, 0 mm, 0 mm]]'}.get(layout)
        if new is None:
            raise EditError('Choose one of the list')
        if item.get('attach'):
            rest = {**{f: v for f, v in rest.items() if f not in ('attach', 'seat')}, 'move': _place_now(placing, name)}
        rest.pop('seat', None)
        return Change(_swapped(placing, name, kind='array', fields={**rest, layout: new}), what if now else f'Repeated {label(name)}', name)
    if now is None:
        raise EditError('It is there only once')
    rows = [[_text(v) for v in row.items] for row in ([item.get(now).value] if now == 'ring' else item.get(now).value.items)]
    if 'add' in edit or 'drop' in edit:
        if now == 'ring':
            raise EditError('A ring has one row')
        if 'drop' in edit:
            if len(rows) == 1:
                raise EditError('It needs at least one')
            del rows[edit['drop']]
        elif now == 'grid' and len(rows) == 3:
            raise EditError('A grid has up to three directions')
        else:
            size = mm(2 * nice(steps._positive(edit, 'size', 20.0)))
            rows.append(['0 mm', size, '0 mm', '2'] if now == 'grid' else ['0 mm', size, '0 mm'])
        return Change(_swapped(placing, name, fields={**rest, now: _list(rows)}), what, name)
    k, n = edit['row'], edit['at']
    row = (item.get(now).value.items if now == 'ring' else item.get(now).value.items[k].items)
    if now == 'ring' and n == 0:
        if edit['text'] not in ('X', 'Y', 'Z'):
            raise EditError('Choose X, Y or Z')
        return Change(_swapped(placing, name, fields={**rest, now: _list([f'"{edit["text"]}"', *rows[0][1:]])}), what, name)
    unit = 'deg' if now == 'ring' and n == 1 else '' if n == (3 if now == 'grid' else 2 if now == 'ring' else -1) else 'mm'
    return _set_node(placing, edit, row[n], f'{now}[{n}]' if now == 'ring' else f'{now}[{k}][{n}]', unit, what)


def _place_now(placing: Placing, name: str) -> str:
    return '[' + ', '.join(f'{_exact(v)} mm' for v in placing.found[name]['transform']['move']) + ']'


def _exact(value: str) -> str:
    """A number of the record as the language writes it: a plain decimal, never cut short."""
    from decimal import Decimal
    return format(Decimal(value), 'f')


def _attach(placing: Placing, edit: dict) -> Change:
    """Holds one of its points on a point of another part, or lets it go where it is now."""
    item = _take(placing, edit)
    if item.kind != 'place':
        raise EditError('Only a single part can be attached. Give the copies a position')
    fields = {f: v for f, v in _fields(item).items() if f not in ('attach', 'move', 'seat')}
    if edit.get('to') is None:
        return Change(_swapped(placing, item.name, fields={**fields, 'move': _place_now(placing, item.name)}), f'Let {label(item.name)} go', item.name)
    if edit['mine'] not in placing.points(placing.design_of(item.name)) or edit['to'] not in placing.anchors(item.name):
        raise EditError('Choose a point of each part')
    if 'orientation' not in placing.found[item.name]['transform']:
        raise EditError('It is turned by an angle that is no quarter turn, so it cannot be attached. Give it a position instead')
    return Change(_swapped(placing, item.name, fields={**fields, 'attach': f'[{edit["mine"]}, {edit["to"]}]'}), f'Attached {label(item.name)}', item.name)


def _new_name(placing: Placing, wanted: str) -> str:
    wanted, n = wanted[:56], 1
    if wanted not in placing.names:
        return wanted
    while f'{wanted}_{n + 1}' in placing.names:
        n += 1
    return f'{wanted}_{n + 1}'


def _with_placed(placing: Placing, new, after=None) -> list:
    """The assembly's items with one more placement, after ``after`` or after the last one."""
    from engineering.language.syntax import CheckDecl, ExportDecl, JointDecl
    items = list(placing.program.items)
    at = items.index(after) + 1 if after else next((k for k, i in enumerate(items) if isinstance(i, (JointDecl, CheckDecl, ExportDecl))), len(items))
    return [*items[:at], new, *items[at:]]


def _again(placing: Placing, edit: dict) -> Change:
    """The same placement once more, beside the first."""
    item = _take(placing, edit)
    name = _new_name(placing, item.name)
    fields = {f: v for f, v in _fields(item).items() if f not in ('attach', 'seat')}
    at = placing.found[item.name]['transform']['move']
    aside = Fraction(at[0]) + Fraction(steps.number(nice(steps._positive(edit, 'size', 20.0)) * 2))
    fields['move'] = f'[{_exact(str(_decimal(aside)))} mm, {_exact(at[1])} mm, {_exact(at[2])} mm]'
    new = _item(item.kind, name, item.child, fields)
    return Change(_written(placing, _with_placed(placing, new, item)), f'Placed {label(placing.design_of(item.name))} again', name)


def _decimal(value: Fraction):
    from decimal import Decimal, localcontext
    with localcontext() as c:
        c.prec = 60
        return Decimal(value.numerator) / Decimal(value.denominator)


def _spot(edit: dict) -> str:
    """Where something new goes: the top of what is there, as the page gives it."""
    spot = edit.get('spot')
    if not isinstance(spot, list) or len(spot) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) and abs(v) < 1e6 for v in spot):
        spot = [0, 0, 0]
    return f'[{mm(round(spot[0]))}, {mm(round(spot[1]))}, {mm(spot[2])}]'


def _use(placing: Placing, unit: str, within: Model | None = None) -> tuple[Placing, str]:
    """(the assembly with ``unit`` among its imports, the name it has there). ``within``: the model with a new one in it."""
    from engineering.language.syntax import ImportDecl
    for name, target in placing.imports.items():
        if target == unit:
            return placing, name
    kind = 'assembly' if (within or placing.model).kind(unit) == 'assembly' else 'part'
    name = _new_name(placing, unit if within is None else f'{unit}_design')  # a new part keeps its own name for where it is placed
    new = _parsed(f'use {kind} {name} = {unit};')[0]
    items = list(placing.program.items)
    at = next((k for k, i in enumerate(items) if not isinstance(i, ImportDecl)), len(items))
    model = placing.model.changed(placing.unit, steps._write(placing.program, [*items[:at], new, *items[at:]]))
    if within is not None:
        model = within.changed(placing.unit, model.sources[placing.unit])
    return Placing(model, placing.unit), name


def _place(placing: Placing, edit: dict) -> Change:
    """One more of a design that the model has already."""
    unit = edit['design']
    if unit not in placing.model.sources or unit == placing.model.root:
        raise EditError('That part is not in the assembly any more')
    if unit in placing.model.on_board and unit not in dict(placing.model.boards):
        raise EditError('That belongs to a circuit board. Place the board')
    placing, child = _use(placing, unit)
    name = _new_name(placing, f'{unit}_1' if unit in placing.names else unit)
    return Change(_written(placing, _with_placed(placing, _item('place', name, child, {'move': _spot(edit)}))), f'Placed {label(unit)}', name)


def _add(placing: Placing, edit: dict) -> Change:
    """Something from a file, which ``adding.py`` has read into a model of its own."""
    other = edit.get('found')
    if not isinstance(other, Model):
        raise EditError('Mirum does not know that change')
    model, unit = assembly.joined(placing.model, other)
    fields = {'move': _spot(edit)}
    if stands := edit.get('stands'):  # a board made to fit something stands on it, turned as that is
        on = placing.placed[stands['on']]
        if f'{on.name}.{stands["to"]}' not in placing.anchors(None):
            raise EditError(f'{label(on.name)} is turned by an odd angle or repeats, so nothing can be attached to it')
        turned = _fields(on).get('turn')
        fields = {**({'turn': turned} if turned else {}), 'attach': f'[{stands["mine"]}, {on.name}.{stands["to"]}]'}
    if unit in placing.model.sources:  # it is there already, and is placed once more
        if stands is None:
            return _place(placing, {'design': unit, 'spot': edit.get('spot')})
        placing, child = _use(placing, unit)
    else:
        placing, child = _use(placing, unit, model)
    name = _new_name(placing, unit)
    return Change(_written(placing, _with_placed(placing, _item('place', name, child, fields))), f'Added {label(unit)}', name)


def _make_again(placing: Placing, edit: dict) -> Change:
    """A circuit board as its file says by now, in the place of the one that is there."""
    name, other = edit.get('board'), edit.get('found')
    if not isinstance(other, Model) or name not in dict(placing.model.boards):
        raise EditError('That board is not in the assembly any more')
    rest = without_unused(placing.model.only({n for n in placing.model.sources if n != name}))
    model, _ = assembly.joined(rest, other, root=name)
    if sorted(model.units) == sorted(placing.model.units) and model.boards == placing.model.boards:
        return Change(placing.model, '')
    return Change(model, f'Made {label(name)} again')


def _new_part(placing: Placing, edit: dict) -> Change:
    """A new part, a plain block to change into what is wanted, on top of what is there."""
    n = 1
    while (unit := f'part_{n}') in placing.model.sources or unit in placing.names:
        n += 1
    size = nice(steps._positive(edit, 'size', 100.0) / 5)
    half = f'{unit}_size / 2'
    source = f'''language mirum "0.5";
part {unit}
  export bottom = [0 mm, 0 mm, 0 mm];
  export top = [0 mm, 0 mm, {unit}_height];
{{
  let {unit}_size = {mm(size)};
  let {unit}_height = {mm(nice(size / 2))};
  sketch outline {{ plane = "XY"; offset = 0 mm; profile = [["start", 0 mm - {half}, 0 mm - {half}], ["line", "u", {half}, "horizontal"], ["line", "vertical", "v", {half}], ["line", "u", 0 mm - {half}, "horizontal"], ["close"]]; }}
  extrude block {{ profile = outline; distance = {unit}_height; }}
}}
'''
    from engineering.language.formatter import format_source
    source = format_source(source.encode()).encode()
    placing, child = _use(placing, unit, replace(placing.model, units=(*placing.model.units, (unit, source))))
    name = _new_name(placing, unit)
    return Change(_written(placing, _with_placed(placing, _item('place', name, child, {'move': _spot(edit)}))), f'Added {label(unit)}', name)


def _delete(placing: Placing, edit: dict) -> Change:
    from engineering.language.syntax import ImportDecl
    name = edit['name']
    if name in placing.lets:
        if placing._uses()[name]:
            raise EditError(f'{label(name)} is still used, so it cannot be deleted')
        return Change(placing.model.changed(placing.unit, steps._patched(placing.source, {'op': 'remove', 'name': name})), f'Deleted {label(name)}')
    item = _take(placing, edit)
    if len(placing.placed) == 1:
        raise EditError('An assembly needs at least one part')
    held = [label(o.name) for o in placing.placed.values() for f in ('attach', 'seat') if o.get(f) and o.get(f).value.items[1].parts[0] == name]
    if held:
        raise EditError(f'{held[0]} is attached to it. Let {held[0]} go first')
    items = _without(placing, name)
    unused = not any(o.child == item.child for o in placing.placed.values() if o is not item)
    items = [i for i in items if not (unused and isinstance(i, ImportDecl) and i.name == item.child)]
    return Change(without_unused(_written(placing, items)), f'Deleted {label(name)}')


def _without(placing: Placing, name: str) -> list:
    """The assembly's items without one placement, without the joints that move nothing else, and without what was checked about them."""
    from engineering.language.syntax import CheckDecl, JointDecl
    items, gone = [], {name}
    for i in placing.program.items:
        if isinstance(i, JointDecl):
            left = [r.text for r in i.get('moves').value.items if r.text != name]
            if not left:
                gone.add(i.name)
                continue
            if any(name == getattr(i.get(f) and i.get(f).value, 'parts', [None])[0] for f in ('through', 'on')):
                raise EditError(f'{label(i.name)} is on it. Delete {label(i.name)} in the code first')
            if len(left) < len(i.get('moves').value.items):
                fields = ' '.join(f'{k} = {v};' for k, v in {**_fields(i), 'moves': _list(left)}.items())
                i = replace(_parsed(f'joint {i.name} = {i.motion} {{ {fields} }}', '0.7')[0], notes=i.notes, close_notes=i.close_notes)
        elif isinstance(i, CheckDecl) and (named := {s.parts[0] for s in i.subjects}) & gone:
            if i.check != 'moves' or not named - gone:
                continue
            i = replace(i, subjects=tuple(s for s in i.subjects if s.parts[0] not in gone))
        if getattr(i, 'name', None) != name or not isinstance(i, type(placing.placed[name])):
            items.append(i)
    return items


def without_unused(model: Model) -> Model:
    """The model without the designs that nothing places any more."""
    keep, todo = set(), [model.root]
    while todo:
        if (name := todo.pop()) not in keep and name in model.sources:
            keep.add(name)
            todo += [i.target for i in assembly._imports(assembly._parse(model.sources[name]))]
    return model.only(keep)


def _rename(placing: Placing, edit: dict) -> Change:
    old = edit['name']
    if old not in placing.placed and old not in placing.lets and old not in placing.joints:
        raise EditError('That is not in the assembly any more')
    new = steps._name_text(edit['to'], placing.names - {old})
    if new == old:
        return Change(placing.model, '', old)
    source = steps._patched(placing.source, {'op': 'rename', 'from': old, 'to': new})
    return Change(placing.model.changed(placing.unit, source), f'Renamed {label(old)} to {label(new)}', new if old in placing.placed else None)


def _size(placing: Placing, edit: dict) -> Change:
    made = steps._size(placing, edit)
    return Change(placing.model.changed(placing.unit, made.source), made.what)


def _new_size(placing: Placing, edit: dict) -> Change:
    from engineering.language.syntax import ImportDecl, LetDecl
    name = steps._name_text(edit['name'], placing.names)
    let = _parsed(f'let {name} = {steps._amount_text(placing, edit["text"], "")};')
    items = list(placing.program.items)
    at = max((k for k, i in enumerate(items) if isinstance(i, (ImportDecl, LetDecl))), default=-1) + 1
    return Change(_written(placing, [*items[:at], *let, *items[at:]]), f'Added the size {label(name)}')


def _code(placing: Placing, edit: dict) -> Change:
    made = steps._code(placing, edit)
    return Change(without_unused(placing.model.changed(placing.unit, made.source)), made.what)


def _new_joint(placing: Placing, edit: dict) -> Change:
    """Makes a placed part turn or slide. A hinge line goes through the point that it is attached to, or through where it stands."""
    item, kind = _take(placing, edit), edit['motion']
    if kind not in ('hinge', 'slide'):
        raise EditError('Choose a hinge or a slide')
    if any(item.name in (r.text for r in j.get('moves').value.items) for j in placing.joints.values()):
        raise EditError(f'{label(item.name)} moves already')
    name = _new_name(placing, f'{item.name}_{kind}')
    attach, held = item.get('attach'), None
    if attach:  # it has to go along with what holds it
        held = attach.value.items[1].parts[0]
        held = held if any(held in j['moves'] for j in placing.moving.values()) else None
    if kind == 'hinge':
        line = _text(attach.value.items[1]) if attach else _place_now(placing, item.name)
        fields = {'moves': f'[{item.name}]', 'axis': '"X"', 'through': line, 'from': '0 deg', 'to': '90 deg'}
    else:
        fields = {'moves': f'[{item.name}]', 'axis': '"X"', 'from': '0 mm', 'to': mm(nice(steps._positive(edit, 'size', 20.0)))}
    if held:
        fields['on'] = held
    joint = _joint(name, kind, fields)
    items = list(placing.program.items)
    after = max(k for k, i in enumerate(items) if i in placing.placed.values() or i in placing.joints.values()) + 1
    items = [*items[:after], joint, *items[after:]]
    items += _parsed(f'check moves({name});', '0.7')
    model = placing.model.changed(placing.unit, steps._write(replace(placing.program, version='0.10' if placing.program.version == '0.10' else '0.7'), items))
    return Change(model, f'Made {label(item.name)} {"turn" if kind == "hinge" else "slide"}', item.name)


def _joint(name: str, kind: str, fields: dict):
    return _parsed(f'joint {name} = {kind} {{ {" ".join(f"{k} = {v};" for k, v in fields.items())} }}', '0.7')[0]


def _change_joint(placing: Placing, edit: dict) -> Change:
    """One thing about a joint: ``from``, ``to``, ``at``, its axis, its line, or whether it is there at all."""
    from engineering.language.syntax import CheckDecl
    joint = placing.joints.get(edit['name'])
    if joint is None:
        raise EditError('That is not in the assembly any more')
    items, unit, field = list(placing.program.items), 'deg' if joint.motion == 'hinge' else 'mm', edit.get('field')
    if edit.get('drop'):
        kept = []
        for i in items:
            if isinstance(i, CheckDecl) and i.check == 'moves' and joint.name in (s.parts[0] for s in i.subjects):
                i = replace(i, subjects=tuple(s for s in i.subjects if s.parts[0] != joint.name))
                if not i.subjects:
                    continue
            if i is not joint:
                kept.append(i)
        return Change(_written(placing, kept), f'{label(joint.name)} moves no more')
    fields = _fields(joint)
    what = f'Changed {label(joint.name)}'
    if field in ('from', 'to', 'at'):
        text = _amount(placing, edit, unit)
        node = joint.get(field).value if joint.get(field) else None
        if node is not None and not edit.get('own') and (let := placing._let_of(node)):
            return Change(placing.model.changed(placing.unit, steps._patched(placing.source, steps._op(let, text))), what)
        fields[field] = text
    elif field == 'axis':
        if edit['text'] not in ('X', 'Y', 'Z'):
            raise EditError('Choose X, Y or Z')
        fields['axis'] = f'"{edit["text"]}"'
    elif field == 'through' and joint.motion == 'hinge':
        if 'along' in edit:
            now = joint.get('through').value
            rows = [_text(v) for v in now.items] if hasattr(now, 'items') else [f'{_exact(v)} mm' for v in placing.moving[joint.name]['through']]
            rows[edit['along']] = _amount(placing, edit, 'mm')
            fields['through'] = _list(rows)
        elif edit['text'] == '':  # the same line, as numbers
            fields['through'] = _list([f'{_exact(v)} mm' for v in placing.moving[joint.name]['through']])
        elif re.fullmatch(r'[a-z]\w*\.[a-z]\w*', str(edit['text'])):
            fields['through'] = edit['text']
        else:
            raise EditError('Choose a point of another part')
    else:
        raise EditError('Mirum does not know that change')
    new = replace(_joint(joint.name, joint.motion, fields), notes=joint.notes, close_notes=joint.close_notes)
    return Change(_written(placing, [new if i is joint else i for i in items]), what)


_EDITS = {'new joint': _new_joint, 'joint': _change_joint, 'move': _move, 'turn': _turn, 'pattern': _pattern, 'attach': _attach, 'again': _again, 'place': _place, 'add': _add, 'make again': _make_again,
          'new part': _new_part, 'delete': _delete, 'rename': _rename, 'size': _size, 'new size': _new_size, 'code': _code}


def _in_step(before: Model, unit: str, after: Model) -> tuple[Model, tuple]:
    """(``after`` with every size that ``unit`` shared with other designs changed there too, those designs)."""
    if after.sources.get(unit) == before.sources[unit]:
        return after, ()
    same, own = assembly._shared(before)
    now = {s.key: s for s in reverie.sizes(after.sources[unit])}
    also = []
    from engineering.language.syntax import LetDecl
    still = {i.name for i in assembly._parse(after.sources[unit]).items if isinstance(i, LetDecl)}
    for key, old in own.get(unit, {}).items():  # a bought part shares no sizes
        others = [n for n in same.get(key, ()) if n != unit and n in after.sources]
        if not others or key in now and (now[key].default, now[key].unit) == (old.default, old.unit) or key not in still:
            continue
        if key not in now or now[key].unit != old.unit:
            raise EditError(f'{label(key)} is one size with {_and(others)}. Type a number in {old.unit or "the same unit"}, or rename it first')
        value = now[key].default
        value = int(value) if value == int(value) else value  # 330 mm, not 330.0 mm
        for name in others:
            after = after.changed(name, reverie.with_values(after.sources[name], {key: value}))
            also.append(name)
    return after, tuple(dict.fromkeys(also))


def _and(names: list) -> str:
    said = [label(n) for n in names]
    return said[0] if len(said) == 1 else f'{", ".join(said[:-1])} and {said[-1]}'


def change(model: Model, unit: str, edit: dict) -> Change:
    """The model after one edit of ``unit``, which is one of its parts or assemblies. Compiled, or ``EditError``."""
    try:
        if unit in model.on_board:
            raise EditError('A circuit board is made from its own file. Change that, and make the board again')
        if (kind := model.kind(unit)) in ('part', 'solid'):
            made = steps.change(model.sources[unit], edit, bought=kind == 'solid')
            done = Change(model.changed(unit, made.source), made.what, made.show)
        else:
            make = _EDITS.get(edit.get('do')) if isinstance(edit.get('do'), str) else None
            if make is None:
                raise EditError('Mirum does not know that change')
            done = make(Placing(model, unit), edit)
        after, also = _in_step(model, unit, done.model)
        if after != model:
            assembly.compile_model(after)
        return replace(done, model=after, also=also)
    except reverie.DesignError as exc:
        facts = exc.facts
        here = facts.get('unit', unit) == unit
        at = str(facts['line']) if edit.get('do') == 'code' and here and 'line' in facts else None
        where = '' if here else f'{label(facts["unit"])}: '
        raise EditError(f'{where}{steps._plainer(facts["message"])}' + (f' (line {at})' if at else ''), at) from None
    except EditError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        raise EditError(str(exc) if isinstance(exc, assembly.SizeError) else 'Mirum could not read that change') from None
