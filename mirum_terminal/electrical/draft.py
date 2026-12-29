"""Writes Reverie designs from plain numbers: the forms of components are drawn with this.

A ``Piece`` is one solid. Its methods add steps and give their names back; ``add`` and ``cut`` join a step to the body. Everything is in
millimetres and degrees. Pure: no CAD kernel, only text.
"""
from __future__ import annotations

import math

DIGITS = 9  # a bow whose middle misses the axis by a millionth of a millimetre makes a ball that no longer closes
_NORMAL = {'XY': 2, 'YZ': 0, 'XZ': 1}


def num(value: float) -> str:
    text = f'{value:.{DIGITS}f}'.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


def mm(value: float) -> str:
    return f'{num(value)} mm'


def at(point) -> str:
    return f'[{", ".join(map(mm, point))}]'


# ------------------------------------------------------------------ outlines, as lists of ('to', u, v) and ('arc', via u, via v, u, v)

def box(u0: float, v0: float, u1: float, v1: float, r: float = 0) -> list:
    """A rectangle, with round corners of radius ``r``."""
    if r <= 0:
        return [(u0, v0), ('to', u1, v0), ('to', u1, v1), ('to', u0, v1)]
    k = r * (1 - math.sqrt(0.5))
    return [(u0 + r, v0), ('to', u1 - r, v0), ('arc', u1 - k, v0 + k, u1, v0 + r), ('to', u1, v1 - r), ('arc', u1 - k, v1 - k, u1 - r, v1),
            ('to', u0 + r, v1), ('arc', u0 + k, v1 - k, u0, v1 - r), ('to', u0, v0 + r), ('arc', u0 + k, v0 + k, u0 + r, v0)]


def middle(u: float, v: float, w: float, h: float, r: float = 0) -> list:
    return box(u - w / 2, v - h / 2, u + w / 2, v + h / 2, r)


def flats(r: float, half: float) -> list:
    """A circle of radius ``r`` cut flat above and below, ``half`` away from its middle, as a small motor is."""
    u = math.sqrt(r * r - half * half)
    return [(-u, -half), ('to', u, -half), ('arc', r, 0, u, half), ('to', -u, half), ('arc', -r, 0, -u, -half)]


def dome(r: float, low: float, high: float) -> tuple:
    """A point half way up the bow from (r, low) to the top of a dome ``high`` above it, whose middle is on the axis."""
    ball = (r * r + high * high) / (2 * high)
    half = math.atan2(r, ball - high) / 2
    return ball * math.sin(half), low + high - ball + ball * math.cos(half)


def way(*points) -> list:
    """Straight lines through points."""
    return [points[0], *(('to', *p) for p in points[1:])]


def strip(points: list, thick: float, bend: float) -> list:
    """The side view of a strip of metal that is ``thick``, along a way of straight lines with round bends of the inner radius ``bend``, or sharp ones."""
    left, right = [], []
    for k, p in enumerate(points):
        a, b = points[max(k - 1, 0)], points[min(k + 1, len(points) - 1)]
        d0, d1 = _unit(a, p) if k else _unit(p, b), _unit(p, b) if k + 1 < len(points) else _unit(a, p)
        n0, n1 = (-d0[1], d0[0]), (-d1[1], d1[0])
        turn = d0[0] * d1[1] - d0[1] * d1[0]
        if abs(turn) < 1e-9:
            for side, s in ((left, 1), (right, -1)):
                side.append(((p[0] + s * n0[0] * thick / 2, p[1] + s * n0[1] * thick / 2),))
            continue
        half = math.atan2(turn, d0[0] * d1[0] + d0[1] * d1[1]) / 2
        if bend <= 0:
            m = _unit((0, 0), (n0[0] + n1[0], n0[1] + n1[1]))
            far = thick / 2 / math.cos(half)
            left.append(((p[0] + m[0] * far, p[1] + m[1] * far),))
            right.append(((p[0] - m[0] * far, p[1] - m[1] * far),))
            continue
        s, mid = math.copysign(1, turn), bend + thick / 2
        c = (p[0] - d0[0] * mid * math.tan(abs(half)) + s * n0[0] * mid, p[1] - d0[1] * mid * math.tan(abs(half)) + s * n0[1] * mid)
        m = _unit((0, 0), (n0[0] + n1[0], n0[1] + n1[1]))
        for side, which in ((left, 1), (right, -1)):
            r = mid - s * which * thick / 2
            side.append(tuple((c[0] - s * n[0] * r, c[1] - s * n[1] * r) for n in (n0, m, n1)))
    out = [left[0][0]]
    for run in (left[1:], [tuple(reversed(x)) for x in reversed(right)]):
        for spot in run:
            out.append(('to', *spot[0]))
            if len(spot) == 3:
                out.append(('arc', *spot[1], *spot[2]))
    return out


