"""The car as something that drives: from its weight, air, tyres and engine to seconds, on a straight road and round a track.

A ``Runner`` is everything that the motion depends on. Real cars are given as one from published figures (``published.py``), Mirum's own come from ``car.py``."""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from . import fast as compiled
from .electric import GEARS, GOOD, LOSES, WARMS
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
    down_fast: tuple | None = None  # m2 on the front and on the rear axle when set for top speed, where that is known; then ``keeps`` does not count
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
    motors: float = 0.0  # W of motors at the front axle, at their shafts
    motors_torque: float = 0.0  # Nm at the front wheels
    motors_end: float = float('inf')  # m/s at which they turn as fast as they can; above it a clutch lets them go
    mate: float = 0.0  # W of a motor on the gearbox's input shaft
    made: float = 0.0  # W of electricity from the exhaust at full power
    battery: float = 0.0  # J between full and empty
    battery_out: float = 0.0  # W that it can give
    battery_in: float = 0.0  # W that it can take
    battery_kg: float = 0.0
    jet: float = 0.0  # N of a cold gas rocket at the tail
    jet_up: float = 0.0  # degrees that it blows upwards: what it presses down with sits behind the rear axle
    jet_gas: float = 0.0  # kg of gas
    jet_for: float = 0.0  # s that the gas lasts
    jet_behind: float = 0.7  # m behind the rear axle
    launch: float = 0.0  # m before the clock starts; 0.305 in American tests
    held: float = 1.0  # share of the weight on driven wheels that a real clutch and driver bring to the road
    roll_front: float = 0.55  # share of the leaning that the front springs hold
    tuck: float = 1.0  # what the suspension makes of the tyres in a bend: 1 keeps them flat on the road
    lap_top: float = float('inf')  # m/s that the tyres of the lap stand
    shafts: object | None = None  # ``turbo.Shafts``: the turbochargers of a hybrid as they are, whose lag then counts on every lap and sprint, and ``lag`` no more

    @property
    def hybrid(self) -> bool:
        return self.motors > 0 or self.mate > 0

    @property
    def passes(self) -> float:
        """Share of the power that arrives at the wheels."""
        return 1 - (self.loss if self.loss is not None else {'rear': 0.075, 'front': 0.075, 'all': 0.105}[self.drive])

    def presses(self, fast=False) -> tuple:
        """m2 of downforce area on the front and on the rear axle."""
        if not fast:
            return self.down_front, self.down_rear
        return self.down_fast or (self.keeps * self.down_front, self.keeps * self.down_rear)


def loads(car: Runner, v, ax=0.0, fast=False):
    """N on the front and on the rear axle at speed ``v`` and acceleration ``ax``."""
    down_front, down_rear = car.presses(fast)
    q = 0.5 * AIR * np.asarray(v, float) ** 2
    fan = 0.0 if fast else car.fan
    shift = car.mass * np.asarray(ax) * car.height / car.wheelbase
    front = car.mass * G * car.front + q * down_front + fan * car.fan_front - shift
    rear = car.mass * G * (1 - car.front) + q * down_rear + fan * (1 - car.fan_front) + shift
    if car.jet:
        down = car.jet * np.sin(np.radians(car.jet_up))
        over = down * car.jet_behind / car.wheelbase
        front, rear = front - over, rear + down + over
    return np.maximum(front, 0.0), np.maximum(rear, 0.0)


def holds(car: Runner, v, ax=0.0, fast=False):
    """N that each axle can push or pull along the road, both wheels equally loaded."""
    front, rear = loads(car, v, ax, fast)
    return front * grip(car.compound, front / 2, car.tyre_front, v), rear * grip(car.compound, rear / 2, car.tyre_rear, v)


def resists(car: Runner, v, fast=False):
    front, rear = loads(car, v, 0.0, fast)
    return 0.5 * AIR * np.asarray(v) ** 2 * (car.drag - (car.slip if fast else 0.0)) + rolling(v) * (front + rear) - car.jet * np.cos(np.radians(car.jet_up))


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


