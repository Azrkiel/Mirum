"""Chooses the views and the dimensions: the cheapest set that defines the part, with none that is not needed.

Every possible dimension is a row over the part's unknowns, with a cost that says how a drafter would rank it: overall
sizes first, then the size of a feature, then its place from a datum edge. Taking rows from the cheapest up and keeping
each one that says something new gives a set that is complete, minimal and cheapest; that is the greedy algorithm on a
linear matroid, not a guess. Views are then added only while they let more, or better, dimensions be placed.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace

import numpy as np

from .features import NEAR, Part, Round, Span, others, same
from .solid import CannotDraw, Line, Mesh, Solid, cut, edges_of, is_sculpted, loops, project

HIDDEN_COST, MISSING_COST, VIEW_COST = 30.0, 1000.0, 9.0
UNSEEN_COST = 1.5  # an edge that no view shows: a side with six of them on it gets a view of its own


def number(value: float) -> str:
    """A size as a shop writes it: no trailing zeros, and two decimals for a number that has no short form."""
    exact = round(value, 3)
    text = f'{exact:.3f}' if abs(value - exact) < 2e-6 else f'{value:.2f}'
    return text.rstrip('0').rstrip('.') if '.' in text else text


def exact(value: float, band: float = 0.0) -> str:
    """A size that has a tolerance ``band`` wide, with as many decimals as keep the rounding out of it."""
    text = number(value)
    if abs(float(text) - value) > band / 50 + 2e-6:
        text = next(t for t in (f'{value:.3f}', f'{value:.4f}') if len(t.split('.')[1]) == 4
                    or abs(float(t) - value) <= band / 50)
        text = text.rstrip('0').rstrip('.')
    return text


@dataclass
class Number:
    """One printed value: what it measures on the part, and the unknowns it settles."""
    text: str
    value: float  # measured on the part
    rows: list
    factor: float = 1.0  # printed value / unknown: 2 for a diameter


@dataclass
class Dim:
    kind: str  # linear, diameter, callout, angle or note
    view: str
    cost: float
    numbers: list
    axis: int = -1
    ends: tuple = ()  # the two positions along ``axis``
    lines: tuple = ()  # text of a callout, one string per line
    targets: list = field(default_factory=list)  # (centre on the part's plane, radius) a leader can point at
    prefix: str = ''
    suffix: str = ''
    about: object = None
    threads: tuple = ()
    tolerance: str = ''  # of a size that is not a callout, as it is printed behind it

    @property
    def text(self) -> str:
        if not self.tolerance:
            return self.prefix + self.numbers[0].text + self.suffix
        if self.suffix == '°':
            return f'{self.prefix}{self.numbers[0].text}° {self.tolerance}°'
        return f'{self.prefix}{self.numbers[0].text} {self.tolerance}{self.suffix}'


@dataclass
class View:
    name: str
    right: np.ndarray
    up: np.ndarray
    lines: list = field(repr=False, default_factory=list)
    section: tuple | None = None  # (axis, position)
    hatch: list = field(repr=False, default_factory=list)
    place: tuple = (0, 0)  # column and row next to the main view, up is positive
    detail: tuple = ()  # (name of the view it enlarges, x, y, radius) in the view's own millimetres
    larger: float = 1.0  # its scale over that of the other views
    shown: dict = field(repr=False, default_factory=dict)  # axis -> Anchors, once worked out

    def __post_init__(self):
        self.h, self.v = int(np.argmax(np.abs(self.right))), int(np.argmax(np.abs(self.up)))
        self.hs, self.vs = float(np.sign(self.right[self.h])), float(np.sign(self.up[self.v]))
        self.toward = np.cross(self.right, self.up)
        self.axis = int(np.argmax(np.abs(self.toward)))
        self.side = float(np.sign(self.toward[self.axis]))

    def flat(self, axis: int, point2) -> tuple:
        """Where a point given along ``others(axis)`` is on this view, which looks along ``axis``."""
        p = np.zeros(3)
        for k, v in zip(others(axis), point2):
            p[k] = v
        return float(p @ self.right), float(p @ self.up)

    @property
    def box(self) -> tuple:
        if self.detail:
            _, x, y, r = self.detail
            return x - r, y - r, x + r, y + r
        points = np.concatenate([line.points for line in self.lines])
        return (*points.min(axis=0), *points.max(axis=0))


class Views:
    """Every view that could be drawn, made when first asked for."""

    def __init__(self, solid: Solid):
        self.solid, self.mesh = solid, solid.mesh
        self.edges = solid.edges
        self.kept: dict = {}
        self.corners = [j for j in solid.joints if not j.smooth] if self.mesh.plain is None else []
        self.shown: dict = {}

    def shows(self, view: View):
        """Which edges of the part this view draws as lines that are seen: one truth value for each."""
        key = view.axis, view.side, view.section
        if key not in self.shown:
            mesh = self.kept[key][2]
            points = np.array([p for j in self.corners for p in _along(j)]).reshape(-1, 3)
            seen = mesh.seen_from(view.right, view.up)(points) if len(points) else np.zeros(0, bool)
            if view.section:
                axis, at = view.section
                seen &= (points[:, axis] - at) * view.side < NEAR
            self.shown[key] = seen.reshape(-1, 3).sum(axis=1) >= 2
        return self.shown[key]

    def get(self, name: str, right, up, section=None, place=(0, 0)) -> View:
        right, up = np.asarray(right, float), np.asarray(up, float)
        toward = np.cross(right, up)
        axis = int(np.argmax(np.abs(toward)))
        key = (axis, float(toward[axis]), section)
        first = np.eye(3)[others(axis)[0]]
        base = first, np.cross(toward, first)
        if key not in self.kept:
            shape, mesh, edges, faces = self.solid.shape, self.mesh, self.edges, []
            if section:
                shape, faces = cut(shape, section[0], section[1], int(toward[axis]))
                mesh, edges = Mesh(shape, float(np.linalg.norm(self.solid.high - self.solid.low))), edges_of(shape)
            self.kept[key] = project(shape, mesh, edges, *base), [loops(f, *base) for f in faces], mesh
        lines, hatch, _ = self.kept[key]
        turn = np.array([[right @ base[0], right @ base[1]], [up @ base[0], up @ base[1]]])
        angle = math.atan2(turn[1, 0], turn[0, 0])
        turned = [replace(line, points=line.points @ turn.T,
                          centre=None if line.centre is None else turn @ line.centre,
                          sweep=tuple(a + angle for a in line.sweep)) for line in lines]
        return View(name, right, up, turned, section, [[p @ turn.T for p in face] for face in hatch], place)


def _along(joint) -> list:
    """Three points along an edge."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    curve = BRepAdaptor_Curve(joint.edge)
    a, b = curve.FirstParameter(), curve.LastParameter()
    points = [curve.Value(a + (b - a) * k) for k in (0.2, 0.55, 0.85)]
    return [(p.X(), p.Y(), p.Z()) for p in points]


# ------------------------------------------------------------------ what a view shows

