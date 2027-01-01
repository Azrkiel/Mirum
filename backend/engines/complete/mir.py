"""Writes Reverie 0.10 parts and assemblies: a part is a list of steps, and every length is a number that a size gave.

A ``Part`` is drawn in its own frame. ``cyl``, ``box``, ``prism``, ``revolve``, ``coil`` and ``pipe`` give solids, ``cut``, ``join`` and ``keep`` combine them, and the last
solid is the part. Frames are 4 x 4 matrices (``at``, ``turn``, ``frame``); Reverie takes them apart into turns about X, Y and Z and a way. mm and degrees."""
from __future__ import annotations

import math
import re

import numpy as np

EYE = np.eye(4)


def num(x) -> str:
    """A decimal that Reverie reads as exactly that number."""
    text = f'{float(x):.7f}'.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


def mm(x) -> str:
    return num(x) + ' mm'


def deg(x) -> str:
    text = f'{float(x):.10f}'.rstrip('0').rstrip('.')
    return ('0' if text in ('-0', '') else text) + ' deg'


def at(x=0.0, y=0.0, z=0.0) -> np.ndarray:
    m = np.eye(4)
    m[:3, 3] = x, y, z
    return m


def turn(axis: str, angle: float) -> np.ndarray:
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    if abs(angle / 90 - round(angle / 90)) < 1e-12:
        c, s = float(round(c)), float(round(s))
    m = np.eye(4)
    i, j = {'X': (1, 2), 'Y': (2, 0), 'Z': (0, 1)}[axis]
    m[i, i] = m[j, j] = c
    m[i, j], m[j, i] = -s, s
    return m