def pushes(car: Runner, v, fast=False):
    """N at the road, whatever is less of what the engine gives and the tyres hold; with the shift of weight that the push itself causes."""
    v = np.maximum(np.asarray(v, float), 0.5)
    watts, gear = engine_power(car, v)
    push = compiled.pushes(car, v, fast, watts)
    if push is not None:
        return push, gear
    wants = watts * car.passes / v
    ax = np.zeros_like(v)
    for _ in range(12):
        front, rear = holds(car, v, ax, fast)
        front, rear = front * car.held, rear * car.held
        if car.drive == 'all':
            got = np.minimum(wants, rear + np.minimum(front, rear * car.split / (1 - car.split)))
        else:
            got = np.minimum(wants, rear if car.drive == 'rear' else front)
        push = got
        ax = 0.5 * ax + 0.5 * (push - resists(car, v, fast)) / car.mass
    return push, gear


def shares(car: Runner, v, fast=False, *, boost=True) -> dict:
    """What drives a hybrid flat out at speed ``v``: N at the road from each axle, and W out of the battery (less than nothing when it is charged).

    Without ``boost`` the battery stays out of it: the motors only get what the exhaust gives, and what the motor at the gearbox can make of power that the rear tyres could not hold."""
    v = np.maximum(np.asarray(v, float), 0.5)
    watts, gear = engine_power(car, v)
    full = car.power if car.curve is None else float(np.max(car.curve[1]))
    made = car.made * np.clip(watts / full, 0, 1)  # as much gas as the engine burns
    able = np.where(v <= car.motors_end, np.minimum(car.motors, car.motors_torque / car.tyre_front.rolling * v / GEARS), 0.0)  # W at the shafts
    out = car.battery_out if boost else 0.0
    found = compiled.shares(car, v, fast, watts, made, out, GOOD, GEARS)
    if found is not None:
        return {**dict(zip(('rear', 'front', 'draw', 'motor', 'mate', 'engine'), found)), 'gear': gear, 'made': made}
    ax = np.zeros_like(v)
    for _ in range(14):
        front, rear = holds(car, v, ax, fast)
        front, rear = front * car.held, rear * car.held
        if car.drive == 'all':  # shafts to the front wheels, and then no motors there
            rear = rear + np.minimum(front, rear * car.split / (1 - car.split))
        rests = rear * v / car.passes - watts  # W at the gearbox that the rear tyres could still take
        spare = np.minimum(np.maximum(-rests, 0), car.mate) * GOOD  # electricity from what they can't
        first = np.minimum(able, front * v / GEARS)
        mover = np.minimum(first, (out + made + spare) * GOOD)  # the front motors come first: their tyres have grip to give away
        helps = np.minimum(np.minimum(car.mate, np.maximum(rests, 0)), np.maximum(out + made - mover / GOOD, 0) * GOOD)
        push_r = np.minimum((watts + helps) * car.passes / v, rear)
        push_f = mover * GEARS / v
        ax = 0.5 * ax + 0.5 * (push_r + push_f - resists(car, v, fast)) / car.mass
    draw = np.maximum(mover / GOOD + helps / GOOD - made - spare, -car.battery_in)
    return {'rear': push_r, 'front': push_f, 'gear': gear, 'draw': draw, 'motor': mover, 'mate': helps + spare / GOOD, 'made': made, 'engine': np.minimum(watts, rear * v / car.passes + spare / GOOD)}


def heats_cells(car: Runner, watts):
    """W that the cells turn into heat while the battery gives or takes ``watts``."""
    return LOSES * np.asarray(watts, float) ** 2 / max(car.battery_out, 1.0)


def inertia(car: Runner, gear):
    """Factor on the mass for everything that turns."""
    wheels = 0.030
    if not car.gears:
        return 1 + wheels + 0.02
    return 1 + wheels + car.spin * (np.asarray(car.gears)[gear] / car.tyre_rear.rolling) ** 2 / car.mass


def brakes(car: Runner, v, fast=False):
    """m/s2 of the hardest braking: ABS keeps all four tyres near their best."""
    v = np.asarray(v, float)
    found = None if fast else compiled.limits(car, v, bends=False)
    if found is not None:
        return found
    ax = np.full(v.shape, -10.0)
    air = 0.5 * AIR * v**2 * (car.drag + car.brake_area)
    for _ in range(12):
        front, rear = holds(car, v, ax, fast)
        ax = 0.5 * ax - 0.5 * (0.94 * (front + rear) + air + rolling(v) * car.mass * G) / car.mass
    return -ax


