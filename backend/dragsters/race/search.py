"""The search: from random bodies to the fastest car the rules allow.

No car is given to it, not as a start and not as a limit. A body is six free sections between a rounded nose and a flat tail;
where they lie, how wide, high and full they are, where the axles go, which wheels are inside the body and every wheel size are
all open. The rules and what can be made are limits; the time over the track is the only aim. Each layout of the wheels
(inside or outside, front and rear) is begun from several lots of random cars, each with a covariance matrix adaptation
evolution strategy of its own (Hansen's CMA-ES), and they climb the ladder that all of Mirum's searches use (``evolution.ladder``).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.stats import norm

from engines.evolve import Evolution
from evolution.ladder import Ladder, Rules
from evolution.log import Log, Scored
from smooth.law import LawError, Station

from .car import CarSpec, Hardware, Wheel
from .rules import SEASONS
from .run import race
from .score import as_runner, drag, standing

SECTIONS = 6
SPARE = {'mass': 0.3, 'length': 0.4, 'pocket_wall': 0.15, 'front_body_width': 0.3, 'rear_body_width': 0.3, 'front_hole_height': 0.3, 'rear_hole_height': 0.3,
         'eye_above_track': 0.4, 'pocket_height': 0.2, 'pocket_diameter': 0.15, 'front_wheel_diameter': 0.1, 'rear_wheel_diameter': 0.1, 'front_wheel_width': 0.05,
         'rear_wheel_width': 0.1, 'pocket_depth': 0.4, 'front_axle_from_nose': 0.3, 'rear_axle_from_tail': 0.3, 'total_width': 0.3, 'height': 0.3}  # room for the making
LIGHTEST = 0.12  # g/cm3, light balsa as sold
THINNEST = 2.0  # mm of wood over a wheel
WAVY = 40.0  # past this the air lets go of any body, and there is no point in asking how much
MOST_GONE = 0.06  # share of the skin where the air may have let go. Past that the quick estimate knows nothing, and a search finds that out before anyone else
LEAST_REAR, LEAST_FRONT = 0.04, 0.16  # N that each axle keeps on the track, always. In the 3D solutions the front axle has up to 0.12 N less than the estimate says
CALM = 6.0  # a random car is smoothed down to this first, near a plain drop's 2
DRAWN = 60  # random cars to begin with; the least impossible one goes on
NEAR = 2.5  # sections: how far a size of a random car carries over to its neighbours
LEAST_STANDING = 0.05  # share of the weight on the front wheels at the start, with the heavy cartridge at the very back


@dataclass(frozen=True)
class Layout:
    season: str = '2025'
    front_inside: bool = True
    rear_inside: bool = True

    @property
    def name(self) -> str:
        return f'front {"in" if self.front_inside else "out"}, rear {"in" if self.rear_inside else "out"}'


def _bounds(layout: Layout) -> list[tuple]:
    """(name, low, high) of every open number."""
    limits = {r.key: r for r in SEASONS[layout.season].limits}

    def between(key):
        spare = SPARE.get(key, 0)
        return limits[key].low + spare, limits[key].high - spare
    out = [('length', *between('length')), ('nose_z', 4, 45), ('front_axle', 17.8, 97), ('rear_axle_back', 17.8, 97), ('front_d', *between('front_wheel_diameter')),
           ('front_w', *between('front_wheel_width')), ('rear_d', *between('rear_wheel_diameter')), ('rear_w', *between('rear_wheel_width')), ('front_track', 8, 34),
           ('pocket_low', *between('pocket_height')), ('pocket_deep', *between('pocket_depth')), ('eye_front', 5, 120), ('eye_rear_back', 5, 120)]
    for k in range(SECTIONS):
        out += [(f'gap{k}', 0.3, 1.7), (f'width{k}', 8, 60), (f'bottom{k}', 1.5, 30), (f'height{k}', 8, 65), (f'wide{k}', 0.15, 0.85), (f'over{k}', 1.7, 5), (f'under{k}', 1.7, 6)]
    out += [('gap6', 0.3, 1.7), ('tail_width', 29, 60), ('tail_bottom', 2, 22), ('tail_height', 29, 65), ('tail_wide', 0.2, 0.8), ('tail_over', 1.8, 4), ('tail_under', 1.8, 4)]
    return out


def decode(u: np.ndarray, layout: Layout) -> CarSpec:
    """The car that a point of the unit cube stands for."""
    bounds = _bounds(layout)
    v = {name: lo + (hi - lo) * float(np.clip(t, 0, 1)) for t, (name, lo, hi) in zip(u, bounds)}
    length = v['length']
    gaps = np.array([v[f'gap{k}'] for k in range(SECTIONS + 1)])
    places = np.cumsum(gaps)[:-1] / gaps.sum() * length
    stations = [Station(0.0, 0.0, v['nose_z'], v['nose_z'], v['nose_z'])]
    for k, x in enumerate(places):
        low, high = v[f'bottom{k}'], v[f'height{k}']
        stations.append(Station(float(x), v[f'width{k}'], low + high, low, low + high * v[f'wide{k}'], v[f'over{k}'], v[f'under{k}']))
    low, high = v['tail_bottom'], v['tail_height']
    stations.append(Station(length, v['tail_width'], low + high, low, low + high * v['tail_wide'], v['tail_over'], v['tail_under']))
    return CarSpec(season=layout.season, stations=tuple(stations), front_axle_x=v['front_axle'], rear_axle_x=length - v['rear_axle_back'],
                   front=Wheel(v['front_d'], v['front_w'], rim=min(1.5, 0.8 + 1.2 / v['front_w'] * .8), disc=0.7), rear=Wheel(v['rear_d'], v['rear_w'], rim=0.8, disc=0.7),
                   front_inside=layout.front_inside, rear_inside=layout.rear_inside, front_track=v['front_track'], pocket_low=v['pocket_low'], pocket_depth=v['pocket_deep'],
                   eyes=(v['eye_front'], length - v['eye_rear_back']), density=LIGHTEST, hardware=Hardware())


def misses(car: CarSpec) -> dict:
    """By how many millimetres the car misses everything a legal and buildable car needs; below 0 there is room left."""
    short = {}
    sizes = car.sizes(weigh=False)
    for rule in SEASONS[car.season].limits:
        if rule.key == 'mass':  # met by the choice of wood, see ``finish``
            continue
        spare, value = SPARE.get(rule.key, 0.0), sizes[rule.key]
        short[rule.key] = max(-np.inf if rule.low is None else rule.low + spare - value, -np.inf if rule.high is None else value - rule.high + spare)
    for key, value in car.skins().items():
        short[key] = {'well': THINNEST, 'pocket': 3.0, 'web': 8.0}[key.rsplit('_', 1)[-1]] - value
    b = car.body
    x = np.linspace(0, car.length, 121)
    q = b.at(x)
    short['clearance'] = 2.0 - float(q['bottom'][3:].min())
    short['thin'] = 7 - float((q['top'] - q['bottom'])[8:].min())
    short['tall'] = float(q['top'].max()) - 74.7
    for w in car.wheels()[:2]:  # a wheel outside must not cut into the body; one inside must fit under it
        if not w['inside']:
            reach = w['wheel'].diameter / 2 + 1
            near = float(b.at(np.clip(np.linspace(w['x'] - reach, w['x'] + reach, 9), 0, car.length))['width'].max()) / 2
            short[f'{w["axle"]}_clash'] = near + car.gap - (w['y'] - w['wheel'].width / 2) - 0.05
        else:
            short[f'{w["axle"]}_fit'] = 2 - (w['y'] - w['wheel'].width / 2 - car.gap)
    short['wheels_touch'] = (car.front.diameter + car.rear.diameter) / 2 + 4 - (car.rear_axle_x - car.front_axle_x)
    return short


def broken(car: CarSpec) -> tuple[float, dict]:
    """(how far from allowed and buildable, the reasons). 0 is a car that may race and can be made."""
    reasons = {key: short for key, short in misses(car).items() if short > 1e-6}
    return float(sum(reasons.values())), reasons


def waviness(car: CarSpec) -> float:
    """How much the outlines bend back and forth, whatever the car's size: about 2 for a plain drop, hundreds for a random row of sections."""
    x = np.linspace(0, 1, 181)
    q = car.body.at(x * car.length)
    bends = [np.diff(q[n] / car.length * (0.5 if n == 'width' else 1), 2)[14:-1] for n in ('width', 'top', 'bottom')]
    return float(sum((b**2).sum() for b in bends) / (x[1] - x[0]) ** 3)


