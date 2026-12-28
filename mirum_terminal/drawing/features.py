"""What has to be said to define a part: its unknown sizes, and what the drawing itself already says about them.

An unknown is one number a machinist would need: the position of a flat face or a hole along X, Y or Z, a radius, an
angle, a thickness. A tie is a relation the picture shows without a number, such as a rounded end that runs into two
parallel sides. ``Unknowns`` holds both as rows of linear algebra, so whether a set of dimensions defines the part,
and whether one of them is not needed, is a question of rank and not of opinion.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from .solid import ANGLE, NEAR, SOFT, Solid, is_sculpted

TURN = 2 * math.pi


class Span:
    """Rows seen so far, kept reduced, to tell whether a new row says anything new."""

    def __init__(self):
        self.rows: dict = {}  # pivot -> row

    def copy(self) -> 'Span':
        other = Span()
        other.rows = dict(self.rows)
        return other

    def reduce(self, row: dict) -> dict:
        row = dict(row)
        while True:
            hit = next((k for k in row if k in self.rows), None)
            if hit is None:
                return row
            factor, held = row[hit], self.rows[hit]
            for k, v in held.items():
                value = row.get(k, 0.0) - factor * v
                if abs(value) < 1e-9:
                    row.pop(k, None)
                else:
                    row[k] = value
            row.pop(hit, None)

    def add(self, row: dict) -> bool:
        """True when ``row`` was not already implied."""
        size = max((abs(v) for v in row.values()), default=0)
        if not size:
            return False
        rest = self.reduce({k: v / size for k, v in row.items()})
        if not rest or max(abs(v) for v in rest.values()) < 1e-7:
            return False
        pivot = max(rest, key=lambda k: abs(rest[k]))
        lead = rest[pivot]
        fresh = {k: v / lead for k, v in rest.items()}
        for p, held in list(self.rows.items()):  # keeps every pivot out of the other rows
            if pivot in held:
                factor = held[pivot]
                merged = {k: held.get(k, 0.0) - factor * fresh.get(k, 0.0) for k in {*held, *fresh}}
                self.rows[p] = {k: v for k, v in merged.items() if abs(v) > 1e-9 and k != pivot}
        self.rows[pivot] = fresh
        return True

    def __len__(self):
        return len(self.rows)


@dataclass
class Unknowns:
    names: list = field(default_factory=list)
    values: list = field(default_factory=list)
    ties: list = field(default_factory=list)

    def new(self, name: str, value: float) -> int:
        self.names.append(name)
        self.values.append(float(value))
        return len(self.names) - 1

    def tie(self, row: dict) -> None:
        self.ties.append(row)


@dataclass
class Level:
    """A position along an axis that flat faces, hole centres or corners share. A hole seen from the front and one seen
    from the side can be at the same height without the drawing showing that they are, so each has its own unknown."""
    axis: int
    at: float
    flat: int = -1  # the unknown of the flat faces and corners here
    seen: dict = field(default_factory=dict)  # axis a hole runs along -> the unknown of such centres here
    up: list = field(default_factory=list)  # faces whose material is below: they look towards +axis
    down: list = field(default_factory=list)
    centres: list = field(default_factory=list)  # of Round
    corner: bool = False


@dataclass
class Step:
    """One stretch of a hole, along its axis."""
    r: float
    low: float
    high: float
    var: int = -1


@dataclass
class Cone:
    axis: int
    centre: tuple
    low: tuple  # (position along the axis, radius) at one end
    high: tuple
    convex: bool
    ends: tuple = ()  # what is at each end: 'plane', 'cylinder' or 'other'
    var: int = -1


@dataclass
class Round:
    """Everything round about one line parallel to an axis: a hole with its steps, or a boss."""
    axis: int
    centre: tuple  # along the two other axes
    steps: list = field(default_factory=list)  # concave, low to high
    bosses: list = field(default_factory=list)  # convex
    cones: list = field(default_factory=list)
    opens: tuple = (False, False)  # whether the hole reaches a flat face at its low and high end
    clear: bool = True  # whether nothing of the part is in line with it, before or behind
    into: float = 0.0  # diameter of the hole it ends in, when it ends in one
    levels: tuple = ()  # Levels of the centre
    group: object = None
    floors: list = field(default_factory=list)  # positions of flat faces that belong to this hole alone


@dataclass
class Group:
    """Equal round features, said once: "4X"."""
    key: tuple
    members: list
    ring: object = None  # Ring they are on
    depths: dict = field(default_factory=dict)  # place in ``Round.floors`` -> unknown depth


@dataclass
class Ring:
    """Equal features evenly spaced around a centre."""
    axis: int
    centre: tuple
    r: float
    count: int
    first: float  # angle of one of them
    var: int = -1
    turn: int = -1  # unknown angle, when no centre line passes through one


@dataclass
class Arc:
    """An outside corner, a slot end or another part-circle, seen along ``axis``."""
    axis: int
    centre: tuple
    r: float
    convex: bool
    var: int
    kind: str  # 'corner' touches two sides that meet, 'end' joins two parallel sides, 'free'
    face: int
    levels: tuple = ()
    span: tuple = (0.0, 0.0)  # along the axis


@dataclass
class Slope:
    """A flat face at an angle, seen along ``axis`` as a line between two corners."""
    axis: int
    ends: list
    levels: list  # for each end the Levels (or None) of its two coordinates
    var: int
    chamfer: float = 0.0  # size of a 45 degree corner cut
    face: int = -1
    angle: float = 0.0


@dataclass
class Blades:
    """Fins, or flats such as a hexagon's, evenly spaced around the main axis."""
    axis: int
    count: int
    thick: float = 0.0
    across: float = 0.0  # between opposite tips or flats, or from the centre when there is no opposite one
    opposite: bool = True
    thick_var: int = -1
    across_var: int = -1
    first: float = 0.0
    turn: int = -1
    fin: bool = True  # material between the two flat sides; a slot has none
    fins: list = field(default_factory=list)  # (angle, radius from, to, axis from, to) of each fin's own stretches