def top_speed(car: Runner, fast=True) -> float:
    """m/s where the push that is left is nothing."""
    v = np.linspace(30, 240, 2101)
    if car.hybrid:  # for good, so with what the exhaust gives and without the battery
        way = shares(car, v, fast, boost=False)
        push = way['front'] + way['rear']
    else:
        push, _ = pushes(car, v, fast)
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


TABLE = np.concatenate([np.linspace(0.5, 40, 80), np.linspace(41, 180, 140)])  # m/s at which a sprint asks what the car can do


def _ahead(car: Runner, table, fast) -> dict:
    """m/s2 and W at every speed of ``table``, as lists."""
    draw = between = None
    if car.hybrid:
        strong, plain = shares(car, table, fast), shares(car, table, fast, boost=False)
        gear, with_, without = strong['gear'], strong['front'] + strong['rear'], plain['front'] + plain['rear']
        draw, between = strong['draw'], strong['front'] / car.mass
    else:
        with_, gear = pushes(car, table, fast)
        without = with_
    back = resists(car, table, fast)
    heavy = car.mass * inertia(car, gear)
    a_with, a_without = ((x - back) / heavy for x in (with_, without))
    return {k: x.tolist() for k, x in (('with', a_with), ('without', a_without), ('gear', np.asarray(gear, float)), ('back', back / car.mass), *((('draw', draw), ('between', between)) if draw is not None else ()))}


def sprint(car: Runner, *, to: float = 400.0, fast: bool = False, step: float = 0.004, last: float = 90.0) -> dict:
    """From standing, flat out: s and m to every round speed, and to 402 m. ``to`` in km/h: where it stops. A rocket burns from the start until its gas is gone."""
    if car.shafts:
        return _shafts(car).sprint(car, to=to, fast=fast)
    table = TABLE
    cold = _ahead(replace(car, jet=0.0) if car.jet else car, table, fast)
    lit = _ahead(car, table, fast) if car.jet else cold
    speeds, warms = table.tolist(), LOSES / max(car.battery_out, 1.0)

    def at(key):
        row = (lit if t < car.jet_for else cold)[key]
        return row[i] + (row[i + 1] - row[i]) * w
    draw = car.hybrid
    v, x, t, wait, now, full, left = 0.0, -car.launch, 0.0, 0.0, 0, 0.35, car.battery
    out = {'speed': {}, 'far': {}, 'trace': []}
    warm = 0.0  # J of heat in the cells
    clock = None
    while t < last and v * 3.6 < to:
        i = min(max(int((v - 0.5) * 2) if v < 40 else 79 + int(v - 40), 0), 218)  # where v lies in the table
        w = min(max((v - speeds[i]) / (speeds[i + 1] - speeds[i]), 0.0), 1.0)
        a = at('with' if left > 0 else 'without')
        g = int(at('gear'))
        if g > now:
            now, wait = g, car.shift
        if car.lag and full < 1:
            full = min(1.0, full + step / car.lag * (1.1 - full) * 2)
            a = min(a, (a + at('back')) * max(full, 0.35) if v > 15 else a)
        coasting = wait > 0
        if coasting:
            wait -= step
            a = -at('back') + (at('between') if draw and left > 0 else 0.0)  # front motors go on pushing
        if left > 0 and draw:
            watts = at('draw')
            left = min(left - watts * step, car.battery)
            warm += warms * watts**2 * step
        if car.jet_gas:
            a *= car.mass / (car.mass - car.jet_gas * min(t / car.jet_for, 1.0))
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
    if car.hybrid:
        out.update(left=left / max(car.battery, 1.0), used=car.battery - left, warmer=warm / max(car.battery_kg * WARMS, 1.0))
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
    found = None if np.any(ax) else compiled.limits(car, v, bends=True)
    if found is not None:
        return found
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


def _shafts(car: Runner):
    from . import turbo
    return turbo


def _tables(car: Runner):
    """What a lap asks for again and again, over the speed."""
    table = np.linspace(1.0, 160.0, 160)
    side, brake = LAPS * corners(car, table), LAPS * brakes(car, table)
    back = resists(car, table)
    need = table**2  # speed at which side(v) = v^2 k
    return table, side, brake, back, np.minimum.accumulate(side / need)


