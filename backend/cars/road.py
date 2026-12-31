"""The car as something that drives: from its weight, air, tyres and engine to seconds, on a straight road and round a track.

A ``Runner`` is everything that the motion depends on. Real cars are given as one from published figures (``published.py``), Mirum's own come from ``car.py``."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, replace

import numpy as np

from .tyres import G, TRACK, Compound, Tyre, grip, rolling

AIR = 1.20  # kg/m3
BETWEEN = 0.90  # of an engine's greatest power that it gives on the mean between two shifts, for cars whose gears nobody publishes
LAPS = 0.90  # share of a tyre's grip that a lap leaves: bumps, kerbs, heat, and a driver who has to find the limit. From the laps in published.py


@dataclass(frozen=True)
class Runner:
    mass: float  # kg, with driver and half a tank
    front: float  # share of the weight on the front axle, standing
    height: float  # m of the balance point
    wheelbase: float
    track: float  # m between the middles of the wheels, mean of both axles
    drag: float  # m2 of drag area in the setting for the track
    down_front: float  # m2 of downforce area on each axle
    down_rear: float
    tyre_front: Tyre
    tyre_rear: Tyre
    power: float  # W at the crankshaft
    drive: str = 'rear'  # rear, front or all
    split: float = 0.45  # share of the push that the shaft to the front can take
    slip: float = 0.0  # m2 of drag area less when set for top speed
    keeps: float = 0.0  # share of the downforce that is left when set for top speed
    fan: float = 0.0  # N that a fan presses the car down with, at any speed
    fan_front: float = 0.5
    loss: float | None = None  # of the power between crankshaft and road; by default from the kind of drive
    curve: tuple | None = None  # (rpm, W) of the engine
    gears: tuple = ()  # whole reduction of every gear
    spin: float = 0.12  # kg m2 of engine and clutch
    shift: float = 0.05  # s without push
    lag: float = 0.35  # s that turbochargers need to follow
    brake_area: float = 0.0  # m2 of drag area that flaps add when braking
    compound: Compound = TRACK
    motors: float = 0.0  # W of motors at the front axle
    motors_torque: float = 0.0  # Nm at the front wheels
    battery: float = 0.0  # J for them
    launch: float = 0.0  # m before the clock starts; 0.305 in American tests
    held: float = 1.0  # share of the weight on driven wheels that a real clutch and driver bring to the road
    roll_front: float = 0.55  # share of the leaning that the front springs hold
    tuck: float = 1.0  # what the suspension makes of the tyres in a bend: 1 keeps them flat on the road

    fast_areas: tuple[float, float] | None = None  # front and rear m²; published cars may only give keeps

    @property
    def passes(self) -> float:
        """Share of the power that arrives at the wheels."""
        return 1 - (self.loss if self.loss is not None else {'rear': 0.075, 'front': 0.075, 'all': 0.105}[self.drive])


def loads(car: Runner, v, ax=0.0, fast=False):
    """N on the front and on the rear axle at speed ``v`` and acceleration ``ax``."""
    front_area, rear_area = car.down_front, car.down_rear
    if fast:
        if car.fast_areas is None:
            front_area *= car.keeps
            rear_area *= car.keeps
        else:
            front_area, rear_area = car.fast_areas
    q = 0.5 * AIR * np.asarray(v, float) ** 2
    fan = 0.0 if fast else car.fan
    shift = car.mass * np.asarray(ax) * car.height / car.wheelbase
    front = car.mass * G * car.front + q * front_area + fan * car.fan_front - shift
    rear = car.mass * G * (1 - car.front) + q * rear_area + fan * (1 - car.fan_front) + shift
    return np.maximum(front, 0.0), np.maximum(rear, 0.0)


def holds(car: Runner, v, ax=0.0, fast=False):
    """N that each axle can push or pull along the road, both wheels equally loaded."""
    front, rear = loads(car, v, ax, fast)
    return front * grip(car.compound, front / 2, car.tyre_front, v), rear * grip(car.compound, rear / 2, car.tyre_rear, v)


def resists(car: Runner, v, fast=False):
    front, rear = loads(car, v, 0.0, fast)
    return 0.5 * AIR * np.asarray(v) ** 2 * (car.drag - (car.slip if fast else 0.0)) + rolling(v) * (front + rear)


def engine_power(car: Runner, v):
    """(W that the engine gives in its best gear at speed ``v``, number of that gear)."""
    v = np.maximum(np.asarray(v, float), 0.1)
    if not car.gears or car.curve is None:
        return np.full(v.shape, BETWEEN * car.power), np.zeros(v.shape, int)
    wheel = v / car.tyre_rear.rolling * 30 / np.pi
    rpm, watts = np.asarray(car.curve[0]), np.asarray(car.curve[1])
    each = np.stack([np.interp(wheel * g, rpm, watts, left=-1.0, right=-2.0) for g in car.gears])
    first = wheel * car.gears[0] < rpm[0]  # the clutch slips: the engine stays where it pulls well
    best = np.argmax(each, axis=0)
    power = np.max(each, axis=0)
    slipping = np.interp(rpm[-1] * 0.62, rpm, watts) / (rpm[-1] * 0.62) * 30 / np.pi * car.gears[0] / car.tyre_rear.rolling * v
    return np.where(first, slipping, np.maximum(power, 0.0)), np.where(first, 0, best)


def pushes(car: Runner, v, fast=False, motors=True):
    """N at the road, whatever is less of what the engine gives and the tyres hold; with the shift of weight that the push itself causes."""
    v = np.maximum(np.asarray(v, float), 0.5)
    watts, gear = engine_power(car, v)
    wants = watts * car.passes / v
    front_motor = np.minimum(car.motors * 0.94 / v, car.motors_torque / car.tyre_front.rolling) if motors and car.motors else np.zeros_like(v)
    ax = np.zeros_like(v)
    for _ in range(12):
        front, rear = holds(car, v, ax, fast)
        front, rear = front * car.held, rear * car.held
        extra = np.minimum(front_motor, front)
        if car.drive == 'all':
            got = np.minimum(wants, rear + np.minimum(front - extra, rear * car.split / (1 - car.split)))
        else:
            got = np.minimum(wants, rear if car.drive == 'rear' else front - extra)
        push = got + extra
        ax = 0.5 * ax + 0.5 * (push - resists(car, v, fast)) / car.mass
    return push, gear


def inertia(car: Runner, gear):
    """Factor on the mass for everything that turns."""
    wheels = 0.030
    if not car.gears:
        return 1 + wheels + 0.02
    return 1 + wheels + car.spin * (np.asarray(car.gears)[gear] / car.tyre_rear.rolling) ** 2 / car.mass


def brakes(car: Runner, v, fast=False):
    """m/s2 of the hardest braking: ABS keeps all four tyres near their best."""
    v = np.asarray(v, float)
    ax = np.full(v.shape, -10.0)
    air = 0.5 * AIR * v**2 * (car.drag + car.brake_area)
    for _ in range(12):
        front, rear = holds(car, v, ax, fast)
        ax = 0.5 * ax - 0.5 * (0.94 * (front + rear) + air + rolling(v) * car.mass * G) / car.mass
    return -ax


def top_speed(car: Runner, fast=True) -> float:
    """m/s where the push that is left is nothing."""
    v = np.linspace(30, 240, 2101)
    push, _ = pushes(car, v, fast, motors=False)
    left = push - resists(car, v, fast)
    over = np.nonzero(left < 0)[0]
    if not len(over):
        return float(v[-1])
    k = over[0]
    return float(v[0]) if k == 0 else float(np.interp(0, [left[k], left[k - 1]], [v[k], v[k - 1]]))


def geared(car: Runner) -> float:
    """m/s at which the engine reaches its last rpm in top gear."""
    return float(car.curve[0][-1] * np.pi / 30 / car.gears[-1] * car.tyre_rear.rolling) if car.gears else float('inf')


SPEEDS = (100, 200, 250, 300, 400, 500)


def _sprint_table(car, fast):
    table = np.concatenate([np.linspace(0.5, 40, 80), np.linspace(41, 180, 140)])
    with_, gear = pushes(car, table, fast)
    without = pushes(car, table, fast, motors=False)[0] if car.motors else with_
    back = resists(car, table, fast)
    heavy = car.mass * inertia(car, gear)
    return table, (with_ - back) / heavy, (without - back) / heavy, gear, back


def sprint(car: Runner, *, to: float = 400.0, fast: bool = False, step: float = 0.004, last: float = 90.0) -> dict:
    """From standing, flat out: s and m to every round speed, and to 402 m. ``to`` in km/h: where it stops."""
    table, a_with, a_without, gear, back = _sprint_table(car, fast)
    # All three curves share a grid. Find the interval once per step and
    # interpolate Python scalars, clamping outside the grid as np.interp does.
    grid = table.tolist()
    inverse = (1.0 / np.diff(table)).tolist() + [0.0]
    a_with, a_without, gear, back = (row.tolist() for row in (a_with, a_without, gear, back))
    for row in (a_with, a_without, gear, back):
        row.append(row[-1])
    v, x, t, wait, now, full, left = 0.0, -car.launch, 0.0, 0.0, 0, 0.35, car.battery
    out = {'speed': {}, 'far': {}, 'trace': []}
    clock = None
    while t < last and v * 3.6 < to:
        i = bisect_right(grid, v) - 1
        if i < 0:
            i, fraction = 0, 0.0
        else:
            fraction = (v - grid[i]) * inverse[i]
        accel = a_with if left > 0 else a_without
        a = accel[i] + fraction * (accel[i + 1] - accel[i])
        g = int(gear[i] + fraction * (gear[i + 1] - gear[i]))
        if g > now:
            now, wait = g, car.shift
        if car.lag and full < 1:
            full = min(1.0, full + step / car.lag * (1.1 - full) * 2)
            a = min(a, (a + (back[i] + fraction * (back[i + 1] - back[i])) / car.mass) * max(full, 0.35) if v > 15 else a)
        coasting = wait > 0
        if coasting:
            wait -= step
            a = -(back[i] + fraction * (back[i + 1] - back[i])) / car.mass
        if left > 0 and car.motors:
            left -= min(car.motors, 1e9) * step
        v2 = max(v + a * step, 0.0)
        x += (v + v2) / 2 * step
        t += step
        if clock is None and x >= 0:
            clock = t
        for k in SPEEDS:
            if v * 3.6 < k <= v2 * 3.6:
                out['speed'][k], out['far'][k] = t - (clock or 0.0), x
        if x >= 402.3 and '400 m' not in out:
            out['400 m'] = t - (clock or 0.0)
        v = v2
        if int(t / step) % 25 == 0:
            out['trace'].append((round(t, 3), v, x))
        if a < 0.004 and not coasting and v > 20:
            break
    out.update(v=v, x=x, t=t - (clock or 0.0))
    return out


def stop(car: Runner, start: float) -> tuple[float, float]:
    """(s, m) from ``start`` m/s to standing."""
    v = np.linspace(0.0, start, 1200)
    a = brakes(car, v)
    dv = v[1] - v[0]
    slow = (1 / a[1:] + 1 / a[:-1]) / 2
    return float((slow * dv).sum() + 0.12), float((slow * dv * (v[1:] + v[:-1]) / 2).sum() + 0.12 * start)


def corners(car: Runner, v, ax=0.0):
    """m/s2 sideways that the car holds at speed ``v``: each axle for itself, the outer wheel with more load than the inner; the weaker axle decides."""
    v = np.asarray(v, float)
    front, rear = loads(car, v, ax)
    ay = np.full(v.shape, 12.0)
    share_f, share_r = car.front, 1 - car.front
    # The air does not weigh anything: what it presses down holds the same mass. So each axle has to turn its own share of the mass.
    for _ in range(25):
        lean = car.mass * ay * car.height / car.track
        able = []
        for load, tyre, part in ((front, car.tyre_front, car.roll_front), (rear, car.tyre_rear, 1 - car.roll_front)):
            move = np.minimum(lean * part, load / 2)
            able.append((load / 2 + move) * grip(car.compound, load / 2 + move, tyre, v) + (load / 2 - move) * grip(car.compound, load / 2 - move, tyre, v))
        ay = 0.4 * ay + 0.6 * car.tuck * np.minimum(able[0] / share_f, able[1] / share_r) / car.mass
    return ay


SLIPS = np.radians(4.5)  # angle that the tyres need at their limit: it holds the car back in every bend


def _lap_table(car, s, bend):
    table = np.linspace(1.0, 160.0, 160)
    side, brake = LAPS * corners(car, table), LAPS * brakes(car, table)
    push, gear = pushes(car, table)
    without = pushes(car, table, motors=False)[0] if car.motors else push
    back = resists(car, table)
    heavy = car.mass * inertia(car, gear)
    speed_front, speed_rear = holds(car, table)
    able = LAPS * (speed_rear if car.drive == 'rear' else speed_front if car.drive == 'front' else speed_front + speed_rear) / car.mass
    if car.motors:
        able = LAPS * (speed_front + speed_rear) / car.mass
    k = np.abs(bend)
    most = table[-1]
    need = table**2  # speed at which side(v) = v^2 k
    ratio = side / need  # falls with speed: the bend that each speed still holds
    ratio = np.minimum.accumulate(ratio)
    limit = np.interp(-k, -ratio, table)
    limit = np.where(k < ratio[-1], most, limit)
    ds = np.diff(np.append(s, s[-1] + (s[1] - s[0])))
    return table, back, k, ds, limit, (side, brake, push / heavy, back / heavy, able, without / heavy)


def lap(car: Runner, s: np.ndarray, bend: np.ndarray, *, detail: bool = False):
    """Seconds round a closed track: ``s`` (m) along it, ``bend`` (1/m) at each point. As fast as the tyres allow in every bend, braking as late and pushing as early as they allow in between."""
    table, back, k, ds, limit, curves = _lap_table(car, s, bend)
    n = len(s)
    start = int(np.argmin(limit))
    order = [(start + i) % n for i in range(n + 1)]
    lim, kk, dd = limit.tolist(), k.tolist(), ds.tolist()
    tb = [x.tolist() for x in curves]

    def at(row, i, fraction):
        return row[i] + (row[i + 1] - row[i]) * fraction

    vs = lim.copy()
    charged = car.battery
    slip = float(SLIPS)
    for a, b in zip(order, order[1:]):  # forwards: pushing
        x = vs[a]
        # The uniform 1..160 m/s grid has one bracket per track point.
        i = min(int(x) - 1, 158)
        fraction = x - (i + 1)
        ay, top = x * x * kk[a], at(tb[0], i, fraction)
        left = max(1 - (ay / max(top, 1e-6)) ** 2, 0.0) ** 0.5
        motor = car.motors and charged > 0
        ahead = min(at(tb[2 if motor or not car.motors else 5], i, fraction), at(tb[4], i, fraction) * left) - at(tb[3], i, fraction) - ay * slip * 0.6
        if motor and ahead > 0:
            charged -= car.motors * dd[a] / max(x, 1)
        new = max(x * x + 2 * ahead * dd[a], 1.0) ** 0.5
        vs[b] = min(new, lim[b]) if b != start or a == order[-2] else vs[b]
    vs[start] = lim[start]
    for a, b in zip(reversed(order), reversed(order[:-1])):  # backwards: braking
        x = vs[a]
        # The uniform 1..160 m/s grid has one bracket per track point.
        i = min(int(x) - 1, 158)
        fraction = x - (i + 1)
        ay, top = x * x * kk[a], at(tb[0], i, fraction)
        left = max(1 - (ay / max(top, 1e-6)) ** 2, 0.0) ** 0.5
        slow = at(tb[1], i, fraction) * left + at(tb[3], i, fraction) * (1 - left)
        vs[b] = min(vs[b], (x * x + 2 * slow * dd[b]) ** 0.5)
    v = np.array(vs)
    return _lap_result(car, bend, table, back, ds, v, detail)


def _lap_result(car, bend, table, back, ds, v, detail):
    after = np.roll(v, -1)
    t = 2 * ds / (v + after)
    if not detail:
        return float(t.sum())
    ax = (after**2 - v**2) / 2 / ds
    resistance = np.interp(v, table, back)
    pushing = np.maximum(car.mass * ax + resistance, 0) * v * (ax > -0.5)
    braking = np.maximum(-car.mass * ax - resistance, 0) * v
    return {'time': float(t.sum()), 'v': v, 't': t, 'ax': ax, 'ay': v**2 * bend, 'push_j': float((pushing * t).sum()), 'brake_w': braking, 'duty': float((pushing * t).sum() / t.sum() / (car.power * car.passes)), 'fastest': float(v.max()), 'slowest': float(v.min())}


def track(parts, step: float = 4.0) -> tuple[np.ndarray, np.ndarray]:
    """(s, bend) from rows of (length in m, radius in m or 0 for straight, + to the left). Bends grow and fall over 25 m, as a driver's line does."""
    long = sum(p[0] for p in parts)
    n = int(round(long / step))
    s = np.arange(n) * long / n
    ends = np.cumsum([p[0] for p in parts])
    turned = np.concatenate([[0.0], np.cumsum([0.0 if p[1] == 0 else p[0] / p[1] for p in parts])])
    edges = np.interp(np.append(s, long), np.concatenate([[0.0], ends]), turned)
    bend = np.diff(edges) * n / long  # so that every bend turns exactly as far as it should
    wide = max(int(25 / step), 1)
    kernel = np.hanning(wide + 2)[1:-1]
    kernel /= kernel.sum()
    pad = np.concatenate([bend[-wide:], bend, bend[:wide]])
    return s, np.convolve(pad, kernel, mode='same')[wide:-wide]