@dataclass
class Anchor:
    """A position that a view shows, and where on it a dimension can start."""
    at: float  # on the part
    page: float  # on the view
    unknowns: list
    spans: list  # stretches of the other view coordinate that belong to it
    hidden: bool = False
    centre: bool = False


def anchors(part: Part, view: View, axis: int) -> list:
    if axis not in view.shown:
        view.shown[axis] = _anchors(part, view, axis)
    return view.shown[axis]


def _anchors(part: Part, view: View, axis: int) -> list:
    sign, k = (view.hs, 0) if axis == view.h else (view.vs, 1)
    straight, points = [], []
    for line in view.lines:
        if line.smooth:
            continue
        a, b = line.points[0], line.points[-1]
        if len(line.points) == 2 and abs(a[k] - b[k]) < NEAR:
            straight.append((a[k], *sorted((float(a[1 - k]), float(b[1 - k]))), line.hidden))
        elif not line.hidden:
            points += [(p[k], float(p[1 - k])) for p in (a, b)]
    circles = [line for line in view.lines if line.centre is not None and not line.hidden and not line.smooth]
    out = []
    for level in part.levels[axis]:
        page = sign * level.at
        unknowns, spans, centre = [], [], False
        seen = [(lo, hi) for at, lo, hi, hidden in straight if not hidden and abs(at - page) < 1e-3]
        behind = [(lo, hi) for at, lo, hi, hidden in straight if hidden and abs(at - page) < 1e-3]
        if level.flat >= 0:
            if not seen and level.corner:
                seen = [(y, y) for x, y in points if abs(x - page) < 1e-3]
            if seen or behind:
                unknowns.append(level.flat)
                spans += seen or behind
        hidden = bool(unknowns) and not seen
        if view.axis in level.seen:
            marks = []
            for r in level.centres:
                if r.axis != view.axis:
                    continue
                x, y = view.flat(r.axis, r.centre)
                found = [c.r for c in circles if abs(c.centre[0] - x) < 1e-3 and abs(c.centre[1] - y) < 1e-3]
                if found:
                    marks.append(((x, y)[1 - k] - max(found), (x, y)[1 - k] + max(found)))
            if marks:
                unknowns.append(level.seen[view.axis])
                spans += marks
                centre, hidden = True, False
        if part.main and part.main.axis != view.axis and level is part.main.levels[
                others(part.main.axis).index(axis)] if part.main and axis != part.main.axis else False:
            unknowns.append(level.seen[part.main.axis])
            box = view.box
            spans.append((box[1 - k], box[3 - k]))
            centre = True
        if unknowns:
            out.append(Anchor(level.at, page, list(dict.fromkeys(unknowns)), spans, hidden, centre))
    return out


def circle_seen(view: View, axis: int, centre, r: float) -> bool:
    if axis != view.axis:
        return False
    x, y = view.flat(axis, centre)
    return any(c.centre is not None and not c.hidden and not c.smooth and abs(c.r - r) < 1e-3
               and math.hypot(c.centre[0] - x, c.centre[1] - y) < 1e-3 for c in view.lines)


def _flat(part: Part, axis: int, at: float) -> int:
    level = part.level(axis, at)
    return -1 if level is None else level.flat


# ------------------------------------------------------------------ hole notes

def hole_note(group, side: float, levels):
    """What is said about equal holes seen from ``side``: (lines of text, numbers), or None when words will not do."""
    first: Round = group.members[0]
    steps = first.steps if side < 0 else first.steps[::-1]  # from the opening inwards
    if not steps:
        return None
    count = f'{len(group.members)}X ' if len(group.members) > 1 else ''

    def near_end(s):
        return s.low if side < 0 else s.high

    def far_end(s):
        return s.high if side < 0 else s.low
    entry = near_end(steps[0])
    sinks = [c for c in first.cones if 'tip' not in c.ends]
    for c in sinks:
        outer = c.low if side < 0 else c.high
        if (outer[0] - entry) * side > NEAR:
            entry = outer[0]
    narrow = min(range(len(steps)), key=lambda k: steps[k].r)
    if any(a.r <= b.r for a, b in zip(steps[:narrow], steps[1:narrow + 1])) or \
            any(a.r >= b.r for a, b in zip(steps[narrow:], steps[narrow + 1:])):
        return None
    hole, lines, numbers = steps[narrow], [], []

    def size(var, r, of='Ø'):
        numbers.append(Number(number(2 * r), 2 * r, [{var: 1.0}], 2.0))
        return of + number(2 * r)

    def depth(at):
        k = min(group.depths, key=lambda k: abs(first.floors[k] - at), default=None)
        deep = abs(entry - at)
        if k is None or abs(first.floors[k] - at) > 1e-3:
            top, bottom = levels(entry), levels(at)
            if top < 0 or bottom < 0:
                return None
            numbers.append(Number(number(deep), deep, [{top: 1.0, bottom: -1.0}]))
            return number(deep)
        numbers.append(Number(number(deep), deep, [{group.depths[k]: 1.0}]))
        return number(deep)
    text = count + size(hole.var, hole.r)
    opposite = first.opens[1 if side < 0 else 0]
    if narrow < len(steps) - 1 or opposite:
        text += ' THRU' if first.clear else ' THRU ONE WALL'
    elif first.into:
        text += f' TO Ø{number(first.into)} BORE'
    else:
        deep = depth(far_end(hole))
        if deep is None:
            return None
        text += f' ↧ {deep}'
    lines.append(text)
    for k, s in enumerate(steps):
        if k == narrow:
            continue
        text = size(s.var, s.r, '⌴ Ø')
        if k < narrow:
            deep = depth(far_end(s))
        else:  # its depth counts from the other face
            floor = near_end(s)
            j = min(group.depths, key=lambda j: abs(first.floors[j] - floor), default=None)
            if j is None or abs(first.floors[j] - floor) > 1e-3:
                return None
            value = abs(far_end(steps[-1]) - floor)
            numbers.append(Number(number(value), value, [{group.depths[j]: 1.0}]))
            deep = number(value)
        if deep is None:
            return None
        lines.append(f'{text} ↧ {deep}' + (' FAR SIDE' if k > narrow else ''))
    for c in sorted(sinks, key=lambda c: -side * c.low[0]):
        wide, tight = (c.low, c.high) if c.low[1] > c.high[1] else (c.high, c.low)
        var = next((v for (level, v), end in zip(c.marks, (c.low, c.high)) if end is wide), -1)
        angle = 2 * math.degrees(math.atan(abs((c.high[1] - c.low[1]) / (c.high[0] - c.low[0]))))
        text = size(var, wide[1], '⌵ Ø')
        numbers.append(Number(number(angle), angle, [{c.var: 1.0}]))
        far = abs(wide[0] - entry) > NEAR
        lines.append(f'{text} × {number(angle)}°' + (' FAR SIDE' if far else ''))
    if group.ring:
        ring = group.ring
        numbers.append(Number(number(2 * ring.r), 2 * ring.r, [{ring.var: 1.0}], 2.0))
        lines.append(f'EQ SP ON Ø{number(2 * ring.r)}')
    return tuple(lines), numbers


