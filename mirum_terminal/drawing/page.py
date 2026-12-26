"""Puts the views on a sheet: which paper, which scale, the title block and the notes."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import fits, layout, scheme
from .features import Part
from .solid import CannotDraw
from .sheet import SIZES, Circle, Sheet, Stroke, Text, printable, width

SCALES = (10, 5, 4, 2, 1, 1 / 2, 1 / 2.5, 1 / 4, 1 / 5, 1 / 8, 1 / 10, 1 / 20, 1 / 50, 1 / 100)
TRACE = None  # a list here collects why each scale was passed over
MARGIN, FOOT, SPACE = 8.0, 34.0, 9.0
FAMILY = {'letter': ('letter', 'tabloid', 'ansi-c', 'ansi-d'), 'a4': ('a4', 'a3', 'a2', 'a1')}
NOT_GIVEN = 'NOT GIVEN'


@dataclass
class Given:
    """What the person said that no shape can show. Nothing here is ever filled in for them."""
    material: str = ''
    finish: str = ''
    tolerance: str = ''
    threads: tuple = ()  # of ``threads.Thread``
    notes: tuple = ()
    fits: tuple = ()  # of ``fits.Fit``: tolerances of single sizes

    def __post_init__(self):
        for name, text in (('material', self.material), ('general tolerance', self.tolerance), ('finish', self.finish),
                           *(('note', n) for n in self.notes)):
            if '?' in printable(text) and '?' not in text:
                raise CannotDraw(f'The drawing has no letters for "{text[:60]}". Write the {name} in Latin letters')
            if name != 'note' and width(printable(text), 1.9) * 1.06 > 79:
                raise CannotDraw(f'The {name} is too long for its box. Give the start of it there, and the rest as a note')
            if len(text) > 300 or len(self.notes) > 8:
                raise CannotDraw('Give at most 8 notes of up to 300 characters')

    @property
    def missing(self) -> list:
        return [name for name in ('material', 'tolerance', 'finish') if not getattr(self, name)]


@dataclass
class Placed:
    sheet: Sheet
    scale: float
    blocks: list
    size: str
    views: list
    dims: list


def scale_text(scale: float) -> str:
    return f'{scale:g}:1' if scale >= 1 else f'1:{1 / scale:g}'


def arrange(part: Part, views: list, dims: list, given: Given, *, title: str, model: str, date: str, maker: str,
            paper: str = 'letter', first_angle: bool = False, open_sizes: int = 0,
            marks: dict | None = None) -> Placed:
    """The smallest sheet of the family, at the largest scale, that everything fits on with room to read it."""
    sizes = FAMILY[paper] if paper in FAMILY else (paper,)
    said = sum(len(d.lines) or 1 for d in dims)
    crowded = None
    for k, name in enumerate(sizes):
        room = SIZES[name][0] - 2 * MARGIN, SIZES[name][1] - 2 * MARGIN - FOOT
        last = name == sizes[-1]
        if not last and said > 0.00055 * room[0] * room[1]:
            continue
        for scale in SCALES:
            reach = _outline(part, views)
            if reach[0] * scale > room[0] or reach[1] * scale > room[1]:
                continue
            if not last and scale < 1 and _smallest_hole(part) * scale < (2, 1.5, 1.2)[min(k, 2)]:
                break  # a bigger sheet shows it better
            shown, sizes_ = scheme.refine(part, views, dims, scale, SCALES)
            if marks:
                sizes_, _ = fits.put_on(sizes_, marks)
            try:
                blocks = _blocks(part, shown, sizes_, scale)
                sheet = Sheet(SIZES[name], title)
                _place(sheet, part, blocks, room, first_angle)
            except layout.Crowded as exc:
                crowded = exc
                if TRACE is not None:
                    TRACE.append((name, scale, str(exc)))
                continue
            dims = sizes_
            foot(sheet, given, notes_of(part, given, dims, blocks, model, bool(part.loose or open_sizes)), title=title,
                 model=model, date=date, maker=maker, scale=scale_text(scale), first_angle=first_angle)
            return Placed(sheet, scale, blocks, name, shown, dims)
    raise crowded or layout.Crowded('the views')


def _smallest_hole(part: Part) -> float:
    return min((2 * s.r for g in part.groups for s in g.members[0].steps), default=1e9)


def _outline(part: Part, views: list) -> tuple:
    """Smallest width and height the bare views can take, to skip scales that cannot fit."""
    cols, rows = {}, {}
    for v in views:
        box = v.box
        cols[v.place[0]] = max(cols.get(v.place[0], 0), box[2] - box[0])
        rows[v.place[1]] = max(rows.get(v.place[1], 0), box[3] - box[1])
    return sum(cols.values()), sum(rows.values())


def _blocks(part: Part, views: list, dims: list, scale: float) -> list:
    letters, cuts = iter('ABCDEFGH'), {v.name: [] for v in views}
    looks = {v.name: {} for v in views}
    titles = {}
    for v in views:
        if v.section and not v.detail:
            letter = next(letters)
            axis, at = v.section
            on = next((w for w in views if w is not v and not w.section and not w.detail and axis in (w.h, w.v)), None)
            if on is not None:
                sign = on.hs if axis == on.h else on.vs
                cuts[on.name].append((letter, axis, at))
                looks[on.name][letter] = -sign * v.side
                titles[v.name] = f'SECTION {letter}-{letter}'
    circles = {v.name: [] for v in views}
    for v in views:
        if v.detail:
            letter = next(letters)
            circles[v.detail[0]].append((letter, *v.detail[1:]))
            titles[v.name] = f'DETAIL {letter}   SCALE {scale_text(round(scale * v.larger, 6))}'
    out = []
    for v in views:
        mine = [d for d in dims if d.view == v.name]
        behind = sum(line.hidden for line in v.lines)
        layout.Block.looks = looks[v.name]
        block = layout.build(part, v, mine, scale, hidden=not v.section and behind <= 24, cuts=cuts[v.name],
                             circles=circles[v.name])
        block.hides = behind > 24 and not v.section
        if v.name in titles:
            e, block.title = block.extent, titles[v.name]
            block.text((e[0] + e[2]) / 2, e[1] - 8, titles[v.name], 3.5, 'center', bold=True)
        out.append(block)
    return out


def _grid(blocks: list, first_angle: bool) -> dict:
    """Where the middle of each view goes, so that folded-out views stay in line."""
    side = -1 if first_angle else 1
    where = {b.view.name: (b.view.place[0] * (side if b.view.place[0] != 2 else 1), b.view.place[1] * side) for b in blocks}
    cols = sorted({c for c, _ in where.values()})
    rows = sorted({r for _, r in where.values()})
    x, y, xs, ys = 0.0, 0.0, {}, {}
    for c in cols:
        mine = [b.extent for b in blocks if where[b.view.name][0] == c]
        x += -min(e[0] for e in mine)
        xs[c] = x
        x += max(e[2] for e in mine) + SPACE
    for r in rows:
        mine = [b.extent for b in blocks if where[b.view.name][1] == r]
        y += -min(e[1] for e in mine)
        ys[r] = y
        y += max(e[3] for e in mine) + SPACE
    spots = {name: (xs[c], ys[r]) for name, (c, r) in where.items()}
    spots['size'] = x - SPACE, y - SPACE
    return spots


def _shift(item, d):
    if isinstance(item, Circle):
        return Circle((item.centre[0] + d[0], item.centre[1] + d[1]), item.r, item.layer, item.sweep)
    if isinstance(item, Text):
        return Text(item.x + d[0], item.y + d[1], item.text, item.height, item.align, item.bold, item.layer, item.turned)
    return type(item)(item.points + np.asarray(d), item.layer)


def _place(sheet: Sheet, part: Part, blocks: list, room, first_angle: bool) -> None:
    """Views in line where they fold out. A lettered section or detail may stand elsewhere when that is what fits."""
    free = [b for b in blocks if b.view.detail]
    cuts = [b for b in blocks if b.view.section and not b.view.detail and b is not blocks[0]]
    for loose in ([], cuts) if cuts else ([],):
        fixed = [b for b in blocks if b not in free and b not in loose]
        spots = _grid(fixed, first_angle)
        used = spots.pop('size')
        if used[0] > room[0] or used[1] > room[1]:
            continue
        spare = room[0] - used[0], room[1] - used[1]
        around = [*loose, *free]
        for share, lift in ((0.5, 0.5), (0.25, 0.5), (0.02, 0.5), (0.5, 0.98), (0.02, 0.98)) if around else ((0.5, 0.5),):
            clear = min(3.0, spare[0] / 2), min(3.0, spare[1] / 2)  # off the border, when there is room for that
            base = MARGIN + max(spare[0] * share, clear[0]), MARGIN + FOOT + min(spare[1] * lift, spare[1] - clear[1])
            taken = []

            def put(block, d):
                block.origin = d
                e = block.extent
                taken.append((e[0] + d[0], e[1] + d[1], e[2] + d[0], e[3] + d[1]))
            for block in fixed:
                put(block, (base[0] + spots[block.view.name][0], base[1] + spots[block.view.name][1]))
            for block in around:
                e = block.extent
                spot = _free(sheet, taken, e[2] - e[0], e[3] - e[1], near=(base[0] + used[0] / 2, base[1] + used[1] / 2))
                if spot is None:
                    break
                put(block, (spot[0] - e[0], spot[1] - e[1]))
            else:
                before = list(sheet.items)
                for block in blocks:
                    sheet.add(*(_shift(i, block.origin) for i in block.items))
                try:
                    _picture(sheet, part.picture(), taken)
                except layout.Crowded:
                    sheet.items = before
                    continue
                return
    raise layout.Crowded('the views')


def _free(sheet: Sheet, taken: list, w: float, h: float, near) -> tuple | None:
    """The free place of this size that is closest to a point."""
    boxes = np.array(taken)
    xs = np.arange(MARGIN + 4, sheet.size[0] - MARGIN - 4 - w, 4)
    ys = np.arange(MARGIN + FOOT + 2, sheet.size[1] - MARGIN - 4 - h, 4)
    spots = [(math.hypot(x + w / 2 - near[0], y + h / 2 - near[1]), float(x), float(y)) for x in xs for y in ys
             if not layout.boxes_hit(boxes, (x, y, x + w, y + h), 5)]
    return min(spots)[1:] if spots else None


def _picture(sheet: Sheet, lines: list, taken: list) -> None:
    """A small view from the corner, in the largest free place, to show at a glance what the part is."""
    points = np.concatenate([line.points for line in lines])
    low, high = points.min(axis=0), points.max(axis=0)
    size = high - low
    inner = (MARGIN + 3, MARGIN + FOOT + 3, sheet.size[0] - MARGIN - 3, sheet.size[1] - MARGIN - 3)
    boxes = np.array(taken)
    best = None
    for tall in (70, 60, 50, 42, 35, 28):
        k = min(tall / size[1], 1.5 * tall / size[0])
        w, h = size * k
        for x in np.arange(inner[2] - w, inner[0], -4):
            for y in np.arange(inner[3] - h, inner[1], -4):
                if not layout.boxes_hit(boxes, (x, y, x + w, y + h), 6):
                    best = (x, y, k)
                    break
            if best:
                break
        if best:
            break
    if best is None:
        raise layout.Crowded('the picture')
    x, y, k = best
    for line in lines:
        sheet.add(Stroke((line.points - low) * k + (x, y), 'FRAME' if not line.smooth else 'SMOOTH'))


# ------------------------------------------------------------------ title block and notes

def notes_of(part: Part, given: Given, dims: list, blocks: list, model: str, unsaid: bool) -> list:
    notes = [f'{text}.' for d in dims if d.kind == 'note' for text in d.lines]
    if part.centred:
        notes.append('FEATURES SHOWN ON A CENTER LINE ARE CENTERED ON IT.')
    if any(b.hides for b in blocks):
        notes.append('HIDDEN EDGES LEFT OUT WHERE THEY CROWD A VIEW.')
    if unsaid:
        notes.append(f'WHAT HAS NO SIZE HERE: MAKE TO {printable(model)}.')
    return notes + [printable(n) for n in given.notes]


def foot(sheet: Sheet, given: Given, notes: list, *, title, model, date, maker, scale: str, first_angle) -> None:
    """The border, the title block and the notes. ``number`` changes which sheet of how many it is."""
    w, h = sheet.size
    sheet.add(Stroke(np.array([(MARGIN, MARGIN), (w - MARGIN, MARGIN), (w - MARGIN, h - MARGIN), (MARGIN, h - MARGIN),
                               (MARGIN, MARGIN)], float), 'FRAME'))
    wide = 150.0
    x0, x1, y0, y1 = w - MARGIN - wide, w - MARGIN, MARGIN, MARGIN + 32.0
    middle = x0 + 82.0

    def line(*points):
        sheet.add(Stroke(np.array(points, float), 'FRAME'))

    def cell(x, y, name, value, room, height=2.8, bold=False):
        sheet.add(Text(x + 1.5, y + 5.0, name, 1.6))
        value = printable(value)
        while width(value, height) * 1.06 > room - 3 and height > 1.9:
            height -= 0.15
        if width(value, height) * 1.06 > room - 3:
            while value and width(value + '...', height) * 1.06 > room - 3:
                value = value[:-1]
            value += '...'
        sheet.add(Text(x + 1.5, y + 1.4, value, height, bold=bold))
    line((x0, y0), (x0, y1), (x1, y1))
    line((middle, y0), (middle, y1))
    for k in range(1, 4):
        line((x0, y0 + 8 * k), (middle, y0 + 8 * k))
    line((middle, y0 + 16), (x1, y0 + 16))
    line((middle, y0 + 8), (x1, y0 + 8))
    cell(x0, y0 + 24, 'MATERIAL', given.material or NOT_GIVEN, 82, bold=not given.material)
    cell(x0, y0 + 16, 'GENERAL TOLERANCE', given.tolerance or NOT_GIVEN, 82, bold=not given.tolerance)
    cell(x0, y0 + 8, 'FINISH', given.finish or NOT_GIVEN, 82, bold=not given.finish)
    cell(x0, y0, '3D MODEL', model, 82)
    name = printable(title).upper()
    size = 5.0
    while width(name, size) * 1.06 > wide - 82 - 4 and size > 2.6:
        size -= 0.2
    while width(name, size) * 1.06 > wide - 82 - 4:
        name = name[:-4] + '...'
    sheet.add(Text(middle + 1.5, y0 + 29, 'TITLE', 1.6), Text(middle + 2, y0 + 20.5, name, size, bold=True))
    third = (wide - 82) / 3
    for k in (1, 2):
        line((middle + third * k, y0 + 8), (middle + third * k, y0 + 16))
    line((middle + 2 * third, y0), (middle + 2 * third, y0 + 8))
    cell(middle, y0 + 8, 'SCALE', scale, third)
    cell(middle + third, y0 + 8, 'UNITS', 'mm', third)
    cell(middle + 2 * third, y0 + 8, 'SHEET', '1 OF 1', third)
    sheet.number = sheet.items[-1]
    cell(middle, y0, 'DRAWN BY', f'{maker}  {date}'.strip(), 2 * third)
    _projection(sheet, middle + 2.5 * third, y0 + 4.0, first_angle)
    room = x0 - MARGIN - 6
    lines = [('NOTES', True)] if notes else []
    for k, note in enumerate(notes, 1):
        words, now = f'{k}. {note}'.split(' '), ''
        for word in words:
            if width(f'{now} {word}', 2.4) > room and now:
                lines.append((now, False))
                now = '    ' + word
            else:
                now = f'{now} {word}'.strip() if not now.startswith('    ') else f'{now} {word}'
        lines.append((now, False))
    step = min(4.2, 28.0 / max(1, len(lines)))
    for k, (text, bold) in enumerate(lines):
        sheet.add(Text(MARGIN + 3, y1 - 4 - k * step, text, min(2.4, step * 0.6), bold=bold))


def _projection(sheet: Sheet, x: float, y: float, first_angle: bool) -> None:
    """The cone sign that says how the views fold out."""
    turn = -1 if first_angle else 1
    ends, cone = x - turn * 5.5, x + turn * 4.0
    for r in (1.2, 2.4):
        sheet.add(Circle((ends, y), r, 'FRAME'))
    sheet.add(Stroke(np.array([(cone - 3, y - 1.2), (cone + 3, y - 2.4), (cone + 3, y + 2.4), (cone - 3, y + 1.2),
                               (cone - 3, y - 1.2)]), 'FRAME'))
    sheet.add(Stroke(np.array([(ends - 3.2, y), (ends + 3.2, y)]), 'SMOOTH'), Stroke(np.array([(ends, y - 3.2), (ends, y + 3.2)]), 'SMOOTH'),
              Stroke(np.array([(cone - 4, y), (cone + 4, y)]), 'SMOOTH'))
