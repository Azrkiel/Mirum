"""Puts the chosen views and dimensions on the page without anything running over anything else.

Drafting practice this follows: views fold out from the main one, sizes stand outside the outline with the short ones
inside the long ones, the first row 9 mm off the part and the rest evenly spaced, all text reads from the bottom, a
note points at a circle towards its centre, and nothing is written across a line.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .features import NEAR, Part, others
from .scheme import Dim, View, anchors
from .sheet import Circle, Fill, Stroke, Text, width

TEXT, ARROW, FIRST, ROW, GAP, PAST = 3.0, 2.6, 9.0, 7.0, 1.2, 1.5


class Crowded(Exception):
    """This view has no room for its notes at this scale."""


@dataclass
class Block:
    """One view with everything written about it, in paper millimetres around the middle of the part."""
    view: View
    scale: float
    title: str = ''
    items: list = field(default_factory=list)
    segments: list = field(default_factory=list)  # (x0, y0, x1, y1, weight) that text must keep off
    boxes: list = field(default_factory=list)  # text, for the same reason
    leaders: list = field(default_factory=list)
    heads: list = field(default_factory=list)  # boxes of the arrowheads

    def line(self, a, b, layer='DIMENSION', weight=3.0):
        self.items.append(Stroke(np.array([a, b], float), layer))
        self.segments.append((*map(float, a), *map(float, b), weight))

    def text(self, *args, **more) -> Text:
        made = Text(*args, **more)
        self.items.append(made)
        self.boxes.append(made.box)
        return made

    def arrow(self, tip, way):
        tip, way = np.asarray(tip, float), np.asarray(way, float) / np.linalg.norm(way)
        back, side = tip - way * ARROW, np.array([-way[1], way[0]]) * ARROW * 0.17
        points = np.array([tip, back + side, back - side])
        self.items.append(Fill(points))
        self.heads.append((*points.min(axis=0), *points.max(axis=0)))

    @property
    def extent(self) -> tuple:
        points = [i.points for i in self.items if not isinstance(i, Text)]
        low = np.min([p.min(axis=0) for p in points] + [np.array(b[:2]) for b in self.boxes], axis=0)
        high = np.max([p.max(axis=0) for p in points] + [np.array(b[2:]) for b in self.boxes], axis=0)
        return (*map(float, low), *map(float, high))


def hits_box(segments: np.ndarray, box, margin: float) -> np.ndarray:
    """Which segments pass through a box."""
    if not len(segments):
        return np.zeros(0, bool)
    x0, y0, x1, y1 = box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin
    a, d = segments[:, :2], segments[:, 2:4] - segments[:, :2]
    enter, leave = np.zeros(len(a)), np.ones(len(a))
    for k, (low, high) in enumerate(((x0, x1), (y0, y1))):
        with np.errstate(divide='ignore', invalid='ignore'):
            t0, t1 = (low - a[:, k]) / d[:, k], (high - a[:, k]) / d[:, k]
        still = np.abs(d[:, k]) < 1e-12
        inside = (a[:, k] > low) & (a[:, k] < high)
        t0, t1 = np.where(still, np.where(inside, -1, 2), t0), np.where(still, np.where(inside, 2, -1), t1)
        enter, leave = np.maximum(enter, np.minimum(t0, t1)), np.minimum(leave, np.maximum(t0, t1))
        leave = np.where(still & ~inside, -1, leave)
    return enter < leave - 1e-9


def crossings(segments: np.ndarray, a, b) -> np.ndarray:
    """Which segments the line from ``a`` to ``b`` crosses."""
    if not len(segments):
        return np.zeros(0, bool)
    a, b = np.asarray(a, float), np.asarray(b, float)
    p, q = segments[:, :2], segments[:, 2:4]

    def side(o, d, x):
        return d[..., 0] * (x[..., 1] - o[..., 1]) - d[..., 1] * (x[..., 0] - o[..., 0])
    s0, s1 = side(a, b - a, p), side(a, b - a, q)
    t0, t1 = side(p, q - p, a), side(p, q - p, b)
    return (s0 * s1 < -1e-9) & (t0 * t1 < -1e-9)


def boxes_hit(boxes: np.ndarray, box, margin: float) -> bool:
    return bool(len(boxes)) and bool(np.any((boxes[:, 0] < box[2] + margin) & (boxes[:, 2] > box[0] - margin)
                                            & (boxes[:, 1] < box[3] + margin) & (boxes[:, 3] > box[1] - margin)))


# ------------------------------------------------------------------ the part itself

def build(part: Part, view: View, dims: list, scale: float, *, hidden: bool, cuts=(), circles=()) -> Block:
    scale = scale * view.larger
    block = Block(view, scale)
    middle = (part.solid.low + part.solid.high) / 2
    zero = np.array(view.detail[1:3] if view.detail else [middle @ view.right, middle @ view.up])

    def page(p):
        return (np.asarray(p, float) - zero) * scale
    block.page = page
    for line in view.lines:
        if line.hidden and not hidden:
            continue
        layer = 'HIDDEN' if line.hidden else 'SMOOTH' if line.smooth else 'VISIBLE'
        points = page(line.points)
        block.items.append(Circle(tuple(page(line.centre)), line.r * scale, layer, line.sweep) if line.centre is not None
                           else Stroke(points, layer))
        for a, b in zip(points, points[1:]):
            block.segments.append((*a, *b, 1.0))
    _hatch(block, view, page, _fins_cut(block, part, view))
    if view.detail:
        rim = Circle((0.0, 0.0), view.detail[3] * scale, 'DIMENSION')
        block.items.append(rim)
        block.segments += [(*a, *b, 3.0) for a, b in zip(rim.points, rim.points[1:])]
    else:
        _centre_lines(block, part, view, hidden)
    outline = page(np.array(view.box).reshape(2, 2)).ravel()
    for axis in (view.h, view.v):
        mine = [d for d in dims if d.axis == axis]
        _rows(block, part, view, axis, [d for d in mine if d.kind in ('linear', 'diameter')], outline)
        _ordinates(block, part, view, axis, [d for d in mine if d.kind == 'ordinate'], outline)
    for letter, x, y, r in circles:
        _circled(block, letter, page((x, y)), r * scale)
    for letter, axis, at in cuts:
        _cutting_line(block, view, letter, axis, at)
    for dim in dims:
        if dim.kind == 'angle':
            _angle(block, dim)
    notes = [d for d in dims if d.kind == 'callout']
    notes.sort(key=lambda d: (len(d.targets), -max(width(t, TEXT) for t in d.lines)))
    for dim in notes:
        _callout(block, dim, outline)
    return block


def _fins_cut(block: Block, part: Part, view: View) -> list:
    """Fins that the cut runs along. They stay unhatched, as thin ribs do, so that the wall behind them can be seen."""
    out = []
    if not view.section or part.main is None or view.section[0] == part.main.axis:
        return out
    b, c = others(part.main.axis)
    for blades in part.blades:
        for seat, r0, r1, z0, z1 in blades.fins:
            way = {b: math.cos(seat), c: math.sin(seat)}
            if abs(way[view.section[0]]) > 1e-3:
                continue
            corners = []
            for r, z in ((r0, z0), (r1, z0), (r1, z1), (r0, z1), (r0, z0)):
                p = np.zeros(3)
                p[part.main.axis] = z
                p[b], p[c] = part.main.centre[0] + r * way[b], part.main.centre[1] + r * way[c]
                corners.append(block.page((p @ view.right, p @ view.up)))
            key = np.round(corners, 3).tolist()
            if key not in [np.round(o, 3).tolist() for o in out]:
                out.append(np.array(corners))
                if not view.detail:
                    block.line(corners[0], corners[3], 'VISIBLE', 1.0)
    return out


def _hatch(block: Block, view: View, page, spared: list) -> None:
    if view.hatch:  # all in one pass, so that every piece of the part has the same hatching
        outline = [*(page(p) for face in view.hatch for p in face), *spared]
        segments = np.concatenate([np.stack([p[:-1], p[1:]], axis=1) for p in outline])
        turn = np.array([[1, 1], [-1, 1]]) / math.sqrt(2)  # along the hatching, across it
        s = segments @ turn.T
        low, high = s[..., 1].min(), s[..., 1].max()
        step = float(np.clip((high - low) / 30, 1.8, 3.5))
        rim = view.detail[3] * block.scale if view.detail else math.inf
        for y in np.arange(math.floor(low / step) * step + step / 3, high, step):
            if abs(y) >= rim:
                continue
            most = math.sqrt(rim * rim - y * y) if view.detail else math.inf
            a, b = s[:, 0], s[:, 1]
            across = (a[:, 1] > y) != (b[:, 1] > y)
            xs = np.sort(a[across, 0] + (y - a[across, 1]) / (b[across, 1] - a[across, 1]) * (b[across, 0] - a[across, 0]))
            for x0, x1 in zip(np.clip(xs[::2], -most, most), np.clip(xs[1::2], -most, most)):
                if x1 - x0 > 0.2:
                    block.items.append(Stroke(np.array([[x0, y], [x1, y]]) @ turn, 'HATCH'))


def _centre_lines(block: Block, part: Part, view: View, hidden: bool) -> None:
    page, s = block.page, block.scale
    marks = {}
    shown = [c for c in view.lines if c.centre is not None and not c.hidden and not c.smooth]

    def reach(x, y):
        return max((c.r for c in shown if math.hypot(c.centre[0] - x, c.centre[1] - y) < 1e-3), default=0)
    ringed = set()
    for ring in part.rings:
        if ring.axis == view.axis:
            c = page(view.flat(ring.axis, ring.centre))
            block.items.append(Circle(tuple(c), ring.r * s, 'CENTER'))
            t = np.linspace(0, 2 * math.pi, 73)
            points = c + ring.r * s * np.stack([np.cos(t), np.sin(t)], axis=1)
            block.segments += [(*a, *b, 0.5) for a, b in zip(points, points[1:])]
            for group in part.groups:
                if group.ring is ring:
                    for m in group.members:
                        ringed.add(id(m))
                        p = page(view.flat(m.axis, m.centre))
                        r = reach(*view.flat(m.axis, m.centre)) * s
                        if r:
                            _centre_mark(block, p, r, ((p - c) / np.linalg.norm(p - c),))
    for r in [*part.rounds, *[a for a in part.arcs if a.kind != 'corner']]:
        if id(r) in ringed:
            continue
        if r.axis == view.axis:
            x, y = view.flat(r.axis, r.centre)
            size = reach(x, y)
            if size:
                marks[(round(x, 3), round(y, 3))] = size
        elif hasattr(r, 'steps') and (r is part.main or (r.steps and (hidden or view.section))):
            ends = [v for q in r.steps + r.bosses for v in (q.low, q.high)] + [v[0] for q in r.cones for v in (q.low, q.high)]
            point = np.zeros(3)
            for k, v in zip(others(r.axis), r.centre):
                point[k] = v
            if view.section and r is not part.main and abs(point[view.axis] - view.section[1]) > 1e-3 and not hidden:
                continue
            a, b = point.copy(), point.copy()
            a[r.axis], b[r.axis] = min(ends), max(ends)
            a, b = (page((q @ view.right, q @ view.up)) for q in (a, b))
            if np.linalg.norm(b - a) < 1e-6:
                continue
            way = (b - a) / np.linalg.norm(b - a) * 3
            key = tuple(np.round([*(a - way), *(b + way)], 2))
            if key not in marks:
                marks[key] = None
                block.line(a - way, b + way, 'CENTER', 0.5)
    for (x, y, *rest), size in marks.items():
        if size is None:
            continue
        _centre_mark(block, page((x, y)), size * s, (np.array([1, 0]), np.array([0, 1])))


def _centre_mark(block: Block, c, r: float, ways) -> None:
    """A small cross in the middle of a circle, and on past its rim after a gap when there is room for one."""
    small = min(1.5, 0.4 * r)
    for way in ways:
        if r > 3.5:
            block.line(c - way * small, c + way * small, 'DIMENSION', 0.5)
            for sign in (-1, 1):
                block.line(c + way * sign * (small + 1.0), c + way * sign * (r + 2.0), 'DIMENSION', 0.5)
        else:
            block.line(c - way * (r + 1.5), c + way * (r + 1.5), 'DIMENSION', 0.5)


# ------------------------------------------------------------------ rows of sizes

@dataclass
class _Row:
    dim: Dim
    a: float  # page coordinates of the two ends, a < b
    b: float
    starts: dict  # side -> where each extension line leaves the part
    side: int = -1
    tier: int = 0
    label: float = 0.0  # length of the text along the row
    out: int = 1  # text that does not fit between the ends: -1 before them, 1 after

    @property
    def taken(self) -> tuple:
        """What it occupies along its row, text and arrows included."""
        low, high = self.a, self.b
        if self.fit < 2:
            low, high = low - ARROW * 2, high + ARROW * 2
        if self.fit == 0:
            low, high = (low - self.label - 1.5, high) if self.out < 0 else (low, high + self.label + 1.5)
        return low, high

    @property
    def words(self) -> tuple:
        """Where its text stands along the row."""
        if self.fit:
            middle = (self.a + self.b) / 2
        elif self.out < 0:
            middle = self.a - 2 * ARROW - self.label / 2 - 0.75
        else:
            middle = self.b + 2 * ARROW + self.label / 2 + 0.75
        return middle - self.label / 2, middle + self.label / 2

    @property
    def fit(self) -> int:
        """2: text and arrows between the ends, 1: only the text, 0: neither."""
        room = self.b - self.a
        return 2 if room > self.label + 2 * ARROW + 2.5 else 1 if room > self.label + 2 else 0


def _rows(block: Block, part: Part, view: View, axis: int, dims: list, outline) -> None:
    if not dims:
        return
    flat = axis == view.h
    k, sign = (0, view.hs) if flat else (1, view.vs)
    held = {a.at: a for a in anchors(part, view, axis)} if not view.detail else {}
    outline_ = view.box
    page, s = block.page, block.scale
    low, high = outline[1 - k], outline[3 - k]

    def place(value, which):
        p = np.zeros(2)
        p[which] = value
        return float(page(p)[which])
    rows = []
    for dim in dims:
        ends = sorted((place(sign * at, k), at) for at in dim.ends)
        starts = {}
        for side in (-1, 1):
            both = []
            for _, at in ends:
                if dim.kind == 'diameter':
                    way = at > sum(dim.ends) / 2
                    spans = [(x[1], x[2]) for x in dim.about[1][int(way) if sign > 0 else int(not way)]]
                    centre = False
                elif dim.about == 'close':
                    spans, centre = [(float(line.points[0][1 - k]), float(line.points[-1][1 - k])) for line in view.lines
                                     if len(line.points) == 2 and not line.smooth and abs(line.points[0][k] - sign * at) < 1e-3
                                     and abs(line.points[-1][k] - sign * at) < 1e-3], False
                elif dim.about == 'overall':
                    spans, centre = [(outline_[1 - k], outline_[3 - k])], False
                else:
                    spans, centre = held[at].spans, held[at].centre
                reach = [place(v, 1 - k) for span in spans for v in span]
                both.append((min(reach) if side < 0 else max(reach), centre))
            starts[side] = both
        text = dim.text
        rows.append(_Row(dim, ends[0][0], ends[1][0], starts, label=width(text, TEXT) if flat else TEXT + 1.5))

    def inside(row, side):
        return sum(max(0.0, start - low if side < 0 else high - start) for start, _ in row.starts[side])

    def settle(rows) -> float:
        """Tiers for the sides as they stand, and what that costs."""
        cost = 0.0
        for side in (-1, 1):
            placed: list = []
            for row in sorted((r for r in rows if r.side == side), key=lambda r: (r.b - r.a, r.a)):
                lo, hi = row.taken
                row.tier = 0
                for other in placed:
                    olo, ohi = other.taken
                    if lo < ohi - 0.5 and hi > olo + 0.5:
                        row.tier = max(row.tier, other.tier + 1)
                cost += 2.0 * row.tier + 0.1 * (row.out < 0)
                placed.append(row)
            for row in placed:  # extension lines on their way out, through a row or its text
                for other in placed:
                    if other.tier < row.tier:
                        olo, ohi = other.taken
                        tlo, thi = other.words
                        for end in (row.a, row.b):
                            cost += 5 * (olo + 0.3 < end < ohi - 0.3) + 12 * (tlo - 0.8 < end < thi + 0.8)
            cost += 3.0 * bool(placed) + 0.35 * sum(inside(r, side) for r in placed)
        return cost + (0.5 if flat else 0.5) * sum(r.side > 0 for r in rows)
    for row in rows:
        row.side = min((-1, 1), key=lambda d: (round(inside(row, d), 3), d))
    now, better = settle(rows), True
    while better:
        better = False
        for row in rows:
            for name in ('side', 'out') if row.fit == 0 else ('side',):
                setattr(row, name, -getattr(row, name))
                trial = settle(rows)
                if trial < now - 1e-9:
                    now, better = trial, True
                else:
                    setattr(row, name, -getattr(row, name))
    settle(rows)
    for side in (-1, 1):
        tiers = sorted({r.tier for r in rows if r.side == side})
        at = (low if side < 0 else high) + side * FIRST
        for tier in tiers:
            mine = [r for r in rows if r.side == side and r.tier == tier]
            if not flat:
                half = max(width(r.dim.text, TEXT) for r in mine) / 2
                at += side * max(0.0, half - 3)
            for row in mine:
                _draw_row(block, row, at, side, flat)
            at += side * (ROW if flat else half + 5.0)


def _draw_row(block: Block, row: _Row, at: float, side: int, flat: bool) -> None:
    def p(u, v):
        return (u, v) if flat else (v, u)
    for end, (start, centre) in zip((row.a, row.b), row.starts[side]):
        begin = start + side * (0.0 if centre else GAP)
        if abs(at - begin) > 1e-6:
            block.line(p(end, begin), p(end, at + side * PAST))
    text, size = row.dim.text, width(row.dim.text, TEXT)
    middle = sum(row.words) / 2
    block.text(*((middle, at - TEXT / 2) if flat else (at, middle - TEXT / 2)), text, TEXT, 'center')
    half = (size if flat else TEXT) / 2 + 1.0
    if row.fit == 2:
        for a, b in ((row.a, middle - half), (middle + half, row.b)):
            block.line(p(a, at), p(b, at))
        block.arrow(p(row.a, at), p(-1, 0))
        block.arrow(p(row.b, at), p(1, 0))
        return
    near, far = row.a - 2 * ARROW, row.b + 2 * ARROW
    block.line(p(near, at), p(row.a, at))
    block.line(p(row.b, at), p(far, at))
    block.arrow(p(row.a, at), p(1, 0))
    block.arrow(p(row.b, at), p(-1, 0))


def _ordinates(block: Block, part: Part, view: View, axis: int, dims: list, outline) -> None:
    """Positions counted from one edge: a line out to each number, bent where numbers would stand too close."""
    if not dims:
        return
    flat = axis == view.h
    k, sign = (0, view.hs) if flat else (1, view.vs)
    held = {a.at: a for a in anchors(part, view, axis)}
    low, high = outline[1 - k], outline[3 - k]
    rows = []
    for at, text in [(dims[0].ends[0], '0'), *((d.ends[1], d.text) for d in dims)]:
        p = np.zeros(2)
        p[k] = sign * at
        spans = [block.page(np.array([v, v]))[1 - k] for span in held[at].spans for v in span]
        rows.append([float(block.page(p)[k]), text, min(spans), max(spans), held[at].centre])
    rows.sort()
    cost = [sum(r[2] - low for r in rows), sum(high - r[3] for r in rows)]
    side = -1 if cost[0] <= cost[1] else 1
    edge = low if side < 0 else high
    if any(b[1] > edge - 25 if side > 0 else b[3] < edge + 25 for b in block.boxes if (b[k] < rows[-1][0] and b[k + 2] > rows[0][0])):
        edge = min([edge, *(b[1 - k] for b in block.boxes)]) if side < 0 else max([edge, *(b[3 - k] for b in block.boxes)])
    pitch = TEXT + 1.4
    spots = [r[0] for r in rows]
    for _ in range(400):  # pushes neighbours apart, evenly to both sides
        moved = False
        for i in range(len(spots) - 1):
            short = pitch - (spots[i + 1] - spots[i])
            if short > 1e-3:
                spots[i] -= short / 2
                spots[i + 1] += short / 2
                moved = True
        if not moved:
            break
    knee, bend, end = edge + side * 4, edge + side * 9, edge + side * 11

    def p(u, v):
        return (u, v) if flat else (v, u)
    for (u, text, lo, hi, centre), spot in zip(rows, spots):
        start = (lo if side < 0 else hi) + side * (0.0 if centre else GAP)
        block.line(p(u, start), p(u, knee))
        block.line(p(u, knee), p(spot, bend))
        block.line(p(spot, bend), p(spot, end))
        if flat:
            size = width(text, TEXT)
            block.text(spot + TEXT / 2, end + side * 1.0 - (size if side < 0 else 0), text, TEXT, 'left', turned=True)
        else:
            block.text(end + side * 1.0, spot - TEXT / 2, text, TEXT, 'right' if side < 0 else 'left')


# ------------------------------------------------------------------ angles, notes and cutting lines

def _angle(block: Block, dim: Dim) -> None:
    a, b = (block.page(p) for p in dim.about)
    best = None
    segments = np.array([s[:4] for s in block.segments]) if block.segments else np.zeros((0, 4))
    boxes = np.array(block.boxes) if block.boxes else np.zeros((0, 4))
    size = width(dim.text, TEXT)
    for origin, end in ((a, b), (b, a)):
        d = end - origin
        for flip in (1, -1):  # the reference line runs level, towards the slope or away from it
            base = np.array([math.copysign(1.0, d[0]) * flip, 0.0])
            first, last = math.atan2(base[1], base[0]), math.atan2(d[1], d[0])
            turn = (last - first + math.pi) % (2 * math.pi) - math.pi
            if flip < 0:
                continue
            for reach in np.arange(12, 45, 3):
                middle = first + turn / 2
                spot = origin + (reach + size / 2 + 1.5) * np.array([math.cos(middle), math.sin(middle)])
                box = (spot[0] - size / 2, spot[1] - TEXT / 2, spot[0] + size / 2, spot[1] + TEXT / 2)
                cost = 4.0 * hits_box(segments, box, 0.8).sum() + 50 * boxes_hit(boxes, box, 1.0) + 0.1 * reach
                if best is None or cost < best[0]:
                    best = (cost, origin, base, first, turn, reach, spot, np.linalg.norm(d))
    _, origin, base, first, turn, reach, spot, length = best
    block.line(origin + base * GAP, origin + base * (reach + PAST))
    if reach > length:
        way = np.array([math.cos(first + turn), math.sin(first + turn)])
        block.line(origin + way * (length + GAP), origin + way * (reach + PAST))
    sweep = (first, first + turn) if turn > 0 else (first + turn, first)
    arc = Circle(tuple(origin), float(reach), 'DIMENSION', sweep)
    block.items.append(arc)
    block.segments += [(*p, *q, 3.0) for p, q in zip(arc.points, arc.points[1:])]
    for t, way in ((sweep[0], -1), (sweep[1], 1)):
        block.arrow(origin + reach * np.array([math.cos(t), math.sin(t)]), way * np.array([-math.sin(t), math.cos(t)]))
    block.text(float(spot[0]), float(spot[1]) - TEXT / 2, dim.text, TEXT, 'center')


def _callout(block: Block, dim: Dim, outline) -> None:
    """Finds the note a free place near the view, and the line to one of the features it speaks of."""
    w = max(width(t, TEXT) for t in dim.lines)
    h = TEXT + (len(dim.lines) - 1) * TEXT * 1.6
    segments = np.array(block.segments)
    boxes = np.array(block.boxes) if block.boxes else np.zeros((0, 4))
    leaders = np.array(block.leaders) if block.leaders else np.zeros((0, 4))
    heads = np.array(block.heads) if block.heads else np.zeros((0, 4))
    weights = segments[:, 4]
    x0, y0, x1, y1 = outline
    around = block.extent
    best = None
    targets = _spread(dim.targets, 10)
    for reach in (45, 90):
        xs, ys = np.arange(x0 - w - reach, x1 + reach, 3.0), np.arange(y0 - h - reach, y1 + reach, 2.5)
        spots = np.stack(np.meshgrid(xs, ys), axis=-1).reshape(-1, 2)
        spots = np.concatenate([spots, spots + (w, h)], axis=1)
        over = (spots[:, 0] < x1 + 3) & (spots[:, 2] > x0 - 3) & (spots[:, 1] < y1 + 3) & (spots[:, 3] > y0 - 3)
        spots = spots[~over]
        grow = sum(np.maximum(0, d) for d in (around[0] - spots[:, 0], spots[:, 2] - around[2], around[1] - spots[:, 1],
                                              spots[:, 3] - around[3]))
        off = np.maximum(0, np.maximum(x0 - spots[:, 2], spots[:, 0] - x1)) + np.maximum(
            0, np.maximum(y0 - spots[:, 3], spots[:, 1] - y1))
        floors = 0.12 * grow + 0.05 * off
        for k in np.argsort(floors, kind='stable'):
            floor, (x, y) = floors[k], spots[k, :2]
            if best is not None and floor >= best[0]:
                break
            box = spots[k]
            if boxes_hit(boxes, box, 2.0) or boxes_hit(heads, box, 3.0) or hits_box(segments, box, 1.8).any() or hits_box(leaders, box, 1.8).any():
                continue
            top = y + h - TEXT / 2
            for elbow, shoulder in (((x - 1.0, top), -3.0), ((x + w + 1.0, top), 3.0)):
                knee = np.array([elbow[0] + shoulder, elbow[1]])
                for target in targets:
                    tip = _tip(block, target, knee)
                    if tip is None:
                        continue
                    d = tip - knee
                    length = math.hypot(*d)
                    cost = floor + 0.10 * length
                    if length < 4 or (d[0] * shoulder) < -0.2 * length or (best is not None and cost >= best[0]):
                        continue  # would fold back under the text, or is worse already
                    lean = abs(math.degrees(math.atan2(d[1], d[0]))) % 90
                    cost += 3.0 * (min(lean, 90 - lean) < 12)
                    hit = crossings(segments, knee, tip - d / length * 0.05)
                    cost += float(weights[hit].sum()) * 0.8 + 25 * crossings(leaders, knee, tip).sum()
                    if best is not None and cost >= best[0]:
                        continue
                    line = np.array([[*knee, *tip], [*elbow, *knee]])
                    cost += 20 * sum(hits_box(line, head, 0.5).any() for head in block.heads)
                    if best is not None and cost >= best[0]:
                        continue
                    if any(hits_box(line, b, 0.8)[0] for b in block.boxes):
                        continue
                    best = (cost, float(x), float(y), elbow, knee, tip)
        if best is not None:
            break
    if best is None:
        raise Crowded(dim.lines[0])
    _, x, y, elbow, knee, tip = best
    for n, text in enumerate(dim.lines):
        block.text(x, y + h - TEXT - n * TEXT * 1.6, text, TEXT)
    block.items += [Stroke(np.array([elbow, knee, tip]), 'DIMENSION')]
    block.arrow(tip, tip - knee)
    block.leaders += [(*elbow, *knee), (*knee, *tip)]


def _spread(targets: list, most: int) -> list:
    if len(targets) <= most:
        return targets
    return [targets[int(k)] for k in np.linspace(0, len(targets) - 1, most)]


def _tip(block: Block, target, knee):
    """Where a leader touches: the rim of a circle in line with its centre, or a point."""
    centre, r = block.page(target[0]), target[1] * block.scale
    way = np.asarray(knee) - centre
    far = float(np.linalg.norm(way))
    if far <= r + 3:
        return None
    if len(target) > 2 and target[2]:  # an arc: the line has to meet it where it is drawn
        angle = math.atan2(way[1], way[0]) % (2 * math.pi)
        for a, sign in ((angle, 1), ((angle + math.pi) % (2 * math.pi), -1)):
            start = (a - target[2][0]) % (2 * math.pi)
            if 0.05 < start < target[2][1] - target[2][0] - 0.05:
                return centre + sign * way / far * r
        return None
    return centre + way / far * r


def _circled(block: Block, letter: str, c, r: float) -> None:
    """The ring around a place that is drawn again larger, with its letter where nothing else is."""
    ring = Circle((float(c[0]), float(c[1])), r, 'DIMENSION')
    block.items.append(ring)
    block.segments += [(*a, *b, 2.0) for a, b in zip(ring.points, ring.points[1:])]
    segments = np.array(block.segments)[:, :4]
    boxes = np.array(block.boxes) if block.boxes else np.zeros((0, 4))
    best = None
    for away in (3.0, 6.0, 9.0, 13.0, 18.0):
        for t in np.linspace(0, 2 * math.pi, 24, endpoint=False):
            way = np.array([math.cos(t), math.sin(t)])
            spot = c + way * (r + away + 2)
            box = (spot[0] - 1.6, spot[1] - 2, spot[0] + 1.6, spot[1] + 2)
            cost = 5 * hits_box(segments, box, 0.6).sum() + 50 * boxes_hit(boxes, box, 0.8) + 0.2 * away
            if best is None or cost < best[0]:
                best = (cost, spot, way, away)
    _, spot, way, away = best
    if away > 3:
        block.line(c + way * r, spot - way * 3)
    block.text(float(spot[0]), float(spot[1]) - 2, letter, 4.0, 'center', bold=True)


def _cutting_line(block: Block, view: View, letter: str, axis: int, at: float) -> None:
    k = 0 if axis == view.h else 1
    sign = view.hs if axis == view.h else view.vs
    p = np.zeros(2)
    p[k] = sign * at
    where = float(block.page(p)[k])
    e = block.extent
    looks = block.looks[letter] if hasattr(block, 'looks') else 1.0
    for side, end in ((-1, e[1 - k] - 2.0), (1, e[3 - k] + 2.0)):
        a, b = np.zeros(2), np.zeros(2)
        a[k] = b[k] = where
        a[1 - k], b[1 - k] = end, end + side * 7
        block.line(a, b, 'SECTION')
        c = b.copy()
        c[k] += looks * 6
        block.line(b, c, 'SECTION')
        way = np.zeros(2)
        way[k] = looks
        block.arrow(c + way * ARROW, way)
        spot = b.copy()
        spot[k] -= looks * 4
        block.text(float(spot[0]), float(spot[1]) - 2.0, letter, 4.0, 'center', bold=True)