@dataclass
class Part:
    solid: Solid
    unknowns: Unknowns
    levels: list  # per axis
    rounds: list
    groups: list
    rings: list
    arcs: list
    slopes: list
    blades: list
    main: Round | None  # the axis of a turned part
    blends: dict  # radius -> (unknown, count, faces) of edge rounds that show as a corner in no single view
    loose: list  # (face, why) that no dimension here can define
    rims: dict = field(default_factory=dict, repr=False)
    threads: tuple = ()  # that the person asked for
    wanted: frozenset = frozenset()  # sizes with a tolerance (``fits.key_of``)
    centred: bool = False  # whether something is centred on the main axis only because it is drawn so

    def ring_of(self, i: int) -> tuple | None:
        """(inner, outer radius) of a flat face between circles about the main axis."""
        if not self.rims:
            centre = np.array(self.main.centre)
            for j in self.solid.joints:
                ok = j.kind == 'circle' and j.closed and np.linalg.norm(
                    np.array([j.centre[k] for k in others(self.main.axis)]) - centre) < 2 * NEAR
                for f in j.faces:
                    self.rims.setdefault(f, []).append(j.r if ok else math.nan)
        radii = self.rims.get(i, [math.nan])
        return None if any(map(math.isnan, radii)) else (min(radii) if len(radii) > 1 else 0.0, max(radii))

    def level(self, axis: int, at: float) -> Level | None:
        return next((v for v in self.levels[axis] if abs(v.at - at) < 2 * NEAR), None)


def others(axis: int) -> tuple:
    return (axis + 1) % 3, (axis + 2) % 3


def along(n) -> int | None:
    """The axis that a direction is parallel to."""
    k = int(np.argmax(np.abs(n)))
    return k if abs(n[k]) > 1 - ANGLE**2 * 2 else None


def same(a, b, near=2 * NEAR) -> bool:
    return all(abs(x - y) < near for x, y in zip(a, b))