def _unit(a, b) -> tuple:
    long = math.dist(a, b)
    return (b[0] - a[0]) / long, (b[1] - a[1]) / long


def _profile(way: list, closed: bool = True) -> str:
    if way[0] == 'circle':
        return f'[["circle", {mm(way[1])}, {mm(way[2])}, {mm(way[3])}]]'
    now, out = way[0], [f'["start", {mm(way[0][0])}, {mm(way[0][1])}]']
    for k, step in enumerate(way[1:], 1):
        end = step[-2:]
        if step[0] == 'arc':
            # The language counts a via point from the start of its bow, in the digits that are written.
            start = [float(num(x)) for x in now]
            out.append(f'["arc", "via", {mm(step[1] - start[0])}, {mm(step[2] - start[1])}, "u", {mm(end[0])}, "v", {mm(end[1])}]')
        elif math.dist(now, end) > 1e-7 and not (closed and k == len(way) - 1 and math.dist(end, way[0]) < 1e-7):
            out.append(f'["line", "u", {mm(end[0])}, "v", {mm(end[1])}]')
        now = end
    if closed and math.dist(now, way[0]) > 1e-7:
        out.append('["close"]')
    elif closed:  # the way ends where it began, with a bow
        out.append('["close"]')
    return f'[{", ".join(out)}]'


def circle(u: float, v: float, r: float) -> tuple:
    return ('circle', u, v, r)


# ------------------------------------------------------------------ one solid

