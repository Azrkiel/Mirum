"""Where the cylinders are and how they drive the shaft, with no list of known layouts.

A layout is four counts and an angle: shafts, spokes round each shaft, rows along it, and how far apart neighbouring spokes stand (all round when nothing is
said). One spoke and four rows is what people call a straight four, two spokes at 90 degrees and four rows a V8, three spokes and five rows fifteen cylinders
in a W, five spokes and one row a star, two shafts with two opposite spokes each an H. ``ring`` puts the cylinders round the shaft and parallel to it, on a wobble
plate. ``opposed`` gives every bore two pistons and no head, with a shaft at each end, as a two-stroke. The names come after the fact, from ``name``.

Which way each throw of the shaft points is worked out, not chosen: the order that fires most evenly and shakes least."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import permutations

import numpy as np


@dataclass(frozen=True)
class Layout:
    spokes: int = 1
    rows: int = 4
    shafts: int = 1
    gap: float | None = None  # degrees between neighbouring spokes; None: all round
    kind: str = 'crank'  # crank, ring or opposed

    def __post_init__(self):
        if self.kind not in ('crank', 'ring', 'opposed') or min(self.spokes, self.rows, self.shafts) < 1:
            raise ValueError(f'No such layout: {self}')

    @property
    def cylinders(self) -> int:
        return self.spokes * self.rows * (1 if self.kind == 'opposed' else self.shafts)

    @property
    def two_stroke(self) -> bool:
        return self.kind == 'opposed'

    @property
    def angle(self) -> float:
        """Degrees between neighbouring spokes."""
        return 360.0 / self.spokes if self.gap is None or self.spokes == 1 else float(self.gap)

    def directions(self) -> np.ndarray:
        """Angle of every spoke from straight up, degrees."""
        k = np.arange(self.spokes)
        if self.spokes == 2 and self.gap is None:  # lies flat
            return np.array([-90.0, 90.0])
        return k * self.angle if self.gap is None else (k - (self.spokes - 1) / 2) * self.angle

    def record(self) -> dict:
        return {'spokes': self.spokes, 'rows': self.rows, 'shafts': self.shafts, 'gap': self.gap, 'kind': self.kind}


def name(q: Layout) -> str:
    """What an engineer would call it."""
    n = q.cylinders
    if q.kind == 'ring':
        return f'ring of {n}, wobble plate'
    if q.kind == 'opposed':
        return f'{n} cylinders with {2 * n} opposed pistons, two-stroke'
    if q.shafts > 1:
        one = name(replace(q, shafts=1))
        return {(2, 1): f'U{n}', (2, 2): f'H{n}' if q.spokes == 2 and abs(q.angle - 180) < 1 else f'double {one}'}.get((q.shafts, q.spokes), f'{q.shafts} x {one}, geared')
    if q.spokes == 1:
        return f'straight {n}'
    if q.gap is None and q.spokes > 2:
        return f'star of {n}' if q.rows == 1 else f'star of {n} in {q.rows} rows'
    if q.spokes == 2:
        return f'flat {n}' if abs(q.angle - 180) < 1 else f'V{n}, {q.angle:.0f} degrees'
    return {3: f'W{n}', 4: f'X{n}'}.get(q.spokes, f'fan of {n}') + f', {q.angle:.0f} degrees apart'


@dataclass(frozen=True)
class Turning:
    """How a layout turns: throw angles, when each cylinder fires, and what still shakes, per unit of m r w2 of one piston."""
    throws: tuple  # degrees, one per row
    fires: tuple  # degrees of the cycle, per cylinder (row by row, spoke by spoke)
    uneven: float  # largest gap between two firings over the even gap, less 1
    primary: float  # once a turn, left after counterweights
    primary_moment: float  # the same as a moment, times the distance between rows
    secondary: float  # twice a turn, times crank radius over rod
    secondary_moment: float
    counter: float  # what the counterweights have to hold of the pistons, per throw


def _shake(throws, dirs, ring):
    """Primary and secondary forces and moments of a row of throws (degrees) with spokes at ``dirs`` (degrees)."""
    t, a = np.radians(np.asarray(throws, float))[:, None], np.radians(np.asarray(dirs, float))[None]
    x = (np.arange(len(throws)) - (len(throws) - 1) / 2)[:, None]
    one = np.ones_like(t * a)
    ahead, behind = 0.5 * np.exp(1j * t) * one, 0.5 * np.exp(-1j * t + 2j * a)
    twice_a, twice_b = 0.5 * np.exp(2j * t - 1j * a), 0.5 * np.exp(-2j * t + 3j * a)
    # what turns with the shaft is cancelled by counterweights, what turns against it is not
    return abs(behind.sum()), abs((behind * x).sum()), abs(twice_a.sum()) + abs(twice_b.sum()), abs((twice_a * x).sum()) + abs((twice_b * x).sum()), abs(ahead.sum(axis=1)).max()


@lru_cache(maxsize=4096)
def turning(q: Layout) -> Turning:
    period = 360.0 if q.two_stroke else 720.0
    dirs = q.directions()
    if q.kind == 'ring':
        n = q.cylinders
        at, uneven = _fire(360.0 * np.arange(n) / n, 720.0) if n % 2 == 0 else (720.0 * np.arange(n) / n, 0.0)  # every other one fires round an odd ring
        return Turning((0.0,), tuple(float(t) for t in at), float(uneven), 0.0, 0.0, 0.0, 0.0, 0.0)  # a wobble plate balances its pistons but for a moment that its own tilt can cancel
    rows, n = q.rows, q.rows * q.spokes
    sets = {tuple(sorted(np.round([k * step % 360 for k in range(rows)], 6))) for step in ({360.0 / rows, 720.0 / rows, 90.0 if rows == 4 else 360.0 / rows} if not q.two_stroke else {360.0 / rows})}
    best = None
    for angles in sorted(sets):
        rest = list(angles)
        first = rest.pop(0)
        seen = set()
        for k, order in enumerate(permutations(rest)):
            if order in seen:
                continue
            seen.add(order)
            if len(seen) > 720:
                break
            throws = (first, *order)
            force, moment, second, second_moment, held = _shake(throws, dirs, q)
            top = (dirs[None] - np.asarray(throws)[:, None]) % 360  # degrees after the start when each piston is at the top
            fires, uneven = _fire(top.ravel(), period)
            twice = 2 if q.shafts > 1 and q.shafts % 2 == 0 and q.kind == 'crank' else 1  # two shafts turning against each other cancel what turns backwards
            cost = 3 * uneven + (force if twice == 1 else 0) / n * 4 + (moment if twice == 1 else 0) / n + second / n * 0.8 + second_moment / n * 0.3
            if best is None or cost < best[0] - 1e-9:
                best = (cost, throws, fires, uneven, 0.0 if twice == 2 else force, 0.0 if twice == 2 else moment, second, second_moment, held)
    _, throws, fires, uneven, force, moment, second, second_moment, held = best
    pistons = q.shafts if q.kind == 'crank' else 1
    return Turning(tuple(float(t) for t in throws), tuple(float(f) for f in fires), float(uneven), float(force) * pistons, float(moment) * pistons, float(second) * pistons, float(second_moment) * pistons, float(held))


def _fire(top, period):
    """When each cylinder fires, so that the gaps are as even as the tops allow: in a four-stroke every top comes round twice and one of them fires."""
    n = len(top)
    if period == 360:
        order = np.sort(top)
        return top, np.diff([*order, order[0] + 360]).max() * n / 360 - 1
    best = None
    by = np.argsort(top, kind='stable')
    for start in (0, 1):
        flags = np.zeros(n, int)
        flags[by] = (np.arange(n) + start) % 2  # neighbours take turns
        for choice in (flags, _pairs(top, by, start)):
            fires = top + 360 * choice
            order = np.sort(fires)
            uneven = np.diff([*order, order[0] + 720]).max() * n / 720 - 1
            if best is None or uneven < best[1] - 1e-9:
                best = (fires, uneven)
    return best


def _pairs(top, by, start):
    """Cylinders at the top together never fire together; the groups follow each other."""
    flags, last, turn = np.zeros(len(top), int), None, start
    for k in by:
        if last is not None and abs(top[k] - last) < 1e-6:
            turn += 1
        flags[k], last = turn % 2, top[k]
    return flags


def reach(q: Layout, barrel, deck, tip, swing):
    """(height, width, how far short the rods are) of the engine's outline across the shaft. ``barrel``: outside width of a cylinder, ``deck``: shaft to the head's
    face, ``tip``: shaft to the top of the head, ``swing``: radius that the crank with its counterweights needs. Arrays. The least room between spokes is where
    neighbouring barrels would touch."""
    dirs = np.radians(q.directions())
    corners = [(np.sin(a) * tip + s * np.cos(a) * barrel / 2, np.cos(a) * tip - s * np.sin(a) * barrel / 2) for a in dirs for s in (-1, 1)]
    xs = np.array([c[0] for c in corners] + [swing, -swing])
    zs = np.array([c[1] for c in corners] + [swing, -swing])
    return zs.max(axis=0) - zs.min(axis=0), xs.max(axis=0) - xs.min(axis=0), -zs.min(axis=0)


def fits(q: Layout, barrel, foot):
    """How far (m) the foot of the barrels is from touching its neighbours; ``foot``: distance from the shaft to the lower end of a cylinder."""
    if q.spokes == 1:
        return np.full(np.shape(barrel), 1.0)
    gap = min(q.angle, 360.0 - (q.spokes - 1) * q.angle if q.gap is not None else q.angle)
    if gap >= 179.9:
        return np.full(np.shape(barrel), 1.0)
    return foot - barrel / 2 / np.tan(np.radians(gap) / 2)