def finish(car: CarSpec) -> CarSpec:
    """The same car in the lightest wood that brings it to the least mass allowed, or in the lightest wood sold if it is heavier than that."""
    least = next(r.low for r in SEASONS[car.season].limits if r.key == 'mass') + SPARE['mass']
    return car.of(max(LIGHTEST, float(car.density_for(least))))


def aim(u: np.ndarray, layout: Layout, detail=(38, 9)) -> tuple[float, dict]:
    """What the search makes small: seconds for a car that may race, and more than any car needs for one that may not."""
    outside = float(np.sum(np.maximum(-u, 0) + np.maximum(u - 1, 0)))
    try:
        car = decode(u, layout)
        far, reasons = broken(car)
    except (LawError, ValueError, FloatingPointError):
        return 100.0 + outside, {'reasons': {'no body': 1}}
    if far > 0:
        return 10.0 + far + outside, {'reasons': reasons}
    wavy = waviness(car)
    if wavy > WAVY:
        return 5.0 + np.log10(wavy) + outside, {'wavy': wavy}
    car = finish(car)
    rough, calm = drag(car, detail=detail, rounds=3)
    aero = {k: (rough[k] + calm[k]) / 2 for k in ('drag_area', 'lift_area', 'pitch_volume', 'friction', 'let_go')}
    if not np.isfinite(aero['drag_area']) or aero['drag_area'] <= 0:
        return 100.0, {'reasons': {'air': 1}}
    if aero['let_go'] > 0.3:  # no race there: its drag means nothing
        return 3.0 + aero['let_go'] + 0.2 * np.log10(1 + wavy) + outside, {'wavy': wavy, 'let_go': aero['let_go']}
    run = race(as_runner(car, aero), step=4e-3, history=False)
    light = max(LEAST_FRONT - run['least_front_n'], 0) + max(LEAST_REAR - run['least_rear_n'], 0)
    gone = max(aero['let_go'] - MOST_GONE, 0)
    light += max(LEAST_STANDING - standing(car), 0)
    return float(run['time_s']) + light * 2 + gone + 0.05 * outside, {'let_go': aero['let_go'], 'time_s': run['time_s'], 'drag_area': aero['drag_area'], 'mass_g': car.weigh()['mass_g'], 'light': light}