class _Reader:
    def __init__(self, solid: Solid):
        self.s, self.u = solid, Unknowns()
        self.levels = [[], [], []]
        self.loose, self.done = [], set()
        self.beside = defaultdict(list)
        for j in solid.joints:
            for me, other in (j.faces, j.faces[::-1]):
                self.beside[me].append((other, j))

    # -------------------------------------------------------------- positions

    def level(self, axis: int, at: float) -> Level:
        for found in self.levels[axis]:
            if abs(found.at - at) < 2 * NEAR:
                return found
        self.levels[axis].append(Level(axis, float(at)))
        return self.levels[axis][-1]

    def flat(self, axis: int, at: float) -> Level:
        level = self.level(axis, at)
        if level.flat < 0:
            level.flat = self.u.new(f'{"xyz"[axis]}={at:.4f}', at)
        return level

    def centre(self, along_: int, centre) -> tuple:
        """The two Levels of a centre, for something round that runs along an axis."""
        levels = tuple(self.level(k, v) for k, v in zip(others(along_), centre))
        for level in levels:
            if along_ not in level.seen:
                level.seen[along_] = self.u.new(f'centre {"xyz"[level.axis]}={level.at:.4f}', level.at)
        return levels

    # -------------------------------------------------------------- blends

    def is_blend(self, i: int) -> bool:
        """An edge round: it runs smoothly into two faces that would meet without it."""
        f = self.s.faces[i]
        smooth = [o for o, j in self.beside[i] if j.smooth]
        if f.kind == 'cylinder':
            sides = [(o, j) for o, j in self.beside[i] if j.smooth and j.kind == 'line' and abs(np.dot(j.n, f.n)) > 1 - 1e-6]
            if len({o for o, _ in sides}) < 2 or f.sweep > math.pi - 1e-3:
                return False
            if along(f.n) is not None:  # seen as an arc, so it is a corner there
                return False
            return True
        if f.kind == 'torus':
            return len(set(smooth)) >= 2
        if f.kind in ('sphere', 'other'):
            size = float(np.linalg.norm(f.high - f.low))
            around = [self.s.faces[o] for o in smooth]
            radii = [g.r if g.kind == 'cylinder' else g.r2 for g in around if g.kind in ('cylinder', 'torus')]
            total = len({o for o, _ in self.beside[i]})
            if f.kind == 'sphere':
                return len(set(smooth)) >= 2 and any(abs(f.r - r) < NEAR for r in radii)
            return total >= 2 and len(set(smooth)) == total and bool(radii) and size < 6 * max(radii)
        return False

    # -------------------------------------------------------------- the pieces

    def cut_corners(self, slopes: list) -> None:
        """A cut edge that goes on around a rounded corner: the cone there runs smoothly into the cuts at either side,
        which have their size, and lies on the axis of the round, which has its own."""
        cuts = {s.face: s.chamfer for s in slopes if s.chamfer}
        for i, f in enumerate(self.s.faces):
            if i in self.done or f.kind != 'cone' or abs(abs(f.slope) - math.pi / 4) > 1e-6:
                continue
            beside = {round(cuts[o], 3) for o, j in self.beside[i] if j.smooth and o in cuts}
            ends = {o for o, j in self.beside[i] if j.smooth}
            wall = any(g.kind == 'cylinder' and o in self.done and abs(abs(np.dot(g.n, f.n)) - 1) < 1e-6
                       and np.linalg.norm(np.cross(g.p - f.p, f.n)) < NEAR for o, g in ((o, self.s.faces[o]) for o, _ in self.beside[i]))
            if len(ends) == 2 and ends <= set(cuts) and len(beside) == 1 and wall:
                self.done.add(i)

    def run(self) -> Part:
        faces = self.s.faces
        blends: dict = {}
        if is_sculpted([f.kind for f in faces]):  # flat strips of a curved skin are part of the skin
            for j in self.s.joints:
                for i, other in (j.faces, j.faces[::-1]):
                    if faces[i].kind == 'plane' and i not in self.done and j.turn < SOFT:
                        self.done.add(i)
                        self.loose.append((i, 'a curved surface'))
        for i, f in enumerate(faces):
            if self.is_blend(i):
                self.done.add(i)
                r = f.r if f.kind in ('cylinder', 'sphere') else f.r2
                if f.kind in ('cylinder', 'torus'):
                    blends.setdefault(round(r, 3), []).append(i)
        rounds = self.rounds()
        main = self.main(rounds) or self.hexagon(rounds)
        self.floors(rounds, main)
        blades = self.blades(main) if main else []
        for i, f in enumerate(faces):
            if i in self.done or f.kind != 'plane':
                continue
            axis = along(f.n)
            if axis is not None:
                level = self.flat(axis, f.p[axis])
                (level.up if f.n[axis] > 0 else level.down).append(i)
                self.done.add(i)
        arcs = self.arcs()
        groups, rings = self.groups(rounds, main)
        self.cones(rounds, main)
        slopes = self.slopes(arcs)
        self.cut_corners(slopes)
        for a in arcs:
            if a.everywhere:
                blends.setdefault(round(a.r, 3), []).append(a.face)
        for i, f in enumerate(faces):
            if i not in self.done:
                self.loose.append((i, 'a curved surface' if f.kind == 'other' else 'at an angle to the views'))
        found = {}
        for r, ids in sorted(blends.items()):
            var = next((a.var for a in arcs if a.everywhere and abs(a.r - r) < 1e-3), None)
            found[r] = (self.u.new(f'edge round R{r}', r) if var is None else var, len(ids), ids)
        part = Part(self.s, self.u, self.levels, rounds, groups, rings, arcs, slopes, blades, main, found, self.loose)
        for levels in self.levels:
            levels.sort(key=lambda v: v.at)
        self.centred(part)
        return part

    def rounds(self) -> list:
        """Cylinders, cones and tori about one line, gathered."""
        out: list = []
        turns = defaultdict(float)
        self.members = defaultdict(list)

        def about(axis, centre):
            for r in out:
                if r.axis == axis and same(r.centre, centre):
                    return r
            out.append(Round(axis, tuple(map(float, centre))))
            return out[-1]
        for i, f in enumerate(self.s.faces):
            if i in self.done or f.kind not in ('cylinder', 'cone', 'torus'):
                continue
            axis = along(f.n)
            if axis is None:
                continue
            centre = tuple(f.p[k] for k in others(axis))
            if f.kind == 'cylinder':
                key = (axis, round(centre[0], 3), round(centre[1], 3), round(f.r, 3), f.convex)
                turns[key] += f.sweep
        for i, f in enumerate(self.s.faces):
            axis = along(f.n) if f.kind in ('cylinder', 'cone', 'torus') else None
            if i in self.done or axis is None:
                continue
            centre = tuple(f.p[k] for k in others(axis))
            if f.kind == 'cylinder':
                key = (axis, round(centre[0], 3), round(centre[1], 3), round(f.r, 3), f.convex)
                if turns[key] < math.pi + 0.05:
                    continue  # part of a circle: an Arc
                r = about(axis, centre)
                (r.bosses if f.convex else r.steps).append(Step(f.r, f.low[axis], f.high[axis]))
                self.members[id(r)].append(i)
                self.done.add(i)
            elif f.kind == 'cone' and f.sweep > math.pi:
                circles = [j for _, j in self.beside[i] if j.kind == 'circle' and j.closed
                           and same([j.centre[k] for k in others(axis)], centre)]
                ends = {}
                for other, j in self.beside[i]:
                    if j in circles:
                        g = self.s.faces[other]
                        ends[round(j.centre[axis], 4)] = (float(j.centre[axis]), j.r,
                                                          g.kind if g.kind in ('plane', 'cylinder', 'cone') else 'other')
                if len(ends) == 1 and f.sweep > TURN - 1e-3:
                    # the point of a drill, whose depth is said to its full width, or of a cone
                    only = next(iter(ends.values()))
                    tip = f.low[axis] if abs(f.low[axis] - only[0]) > abs(f.high[axis] - only[0]) else f.high[axis]
                    ends[round(float(tip), 4)] = (float(tip), 0.0, 'apex' if f.convex else 'tip')
                if len(ends) != 2:
                    continue
                low, high = (ends[k] for k in sorted(ends))
                r = about(axis, centre)
                r.cones.append(Cone(axis, r.centre, low[:2], high[:2], f.convex, (low[2], high[2])))
                self.members[id(r)].append(i)
                self.done.add(i)
        for r in out:
            for name in ('steps', 'bosses'):
                merged: list = []
                for s in sorted(getattr(r, name), key=lambda s: (s.r, s.low)):
                    if merged and abs(merged[-1].r - s.r) < NEAR:
                        merged[-1].high = max(merged[-1].high, s.high)
                        merged[-1].low = min(merged[-1].low, s.low)
                    else:
                        merged.append(Step(float(s.r), float(s.low), float(s.high)))
                setattr(r, name, sorted(merged, key=lambda s: s.low))
        return [r for r in out if r.steps or r.bosses or r.cones]

    def hexagon(self, rounds) -> Round | None:
        """The axis of a bar with equal flats all around, such as hexagon stock."""
        for axis in (2, 0, 1):
            b, c = others(axis)
            sides = [f for i, f in enumerate(self.s.faces) if f.kind == 'plane' and abs(f.n[axis]) < ANGLE]
            middle = (self.s.low + self.s.high) / 2
            own = [r for r in rounds if r.axis == axis]
            for centre in [r.centre for r in own] or [(float(middle[b]), float(middle[c]))]:
                away = [f.n[b] * (f.p[b] - centre[0]) + f.n[c] * (f.p[c] - centre[1]) for f in sides]
                angles = _distinct([math.atan2(f.n[c], f.n[b]) for f in sides])
                if len(angles) >= 5 and len(angles) == len(sides) and _evenly(angles) and np.ptp(away) < 1e-3 and away[0] > 0:
                    found = next((r for r in own if same(r.centre, centre)), None)
                    if found is None:
                        found = Round(axis, tuple(map(float, centre)))
                        rounds.append(found)
                    return found
        return None

    def floors(self, rounds, main) -> None:
        """The bottom of a blind hole and the shoulder of a counterbore are said as a depth, not as a position."""
        for r in rounds:
            if r is main or not r.steps:
                continue
            for other in {o for i in self.members[id(r)] for o, _ in self.beside[i]}:
                f = self.s.faces[other]
                if f.kind != 'plane' or along(f.n) != r.axis or other in self.done:
                    continue
                inside = max(s.r for s in r.steps) + NEAR
                if all(j.kind == 'circle' and j.closed and same([j.centre[k] for k in others(r.axis)], r.centre)
                       and j.r < inside for _, j in self.beside[other]) and not any(
                           j.r > max(s.r for s in r.steps) - NEAR and self._outer(f, r) for _, j in self.beside[other]):
                    r.floors.append(float(f.p[r.axis]))
                    self.done.add(other)
            r.floors.sort()

    def _outer(self, f, r: Round) -> bool:
        """Whether a ring-shaped face looks out of the part, like the end of a tube."""
        ends = min(s.low for s in r.steps), max(s.high for s in r.steps)
        at = f.p[r.axis]
        return (at > ends[1] - NEAR and f.n[r.axis] > 0) or (at < ends[0] + NEAR and f.n[r.axis] < 0)

    def main(self, rounds) -> Round | None:
        """The axis of a turned part: one round surface about it holds the whole part."""
        best = None
        for r in rounds:
            widest = max([s.r for s in r.bosses] + [c for k in r.cones if k.convex for c in (k.low[1], k.high[1])], default=0)
            b, c = others(r.axis)
            reach = (self.s.low[b] - r.centre[0] + widest, r.centre[0] + widest - self.s.high[b],
                     self.s.low[c] - r.centre[1] + widest, r.centre[1] + widest - self.s.high[c])
            if widest and max(map(abs, reach)) < 0.02 * widest and (best is None or widest > best[0]):
                corner = max(math.hypot(p[b] - r.centre[0], p[c] - r.centre[1])
                             for j in self.s.joints for p in j.ends) if self.s.joints else widest
                if corner < widest * 1.001:
                    best = (widest, r)
        return best[1] if best else None

    # -------------------------------------------------------------- evenly spaced around the axis

    def blades(self, main: Round) -> list:
        """Flat faces that repeat around the main axis: fins, a hexagon, splines with flat sides."""
        b, c = others(main.axis)
        flats = defaultdict(list)  # distance from the axis -> [(angle of the normal, face)]
        for i, f in enumerate(self.s.faces):
            if i in self.done or f.kind != 'plane' or abs(f.n[main.axis]) > ANGLE:
                continue
            away = f.n[b] * (f.p[b] - main.centre[0]) + f.n[c] * (f.p[c] - main.centre[1])
            flats[round(float(away), 2)].append((math.atan2(f.n[c], f.n[b]) % TURN, i))
        even, out = {}, []
        for away, found in flats.items():
            angles = _distinct([a for a, _ in found])
            n = len(angles)
            if n < 3 or not _evenly(angles) or (n == 4 and min(angles[0] % (math.pi / 2), -angles[0] % (math.pi / 2)) < 1e-3):
                continue
            even[away] = (angles, [i for _, i in found])
        if not even:
            return []
        pairs = [d for d in even if 0 < abs(d) and self._two_sided(main, even[d][1])]
        for d in sorted(pairs, key=abs)[:1]:
            angles, ids = even.pop(d)
            seats = _distinct([self._seat(main, i) for i in ids])
            made = Blades(main.axis, len(seats), thick=2 * abs(d), first=seats[0])
            made.thick_var = self.u.new(f'{len(seats)} blades {2 * abs(d):.3f} thick', 2 * abs(d))
            self.done.update(ids)
            made.fin = d > 0
            made.fins = self._stretches(main, ids) if made.fin else []
            tips = max((k for k in even if len(even[k][0]) == len(seats)), default=None)
            if tips is not None and all(any(_apart(a, s) < 1e-3 for s in seats) for a in even[tips][0]):
                self._across(made, tips, even.pop(tips))
            out.append(made)
        for d in sorted(even):
            angles, ids = even[d]
            made = Blades(main.axis, len(angles), first=angles[0])
            self._across(made, d, (angles, ids))
            out.append(made)
        for made in out:
            if not _on_axis(made.first, made.count) and self._other_angles(main):
                made.turn = self.u.new('angle of the blades', made.first)
        return out

    def _across(self, made: Blades, d: float, found) -> None:
        angles, ids = found
        made.opposite = len(angles) % 2 == 0
        made.across = abs(d) * (2 if made.opposite else 1)
        made.across_var = self.u.new(f'across {made.across:.3f}', made.across)
        self.done.update(ids)

    def _seat(self, main: Round, i: int) -> float:
        """The angle at which a blade stands, from one of its sides."""
        f = self.s.faces[i]
        b, c = others(main.axis)
        to = np.array([f.mid[b] - main.centre[0], f.mid[c] - main.centre[1]])
        side = np.array([-f.n[c], f.n[b]])
        if to @ side < 0:
            side = -side
        return math.atan2(side[1], side[0]) % TURN

    def _stretches(self, main: Round, ids) -> list:
        b, c = others(main.axis)
        out = []
        for i in ids:
            f = self.s.faces[i]
            seat = self._seat(main, i)
            way = np.array([math.cos(seat), math.sin(seat)])
            reach = [float((p[[b, c]] - main.centre) @ way) for _, j in self.beside[i] for p in j.ends]
            out.append((seat, min(reach), max(reach), float(f.low[main.axis]), float(f.high[main.axis])))
        return out

    def _two_sided(self, main: Round, ids) -> bool:
        b, c = others(main.axis)
        reach = 0.0
        for i in ids:
            f = self.s.faces[i]
            away = abs(f.n[b] * (f.p[b] - main.centre[0]) + f.n[c] * (f.p[c] - main.centre[1]))
            reach = max(reach, math.hypot(f.mid[b] - main.centre[0], f.mid[c] - main.centre[1]) - away)
        return reach > 2 * away

    def _other_angles(self, main: Round) -> bool:
        """Whether something else on the part points in a direction, so that the angle between them matters."""
        return any(f.kind == 'plane' and i not in self.done and abs(f.n[main.axis]) < ANGLE
                   for i, f in enumerate(self.s.faces)) or sum(
                       r.axis != main.axis or not same(r.centre, main.centre) for r in self._rounds_seen) > 0

    _rounds_seen: tuple = ()

    # -------------------------------------------------------------- part-circles

    def arcs(self) -> list:
        out: list = []
        for i, f in enumerate(self.s.faces):
            axis = along(f.n) if f.kind == 'cylinder' else None
            if i in self.done or axis is None:
                continue
            centre = tuple(float(f.p[k]) for k in others(axis))
            twin = next((a for a in out if a.axis == axis and same(a.centre, centre) and abs(a.r - f.r) < NEAR
                         and a.convex == f.convex), None)
            self.done.add(i)
            if twin:
                twin.span = min(twin.span[0], float(f.low[axis])), max(twin.span[1], float(f.high[axis]))
                continue
            sides = [self.s.faces[o] for o, j in self.beside[i]
                     if j.smooth and j.kind == 'line' and self.s.faces[o].kind in ('plane', 'cylinder')]
            flats = [g for g in sides if g.kind == 'plane']
            parallel = len(flats) == 2 and abs(np.dot(flats[0].n, flats[1].n)) > 1 - 1e-9
            kind = 'end' if parallel else 'corner' if len(sides) >= 2 else 'free'
            made = Arc(axis, centre, float(f.r), f.convex, -1, kind, i,
                       span=(float(f.low[axis]), float(f.high[axis])))
            made.sides = flats
            out.append(made)
        sizes: dict = {}
        for a in out:
            shared = a.kind == 'corner' and len({o.axis for o in out if o.kind == 'corner' and abs(o.r - a.r) < NEAR}) > 1
            key = ('all' if shared else a.axis, round(a.r, 3), a.convex or shared, a.kind)
            a.everywhere = shared
            if key not in sizes:
                sizes[key] = self.u.new(f'{a.kind} R{a.r:.3f}', a.r)
            a.var = sizes[key]
            if a.kind == 'corner':
                continue
            a.levels = self.centre(a.axis, a.centre)
            for v in a.levels:
                v.centres.append(a)
            for g in a.sides:  # the side is a radius away from the centre
                side = along(g.n)
                if side is None:
                    continue
                v = a.levels[others(a.axis).index(side)]
                at = self.flat(side, g.p[side])
                self.u.tie({at.flat: 1.0, v.seen[a.axis]: -1.0, a.var: -math.copysign(1.0, at.at - v.at)})
        return out

    # -------------------------------------------------------------- holes and bosses

    def _ends(self, r: Round) -> None:
        """Where a hole opens, and what it runs into."""
        if not r.steps:
            return
        low, high = r.steps[0].low, r.steps[-1].high
        opens, closed, breaks = [False, False], [False, False], [False, False]
        for c in r.cones:
            if 'tip' in c.ends:
                closed[int(c.ends.index('tip'))] = True
        for i in self.members[id(r)]:
            f = self.s.faces[i]
            for other, j in self.beside[i] if not f.convex else ():
                g = self.s.faces[other]
                at = float(np.mean([p[r.axis] for p in j.ends]))
                end = 1 if at > high - 1e-3 else 0 if at < low + 1e-3 else None
                if g.kind == 'plane' and along(g.n) == r.axis:
                    if end is not None:  # a face that looks out of the hole is around its mouth, one that looks in its floor
                        (opens if (g.n[r.axis] > 0) == bool(end) else closed)[end] = True
                elif other in self.members[id(r)]:
                    continue
                elif g.kind == 'cylinder' and not g.convex:
                    if abs(np.dot(g.n, f.n)) < 0.99 and g.r >= f.r - NEAR:
                        r.into = max(r.into, 2 * g.r)
                else:
                    breaks[int(at > (low + high) / 2)] = True  # perhaps it comes out through a round or sloping wall
        r.opens = tuple(o or (b and not c) for o, b, c in zip(opens, breaks, closed))
        if all(r.opens):
            r.clear = self._clear(r, (low + high) / 2)
        if any(closed):
            r.into = 0.0  # it only passes through the other hole, and ends in the part

    def _clear(self, r: Round, at: float) -> bool:
        a, b = (np.eye(3)[k] for k in others(r.axis))
        reach = 0.6 * min(s.r for s in r.steps)
        middle = a * r.centre[0] + b * r.centre[1] + np.eye(3)[r.axis] * at
        points = np.array([middle, *(middle + reach * d for d in (a, b, -a, -b))])
        return all(self.s.mesh.seen_from(right, up)(points).all() for right, up in ((a, b), (b, a)))

    def groups(self, rounds, main) -> tuple:
        held: dict = {}
        for r in rounds:
            self._ends(r)
            if r is main:
                continue
            r.steps, r.bosses = [s for s in r.steps], [s for s in r.bosses]
            ends = [x for s in r.steps + r.bosses for x in (s.low, s.high)] + [x for c in r.cones for x in (c.low[0], c.high[0])]
            low = min(ends)
            shape = tuple((round(s.r, 3), round(s.low - low, 3), round(s.high - low, 3)) for s in r.steps)
            solid = tuple((round(s.r, 3), round(s.low - low, 3), round(s.high - low, 3)) for s in r.bosses)
            cones = tuple(sorted(tuple(round(x, 3) for x in (c.low[0] - low, c.low[1], c.high[0] - low, c.high[1])) for c in r.cones))
            if r.into:  # its length follows from where it breaks into the other hole
                shape = tuple((round(s.r, 3), 0, 0) for s in r.steps[:1]) if len(r.steps) == 1 else tuple(
                    (round(s.r, 3), 0 if k == 0 else round(s.low - r.steps[-1].high, 3), 0) for k, s in enumerate(r.steps))
            if all(r.opens) and len(r.steps) == 1 and not r.cones and not r.bosses:
                shape = ((round(r.steps[0].r, 3), 0, 0),)  # how long it is follows from the part around it
            held.setdefault((r.axis, shape, solid, cones, r.opens, r.clear, round(r.into, 3)), []).append(r)
        groups, rings = [], []
        for key, members in held.items():
            group = Group(key, members)
            groups.append(group)
            first = members[0]
            for k, at in enumerate(first.floors):
                group.depths[k] = self.u.new(f'{len(members)}x depth to {at:.3f}', at)
            for name in ('steps', 'bosses'):
                for k, s in enumerate(getattr(first, name)):
                    var = self.u.new(f'{len(members)}x {name} radius {s.r:.3f}', s.r)
                    for m in members:
                        getattr(m, name)[k].var = var
            ring = self.ring(group, main, rounds)
            for m in members:
                m.group = group
                if ring:
                    continue
                m.levels = self.centre(m.axis, m.centre)
                for v in m.levels:
                    v.centres.append(m)
            if ring:
                group.ring = ring
                rings.append(ring)
        if main:
            main.levels = self.centre(main.axis, main.centre)
            for v in main.levels:
                v.centres.append(main)
            for s in main.steps + main.bosses:
                s.var = self.u.new(f'main radius {s.r:.3f}', s.r)
        self._rounds_seen = tuple(rounds)
        for ring in rings:
            if not _on_axis(ring.first, ring.count) and (not main or len(rings) > 1 or self._pointed(main)):
                ring.turn = self.u.new('angle of the ring', ring.first)
        return groups, rings

    def _pointed(self, main: Round) -> bool:
        return any(f.kind == 'plane' and abs(f.n[main.axis]) < ANGLE for f in self.s.faces) or any(
            r.axis != main.axis for r in self._rounds_seen)

    def ring(self, group: Group, main, rounds) -> Ring | None:
        """The circle that a group is evenly spaced on, when that is the shorter way to say where it is."""
        n = len(group.members)
        if n < 3:
            return None
        axis = group.members[0].axis
        points = np.array([m.centre for m in group.members])
        middle = points.mean(axis=0)
        away = np.linalg.norm(points - middle, axis=1)
        if np.ptp(away) > 1e-3 or away[0] < NEAR:
            return None
        angles = sorted(math.atan2(p[1] - middle[1], p[0] - middle[0]) % TURN for p in points)
        if not _evenly(angles):
            return None
        turned = main is not None and main.axis == axis and same(main.centre, middle, 1e-3)
        if not turned:
            grid = max(len(_distinct_values(points[:, k])) for k in (0, 1)) <= 2
            centre = next((r for r in rounds if r.axis == axis and same(r.centre, middle, 1e-3)), None)
            if grid or centre is None:
                return None
            middle = np.array(centre.centre)
        else:
            middle = np.array(main.centre)
        made = Ring(axis, tuple(map(float, middle)), float(away.mean()), n, angles[0])
        made.var = self.u.new(f'ring of {n}, radius {made.r:.3f}', made.r)
        return made

    # -------------------------------------------------------------- cones and slopes

    def cones(self, rounds, main) -> None:
        shared: dict = {}
        for r in rounds:
            for c in sorted(r.cones, key=lambda c: c.low):
                if 'tip' in c.ends:
                    if r is not main:
                        r.floors = sorted([*r.floors, c.low[0] if c.ends[1] == 'tip' else c.high[0]])
                        k = r.floors.index(c.low[0] if c.ends[1] == 'tip' else c.high[0])
                        if len(r.group.depths) < len(r.floors):
                            r.group.depths[k] = self.u.new(f'{len(r.group.members)}x depth to full width', r.floors[k])
                    else:
                        self.flat(c.axis, c.low[0] if c.ends[1] == 'tip' else c.high[0]).corner = True
                    continue
                run = c.high[0] - c.low[0]
                rate = (c.high[1] - c.low[1]) / run
                key = (id(r.group) if r.group else id(r), round(c.low[1], 3), round(c.high[1], 3), round(run, 3))
                fresh = key not in shared
                if fresh:
                    shared[key] = (self.u.new(f'cone {math.degrees(math.atan(rate)):.2f} deg', rate), {})
                c.var, radii = shared[key]
                ends = []
                for k, (at, radius) in enumerate((c.low, c.high)):
                    level = self.flat(c.axis, at)
                    step = next((s for s in r.steps + r.bosses if abs(s.r - radius) < NEAR), None)
                    if radius < NEAR:
                        var = -1  # the point of a cone
                    elif step:
                        var = step.var
                    elif k in radii:
                        var = radii[k]
                    else:
                        var = radii[k] = self.u.new(f'cone radius {radius:.3f}', radius)
                    if c.ends[k] != 'plane':
                        level.corner = True
                    ends.append((level, var))
                c.marks = ends
                # radius difference = rate x length
                row = {ends[1][0].flat: -rate, ends[0][0].flat: rate, c.var: -run}
                row.update({v: w for v, w in ((ends[1][1], 1.0), (ends[0][1], -1.0)) if v >= 0})
                self.u.tie(row)

    def slopes(self, arcs) -> list:
        out: list = []
        flats = [(i, f, next((k for k in range(3) if abs(f.n[k]) < ANGLE), None))
                 for i, f in enumerate(self.s.faces) if i not in self.done and f.kind == 'plane']
        corners: dict = {}
        for i, f, axis in flats:
            if axis is None:
                continue
            b, c = others(axis)
            n = np.array([f.n[b], f.n[c]])
            line = float(n @ [f.p[b], f.p[c]])
            angle = math.atan2(n[1], n[0])
            twin = next((s for s in out if s.axis == axis and abs(s.line - line) < NEAR and _apart(s.angle, angle) < 1e-4), None)
            if twin:
                self.done.add(i)
                continue
            var, away = self.u.new(f'angle {math.degrees(angle):.2f}', angle), self.u.new(f'offset {line:.3f}', line)
            made = Slope(axis, [], [], var, face=i, angle=angle)
            made.line, made.offset = line, away
            side = np.array([-n[1], n[0]])
            ends = sorted({float(p[[b, c]] @ side) for _, j in self.beside[i] for p in j.ends})
            if len(ends) < 2:
                continue
            for t in (ends[0], ends[-1]):
                point = n * line + side * t
                touching = [(o, j) for o, j in self.beside[i]
                            if all(abs(p[[b, c]] @ side - t) < 1e-3 for p in j.ends)]
                next_to = [(self.s.faces[o], o, j) for o, j in touching]
                round_ = next((g for g, _, j in next_to if j.smooth and g.kind == 'cylinder'), None)
                if round_ is not None:
                    arc = next((a for a in arcs if a.axis == axis and same(a.centre, [round_.p[b], round_.p[c]])
                                and abs(a.r - round_.r) < NEAR), None)
                    if arc is not None and arc.kind != 'corner':  # runs smoothly into a round end
                        way = math.copysign(1.0, line - n @ arc.centre)
                        self.u.tie({arc.levels[0].seen[axis]: n[0], arc.levels[1].seen[axis]: n[1], var: float(side @ arc.centre),
                                    away: -1.0, arc.var: way})
                        made.ends.append(point)
                        made.levels.append((None, None))
                        continue
                    if arc is not None:  # past the corner round, where the two sides would meet
                        far = next((self.s.faces[o] for o, j in self.beside[arc.face] if j.smooth and o != i
                                    and self.s.faces[o].kind == 'plane'), None)
                        if far is not None:
                            m = np.array([far.n[b], far.n[c]])
                            point = np.linalg.solve(np.array([n, m]), [line, m @ [far.p[b], far.p[c]]])
                            next_to = [(far, -1, None)]
                known = {along(g.n) for g, _, _ in next_to if g.kind == 'plane'} & {b, c}
                key = (axis, round(float(point[0]), 3), round(float(point[1]), 3))
                if key not in corners:
                    corners[key] = tuple(self.flat(k, point[m]) for m, k in enumerate((b, c)))
                    for m, k in enumerate((b, c)):
                        if k not in known:
                            corners[key][m].corner = True
                levels = corners[key]
                self.u.tie({levels[0].flat: n[0], levels[1].flat: n[1], var: float(side @ point), away: -1.0})
                made.ends.append(point)
                made.levels.append(levels)
                made.convex = getattr(made, 'convex', True) and all(
                    self._convex(i, o, j) for g, o, j in next_to if o >= 0 and g.kind == 'plane')
            self.done.add(i)
            legs = np.abs(made.ends[1] - made.ends[0])
            square = all(v[0] is not None for v in made.levels)
            if square and made.convex and abs(legs[0] - legs[1]) < 1e-3 and legs[0] < 0.2 * min(self.s.high - self.s.low)[()] + 3:
                made.chamfer = float(legs[0])
            out.append(made)
        return out

    def _convex(self, i, o, j) -> bool:
        """Whether two flat faces meet at an outside corner."""
        f, g = self.s.faces[i], self.s.faces[o]
        return bool(np.dot(f.n, g.mid - j.ends[0]) < 0)

    # -------------------------------------------------------------- symmetry about the main axis

    def centred(self, part: Part) -> None:
        """On a turned part a feature drawn evenly about the centre line is centred on it; the sheet says so."""
        if part.main is None:
            return
        for axis, centre in zip(others(part.main.axis), part.main.levels):
            middle = centre.seen[part.main.axis]
            for var in [centre.flat, *centre.seen.values()]:
                if var >= 0 and var != middle:
                    self.u.tie({var: 1.0, middle: -1.0})
                    part.centred = True
            for v in part.levels[axis]:
                twin = part.level(axis, 2 * centre.at - v.at)
                if v.at > centre.at + NEAR and twin is not None:
                    for mine, its in [(v.flat, twin.flat), *((v.seen[k], twin.seen.get(k, -1)) for k in v.seen)]:
                        if mine >= 0 and its >= 0:
                            self.u.tie({mine: 1.0, its: 1.0, middle: -2.0})
                            part.centred = True


def _distinct(angles) -> list:
    out: list = []
    for a in sorted(x % TURN for x in angles):
        if not out or a - out[-1] > 1e-3:
            out.append(a)
    if len(out) > 1 and out[0] + TURN - out[-1] < 1e-3:
        out.pop()
    return out


def _distinct_values(values) -> list:
    out: list = []
    for v in sorted(map(float, values)):
        if not out or v - out[-1] > 1e-3:
            out.append(v)
    return out


def _apart(a: float, b: float) -> float:
    return abs((a - b + math.pi) % TURN - math.pi)


def _evenly(angles) -> bool:
    n, gaps = len(angles), np.diff([*angles, angles[0] + TURN])
    return bool(np.max(np.abs(gaps - TURN / n)) < 1e-3)


def _on_axis(first: float, count: int) -> bool:
    """Whether one of ``count`` evenly spaced things stands on a horizontal or vertical centre line."""
    return any(_apart(first + k * TURN / count, q * math.pi / 2) < 1e-3 for k in range(count) for q in range(4))


def read(solid: Solid) -> Part:
    return _Reader(solid).run()