def frame(origin, way, side=None) -> np.ndarray:
    """A frame at ``origin`` with its Z along ``way`` and its X as near to ``side`` as can be."""
    z = np.asarray(way, float) / np.linalg.norm(way)
    if side is None:
        side = (1, 0, 0) if abs(z[0]) < 0.9 else (0, 1, 0)
    x = np.asarray(side, float) - z * (np.asarray(side, float) @ z)
    x /= np.linalg.norm(x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, np.cross(z, x), z, origin
    return m


def turns(m: np.ndarray) -> list:
    """Turns about X, Y and Z, in that order, that make the rotation of ``m``."""
    r = m[:3, :3]
    b = math.asin(max(-1.0, min(1.0, -r[2, 0])))
    if abs(r[2, 0]) < 1 - 1e-12:
        a, c = math.atan2(r[2, 1], r[2, 2]), math.atan2(r[1, 0], r[0, 0])
    else:
        a, c = math.atan2(-r[1, 2], r[1, 1]), 0.0
    out = []
    for axis, angle in zip('XYZ', map(math.degrees, (a, b, c))):
        if abs(angle / 90 - round(angle / 90)) < 1e-10:
            angle = 90.0 * round(angle / 90)
        if abs(angle) > 1e-10:
            out.append((axis, angle))
    return out


def _turn_text(m) -> str:
    return '[' + ', '.join(f'["{a}", {deg(v)}]' for a, v in turns(m)) + ']'


def _way_text(m) -> str:
    return '[' + ', '.join(mm(v) for v in m[:3, 3]) + ']'


class Solid(str):
    """The name of a step that gives a solid."""


def rounded(points, radius) -> list:
    """An outline of corners with every corner rounded: entries for ``Part.outline``. ``radius``: one for all, or one a corner."""
    n = len(points)
    radii = radius if np.ndim(radius) else [radius] * n
    p = [np.asarray(q, float) for q in points]
    out = []
    for k in range(n):
        a, b, c, r = p[k - 1], p[k], p[(k + 1) % n], radii[k]
        u, w = (a - b) / np.linalg.norm(a - b), (c - b) / np.linalg.norm(c - b)
        half = math.acos(max(-1, min(1, float(u @ w)))) / 2
        if r <= 0 or half > math.pi / 2 - 1e-4:
            out.append(tuple(b))
            continue
        back = r / math.tan(half)
        back = min(back, 0.499 * np.linalg.norm(a - b), 0.499 * np.linalg.norm(c - b))
        r = back * math.tan(half)
        middle = b + (u + w) / np.linalg.norm(u + w) * r / math.sin(half)
        start, end = b + u * back, b + w * back
        via = middle + (b - middle) / np.linalg.norm(b - middle) * r
        out += [tuple(start), ('arc', *via, *end)]
    return out


def ring_points(radius, n, start=0.0, middle=(0.0, 0.0)) -> list:
    return [(middle[0] + radius * math.cos(math.radians(start + 360 * k / n)), middle[1] + radius * math.sin(math.radians(start + 360 * k / n))) for k in range(n)]


def hull(circles, step=6.0) -> list:
    """The outline round circles (u, v, r) as lines and arcs, counter-clockwise: entries for ``Part.outline``."""
    circles = [tuple(map(float, c)) for c in circles]
    ways = np.radians(np.arange(0, 360, 0.25))
    who = [max(range(len(circles)), key=lambda k: circles[k][0] * math.cos(w) + circles[k][1] * math.sin(w) + circles[k][2]) for w in ways]
    runs = []
    for w, k in zip(ways, who):
        if runs and runs[-1][0] == k:
            runs[-1][2] = w
        else:
            runs.append([k, w, w])
    if len(runs) > 1 and runs[0][0] == runs[-1][0]:
        last = runs.pop()
        runs[0][1] = last[1] - 2 * math.pi
    if len(runs) == 1:
        return [('circle', *circles[runs[0][0]])]

    def border(a, b, near):
        """The way at which circle ``a`` hands over to ``b``: where both reach equally far."""
        (ax, ay, ar), (bx, by, br) = circles[a], circles[b]
        d = math.hypot(bx - ax, by - ay)
        base, off = math.atan2(by - ay, bx - ax), math.acos(max(-1, min(1, (ar - br) / d)))
        return min((base + s * off + 2 * math.pi * k for s in (1, -1) for k in (-1, 0, 1)), key=lambda q: abs(q - near))
    out = []
    n = len(runs)
    lims = [border(runs[k][0], runs[(k + 1) % n][0], runs[k][2] + (0 if k < n - 1 else 0)) for k in range(n)]
    for k in range(n):
        i = runs[k][0]
        x, y, r = circles[i]
        start, end = lims[k - 1] - (2 * math.pi if k == 0 else 0), lims[k]
        while start > end:
            start -= 2 * math.pi
        while end - start > 2 * math.pi:
            start += 2 * math.pi
        if r <= 1e-9:
            out.append((x, y))
            continue
        mid = (start + end) / 2
        out += [(x + r * math.cos(start), y + r * math.sin(start)), ('arc', x + r * math.cos(mid), y + r * math.sin(mid), x + r * math.cos(end), y + r * math.sin(end))]
    return out


def fitted(points, bend, radius) -> tuple:
    """(points, bend) of a pipe that can be made: as asked where that goes, else with the largest bend that has room between the points, and without a point that leaves none. So the same way fits
    engines of other sizes; what it then meets is for the collision check to say."""
    q = [np.asarray(p, float) for p in points]
    while len(q) > 2:
        ways = [(b - a) / np.linalg.norm(b - a) for a, b in zip(q, q[1:])]
        t = [0.0, *(math.tan(math.acos(max(-1.0, min(1.0, float(a @ b)))) / 2) for a, b in zip(ways, ways[1:])), 0.0]
        room = [np.linalg.norm(b - a) / max(t[k] + t[k + 1], 1e-9) for k, (a, b) in enumerate(zip(q, q[1:]))]
        k = int(np.argmin(room))
        if room[k] >= bend - 1e-9:
            return points if len(q) == len(points) else q, bend
        if room[k] > radius * 1.06 + 2.5:
            return points if len(q) == len(points) else q, room[k] * 0.999
        inner = [i for i in (k, k + 1) if 0 < i < len(q) - 1]
        q.pop(min(inner, key=lambda i: t[i]))
    return q, bend


class Part:
    """One kind of part. ``material`` is a key of ``stock.MATERIALS``; ``made`` is 'loads', 'standard' or 'stand-in'; ``why`` says what sized it or what is left out."""

    def __init__(self, name: str, material: str, made: str, why: str, *, title: str | None = None):
        if made not in ('loads', 'standard', 'stand-in', 'room'):
            raise ValueError(made)
        self.name, self.material, self.made, self.why, self.title = name, material, made, why, title or name.replace('_', ' ')
        self.steps: list = []
        self.count: dict = {}
        self.last: Solid | None = None
        self.meta: dict = {}

    def _step(self, kind: str, fields: str, solid=True):
        self.count[kind] = self.count.get(kind, 0) + 1
        name = f'{kind[:2]}{self.count[kind]}'
        self.steps.append(f'  {kind} {name} {{ {fields} }}')
        if solid:
            self.last = Solid(name)
            return self.last
        return name

    # ---------------------------------------------------------------- outlines
    def outline(self, points, plane='XY', offset=0.0, close=True) -> str:
        """A sketch from points and arcs ('arc', via u, via v, u, v), curves ('curve', [(u, v), ...]), one ('circle', u, v, r) or one ('loop', [(u, v), ...])."""
        head = f'plane = "{plane}"; offset = {mm(offset)}; profile = '
        first = points[0]
        if first[0] == 'circle':
            return self._step('sketch', head + f'[["circle", {mm(first[1])}, {mm(first[2])}, {mm(first[3])}]];', False)
        if first[0] == 'loop':
            return self._step('sketch', head + '[["loop", ' + ', '.join(f'[{mm(u)}, {mm(v)}]' for u, v in first[1]) + ']];', False)
        q = [f'["start", {mm(first[0])}, {mm(first[1])}]']
        now = start = (round(float(first[0]), 7), round(float(first[1]), 7))
        for k, p in enumerate(points[1:]):
            if p[0] == 'arc':
                end = round(float(p[3]), 7), round(float(p[4]), 7)
                q.append(f'["arc", "via", {mm(round(float(p[1]), 7) - now[0])}, {mm(round(float(p[2]), 7) - now[1])}, "u", {mm(end[0])}, "v", {mm(end[1])}]')
            elif p[0] == 'curve':
                end = round(float(p[1][-1][0]), 7), round(float(p[1][-1][1]), 7)
                q.append('["curve", ' + ', '.join(f'[{mm(u)}, {mm(v)}]' for u, v in p[1]) + ']')
            else:
                end = round(float(p[0]), 7), round(float(p[1]), 7)
                if math.hypot(end[0] - now[0], end[1] - now[1]) < 1e-6 or (close and k == len(points) - 2 and math.hypot(end[0] - start[0], end[1] - start[1]) < 1e-6):
                    continue
                q.append(f'["line", "u", {mm(end[0])}, "v", {mm(end[1])}]')
            now = end
        if close:
            q.append('["close"]')
        return self._step('sketch', head + '[' + ', '.join(q) + '];', False)

    # ---------------------------------------------------------------- solids
    def extrude(self, sketch, high) -> Solid:
        return self._step('extrude', f'profile = {sketch}; distance = {mm(high)};')

    def move(self, solid, m) -> Solid:
        if np.allclose(m, EYE, atol=1e-12):
            return Solid(solid)
        return self._step('move', f'target = {solid}; turn = {_turn_text(m)}; by = {_way_text(m)};')

    def prism(self, points, low, high, m=None) -> Solid:
        """An outline in the XY plane of ``m``, from ``low`` to ``high`` along its Z."""
        low, high = min(low, high), max(low, high)
        m = EYE if m is None else m
        if np.allclose(m[:3, :3], np.eye(3), atol=1e-12) and np.allclose(m[:2, 3], 0, atol=1e-12):
            return self.extrude(self.outline(points, 'XY', low + m[2, 3]), high - low)
        return self.move(self.extrude(self.outline(points, 'XY', low), high - low), m)

    def cyl(self, r, low, high, m=None) -> Solid:
        """A cylinder about the Z of ``m``."""
        low, high = min(low, high), max(low, high)
        m = EYE if m is None else m
        z, o = m[:3, 2], m[:3, 3]
        for k, plane in ((2, 'XY'), (0, 'YZ'), (1, 'XZ')):
            if abs(abs(z[k]) - 1) < 1e-12:
                a, b = sorted((o[k] + z[k] * low, o[k] + z[k] * high))
                u, v = {'XY': (0, 1), 'YZ': (1, 2), 'XZ': (0, 2)}[plane]
                return self.extrude(self.outline([('circle', o[u], o[v], r)], plane, -b if plane == 'XZ' else a), b - a)
        return self.move(self.extrude(self.outline([('circle', 0, 0, r)], 'XY', low), high - low), m)

    def tube(self, outer, inner, low, high, m=None) -> Solid:
        return self.revolve([(inner, low), (outer, low), (outer, high), (inner, high)], m)

    def box(self, x, y, z, m=None) -> Solid:
        """A box over the ranges ``x``, ``y`` and ``z``."""
        return self.prism([(x[0], y[0]), (x[1], y[0]), (x[1], y[1]), (x[0], y[1])], z[0], z[1], m)

    def revolve(self, points, m=None, angle=360.0) -> Solid:
        """An outline (radius, z) turned about the Z of ``m``."""
        s = self._step('revolve', f'profile = {self.outline(points, "XZ")}; axis = "Z"; angle = {deg(angle)};')
        return s if m is None else self.move(s, m)

    def ball(self, r, m=None) -> Solid:
        return self.revolve([(0, -r), ('arc', r, 0, 0, r)], m)

    def cone(self, r0, r1, low, high, m=None) -> Solid:
        points = [(0, low)] + ([(r0, low)] if r0 > 1e-9 else []) + ([(r1, high)] if r1 > 1e-9 else []) + [(0, high)]
        return self.revolve(points, m)

    def coil(self, points, pitch, rounds, hand='right') -> Solid:
        return self._step('coil', f'profile = {self.outline(points, "XZ")}; axis = "Z"; pitch = {mm(pitch)}; turns = {num(rounds)}; hand = "{hand}";')

    def pipe(self, points, bend, radius, hole=0.0) -> Solid:
        points, bend = fitted(points, bend, radius)
        text = ', '.join('[' + ', '.join(mm(v) for v in p) + ']' for p in points)
        return self._step('pipe', f'points = [{text}]; bend = {mm(bend)}; radius = {mm(radius)}; hole = {mm(hole)};')

    def loft(self, sections, mode='ruled', plane='XY', m=None) -> Solid:
        """``sections``: (offset, outline) in rising order."""
        names = [self.outline(p, plane, z) for z, p in sections]
        s = self._step('loft', f'profiles = [{", ".join(names)}]; mode = "{mode}";')
        return s if m is None else self.move(s, m)

    # ---------------------------------------------------------------- sets and combinations
    def group(self, *solids) -> Solid:
        solids = _flat(solids)
        if len(solids) > 250:  # a list holds 256 elements
            solids = [self.group(*solids[k:k + 250]) for k in range(0, len(solids), 250)]
        return Solid(solids[0]) if len(solids) == 1 else self._step('group', f'solids = [{", ".join(solids)}];')

    def round(self, solid, n, step=None) -> Solid:
        """``n`` copies round Z."""
        if n == 1:
            return solid
        return self._step('pattern', f'target = {solid}; arrangement = "polar"; count = {n}; axis = "Z"; step = {"360 deg / " + str(n) if step is None else deg(step)};')

    def row(self, solid, n, spacing, way='Z') -> Solid:
        if n == 1:
            return solid
        return self._step('pattern', f'target = {solid}; arrangement = "linear"; count = {n}; direction = "{way}"; spacing = {mm(spacing)};')

    def _both(self, how, a, b) -> Solid:
        return self._step('boolean', f'operation = "{how}"; target = {a}; tool = {self.group(*b)};')

    def cut(self, body, *tools) -> Solid:
        return self._both('subtract', body, tools) if _flat(tools) else body

    def join(self, body, *more) -> Solid:
        return self._both('union', body, more) if _flat(more) else body

    def keep(self, body, tool) -> Solid:
        return self._both('intersect', body, [tool])

    def soften(self, solid, edges, size, how='chamfer') -> Solid:
        size = f'distance = {mm(size)}' if how == 'chamfer' else f'radius = {mm(size)}'
        return self._step(how, f'target = {solid}; edges = [{", ".join(edges)}]; {size};')

    def text(self) -> str:
        return f'language mirum "0.10";\n// {self.title}. {self.why}\npart {self.name} {{\n' + '\n'.join(self.steps) + '\n}\n'


def _flat(things) -> list:
    out = []
    for t in things:
        if isinstance(t, (list, tuple)):
            out += _flat(t)
        elif t is not None:
            out.append(t)
    return out


NAME = re.compile(r'^[a-z][a-z0-9_]{0,63}$')


class Group:
    """Things put in their places: parts and other groups, each with a name, a frame and the step of the assembly order at which it goes in."""

    def __init__(self, name: str, title: str | None = None):
        self.name, self.title, self.items = name, title or name.replace('_', ' '), []
        self.joints: list = []
        self.checks: list = []

    def put(self, thing, m=None, name: str | None = None):
        base = name or thing.name
        self._used = getattr(self, '_used', {})
        k = self._used[base] = self._used.get(base, 0) + 1
        label = base if k == 1 and name else f'{base}_{k}'
        if not NAME.match(label):
            raise ValueError(label)
        self.items.append((label, thing, EYE if m is None else m))
        return label

    def text(self) -> str:
        kinds = list(dict.fromkeys(t.name for _, t, _ in self.items))
        whole = {t.name for _, t, _ in self.items if isinstance(t, Group)}
        out = ['language mirum "0.10";', f'// {self.title}', f'assembly {self.name} {{']
        out += [f'  use {"assembly" if k in whole else "part"} {k} = {k};' for k in kinds]
        for label, t, m in self.items:
            fields = [f'turn = {_turn_text(m)};'] if turns(m) else []
            if np.abs(m[:3, 3]).max() > 1e-9:
                fields.append(f'move = {_way_text(m)};')
            out.append(f'  place {label} = {t.name}' + (f' {{ {" ".join(fields)} }}' if fields else ';').replace(' ;', ';'))
        out += [f'  joint {n} = {k} {{ {f} }}' for n, k, f in self.joints]
        out += [f'  check {c};' for c in self.checks]
        return '\n'.join(out) + '\n}\n'

    def leaves(self, m=EYE, path=()):
        for label, t, mine in self.items:
            here = m @ mine
            if isinstance(t, Group):
                yield from t.leaves(here, (*path, label))
            else:
                yield (*path, label), t, here

    def parts(self) -> dict:
        return {t.name: t for _, t, _ in self.leaves()}

    def groups(self) -> dict:
        out = {}
        for _, t, _ in self.items:
            if isinstance(t, Group):
                out.update(t.groups())
                out[t.name] = t
        return out