# ------------------------------------------------------------------ whole searches

def open_numbers(layout: Layout) -> int:
    return len(_bounds(layout))


def kinship(layout: Layout) -> np.ndarray:
    """How alike the open numbers of a random car are: the same size of two sections near each other mostly goes the same way, everything
    else is independent. It favours no shape, only bodies over rows of unrelated sections, which no air follows and few rules allow."""
    names = [b[0] for b in _bounds(layout)]
    row = {}
    for i, name in enumerate(names):
        kind = name.rstrip('0123456789')
        if kind != name and kind != 'gap':
            row[i] = (kind, float(name[len(kind):]))
    kin = np.eye(len(names))
    for i, (kind, k) in row.items():
        for j, (other, m) in row.items():
            if i != j and kind == other:
                kin[i, j] = 0.95 * np.exp(-((k - m) / NEAR) ** 2 / 2)
    return kin


def random_car(layout: Layout, rng: np.random.Generator) -> np.ndarray:
    """A random car: every number anywhere between its limits, neighbouring sections related as ``kinship`` says."""
    return norm.cdf(np.linalg.cholesky(kinship(layout)) @ rng.standard_normal(open_numbers(layout)))


def straighten(u: np.ndarray, layout: Layout, *, room: float = 0.3, asks: int = 25, tell=lambda: None) -> np.ndarray:
    """The nearest car to a random one that keeps to the rules, can be made and is smooth, as far as least squares finds it. An
    evolution alone needs over 10,000 cars for this: the first legal ones lie in a corner between some thirty limits."""
    def short(q):
        tell()
        try:
            car = decode(q, layout)
            every = [*misses(car).values(), 3 * np.log10(waviness(car) / CALM)]
        except (LawError, ValueError, FloatingPointError):
            every = [50.0] * size
        return np.concatenate([np.maximum(np.array(every) + room, 0), 0.02 * (q - u)])
    size = 1
    size = len(short(u)) - len(u)
    return least_squares(short, np.clip(u, 0.001, 0.999), bounds=(0, 1), diff_step=2e-3, max_nfev=asks).x


@dataclass(frozen=True)
class Start:
    """What a search holds against each other: a layout of the wheels, begun from one lot of random cars."""
    layout: Layout
    lot: int = 0


class Free(Evolution):
    """The usual strategy, but a number may leave its range: ``aim`` then says by how much, and a car at a limit is found sooner than by mirroring. Neighbouring sections begin as kin."""

    def __init__(self, layout: Layout, start, **how):
        super().__init__(start, **how)
        self.C = kinship(layout).copy()

    def ask(self) -> np.ndarray:
        super().ask()
        return self._points