# ------------------------------------------------------------------ all possible dimensions

def candidates(part: Part, view: View) -> list:
    if view.detail:
        return _wanted(part, [d for axis in (view.h, view.v) for d in _close_up(part, view, axis)])
    out = [*_round_notes(part, view), *_corner_notes(part, view), *_blade_notes(part, view), *_angles(part, view)]
    for axis in (view.h, view.v):
        out += _linear(part, view, axis)
    for d in out if part.threads else ():
        _add_thread(part, d)
    return _wanted(part, out)


def _wanted(part: Part, dims: list) -> list:
    """Puts the sizes that have a tolerance first: each has to stand on the page itself, not follow from others."""
    if part.wanted:
        from .fits import key_of
        for d in dims:
            if d.cost < HIDDEN_COST and any(key_of(d, n) in part.wanted for n in d.numbers):
                d.cost -= 60.0
    return dims


def _add_thread(part: Part, dim: Dim) -> None:
    """Puts the thread that was asked for next to the diameter of its holes."""
    if dim.kind not in ('callout', 'diameter'):
        return
    bores = {s.var for r in part.rounds for s in r.steps}
    for n in dim.numbers:
        thread = next((t for t in part.threads if n.factor == 2 and abs(n.value - t.hole) < 6e-3), None)
        if thread is None or not set(n.rows[0]) <= bores:
            continue
        if dim.kind == 'diameter':
            dim.suffix = f'  {thread.text}'
        else:
            at = next(k for k, line in enumerate(dim.lines) if f'Ø{n.text}' in line)
            dim.lines = (*dim.lines[:at + 1], thread.text, *dim.lines[at + 1:])
        dim.threads = (thread,)
        return


def _round_notes(part: Part, view: View) -> list:
    out = []
    for group in part.groups:
        first = group.members[0]
        if first.axis != view.axis:
            continue
        if first.steps and (first.opens[int(view.side > 0)] or not any(first.opens)):
            outer = max([s.r for s in first.steps] + [r for c in first.cones if not c.convex for _, r in (c.low, c.high)])
            seen = [m for m in group.members if circle_seen(view, m.axis, m.centre, outer)]
            note = hole_note(group, view.side, lambda at: _flat(part, view.axis, at))
            if note and len(seen) == len(group.members):
                out.append(Dim('callout', view.name, 1.0, note[1], lines=note[0], about=group,
                               targets=[(view.flat(m.axis, m.centre), outer) for m in seen]))
        for s in first.bosses:
            seen = [m for m in group.members if circle_seen(view, m.axis, m.centre, s.r)]
            if len(seen) == len(group.members):
                text = f'{len(seen)}X ' if len(seen) > 1 else ''
                numbers = [Number(number(2 * s.r), 2 * s.r, [{s.var: 1.0}], 2.0)]
                lines = [f'{text}Ø{numbers[0].text}']
                if group.ring and not first.steps:
                    ring = group.ring
                    numbers.append(Number(number(2 * ring.r), 2 * ring.r, [{ring.var: 1.0}], 2.0))
                    lines.append(f'EQ SP ON Ø{number(2 * ring.r)}')
                out.append(Dim('callout', view.name, 1.2, numbers, lines=tuple(lines), about=group,
                               targets=[(view.flat(m.axis, m.centre), s.r) for m in seen]))
    if part.main and part.main.axis == view.axis:
        for s in part.main.bosses + part.main.steps:
            if circle_seen(view, view.axis, part.main.centre, s.r):
                value = Number(number(2 * s.r), 2 * s.r, [{s.var: 1.0}], 2.0)
                out.append(Dim('callout', view.name, 5.0, [value], lines=(f'Ø{value.text}',), about=part.main,
                               targets=[(view.flat(view.axis, part.main.centre), s.r)]))
    elif part.main:
        axis = view.h if view.v == part.main.axis else view.v
        k, sign = (0, view.hs) if axis == view.h else (1, view.vs)
        middle = part.main.centre[others(part.main.axis).index(axis)]
        for s in part.main.bosses + part.main.steps:
            spans, hidden = [], True
            for line in view.lines:
                a, b = line.points[0], line.points[-1]
                if len(line.points) == 2 and not line.smooth and abs(a[k] - b[k]) < NEAR and \
                        abs(abs(a[k] - sign * middle) - s.r) < 1e-3:
                    spans.append((a[k], *sorted((float(a[1 - k]), float(b[1 - k]))), line.hidden))
            both = [[x for x in spans if (x[0] > sign * middle) == up and not x[3]] for up in (False, True)]
            hidden = not all(both)
            if hidden:
                both = [[x for x in spans if (x[0] > sign * middle) == up] for up in (False, True)]
            if all(both):
                value = Number(number(2 * s.r), 2 * s.r, [{s.var: 1.0}], 2.0)
                out.append(Dim('diameter', view.name, 1.0 + HIDDEN_COST * hidden, [value], axis, (middle - s.r, middle + s.r),
                               prefix='Ø', about=(part.main, both)))
        out += _turned_cones(part, view, axis, k)
    return out


def _turned_cones(part: Part, view: View, axis: int, k: int) -> list:
    out = []
    held = defaultdict(list)
    sign = view.hs if axis == view.h else view.vs
    along_sign = view.vs if axis == view.h else view.hs
    middle = sign * part.main.centre[others(part.main.axis).index(axis)]

    def drawn(c):
        for line in view.lines:
            if len(line.points) != 2 or line.hidden or line.smooth:
                continue
            for flip in (1, -1):
                want = [np.array([along_sign * z, middle + flip * r][::(1 if k else -1)]) for z, r in (c.low, c.high)]
                if min(np.abs(line.points - np.array(want)).max(), np.abs(line.points[::-1] - np.array(want)).max()) < 1e-3:
                    return want
        return None
    for c in part.main.cones:
        if c.var < 0:
            continue
        want = drawn(c)
        rise, run = abs(c.high[1] - c.low[1]), abs(c.high[0] - c.low[0])
        if want is not None and abs(rise - run) < 1e-3 and run < 0.12 * max(part.solid.high - part.solid.low):
            held[(round(run, 3), c.convex)].append((c, want))
        elif want is not None:
            angle = math.degrees(math.atan2(rise, run))
            value = Number(number(2 * angle), 2 * angle, [{c.var: 1.0}])
            tidy = abs(2 * angle - round(2 * angle)) < 1e-4
            out.append(Dim('callout', view.name, 3.4 if tidy else 9.0, [value], lines=(f'{value.text}° INCL',), about=c,
                           targets=[(tuple((want[0] + want[1]) / 2), 0.0)]))
            for (z, r), (level, var), point in zip((c.low, c.high), c.marks, want):
                if var < 0 or var in [s.var for s in part.main.steps + part.main.bosses]:
                    continue
                value = Number(number(2 * r), 2 * r, [{var: 1.0}], 2.0)
                centre = part.main.centre[others(part.main.axis).index(axis)]
                both = [[(middle - r, point[1 - k], point[1 - k], False)], [(middle + r, point[1 - k], point[1 - k], False)]]
                out.append(Dim('diameter', view.name, 3.0, [value], axis, (centre - r, centre + r), prefix='Ø',
                               about=(c, both)))
    for (size, _), found in held.items():
        rows, angles, count = [], [], len(found)
        for c, _ in found:
            (low, a), (high, b) = c.marks
            rows.append({high.flat: 1.0, low.flat: -1.0})
            angles.append({c.var: 1.0})
        value = Number(number(size), size, rows)
        text = f'{count}X ' if count > 1 else ''
        out.append(Dim('callout', view.name, 0.8, [value, Number('45', 45.0, angles)],
                       lines=(f'{text}{value.text} × 45°',), about='chamfer',
                       targets=[(tuple((w[0] + w[1]) / 2), 0.0) for _, w in found]))
    return out


