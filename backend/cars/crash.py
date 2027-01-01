"""A crash, step by step: how tubes that fold or crumble stop the car, what the people feel, and whether the length that is free is enough.

Three sums. **The force of one tube.** A metal tube folds like a bellows: Abramowicz and Jones' formula gives its mean force from section, wall and strength. A carbon tube does not fold, it crumbles to dust at its front edge; each
kilogram takes the same energy again and again, and how much can only be measured. So metal gets a number and carbon a range. **The crash.** One or two masses and the force between them, in steps of 0.02 ms: into a wall, or hit
from behind by the steel block of UN R153. **The people.** What a belt that gives way by 0.235 m does to somebody who first flies on for 0.065 m: Euro NCAP's occupant load criterion.

Not in it: a hit at an angle (5 degrees alone cost a metal tube half of its energy in one study), from the side or against a pole, glued joints, what flies about in the cabin, and injuries."""
from __future__ import annotations

import numpy as np

G = 9.81
CARBON, YOUNG = 1550.0, 52e9  # kg/m3 and Pa of laid cloth, as in strength.py and shells.py
EATS = (31.6e3, 36.9e3, 42.7e3)  # J that a kilogram of crushed carbon takes: the weakest flat-walled shape, the square tube, and the best C of one cloth in the FAA's tests. Shapes that are all corners took up to 78
REST = (0.10, 0.20, 0.30)  # of the energy that goes into nose, cooler, wheels and floor in front: no source, so a wide guess
FRONT = ((0.110, 0.124), (0.076, 0.084))  # m, outside width and height of a front crash tube at the tub and at the nose
REAR = (0.084, 0.096)
THICKEST = 0.014  # m of laid wall
SAFE = 1.5  # times the force that crumbles a tube before it may give way anywhere else
STARTS = 0.020  # m over which a bevelled edge comes to its full force
HARD = 20e6  # N/m once the free length is used up: a guess, so only the speed that is left there counts
WALL, BEHIND = 56 / 3.6, 50 / 3.6  # m/s: into a rigid wall as in the American test, and the speed of R153's block
BLOCK = 1100.0  # kg of R153's block: steel, flat, wider than the car, so that all of the energy goes into the car
OLC = (25.0, 40.0)  # g: where Euro NCAP's scale for this number begins and where it ends
FLIES, GIVES = 0.065, 0.235  # m: slack of the belt, then its give
METALS = {'mild steel, Cape Town': {'flow': 328e6, 'rate': (844.0, 2.207), 'dense': 7850.0}, 'aluminium 6060-T6': {'flow': (167e6 + 209e6) / 2, 'rate': None, 'dense': 2700.0}}  # Pa: what it flows at, half way from yield to breaking where both are known; and how much stronger it is when it is quick


# ---------------------------------------------------------------- one tube
def folds(side: float, wall: float, flow: float) -> float:
    """Mean force, N, of a square metal tube that folds slowly. ``side``: outside, m. Abramowicz and Jones 1984."""
    return 52.22 * ((side - wall) / wall) ** (1 / 3) * flow * wall**2 / 4


def quicker(speed, side: float, wall: float, rate) -> np.ndarray:
    """How much more force at ``speed``: Cowper and Symonds' rule at the stretch of Jones' folds."""
    return 1.0 if rate is None else 1 + (0.33 * np.maximum(speed, 0.0) / ((side - wall) * rate[0])) ** (1 / rate[1])


def wall_for(force: float, side: float, flow: float) -> float:
    """Wall, m, of a square metal tube that folds at ``force``."""
    wall = 0.02 * side
    for _ in range(60):
        wall = (4 * force / 52.22 / flow / (side - wall) ** (1 / 3)) ** 0.6
        wall = min(wall, 0.45 * side)
    return wall


def crumbles(around, wall: float, eats: float):
    """Force, N, of a carbon tube that is ``around`` m round on the outside and crumbles."""
    return (around - 4 * wall) * wall * CARBON * eats


def laid_for(force: float, around: float, eats: float) -> float:
    """Wall, m, of a carbon tube that crumbles at ``force``; as thick as it can be when no wall is enough."""
    return (around - np.sqrt(max(around**2 - 16 * force / CARBON / eats, 0.0))) / 8


def buckles(wide: float, high: float, wall: float, long: float) -> float:
    """Force, N, at which a tube gives way as a whole instead of at its front edge: sideways as a mast that only its foot holds (Euler), or a flat side of it in waves."""
    a, b = min(wide, high) - wall, max(wide, high) - wall
    second = wall * (a**3 / 6 + b * a**2 / 2)
    mast = np.pi**2 * YOUNG * second / (2 * long) ** 2
    waves = 4 * np.pi**2 * YOUNG / 12 / (1 - 0.3**2) * (wall / b) ** 2 * 2 * (a + b) * wall
    return float(min(mast, waves))