class Dragsters:
    """What ``evolution.ladder`` asks of a problem, for CO2 cars. Breaking a rule is not impossible: such a car is scored by how far it is from the rules, which takes a tenth of the time that its air would."""
    name, many, starts, guess, checks, impossible, still = 'dragster', 20, DRAWN, True, 1, 100.0, 2e-4
    rules = Rules(first=12, rung=15, most=6, protect=5,  # the best of each of the four layouts gets 480 generations: with the rear wheels inside it takes 300 to become as fast as others are after 60
                   sigma=(0.04, 0.04, 0.015, 0.004), heats=((4, 0.4), (2, 0.6)), mixed=False, restart=False)

    def __init__(self, season: str):
        self.season = season

    def random(self, rng) -> Start:
        every = layouts(self.season)
        return Start(every[int(rng.integers(len(every)))], int(rng.integers(10**6)))

    settling = 400  # to bring a random car near the rules takes as long as scoring so many legal ones, and comes out of the share for new kinds
    child = None  # the numbers of one layout are no start for another, and nothing else about a layout can change

    def key(self, kind: Start) -> str:
        return f'{kind.layout.name}, lot {kind.lot}'

    def family(self, kind: Start) -> tuple:
        return kind.layout.front_inside, kind.layout.rear_inside

    def traits(self, kind: Start) -> dict:
        return {'front': kind.layout.front_inside, 'rear': kind.layout.rear_inside}

    def strategy(self, kind: Start, start, sigma: float, seed: int) -> Free:
        return Free(kind.layout, start, sigma=sigma, many=self.many, seed=seed)

    def random_points(self, kind: Start, rng, library=None) -> np.ndarray:
        return np.array([random_car(kind.layout, rng) for _ in range(DRAWN)])

    def settle(self, kind: Start, start, rng) -> np.ndarray:
        """The least impossible of the random cars, straightened; and if that does not bring it within a millimetre of legal, where the evolution can do the rest, some others too."""
        out = [straighten(start, kind.layout)]
        while len(out) < 4 and aim(out[-1], kind.layout)[0] >= 11:
            out.append(straighten(min((random_car(kind.layout, rng) for _ in range(DRAWN)), key=lambda u: aim(u, kind.layout)[0]), kind.layout))
        return np.array(out)

    def score(self, tasks) -> list:
        out = []
        for kind, points, _ in tasks:
            found = [aim(u, kind.layout) for u in points]
            misses = [{**info.get('reasons', {}), **({'wavy': info['wavy']} if info.get('wavy', 0) > WAVY else {}), **({'air lets go': info['let_go'] - MOST_GONE} if info.get('let_go', 0) > MOST_GONE else {}), **({'wheels too light on the track': info['light']} if info.get('light', 0) > 0 else {})} for _, info in found]
            stages = [3 if 'time_s' in info or 'let_go' in info else 2 if 'wavy' in info else 1 for _, info in found]  # how far it came: the rules, smooth enough, air and race
            goals = [(info['time_s'], info['mass_g']) if 'time_s' in info and not misses[k] else None for k, (_, info) in enumerate(found)]
            out.append(Scored(np.array([v for v, _ in found]), np.array(stages), misses, goals))
        return out

    def tell(self, value: float) -> str:
        return f'{value:.3f} s' if value < 2.5 else 'not legal yet'

    def record(self, kind: Start) -> dict:
        return {'season': kind.layout.season, 'front_inside': kind.layout.front_inside, 'rear_inside': kind.layout.rear_inside, 'lot': kind.lot}

    def read(self, data: dict) -> Start:
        return Start(Layout(data['season'], data['front_inside'], data['rear_inside']), data['lot'])


def search(season: str, *, minutes: float | None = None, designs: int = 0, seed: int = 0, pool, say=lambda text: None, keep: Path | None = None, rules: Rules | None = None) -> dict:
    """The search for the fastest car of a season, for so many ``minutes`` or, to get the same cars again, so many ``designs``."""
    log = Log(keep)
    ladder = Ladder(Dragsters(season), budget=designs or 2000, seconds=60 * minutes if minutes else None, seed=seed, rules=rules, log=log)
    few = ladder.climb(pool, say=say, saved=(lambda q: q.save(keep)) if keep else lambda q: None)
    rows = []
    for q in few + [o for o in sorted(ladder.bag, key=lambda o: o.value) if o not in few]:
        if q.value < 2.5:
            layout = q.kind.layout
            rows.append({'layout': [layout.season, layout.front_inside, layout.rear_inside], 'name': layout.name, 'seed': seed, 'lot': q.kind.lot, 'tried': q.tried, 'value': float(q.value), 'u': [float(x) for x in q.best], 'story': q.story, 'car': finish(decode(q.best, layout)).record()})
    return {'cars': sorted(rows, key=lambda r: r['value']), 'tried': log.count, 'ladder': ladder}


def layouts(season: str) -> list[Layout]:
    every = [Layout(season, f, r) for f in (True, False) for r in (True, False)]
    return [q for q in every if not SEASONS[season].opposite_wheels or q.front_inside != q.rear_inside]