def _corner_notes(part: Part, view: View) -> list:
    out, held = [], defaultdict(list)
    for a in part.arcs:
        if a.axis == view.axis:
            held[a.var].append(a)
    for var, arcs in held.items():
        shown = []
        for a in arcs:
            x, y = view.flat(a.axis, a.centre)
            line = next((c for c in view.lines if c.centre is not None and not c.hidden and not c.smooth
                         and abs(c.r - a.r) < 1e-3 and math.hypot(c.centre[0] - x, c.centre[1] - y) < 1e-3), None)
            if line is not None:
                shown.append(((x, y), a.r, line.sweep))
        if shown:
            value = Number(number(arcs[0].r), arcs[0].r, [{var: 1.0}])
            text = f'{len(arcs)}X ' if len(arcs) > 1 else ''
            out.append(Dim('callout', view.name, {'corner': 1.4, 'free': 1.4, 'end': 5.0}[arcs[0].kind], [value],
                           lines=(f'{text}R{value.text}',), targets=shown, about='corner'))
    cuts = defaultdict(list)
    for s in part.slopes:
        if s.axis == view.axis and s.chamfer:
            cuts[round(s.chamfer, 3)].append(s)
    for size, found in cuts.items():
        rows = []
        for s in found:
            for a, b in zip(*s.levels):
                rows.append({a.flat: 1.0, b.flat: -1.0})
        points = [view.flat(s.axis, (np.asarray(s.ends[0]) + np.asarray(s.ends[1])) / 2) for s in found]
        text = f'{len(found)}X ' if len(found) > 1 else ''
        out.append(Dim('callout', view.name, 0.8, [Number(number(size), size, rows)], lines=(f'{text}{number(size)} × 45°',),
                       about='chamfer', targets=[(p, 0.0) for p in points]))
    return out


def _blade_notes(part: Part, view: View) -> list:
    out = []
    for b in part.blades:
        if b.axis != view.axis:
            continue
        lines, numbers = [], []
        if b.thick:
            numbers.append(Number(number(b.thick), b.thick, [{b.thick_var: 1.0}]))
            lines.append(f'{b.count}X FIN {numbers[0].text} THICK, EQ SP' if b.fin else f'{b.count}X SLOT {numbers[0].text} WIDE, EQ SP')
        if b.across_var >= 0:
            numbers.append(Number(number(b.across), b.across, [{b.across_var: 1.0}]))
            where = 'ACROSS' if b.opposite else 'FROM CENTER'
            named = 'HEX ' if b.count == 6 and b.opposite else ''
            lines.append(f'{named}{numbers[-1].text} {where} ' + (
                'TIPS' if b.thick else 'FLATS' if b.opposite else f'{b.count} FLATS'))
        reach = b.across / 2 if b.opposite else b.across
        spots = [b.first + k * 2 * math.pi / b.count for k in range(b.count)]
        centre = part.main.centre
        points = [view.flat(b.axis, (centre[0] + reach * math.cos(t), centre[1] + reach * math.sin(t))) for t in spots]
        out.append(Dim('callout', view.name, 1.1, numbers, lines=tuple(lines), about=b, targets=[(p, 0.0) for p in points]))
    return out


def _angles(part: Part, view: View) -> list:
    out = []
    centre = part.main.centre if part.main else None
    for s in part.slopes:
        if s.axis != view.axis or s.chamfer:
            continue
        a, b = (np.array(view.flat(s.axis, e)) for e in s.ends)
        if not any(len(line.points) == 2 and not line.hidden and _on(line, (a + b) / 2) for line in view.lines):
            continue
        lean = math.degrees(math.atan2(abs(b[1] - a[1]), abs(b[0] - a[0])))
        value = Number(number(lean), lean, [{s.var: 1.0}])
        tidy = abs(lean - round(lean)) < 1e-4
        out.append(Dim('angle', view.name, 3.1 if tidy else 7.0, [value], suffix='°', about=(a, b)))
    for thing in [*part.rings, *part.blades]:
        if thing.turn >= 0 and thing.axis == view.axis:
            middle = np.array(view.flat(thing.axis, thing.centre if hasattr(thing, 'centre') else centre))
            spots = [thing.first + k * 2 * math.pi / thing.count for k in range(thing.count)]
            reach = getattr(thing, 'r', 0) or thing.across / 2
            points = [np.array(view.flat(thing.axis, (reach * math.cos(t), reach * math.sin(t)))) for t in spots]
            best = min((p for p in points if p[0] > 0 and p[1] > 0), key=lambda p: math.atan2(p[1], p[0]), default=None)
            if best is not None:
                lean = math.degrees(math.atan2(best[1], best[0]))
                out.append(Dim('angle', view.name, 2.0, [Number(number(lean), lean, [{thing.turn: 1.0}])], suffix='°',
                               about=(middle, middle + best)))
    return out


def _on(line: Line, p) -> bool:
    a, b = line.points[0], line.points[-1]
    d = b - a
    t = float((p - a) @ d / (d @ d))
    return -1e-6 <= t <= 1 + 1e-6 and float(np.linalg.norm(a + t * d - p)) < 1e-3


def _overlap(part: Part, i: int, j: int, axis: int, share: float = 0.0) -> bool:
    """Whether two faces stand opposite each other, over at least ``share`` of the wider one."""
    f, g = part.solid.faces[i], part.solid.faces[j]
    if part.main is not None and axis == part.main.axis:
        a, b = part.ring_of(i), part.ring_of(j)
        if a and b:
            common = min(a[1], b[1]) - max(a[0], b[0])
            return common > NEAR and common >= share * max(a[1] - a[0], b[1] - b[0])
    both, widest = 1.0, 1.0
    for k in others(axis):
        common = min(f.high[k], g.high[k]) - max(f.low[k], g.low[k])
        if common < NEAR:
            return False
        both *= common
        widest *= max(f.high[k] - f.low[k], g.high[k] - g.low[k])
    return both >= share * widest