# ---------------------------------------------------------------- the crash in time
def hit(mass: float, speed: float, force, length: float, *, other: float = np.inf, push: float = 0.0, step: float = 2e-5) -> dict:
    """``force(crushed, how fast)`` in N stops ``mass`` against a wall, or against ``other`` kg that stood still; ``push`` N, such as a falling weight, keeps pushing. What is crushed stays crushed, so it ends when both go equally fast."""
    both = 1 / mass + (0.0 if np.isinf(other) else 1 / other)
    x, v, t, work = 0.0, float(speed), 0.0, 0.0
    rows, left = [(0.0, 0.0, v, 0.0)], 0.0
    while v > 0 and t < 1.0:
        middle = x + v * step / 2
        f = float(force(middle, v)) + HARD * max(middle - length, 0.0)
        slower = (f - push) * both * step
        if slower >= v:  # the last, shorter step
            part = v / slower if slower > 0 else 1.0
            x, t, work, v = x + v * step * part / 2, t + step * part, work + f * v * step * part / 2, 0.0
        else:
            go = (v - slower / 2) * step
            if x < length <= x + go:
                left = v
            x, t, work, v = x + go, t + step, work + f * go, v - slower
        rows.append((t, x, v, f))
    t, x, v, f = np.array(rows).T
    return {'t': t, 'x': x, 'v': v, 'force': f, 'used': float(x[-1]), 'left': float(left), 'work': float(work), 'time': float(t[-1])}


def belted(t, v) -> float:
    """Euro NCAP's occupant load criterion, in g, of a car that goes ``v`` m/s at ``t`` s: free for 0.065 m, then slowed evenly over the next 0.235 m until both go equally fast. 0 when the crash is over before the belt is tight."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    late = np.linspace(t[-1], t[-1] + 2.0, 20001)[1:]
    t, v = np.concatenate([t, late]), np.concatenate([v, np.full(len(late), v[-1])])
    gone = np.concatenate([[0.0], np.cumsum((v[1:] + v[:-1]) / 2 * np.diff(t))])
    ahead = v[0] * t - gone
    if ahead[-1] < FLIES:
        return 0.0
    first = float(np.interp(FLIES, ahead, t))
    start = float(np.interp(first, t, gone))
    k = np.flatnonzero(t > first + 1e-6)
    long = t[k] - first
    slow = (v[0] - v[k]) / long
    given = v[0] * long - slow * long**2 / 2 - (gone[k] - start)
    past = np.flatnonzero(given >= GIVES)
    if not len(past):
        return 0.0
    n = int(past[0])
    if n == 0:
        return float(slow[0] / G)
    w = (GIVES - given[n - 1]) / (given[n] - given[n - 1])
    return float((slow[n - 1] + w * (slow[n] - slow[n - 1])) / G)


# ---------------------------------------------------------------- the tubes of a car
def energy_front(mass: float) -> float:
    return 0.5 * mass * WALL**2


def energy_rear(mass: float) -> float:
    """Of R153's block only what is left once block and car roll on together goes into the car."""
    return 0.5 * mass * BLOCK / (mass + BLOCK) * BEHIND**2


def around(at, long: float):
    """Distance round a front tube ``at`` m behind its front end, m."""
    (a, b), (c, d) = FRONT
    k = np.clip(np.asarray(at, float) / max(long, 1e-3), 0, 1)
    return 2 * ((c + (a - c) * k) + (d + (b - d) * k))


def least(wide: float, high: float) -> float:
    """Wall, m, below which a flat side of a carbon tube goes into waves before its edge crumbles, with the strongest carbon."""
    flat = np.sqrt(SAFE * EATS[2] * CARBON * 12 * (1 - 0.3**2) / 4 / np.pi**2 / YOUNG) * 1.001  # wall over side
    return float(max(wide, high) * flat / (1 + flat))


def tubes(mass: float, front: float, front_long: float, rear: float, rear_long: float) -> dict:
    """Walls and weights of the four crash tubes so that the likely carbon uses up just the length that is free, or less where a thinner wall would go into waves. ``front`` and ``rear``: what may be crushed; ``..._long``: how long the tubes are, m."""
    half = STARTS / 2  # lost while the edge comes to its full force
    each = (1 - REST[1]) * energy_front(mass) / max(front - half, half) / 2
    wall = float(np.clip(laid_for(each, float(around(front / 2, front_long)), EATS[1]), least(*FRONT[0]), THICKEST))
    each = energy_rear(mass) / max(rear - half, half) / 2
    back = float(np.clip(laid_for(each, 2 * sum(REAR), EATS[1]), least(*REAR), THICKEST))
    middle, behind = float(around(front_long / 2, front_long)), 2 * sum(REAR)
    return {'front_wall': wall, 'rear_wall': back, 'front_kg': 2 * (middle - 4 * wall) * wall * front_long * CARBON, 'rear_kg': 2 * (behind - 4 * back) * back * rear_long * CARBON}