def lap(car: Runner, s: np.ndarray, bend: np.ndarray, *, detail: bool = False, last: bool = False):
    """Seconds round a closed track: ``s`` (m) along it, ``bend`` (1/m) at each point. As fast as the tyres allow in every bend, braking as late and pushing as early as they allow in between.
    A hybrid ends the lap with as much in its battery as it began with, so that it can do it again; ``last``: it may empty it instead."""
    if car.hybrid:
        out = _shafts(car).lap(car, s, bend, last=last) if car.shafts else _hybrid_lap(car, s, bend, last)
        return out if detail else out['time']
    table = np.linspace(1.0, 160.0, 160)
    side, brake = LAPS * corners(car, table), LAPS * brakes(car, table)
    push, gear = pushes(car, table)
    back = resists(car, table)
    heavy = car.mass * inertia(car, gear)
    speed_front, speed_rear = holds(car, table)
    able = LAPS * (speed_rear if car.drive == 'rear' else speed_front if car.drive == 'front' else speed_front + speed_rear) / car.mass
    k = np.abs(bend)
    most = table[-1]
    need = table**2  # speed at which side(v) = v^2 k
    ratio = side / need  # falls with speed: the bend that each speed still holds
    ratio = np.minimum.accumulate(ratio)
    limit = np.interp(-k, -ratio, table)
    limit = np.minimum(np.where(k < ratio[-1], most, limit), car.lap_top)
    n, ds = len(s), np.diff(np.append(s, s[-1] + (s[1] - s[0])))
    start = int(np.argmin(limit))
    order = [(start + i) % n for i in range(n + 1)]
    none = np.zeros_like(table)
    drive = compiled.drive(limit, k, ds, SLIPS, (side, brake, back / heavy, none, able, none, push / heavy, none, push / heavy))
    def plain() -> np.ndarray:
        lim, kk, dd = limit.tolist(), k.tolist(), ds.tolist()
        tb = [x.tolist() for x in (side, brake, push / heavy, back / heavy, able)]

        def at(row, x):
            i = min(max(int(x) - 1, 0), 158)
            return row[i] + (row[i + 1] - row[i]) * (x - table[i])
        vs = limit.tolist()
        for a, b in zip(order, order[1:]):  # forwards: pushing
            x = vs[a]
            ay, top = x * x * kk[a], at(tb[0], x)
            left = max(1 - (ay / max(top, 1e-6)) ** 2, 0.0) ** 0.5
            ahead = min(at(tb[2], x), at(tb[4], x) * left) - at(tb[3], x) - ay * SLIPS * 0.6
            new = max(x * x + 2 * ahead * dd[a], 1.0) ** 0.5
            vs[b] = min(new, lim[b]) if b != start or a == order[-2] else vs[b]
        vs[start] = lim[start]
        for a, b in zip(order[::-1], order[::-1][1:]):  # backwards: braking
            x = vs[a]
            ay, top = x * x * kk[a], at(tb[0], x)
            left = max(1 - (ay / max(top, 1e-6)) ** 2, 0.0) ** 0.5
            slow = at(tb[1], x) * left + at(tb[3], x) * (1 - left)
            vs[b] = min(vs[b], (x * x + 2 * slow * dd[b]) ** 0.5)
        return np.array(vs)
    v = drive(table[-1]) if drive else plain()
    after = np.roll(v, -1)
    t = 2 * ds / (v + after)
    if not detail:
        return float(t.sum())
    ax = (after**2 - v**2) / 2 / ds
    pushing = np.maximum(car.mass * ax + np.interp(v, table, back), 0) * v * (ax > -0.5)
    braking = np.maximum(-car.mass * ax - np.interp(v, table, back), 0) * v
    return {'time': float(t.sum()), 'v': v, 't': t, 'ax': ax, 'ay': v**2 * bend, 'push_j': float((pushing * t).sum()), 'brake_w': braking, 'duty': float((pushing * t).sum() / t.sum() / (car.power * car.passes)), 'fastest': float(v.max()), 'slowest': float(v.min())}