def _linear(part: Part, view: View, axis: int) -> list:
    held = anchors(part, view, axis)
    by_at = {a.at: a for a in held}
    radial = part.main is not None and axis != part.main.axis
    out: dict = {}

    def offer(lo: float, hi: float, cost: float, prefix='', steps: int = 1):
        a, b = by_at.get(lo), by_at.get(hi)
        if a is None or b is None or hi - lo < NEAR:
            return
        cost += HIDDEN_COST * (a.hidden + b.hidden)
        rows = [{q: 1.0, p: -1.0} for p in a.unknowns for q in b.unknowns]
        value = hi - lo
        key = (lo, hi)
        if key not in out or out[key].cost > cost:
            out[key] = Dim('linear', view.name, cost + 1e-4 * value, [Number(number(value), value, rows)], axis, key)
    levels = [v for v in part.levels[axis]]
    flats = [v for v in levels if v.flat >= 0 and (v.up or v.down)]
    if not radial and len(flats) > 1:
        offer(flats[0].at, flats[-1].at, 0.0)
        ends = flats[0], flats[-1]
        size = [sum(part.solid.faces[i].area for i in v.down + v.up) for v in ends]
        swap = part.main is not None and size[1] > size[0] * 1.001
        for v in levels:
            offer(ends[0].at, v.at, 3.0 + 0.4 * swap + 0.2 * v.corner)
            offer(v.at, ends[1].at, 3.4 - 0.4 * swap + 0.2 * v.corner)
    walls = defaultdict(list)
    for lower in flats:  # the thickness of a wall or rib, and the width of a slot
        for mine, theirs, cost, share in ((lower.down, 'up', 1.5, 0.0), (lower.up, 'down', 1.4, 0.6)):
            for upper in flats:
                if upper.at > lower.at and any(_overlap(part, i, j, axis, share)
                                               for i in mine for j in getattr(upper, theirs)):
                    offer(lower.at, upper.at, cost + (0.0 if not radial else 0.2))
                    if (lower.at, upper.at) in out:
                        walls[(theirs, round(upper.at - lower.at, 3))].append((lower.at, upper.at))
                    break
    for (kind, _), pairs in walls.items():  # equal walls are said once
        if len(pairs) > 1:
            held_ = [out[p] for p in pairs]
            rows = [row for d in held_ for row in d.numbers[0].rows]
            value = pairs[0][1] - pairs[0][0]
            out[('walls', kind, value)] = Dim('linear', view.name, min(d.cost for d in held_) - 0.05, [
                Number(number(value), value, rows)], axis, pairs[-1], prefix=f'{len(pairs)}X ', about='walls')
    if part.main and not radial and part.main.steps:  # a blind bore is given by its depth
        ends = min(s.low for s in part.main.steps), max(s.high for s in part.main.steps)
        shut = [abs(e - f.at) > NEAR for e, f in zip(ends, (flats[0], flats[-1]))] if flats else [False]
        if sum(shut) == 1:
            for s in part.main.steps:
                a, b = (s.low, flats[-1].at) if shut[0] else (flats[0].at, s.high)
                near = [part.level(axis, x) for x in (a, b)]
                if None not in near:
                    offer(near[0].at, near[1].at, 1.3)
    if radial:
        middle = part.main.centre[others(part.main.axis).index(axis)]
        for v in levels:
            offer(*sorted((middle, v.at)), 3.0)
            twin = part.level(axis, 2 * middle - v.at)
            if twin is not None and v.at > middle:
                offer(twin.at, v.at, 1.4)
    rows_of = defaultdict(set)  # centres of equal features
    for v in levels:
        for r in v.centres:
            if r.axis == view.axis:
                rows_of[('g', id(r.group)) if isinstance(r, Round) else ('a', r.var)].add(v.at)
    for spots in rows_of.values():
        spots = sorted(spots)
        gaps = np.diff(spots)
        if len(spots) >= 3 and np.ptp(gaps) < 1e-3 and all(s in by_at for s in spots):
            rows = [{q: 1.0, p: -1.0} for lo, hi in zip(spots, spots[1:])
                    for p in by_at[lo].unknowns for q in by_at[hi].unknowns
                    if view.axis in part.level(axis, lo).seen and p == part.level(axis, lo).seen[view.axis]
                    and q == part.level(axis, hi).seen[view.axis]]
            pitch = float(gaps.mean())
            out[('pitch', spots[0])] = Dim('linear', view.name, 1.8, [Number(number(pitch), pitch, rows)], axis,
                                           (spots[0], spots[-1]), prefix=f'{len(gaps)}X ',
                                           suffix=f' (={number(spots[-1] - spots[0])})', about='pitch')
        else:
            for lo, hi in zip(spots, spots[1:]):
                offer(lo, hi, 2.0)
    for lo, hi in zip(held, held[1:]):
        offer(lo.at, hi.at, 6.0)
    return list(out.values())


def _edge_rounds(part: Part, views: list) -> list:
    """Rounds along edges that no view shows as a clean arc of their own."""
    out = []
    for r, (var, count, _) in part.blends.items():
        rows = [{var: 1.0}] + [{v: 1.0} for v in {a.var for a in part.arcs if a.kind == 'corner' and abs(a.r - r) < 1e-3}]
        value = Number(number(r), r, rows)
        out.append(Dim('note', '', 1.3 if len(part.blends) == 1 else 40.0, [value],
                       lines=(f'EDGE ROUNDS R{value.text} UNLESS SHOWN',), about='round'))
        for view in views:
            shown = [(tuple(c.centre), c.r, c.sweep) for c in view.lines if c.centre is not None and c.sweep
                     and not c.hidden and not c.smooth and abs(c.r - r) < 1e-3 and c.sweep[1] - c.sweep[0] < math.pi]
            if shown and len(part.blends) > 1:
                text = f'{count}X ' if count > 1 else ''
                out.append(Dim('callout', view.name, 2.0, [Number(number(r), r, [{var: 1.0}])],
                               lines=(f'{text}R{number(r)}',), targets=shown, about='corner'))
    return _wanted(part, out)


# ------------------------------------------------------------------ the cheapest complete set

def ground(part: Part, views: list) -> Span:
    """What is known before any dimension: the ties, one zero for each axis, and what a view shows in one line."""
    span = Span()
    for tie in part.unknowns.ties:
        span.add(tie)
    for view in views:
        for axis in (view.h, view.v) if not view.detail else ():
            for a in anchors(part, view, axis):
                for other in a.unknowns[1:] if not a.hidden else ():
                    span.add({a.unknowns[0]: 1.0, other: -1.0})
    for axis in range(3):
        if part.main and axis != part.main.axis:
            level = part.main.levels[others(part.main.axis).index(axis)]
            span.add({level.seen[part.main.axis]: 1.0})
            continue
        first = next((v.flat for v in part.levels[axis] if v.flat >= 0), None)
        if first is None:
            first = next((x for v in part.levels[axis] for x in v.seen.values()), None)
        if first is not None:
            span.add({first: 1.0})
    return span