def upright(c: dict) -> dict:
    """How many times the force that the strongest carbon crumbles at a tube stands before it gives way elsewhere. ``c``: what ``strength.crash`` found."""
    slim = [(p + q) / 2 for p, q in zip(*FRONT)]
    most = crumbles(float(around(min(c['crush'], c['front_long']), c['front_long'])), c['front_wall'], EATS[2])
    return {'front': buckles(*slim, c['front_wall'], c['front_long']) / most, 'rear': buckles(*REAR, c['rear_wall'], c['rear_long']) / crumbles(2 * sum(REAR), c['rear_wall'], EATS[2])}


def _pushes(car, end: str, case: int):
    """Force over crushed length of one end of a car; ``case``: 0 weakest, 1 likely, 2 strongest."""
    c = car.crash
    if end == 'rear':
        full = 2 * crumbles(2 * sum(REAR), c['rear_wall'], EATS[case])
        return lambda x, v: full * min(x / STARTS, 1.0)
    rest = REST[case] * energy_front(car.mass) * 2 / c['crush'] ** 2  # N/m: nose and wheels push more the further they are pushed in
    full, low = 2 * c['front_wall'] * CARBON * EATS[case], float(around(0.0, 1.0)) - 4 * c['front_wall']
    more = (float(around(1.0, 1.0)) - float(around(0.0, 1.0))) / c['front_long']
    return lambda x, v: full * (low + more * min(x, c['front_long'])) * min(x / STARTS, 1.0) + rest * x


def crash(car) -> dict:
    """Head on into a wall at 56 km/h and hit from behind at 50 km/h, each with the weakest, the likely and the strongest carbon."""
    c, out = car.crash, {}
    for end, speed, other, length in (('front', WALL, np.inf, c['crush']), ('rear', BEHIND, BLOCK, c['behind'])):
        cases = []
        for case in range(3):
            force = _pushes(car, end, case)
            run = hit(car.mass, speed, force, length, other=other)
            x = np.linspace(0, length, 400)
            holds = np.trapezoid([force(q, 0.0) for q in x], x)
            there = run['x'] <= length
            shared = car.mass if np.isinf(other) else car.mass * other / (car.mass + other)
            pull = run['force'] / car.mass / G
            cases.append({'run': run, 'g': pull, 'mean_g': float((run['v'][0] - run['v'][there][-1]) * (shared / car.mass) / run['t'][there][-1] / G), 'peak_g': float(pull[there].max()), 'used': run['used'] / length, 'left_kmh': run['left'] * 3.6, 'stands_kmh': float(np.sqrt(2 * holds / shared)) * 3.6, 'olc': belted(run['t'], run['v']) if end == 'front' else None,  # from behind the people are pressed into their seats, not into their belts
                          'ms': run['time'] * 1e3})
        out[end] = {'cases': cases, 'length': length, 'speed': speed}
    out['upright'] = upright(c)
    m = METALS['aluminium 6060-T6']
    side, mean = float(np.mean(FRONT)), (1 - REST[1]) * energy_front(car.mass) / c['crush'] / 2
    wall = wall_for(mean, side, m['flow'])
    out['metal'] = {'of': 'aluminium 6060-T6', 'side': side, 'wall': wall, 'kg': 2 * 4 * (side - wall) * wall * c['front_long'] * m['dense'], 'force': mean}
    return out


def checks(found: dict) -> list:
    """What the crash adds to a car's checks."""
    f, r, up = found['front']['cases'], found['rear']['cases'], found['upright']

    def says(cases):
        weak = cases[0]
        return f'{cases[1]["used"]:.0%} of it used' + (f'; the weakest carbon still has {weak["left_kmh"]:.0f} km/h there' if weak['left_kmh'] > 0 else '; the weakest carbon holds too')
    return [{'name': f'Crash into a wall at {found["front"]["speed"] * 3.6:.0f} km/h: the front tubes stop the car within their {found["front"]["length"]:.2f} m', 'passed': bool(f[1]['used'] <= 1.0), 'says': says(f)},
            {'name': f'The same crash: a belt holds the people with no more than {OLC[1]:.0f} g', 'passed': bool(f[1]['olc'] <= OLC[1]), 'says': f'{f[1]["olc"]:.0f} g, {min(q["olc"] for q in f):.0f} to {max(q["olc"] for q in f):.0f}'},
            {'name': f'Hit from behind at {found["rear"]["speed"] * 3.6:.0f} km/h: the rear tubes stop it within their {found["rear"]["length"]:.2f} m', 'passed': bool(r[1]['used'] <= 1.0), 'says': says(r)},
            {'name': 'The crash tubes crumble from their ends and do not buckle', 'passed': bool(min(up.values()) >= SAFE * 0.999), 'says': f'{min(up.values()):.1f} times the force'}]


def rows(found: dict) -> list[dict]:
    """The likely crash into the wall, every millisecond."""
    q = found['front']['cases'][1]
    run = q['run']
    at = np.arange(0, run['time'] * 1e3 + 1) / 1e3
    return [{'ms': round(t * 1e3), 'kmh': round(float(np.interp(t, run['t'], run['v'])) * 3.6, 1), 'crushed_mm': round(float(np.interp(t, run['t'], run['x'])) * 1e3), 'g': round(float(np.interp(t, run['t'], q['g'])), 1)} for t in at]