def _hybrid_lap(car: Runner, s, bend, last) -> dict:
    """A lap with motors. The battery helps below a certain speed, where a kilojoule gains the most, and that speed is the highest at which braking, exhaust and spare engine power give back all that was taken."""
    table, side, brake, back, ratio = _tables(car)
    strong, plain = shares(car, table), shares(car, table, boost=False)
    heavy = np.broadcast_to(car.mass * inertia(car, strong['gear']), table.shape)
    hold_f, hold_r = holds(car, table)
    if car.drive == 'all':
        hold_r = hold_f + hold_r
    k = np.abs(bend)
    limit = np.minimum(np.where(k < ratio[-1], table[-1], np.interp(-k, -ratio, table)), car.lap_top)
    n, ds = len(s), np.diff(np.append(s, s[-1] + (s[1] - s[0])))
    start = int(np.argmin(limit))
    order = [(start + i) % n for i in range(n + 1)]
    lim, kk, dd = limit.tolist(), k.tolist(), ds.tolist()
    t_side, t_brake, t_back = (x.tolist() for x in (side, brake, back / heavy))
    able = [(LAPS * h / car.mass).tolist() for h in (hold_f, hold_r)]
    ways = [[(w[e] / heavy).tolist() for e in ('front', 'rear')] for w in (plain, strong)]

    def drive(cut: float) -> np.ndarray:
        vs = list(lim)
        for a, b in zip(order, order[1:]):  # forwards: pushing
            x = vs[a]
            i = min(max(int(x) - 1, 0), 158)
            w = x - 1 - i
            ay, top = x * x * kk[a], t_side[i] + (t_side[i + 1] - t_side[i]) * w
            left = max(1 - (ay / max(top, 1e-6)) ** 2, 0.0) ** 0.5
            f, r = ways[1 if x < cut else 0]
            ahead = (min(f[i] + (f[i + 1] - f[i]) * w, (able[0][i] + (able[0][i + 1] - able[0][i]) * w) * left) + min(r[i] + (r[i + 1] - r[i]) * w, (able[1][i] + (able[1][i + 1] - able[1][i]) * w) * left)
                     - t_back[i] - (t_back[i + 1] - t_back[i]) * w - ay * SLIPS * 0.6)
            new = max(x * x + 2 * ahead * dd[a], 1.0) ** 0.5
            vs[b] = min(new, lim[b]) if b != start or a == order[-2] else vs[b]
        vs[start] = lim[start]
        for a, b in zip(order[::-1], order[::-1][1:]):  # backwards: braking
            x = vs[a]
            i = min(max(int(x) - 1, 0), 158)
            w = x - 1 - i
            ay, top = x * x * kk[a], t_side[i] + (t_side[i + 1] - t_side[i]) * w
            left = max(1 - (ay / max(top, 1e-6)) ** 2, 0.0) ** 0.5
            slow = (t_brake[i] + (t_brake[i + 1] - t_brake[i]) * w) * left + (t_back[i] + (t_back[i + 1] - t_back[i]) * w) * (1 - left)
            vs[b] = min(vs[b], (x * x + 2 * slow * dd[b]) ** 0.5)
        return np.array(vs)

    drive = compiled.drive(limit, k, ds, SLIPS, (side, brake, back / heavy, *(LAPS * h / car.mass for h in (hold_f, hold_r)), *(w[e] / heavy for w in (plain, strong) for e in ('front', 'rear')))) or drive

    def account(v, cut) -> dict:
        after = np.roll(v, -1)
        t = 2 * ds / (v + after)
        ax = (after**2 - v**2) / 2 / ds
        force = np.interp(v, table, heavy) * ax + np.interp(v, table, back)
        on = force > 0
        see = lambda key: np.where(v < cut, np.interp(v, table, strong[key]), np.interp(v, table, plain[key]))  # noqa: E731
        share = np.clip(np.maximum(force, 0) / np.maximum(see('front') + see('rear'), 1.0), 0, 1)
        draw = see('draw') * share
        braking = np.maximum(-car.mass * ax - np.interp(v, table, back), 0) * v
        load_f, load_r = loads(car, v, ax)
        lean = load_f / np.maximum(load_f + load_r, 1.0)  # what ABS leaves to the front
        room = car.battery_in / GOOD
        torque = np.where(v <= car.motors_end, np.minimum(car.motors, car.motors_torque / car.tyre_front.rolling * v), 0.0)
        got_f = np.minimum(np.minimum(torque, braking * lean * 0.9 * GEARS), room)
        got_r = np.minimum(np.minimum(car.mate, braking * (1 - lean) * 0.9 * car.passes), np.maximum(room - got_f, 0))
        flow = np.where(on, draw, -(got_f + got_r) * GOOD)  # W out of the battery
        return {'t': t, 'ax': ax, 'force': force, 'share': share, 'flow': flow, 'braking': braking, 'got_f': got_f / GEARS, 'got_r': got_r / car.passes, 'motor': np.where(on, see('motor') * share, got_f), 'mate': np.where(on, see('mate') * share, got_r),
                'engine': np.where(on, see('engine') * share, 0.0), 'made': np.where(on, see('made') * share, 0.0), 'left': float(-(flow * t).sum())}

    cut, low, high = float(table[-1]), 0.0, float(table[-1])
    v = drive(cut)
    q = account(v, cut)
    allowed = -car.battery if last else 0.0
    for _ in range(5):  # J given back below what was taken: help only up to a lower speed
        taken = float((np.maximum(q['flow'], 0) * q['t']).sum())
        if abs(q['left'] - allowed) < 0.01 * max(taken, 1e3) or (q['left'] > allowed and cut >= high):
            break
        low, high = (cut, high) if q['left'] > allowed else (low, cut)
        used = np.maximum(q['flow'] * q['t'], 0) - np.where((q['force'] > 0), np.interp(v, table, plain['draw']) * q['share'] * q['t'], 0)
        rank = np.argsort(v)
        total = np.cumsum(np.where(v < cut, np.maximum(used, 0), 0)[rank])
        want = total[-1] + q['left'] - allowed
        guess = float(np.interp(want, total, v[rank])) if want < total[-1] else 0.5 * (cut + high)
        cut = float(np.clip(guess, low + 0.02 * (high - low), high))
        v = drive(cut)
        q = account(v, cut)
    t, whole = q['t'], float(q['t'].sum())
    held = np.cumsum(-(q['flow'] * t))
    cells = heats_cells(car, q['flow'])
    mean = lambda x: float((x * t).sum() / whole)  # noqa: E731
    return {'time': whole, 'v': v, 't': t, 'ax': q['ax'], 'ay': v**2 * bend, 'push_j': float((q['engine'] * t).sum() * car.passes), 'brake_w': q['braking'], 'regen_front_w': q['got_f'], 'regen_rear_w': q['got_r'],
            'duty': float((q['engine'] * t).sum() / whole / car.power), 'fastest': float(v.max()), 'slowest': float(v.min()), 'cut': cut, 'left': q['left'], 'swing': float(max(held.max(), 0.0) - min(held.min(), 0.0)), 'flow': q['flow'], 'cells_w': mean(cells),
            'machines_w': mean((q['motor'] + q['mate']) * (1 / GOOD - 1) + q['made'] * 0.07), 'motor_rms': mean(q['motor'] ** 2) ** 0.5, 'mate_rms': mean(q['mate'] ** 2) ** 0.5, 'made_j': float((q['made'] * t).sum()), 'regen_j': float(((q['got_f'] * GEARS + q['got_r'] * car.passes) * GOOD * t * (q['force'] <= 0)).sum()),
            'used_j': float((np.maximum(q['flow'], 0) * t).sum())}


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