def from_one_edge(part: Part, view: View, axis: int) -> list:
    """Every position along an axis from the same edge, for a view with too many for rows of separate sizes."""
    held = [a for a in anchors(part, view, axis) if not a.hidden]
    zero = next((a for a in held if part.level(axis, a.at).flat in a.unknowns), None)
    if zero is None:
        return []
    out = []
    for a in held:
        if a is not zero:
            rows = [{q: 1.0, p: -1.0} for p in zero.unknowns for q in a.unknowns]
            value = a.at - zero.at
            out.append(Dim('ordinate', view.name, 0.5 + 1e-4 * abs(value), [Number(number(abs(value)), abs(value), rows)], axis,
                           (zero.at, a.at)))
    return _wanted(part, out)


MOST_ROWS = 8


def settle(part: Part, views: list, offered: list) -> tuple:
    """``basis``, with the positions counted from one edge wherever separate sizes would be too many."""
    chosen, missing = basis(part, views, offered)
    for view in views:
        for axis in (view.h, view.v):
            rows = [d for d in chosen if d.view == view.name and d.axis == axis and d.kind == 'linear']
            if len(rows) > MOST_ROWS and not view.detail and not (part.main and axis != part.main.axis):
                offered = [d for d in offered if not (d.view == view.name and d.axis == axis and d.kind == 'linear')]
                offered += from_one_edge(part, view, axis)
                chosen, missing = basis(part, views, offered)
    return chosen + _overall(part, views, chosen), missing


def _overall(part: Part, views: list, chosen: list) -> list:
    """The outside size of a part that these dimensions cannot define, in brackets: it helps to order stock."""
    out = []
    for axis in range(3) if part.loose else ():
        low, high = float(part.solid.low[axis]), float(part.solid.high[axis])
        if any(d.axis == axis and d.kind == 'linear' and same(d.ends, (low, high), 1e-3) for d in chosen):
            continue
        view = next((v for v in views if axis in (v.h, v.v) and not v.section), None)
        if view is not None:
            out.append(Dim('linear', view.name, 0.0, [Number(number(high - low), high - low, [])], axis, (low, high),
                           prefix='(', suffix=')', about='overall'))
    return out


def basis(part: Part, views: list, offered: list) -> tuple:
    """(chosen dimensions, how many unknowns nothing offered here settles)."""
    span, chosen = ground(part, views), []
    for dim in sorted(offered, key=lambda d: d.cost):
        fresh = [any([span.add(row) for row in n.rows]) for n in dim.numbers]
        if any(fresh):
            chosen.append(dim)
    for dim in sorted(chosen, key=lambda d: -d.cost):  # a note that says several things can overtake an earlier size
        if dim.kind != 'callout':
            rest = ground(part, views)
            for other in chosen:
                if other is not dim:
                    for n in other.numbers:
                        for row in n.rows:
                            rest.add(row)
            if len(rest) == len(span):
                chosen.remove(dim)
    return chosen, len(part.unknowns.names) - len(span)


# ------------------------------------------------------------------ which views

def beside(main: View, get, part: Part) -> dict:
    """The views around the main one, as they fold out from it, and each of them cut through."""
    r, u, t = main.right, main.up, main.toward
    around = {'above': (r, -t, (0, 1)), 'below': (r, t, (0, -1)), 'right': (-t, u, (1, 0)), 'left': (t, u, (-1, 0)),
              'behind': (-r, u, (2, 0))}
    out = {}
    for name, (right, up, place) in around.items():
        out[name] = lambda right=right, up=up, place=place, name=name: get(name, right, up, None, place)
        axis = int(np.argmax(np.abs(np.cross(right, up))))
        for at in _worth_cutting(part, axis):
            if name != 'behind':
                out[f'{name} cut at {at:g}'] = lambda right=right, up=up, place=place, name=name, at=at, axis=axis: get(
                    f'{name} cut at {at:g}', right, up, (axis, at), place)
    return out


def _worth_cutting(part: Part, axis: int) -> list:
    """Positions along ``axis`` where a cut opens something up: through the middle of holes and slots."""
    if is_sculpted([f.kind for f in part.solid.faces]):
        return []  # a sculpted body: a cut takes minutes and shows no size
    if part.main and axis != part.main.axis:
        return [part.main.centre[others(part.main.axis).index(axis)]]
    if part.main:  # across a shaft, where something is milled into its side
        spots = [(a.span, a.centre[others(a.axis).index(axis)]) for a in part.arcs if a.axis != axis and a.kind != 'corner']
        if not spots and not any(k.axis != axis for k in part.rounds):
            return []
        held = sorted({round(at, 3) for _, at in spots} | {round(k.centre[others(k.axis).index(axis)], 3)
                                                         for k in part.rounds if k.axis != axis})
        if len(spots) == 2:
            held = [sum(at for _, at in spots) / 2]
        return held[:2]
    held: dict = defaultdict(int)
    for r in part.rounds:
        if r.axis != axis and r.steps:
            at = r.centre[others(r.axis).index(axis)]
            held[round(at, 4)] += 1 + 2 * (len(r.steps) > 1) + 2 * bool(r.into)
    best = sorted(held, key=lambda at: (-held[at], at))[:2]
    middle = float(part.solid.low[axis] + part.solid.high[axis]) / 2
    return best or [middle]


def profiles(part: Part, corners: bool = True) -> set:
    """The axes along which something is seen from its end: slopes, round corners, steps right through the part. A reader
    has to guess the shape when no view looks that way."""
    wanted = {s.axis for s in part.slopes} | {a.axis for a in part.arcs if corners and not a.everywhere}
    size = part.solid.high - part.solid.low
    for j in part.solid.joints:
        if j.kind != 'line' or j.smooth:
            continue
        axis = int(np.argmax(np.abs(j.n)))
        f, g = (part.solid.faces[i] for i in j.faces)
        if f.kind == g.kind == 'plane' and abs(np.linalg.norm(j.ends[0] - j.ends[1]) - size[axis]) < 1e-3 and \
                abs(abs(j.n[axis]) - 1) < 1e-9 and np.dot(f.n, g.mid - j.ends[0]) > NEAR:
            wanted.add(axis)
    return wanted


def unseen(part: Part, views: list) -> int:
    looks = {v.axis for v in views}
    if part.main is not None and (len(part.main.steps + part.main.bosses) > 1 or part.main.cones) and looks == {part.main.axis}:
        return 1
    return len(profiles(part) - looks)


def _prefer(part: Part, views: list, offered: list) -> None:
    """Between views that show a size equally well: the one where the shape is seen from its end, then the earlier one."""
    ends = profiles(part, corners=False)
    for k, view in enumerate(views):
        for d in offered:
            if d.view == view.name:
                d.cost += 0.05 * k
                if d.kind == 'linear' and view.axis in ends and d.about != 'pitch':
                    levels = [part.level(d.axis, at) for at in d.ends]
                    if all(v is not None and view.axis not in v.seen for v in levels):
                        d.cost -= 0.25


def _cuts(view: View, group) -> bool:
    """Whether a section goes through the middle of one of these holes."""
    axis, at = view.section
    return any(axis != m.axis and abs(m.centre[others(m.axis).index(axis)] - at) < 1e-3 for m in group.members)