class Piece:
    def __init__(self, name: str, color: str):
        self.name, self.color, self.lines, self.body = name, color, [], None
        self.count, self.points = 0, {}
        self.rise = 0.0  # mm that it is placed higher than it is drawn, for what is turned around an axis that lies higher
        self.spots = None  # [(turn around Z, [places])] where it stands, when that is not once where it is drawn

    def _name(self, kind: str) -> str:
        self.count += 1
        return f'{kind}_{self.count}'

    def _sketch(self, plane: str, offset: float, outline, closed: bool = True) -> str:
        name = self._name('outline')
        self.lines.append(f'  sketch {name} {{ plane = "{plane}"; offset = {mm(offset)}; profile = {_profile(outline, closed)}; }}')
        return name

    def _step(self, kind: str, name: str, **fields) -> str:
        self.lines.append(f'  {kind} {name} {{ {" ".join(f"{k} = {v};" for k, v in fields.items())} }}')
        return name

    def prism(self, plane: str, low: float, high: float, outline) -> str:
        """``outline`` between two places along the axis that the plane looks at. In XY it is (x, y), in YZ (y, z), in XZ (x, z)."""
        sketch = self._sketch(plane, -high if plane == 'XZ' else low, outline)
        return self._step('extrude', self._name('block'), profile=sketch, distance=mm(high - low))

    def rod(self, axis: str, u: float, v: float, r: float, low: float, high: float) -> str:
        return self.prism({'X': 'YZ', 'Y': 'XZ', 'Z': 'XY'}[axis], low, high, circle(u, v, r))

    def turned(self, axis: str, outline) -> str:
        """``outline`` turned around an axis through the origin. For Z it is (radius, z), for X (x, radius)."""
        sketch = self._sketch({'Z': 'XZ', 'X': 'XY'}[axis], 0, outline)
        return self._step('revolve', self._name('turned'), profile=sketch, axis=f'"{axis}"', angle='360 deg')

    def lofted(self, plane: str, sections: list) -> str:
        """Through outlines with the same number of sides: [(offset, outline), ...]."""
        names = [self._sketch(plane, offset, outline) for offset, outline in sections]
        return self._step('loft', self._name('lofted'), profiles=f'[{", ".join(names)}]', mode='"smooth"' if len(names) > 2 else '"ruled"')

    def tube(self, plane: str, offset: float, path: list, r: float) -> str:
        """A round wire along a flat way that starts along one of the two directions of its plane."""
        first = path[1] if path[1][0] == 'to' else None
        if first is None:
            raise ValueError('a wire starts straight')
        du, dv = first[1] - path[0][0], first[2] - path[0][1]
        u, v = path[0]
        along = 0 if abs(du) > abs(dv) else 1
        # The plane across the start, and where its middle is there.
        across, spot = {('XY', 0): ('YZ', (u, v, offset)), ('XY', 1): ('XZ', (v, u, offset)), ('XZ', 0): ('YZ', (u, -offset, v)),
                        ('XZ', 1): ('XY', (v, u, -offset)), ('YZ', 0): ('XZ', (u, offset, v)), ('YZ', 1): ('XY', (v, offset, u))}[plane, along]
        ring = self._sketch(across, -spot[0] if across == 'XZ' else spot[0], circle(spot[1], spot[2], r))
        line = self._sketch(plane, offset, path, closed=False)
        return self._step('sweep', self._name('wire'), profile=ring, path=line)

    def ring_of(self, target: str, count: int, axis: str = 'Z', step: float | None = None) -> str:
        return self._step('pattern', self._name('around'), target=target, arrangement='"polar"', count=count, axis=f'"{axis}"', step=f'{num(step or math.floor(360e9 / count) / 1e9)} deg')

    def row_of(self, target: str, count: int, direction: str, spacing: float) -> str:
        if count == 1:
            return target
        return self._step('pattern', self._name('row'), target=target, arrangement='"linear"', count=count, direction=f'"{direction}"', spacing=mm(spacing))

    def rounded(self, target: str, edges: str, r: float) -> str:
        return self._step('fillet', self._name('rounded'), target=target, edges=f'{target}.{edges}', radius=mm(r))

    def add(self, *steps: str) -> 'Piece':
        for step in steps:
            self.body = step if self.body is None else self._step('boolean', self._name('with'), operation='"union"', target=self.body, tool=step)
        return self

    def cut(self, *steps: str) -> 'Piece':
        for step in steps:
            self.body = self._step('boolean', self._name('less'), operation='"subtract"', target=self.body, tool=step)
        return self

    def source(self, points: dict | None = None, first: str = '') -> str:
        """The design. Its last step is the body, as the language wants it."""
        said = {**self.points, **(points or {})}
        return '\n'.join(['language mirum "0.5";', *([first] if first else []), f'// color {self.color}', f'part {self.name}',
                          *(f'  export {n} = {at(p)};' for n, p in said.items()), '{', *self.lines, '}', ''])


def bend(points: list, r: float) -> list:
    """An open way of straight lines through ``points``, with round corners of radius ``r``."""
    out = [points[0]]
    for a, p, b in zip(points, points[1:], points[2:]):
        d0, d1 = _unit(a, p), _unit(p, b)
        turn = math.atan2(d0[0] * d1[1] - d0[1] * d1[0], d0[0] * d1[0] + d0[1] * d1[1])
        if abs(turn) < 1e-9:
            continue
        back = r * math.tan(abs(turn) / 2)
        start, end = (p[0] - d0[0] * back, p[1] - d0[1] * back), (p[0] + d1[0] * back, p[1] + d1[1] * back)
        s = math.copysign(1, turn)
        c = (start[0] - s * d0[1] * r, start[1] + s * d0[0] * r)
        m = _unit(c, p)
        out += [('to', *start), ('arc', c[0] + m[0] * r, c[1] + m[1] * r, *end)]
    return [*out, ('to', *points[-1])]