def there_and_back(car: Runner, *, record: bool = True) -> dict:
    """0 to 400 km/h and back to standing; when a car never gets there, the seconds grow smoothly with what is missing. A search needs no ``record`` of the speeds on the way."""
    rows = None if record or car.jet or car.shafts else _ahead(car, TABLE, False)
    quick = rows and compiled.sprint(car, TABLE, [rows.get(key, np.zeros(len(TABLE))) for key in ('with', 'without', 'gear', 'back', 'draw', 'between')], LOSES)
    if quick is not None:
        up, v, left, warm = (float(q) for q in quick)
        run = {'v': v, 'speed': {400: up} if up > 0 else {}, 'left': left / max(car.battery, 1.0), 'warmer': warm / max(car.battery_kg * WARMS, 1.0)}
        t = stop(car, 400 / 3.6)[0]
        return {'time': up + t if up > 0 else 60.0 + (400 - v * 3.6) * 0.5, 'up': up if up > 0 else np.inf, 'down': t if up > 0 else np.inf, 'run': run}
    run = sprint(replace(car, launch=0.0), to=400.001, fast=False)
    if 400 in run['speed']:
        t, x = stop(car, 400 / 3.6)
        return {'time': run['speed'][400] + t, 'up': run['speed'][400], 'down': t, 'far': run['far'][400] + x, 'run': run}
    return {'time': 60.0 + (400 - run['v'] * 3.6) * 0.5, 'up': np.inf, 'down': np.inf, 'far': np.inf, 'run': run}