def score(part: Part, views: list, blind: int = 0) -> tuple:
    """``blind`` is how many edges of the part no view shows as seen."""
    offered = [d for v in views for d in candidates(part, v)] + _edge_rounds(part, views)
    _prefer(part, views, offered)
    chosen, missing = settle(part, views, offered)
    price = 0.5 * MISSING_COST * unseen(part, views) + UNSEEN_COST * blind
    meeting = [g for g in part.groups if g.members[0].into and g.members[0].steps]  # holes that run into other holes
    if not any(v.section and _cuts(v, g) for v in views for g in meeting):
        price += 4 * len(meeting)  # how they meet is hard to see from outside
    for k, view in enumerate(views):
        price += (0 if k == 0 else VIEW_COST) + 2.5 * bool(view.section) + 6 * (view.place[0] == 2)
        price += 0.12 * min(12, sum(line.hidden for line in view.lines)) * (not view.section)
        price += 0.3 * (view.place[1] > 0) + 0.3 * (view.place[0] < 0)
        if view.section and part.main and view.axis != part.main.axis:
            price += 12 * (not part.main.steps)  # a solid shaft is not cut lengthwise
            across = view.section[0]
            price -= 1.0 * any(abs(m.centre[others(m.axis).index(across)] - view.section[1]) < 1e-3 for g in part.groups
                               if g.ring for m in g.members)
    return sum(d.cost for d in chosen) + price + MISSING_COST * missing, chosen, missing


def choose(part: Part, views: Views) -> tuple:
    """(views with the main one first, dimensions, how many unknowns are left open)."""
    eye = np.eye(3)
    size = part.solid.high - part.solid.low
    options = []
    if part.main:
        a = part.main.axis
        b, c = others(a)
        for way in (1.0, -1.0):
            for up, back in ((c, b), (b, c)):
                right = eye[a] * way
                options.append((right, eye[up], None))
                if part.main.steps:
                    options.append((right, eye[up], (back, part.main.centre[others(a).index(back)])))
    else:
        for axis in range(3):
            b, c = others(axis)
            wide, tall = (b, c) if size[b] >= size[c] - NEAR else (c, b)
            if abs(size[b] - size[c]) < NEAR:
                wide, tall = min(b, c), max(b, c)
            for side in (1.0, -1.0):
                right, up = eye[wide], eye[tall]
                if np.cross(right, up)[axis] * side < 0:
                    right = -right
                options.append((right, up, None))

    ends = profiles(part, corners=False)

    def rank(view: View) -> float:
        """How much this side tells by itself."""
        shown = sum(circle_seen(view, r.axis, r.centre, max(s.r for s in r.steps + r.bosses)) for r in part.rounds
                    if r is not part.main and (r.steps or r.bosses))
        kinds = len({id(g) for g in part.groups if circle_seen(
            view, g.members[0].axis, g.members[0].centre, max([s.r for s in g.members[0].steps + g.members[0].bosses] or [0]))})
        edges = sum(not line.hidden and not line.smooth for line in view.lines)
        width, height = view.box[2] - view.box[0], view.box[3] - view.box[1]
        natural = 0.3 * (view.right.max() > 0) + 0.3 * (view.up.max() > 0) + 0.2 * (view.axis != 0)
        return 2 * kinds + 3 * (view.axis in ends) + 0.2 * min(shown, 10) + 0.06 * min(edges, 40) + 1.5 * (width * height) / max(
            size[0] * size[1], size[1] * size[2], size[0] * size[2]) + natural

    def blind(held: list) -> int:
        return int((~np.any([views.shows(v) for v in held], axis=0)).sum())
    mains = [views.get('main', right, up, cut_at) for right, up, cut_at in options]
    if not part.main:
        mains = sorted(mains, key=rank, reverse=True)[:2]
    best = None
    for main in mains:
        held = [main]
        now, chosen, missing = score(part, held, blind(held))
        now -= 0.8 * rank(main) if not part.main else 0.2 * (main.right.max() > 0) + 0.1 * (main.up.max() > 0)
        pool = beside(main, views.get, part)
        flat_part = min(size) < 0.25 * max(size) or bool(part.main)
        while pool and len(held) < 6:
            trials = []
            for name, make in list(pool.items()):
                try:
                    view = make()
                except CannotDraw:  # do without this cut
                    pool.pop(name)
                    continue
                taken = {v.place for v in held}
                if view.place in taken:
                    continue
                trials.append((score(part, [*held, view], blind([*held, view])), name, view))
            if not trials:
                break
            (cost, dims, left), name, view = min(trials, key=lambda t: t[0][0])
            shift = 0.8 * rank(main) if not part.main else 0.2 * (main.right.max() > 0) + 0.1 * (main.up.max() > 0)
            if cost - shift >= now - 1e-9:
                break
            now, chosen, missing = cost - shift, dims, left
            held.append(view)
            pool.pop(name)
        if best is None or now < best[0] - 1e-9:
            best = (now, held, chosen, missing)
    return best[1:]


def corner(part: Part, views: Views, main: View) -> tuple:
    """(right, up) of the picture that shows the part from a corner: the corner that shows most of its edges."""
    size = part.solid.high - part.solid.low
    if part.main and size[part.main.axis] > 1.2 * max(size[a] for a in others(part.main.axis)):
        top, sides = main.up, (main.right, main.toward)  # a shaft lies in the picture as it does in the main view
        lay = [main.toward + main.up + main.right, main.toward + main.up - main.right]
    else:
        top, sides = np.eye(3)[2], np.eye(3)[:2]
        lay = [top + a * sides[0] + b * sides[1] for a, b in ((1, -1), (-1, -1), (1, 1), (-1, 1))]
        lay += [eye - 2 * top for eye in lay]  # from below only when that shows much more
    points = np.array([p for j in views.corners for p in _along(j)]).reshape(-1, 3)
    best = None
    for k, eye in enumerate(lay):
        eye = eye / np.linalg.norm(eye)
        right = np.cross(top, eye)
        right /= np.linalg.norm(right)
        up = np.cross(eye, right)
        shown = int(views.mesh.seen_from(right, up)(points).sum()) if len(points) else 0
        worth = shown * (1.0 if k < 4 else 0.6)
        if best is None or worth > best[0] * 1.02:
            best = worth, right, up
    return best[1:]


# ------------------------------------------------------------------ enlarged details

TIGHT, EASY = 1.6, 4.0  # mm on paper: lines closer than the first run together, sizes as wide as the second read well


def _surfaces(part: Part, view: View, axis: int) -> list:
    """(position on the page, unknown, factor, stretches it is seen on) of every straight edge across ``axis``."""
    k, sign = (0, view.hs) if axis == view.h else (1, view.vs)
    out = []
    seen = defaultdict(list)
    for line in view.lines:
        a, b = line.points[0], line.points[-1]
        if len(line.points) == 2 and not line.hidden and not line.smooth and abs(a[k] - b[k]) < NEAR:
            seen[round(float(a[k]), 3)].append(tuple(sorted((float(a[1 - k]), float(b[1 - k])))))
    radial = part.main is not None and axis != part.main.axis and view.axis != part.main.axis
    for page, spans in sorted(seen.items()):
        at = page * sign
        level = part.level(axis, at)
        if level is not None and level.flat >= 0:
            out.append((page, level.flat, 1.0, spans))
        elif radial:
            middle = part.main.centre[others(part.main.axis).index(axis)]
            step = next((s for s in part.main.steps + part.main.bosses if abs(s.r - abs(at - middle)) < 1e-3), None)
            if step is not None:
                out.append((page, step.var, math.copysign(1.0, at - middle), spans))
    return out