# Mirum's own test track: every kind of bend that a race track has, from a hairpin to one that is taken nearly flat, and a straight of 1.3 km. It turns once, ends where it begins and never crosses itself. It exists nowhere.
RING = ((1292.4, 0), (330, 383.46), (90.1, 0), (75, 41.08), (180.4, 0), (95, -54.78), (240.7, 0), (160, 118.69), (225.9, 0), (50, 27.39), (417.7, 0), (240, -155.21), (140.3, 0), (100, 56.61), (515.6, 0), (60, -25.56), (261.3, 0), (210, 219.12), (80.1, 0), (120, 77.6),
        (328.1, 0), (80, -45.65), (120.2, 0), (55, 21.91), (59.9, 0), (70, 68.47), (109.9, 0))


def ring() -> tuple[np.ndarray, np.ndarray]:
    return track(RING)


def there_and_back(car: Runner) -> dict:
    """0 to 400 km/h and back to standing; only the search cost is defined when the car never gets there."""
    run = sprint(replace(car, launch=0.0), to=400.001, fast=False)
    if 400 in run['speed']:
        t, x = stop(car, 400 / 3.6)
        elapsed = run['speed'][400] + t
        return {'time': elapsed, 'cost': elapsed, 'up': run['speed'][400], 'down': t, 'far': run['far'][400] + x, 'run': run}
    return {'time': None, 'cost': 60.0 + (400 - run['v'] * 3.6) * 0.5, 'up': np.inf, 'down': np.inf, 'far': np.inf, 'run': run}