def _close_up(part: Part, view: View, axis: int) -> list:
    sign = view.hs if axis == view.h else view.vs
    held = _surfaces(part, view, axis)
    out = []
    for (p0, v0, f0, _), (p1, v1, f1, _) in zip(held, held[1:]):
        if p1 - p0 < NEAR:
            continue
        value = p1 - p0
        rows = [{v1: f1 * sign, v0: -f0 * sign}] if v0 != v1 else []
        ends = tuple(sorted((p0 * sign, p1 * sign)))
        if rows:
            out.append(Dim('linear', view.name, 2.0 + 1e-3 * value, [Number(number(value), value, rows)], axis, ends,
                           about='close'))
    return out


def _tight_spots(part: Part, view: View, dims: list, scale: float) -> list:
    """Places in a view where edges that carry sizes would run together on paper: (x, y, gap)."""
    out = []
    used = defaultdict(set)
    for d in dims:
        if d.view == view.name and d.kind in ('linear', 'diameter'):
            for at in d.ends:
                used[d.axis].add(round(at * (view.hs if d.axis == view.h else view.vs), 3))
    for axis in (view.h, view.v):
        k = 0 if axis == view.h else 1
        held = [s for s in _surfaces(part, view, axis) if any(abs(s[0] - u) < 2e-3 for u in used[axis])]
        for (p0, _, _, a), (p1, _, _, b) in zip(held, held[1:]):
            if not NEAR < (p1 - p0) * scale < TIGHT:
                continue
            near = min(((max(s[0], t[0]) - min(s[1], t[1]), s, t) for s in a for t in b), key=lambda x: x[0])
            if near[0] * scale > 4:
                continue  # far apart along the other direction, so they do not run together
            lo, hi = max(near[1][0], near[2][0]), min(near[1][1], near[2][1])
            shorter = min(near[1:], key=lambda s: s[1] - s[0])
            mid = (lo + hi) / 2 if hi - lo < 8 / scale else (shorter[0] + shorter[1]) / 2
            if hi - lo >= 8 / scale and shorter[1] - shorter[0] >= 8 / scale:
                mid = hi - 3 / scale
            point = np.zeros(2)
            point[k], point[1 - k] = (p0 + p1) / 2, mid
            out.append((float(point[0]), float(point[1]), p1 - p0))
    return out


def _clip(line: Line, x: float, y: float, r: float) -> list:
    points = line.points - (x, y)
    if np.all(np.linalg.norm(points, axis=1) <= r):
        return [line]
    runs, now = [], []
    for a, b in zip(points, points[1:]):
        d = b - a
        A, B, C = d @ d, 2 * a @ d, a @ a - r * r
        root = B * B - 4 * A * C
        if A < 1e-18 or root <= 0:
            now = []
            continue
        t0, t1 = max(0.0, (-B - math.sqrt(root)) / (2 * A)), min(1.0, (-B + math.sqrt(root)) / (2 * A))
        if t1 <= t0 + 1e-9:
            now = []
            continue
        if not now or t0 > 0:
            now = [a + t0 * d]
            runs.append(now)
        now.append(a + t1 * d)
        if t1 < 1:
            now = []
    return [replace(line, points=np.array(run) + (x, y), centre=None, sweep=()) for run in runs if len(run) > 1]


def refine(part: Part, views: list, dims: list, scale: float, scales) -> tuple:
    """(views, dimensions) with enlarged details of the places that would be too small to read at this scale."""
    details = []
    for view in views:
        spots = _tight_spots(part, view, dims, scale)
        if part.main is not None and view.axis != part.main.axis:  # the same on both sides of the centre line: show one
            k = 1 if view.h == part.main.axis else 0
            middle = part.main.centre[others(part.main.axis).index(view.v if k else view.h)] * (view.vs if k else view.hs)
            spots = [s for s in spots if s[k] > middle]
        while spots:
            x, y, gap = spots.pop(0)
            group = [(x, y, gap)]
            for other in list(spots):
                if any(math.hypot(other[0] - g[0], other[1] - g[1]) < 9 / scale for g in group):
                    group.append(other)
                    spots.remove(other)
            points = np.array([g[:2] for g in group])
            centre = (points.min(axis=0) + points.max(axis=0)) / 2
            reach = float(np.max(np.linalg.norm(points - centre, axis=1))) + 1.6 * max(g[2] for g in group)
            tiny = min(g[2] for g in group)
            larger = next((s for s in sorted(scales) if tiny * s >= EASY), None)
            if larger is None or larger <= scale or 2 * reach * larger > 70:
                larger = max((s for s in scales if 2 * reach * s <= 60), default=scale)
            if larger < 1.9 * scale:
                continue
            reach = max(reach, 9 / larger)
            made = replace(view, shown={}, name=f'detail of {view.name} {len(details)}', section=view.section,
                           lines=[c for line in view.lines if not line.hidden for c in _clip(line, *centre, reach)],
                           detail=(view.name, *map(float, centre), reach), larger=larger / scale, place=(9, 9))
            details.append(made)
    if not details:
        return views, dims
    details = details[:3]
    offered = [d for v in [*views, *details] for d in candidates(part, v)] + _edge_rounds(part, views)
    _prefer(part, [*views, *details], offered)
    for d in offered:
        base = next((v for v in views if v.name == d.view), None)
        if base is None or d.kind not in ('linear', 'diameter') or d.cost < 0.5 or any(
                c.kind == 'ordinate' and c.view == d.view and c.axis == d.axis for c in dims):
            continue
        for detail in details:
            if detail.detail[0] == base.name and any(_only_inside(base, detail, d.axis, at) for at in d.ends):
                d.cost += 20.0
    chosen, _ = settle(part, views, offered)
    used = {d.view for d in chosen}
    return [*views, *[v for v in details if v.name in used]], chosen


def _only_inside(base: View, detail: View, axis: int, at: float) -> bool:
    """Whether everything the view shows at this position is within the enlarged circle, or its mirror image."""
    k, sign = (0, base.hs) if axis == base.h else (1, base.vs)
    _, x, y, r = detail.detail
    found = False
    for line in base.lines:
        a, b = line.points[0], line.points[-1]
        if len(line.points) == 2 and not line.hidden and not line.smooth and abs(a[k] - b[k]) < NEAR and abs(a[k] - sign * at) < 1e-3:
            found = True
            if not any(all(math.hypot(p[0] * mx - x, p[1] * my - y) < r * 1.05 for p in (a, b)) for mx, my in ((1, 1), (1, -1), (-1, 1))):
                return False
    return found
