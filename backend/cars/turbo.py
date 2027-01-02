"""Turbochargers that take their time: what their shafts do while a car drives, and what an electric motor on them changes.

``road`` knows turbo lag as one fixed time at a standing start, and its laps give an engine its full power at once. Here every shaft has the inertia of its wheels, and its speed follows from what the turbine gives, what the compressor takes and what a motor adds.
The engine is a map from Mirum's own engine simulator (``charted``): power, air and exhaust temperature over speed, pressure before the cylinders and pressure before the turbines. The lap is driven as ``road`` drives it, with the same tyres, brakes, front motors and battery; only the engine's push is what the plenum holds at that moment.

Turbines swallow by the ellipse law, and their efficiency is a parabola over rim speed over gas speed. A compressor's pressure goes with the square of its speed and falls with flow. Two alike work side by side, and a ``small`` pair may stand in series with them: first in the exhaust, last in the air, until the large ones give enough by themselves.

The steps run through ``numba`` where that is installed, and as plain Python where it isn't, some hundred times slower."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import wraps

import numpy as np

from . import electric, motor, road
from .electric import GEARS, GOOD

try:
    from numba import njit
except ImportError:  # the same numbers, slowly
    def njit(f=None, **_):
        return f if f else lambda g: g

CP, CPX, R = 1005.0, 1180.0, 287.0
T1, P1 = 298.0, 0.98 * 1.013e5  # K and Pa before the compressor, behind its filter
COOLER = 1.04  # of its pressure that the air loses between compressor and cylinders
EX = 0.32 / 1.32
STEP = 0.010  # s
ROTOR = 1.7e-4 / 31e3  # a rotor of 44 mm and 68 mm length, 0.7 kg, for 5.2 Nm at 25 kPa in the gap
FILL = 0.03  # s in which a compressor evens out its own pressure and the plenum's, as far as its flow allows


@dataclass(frozen=True)
class Wheels:
    """One of two turbochargers alike. The defaults are the W18's as they are drawn."""
    radius: float = 0.056  # m of both wheels
    inertia: float = 1.063e-3  # kg m2 of a shaft with its wheels
    flow: float = 1.008  # kg/s of air through one compressor at full power
    lift: float = 0.7187  # J/kg that it puts in there, over the square of its rim speed
    good: float = 0.75  # its efficiency there
    turns: float = 0.72  # of the turbine at its best
    best: float = 0.66  # rim speed over the speed that the gas could reach, where that is
    throat: float = 1.0  # size of the turbine, over the one that gives the designed boost at full power with a tenth of the gas round it
    swallows: float = 1.6685e-4  # kg/s sqrt(K) / Pa of that one: gas through it, its heat, and the pressures before and behind it
    most: float = 8846.0  # rad/s that the turbine wheel stands
    kg: float = 20.6  # as the car weighs it, housings included

    def scaled(self, size: float, *, flow: float | None = None) -> 'Wheels':
        """Wheels of another diameter with the same rim speed: inertia with the fifth power, flow with the square."""
        return replace(self, radius=self.radius * size, inertia=self.inertia * size**5, flow=self.flow * size**2 if flow is None else flow, throat=self.throat * size**2, most=self.most / size, kg=3.0 * size + (self.kg - 3.0) * size**2.4)


@dataclass(frozen=True)
class Setup:
    wheels: Wheels = Wheels()
    small: Wheels | None = None
    drives: float = 0.0  # W of the motor on each large shaft
    makes: float = 0.0  # W that it takes back as a generator, each
    good: float = 0.93  # of both ways, inverter included
    full_torque: float = 6000.0  # rad/s up to which the motor is held to its torque and not to its power. 31 kW there are 5.2 Nm; Formula 1's 90 kW at 13,000 rad/s are 6.9 Nm from 4 kg
    rotor: float = ROTOR  # kg m2 for every W of the motor
    holds: float = 0.0  # of its greatest speed that a motor keeps a shaft at while the driver brakes or wants little
    target: float = 3.39e5  # Pa before the cylinders at full load
    back: float = 1.05e5  # Pa behind the turbines
    plenum: float = 0.035  # m3 between compressors and throttles
    cut: bool = False  # part load with cylinders that get no fuel, which keep the air moving, and not with the throttle
    spill: float = 0.50  # of a compressor's best flow that it goes on moving, in a circle, when the engine wants less
    fires: float = 0.0  # anti-lag: of the full gas flow, burning before the turbines while the driver brakes
    shared: bool = False  # the front motors give way to the ones on the shafts, and the battery stays as it is
    instant: bool = False  # no lag at all: the plenum always holds the target

    def numbers(self) -> np.ndarray:
        out = []
        for w in (self.wheels, self.small or self.wheels):
            size = w.throat * w.swallows
            out += [w.radius, w.inertia + (self.rotor * max(self.drives, self.makes) if w is self.wheels else 0.0), w.flow, w.lift, w.good, w.turns, w.best, size, w.most]
        return np.array([*out, float(self.small is not None), self.drives, self.makes, self.good, self.full_torque, self.holds, self.target, self.back, self.plenum, float(self.cut), self.spill, self.fires, float(self.instant), float(self.shared)])


BEFORE_CYLINDERS, BEFORE_TURBINES = (0.4e5, 0.7e5, 1.0e5, 1.5e5, 2.0e5, 2.6e5, 3.2e5, 3.6e5), (1.05e5, 1.4e5, 1.9e5, 2.5e5, 3.2e5, 4.0e5)


def mapped(data: dict) -> dict:
    """The map of a saved engine (``engine.json``): W, kg/s of air and K of exhaust over speed, pressure before the cylinders and pressure before the turbines. As ``engines.dyno`` runs it, with the burn of its own flame, the cams and mixture of its first tune and the spark at the knock limit, and its power as likely as ``motor.carded`` takes it. Some fifty seconds."""
    from engines import car, cycle, dyno, engine, friction, prove
    from engines.engine import Brief
    v, q, turbo, fuel = engine.read(data)
    brief = Brief(power=1.0, most=9e9, fuel=data['fuel'], grade=data.get('grade', 'supercar'), engines=1, car=replace(car.Car(), **data.get('car', {})))
    found, _ = prove.strict(v, q, turbo, brief, fuel)
    given = {**v, 'given': {'burn': float(np.ravel(found['chamber']['burn'])[0])}}
    sized = found['sized']
    tune = dyno.first_tune(given, 0, q, turbo, fuel, brief, sized, float(found['rpm'][0]))
    speeds = np.array([r for r in tune.rpm if r <= tune.limit * 1.001])
    pms, pxs = np.array(BEFORE_CYLINDERS), np.array(BEFORE_TURBINES)
    rpm, pm, px = (x.ravel() for x in np.meshgrid(speeds, pms, pxs, indexing='ij'))
    one = {k: np.broadcast_to(np.asarray(x)[0], len(rpm)) for k, x in v.items()}
    one.update(given=given['given'], pressure=np.maximum(pm / 1e5, 1.0))
    e = engine.chamber(one, q, turbo, fuel, brief)
    mixture, cam_in, cam_ex = (np.array([tune.at(k, r, 1.0) for r in rpm]) for k in ('mixture', 'intake_cam', 'exhaust_cam'))
    e.update(p_plenum=pm, p_back=px, boost=0 * px, mid_in=e['mid_in'] + cam_in, mid_ex=e['mid_ex'] + cam_ex, phi=mixture)  # without boost the cycle takes the pressure behind the valves as it is told
    c = cycle.run(engine.tables(e, q, 1.0), e, rpm, cycles=12)
    volume = np.pi / 4 * e['bore'] ** 2 * e['stroke'] * q.cylinders
    rub = {'bore': e['bore'], 'stroke': e['stroke'], 'cylinders': q.cylinders, 'pins': q.cylinders, 'seals': q.shafts, 'ratio': e['ratio'], 'inlet': pm / 1.013e5, 'lift': np.maximum(e['lift_in'], 1e-4), 'valves': 4 * q.cylinders,
           'cam_bearings': 2 * q.cylinders + 2 * q.spokes * q.shafts, 'follower': 'dlc', **{k: sized[k][0] for k in ('main', 'main_width', 'mains', 'pin')}, 'pin_width': sized['rod_width'][0]}
    watts = (c['imep'] - friction.fmep(rub, rpm)['all']) * volume * rpm / 120 * prove.band()['power']['middle']
    shape = (len(speeds), len(pms), len(pxs))
    flow = float(found['air'][0]) / 2  # kg/s through each of two
    hot, before, back = (float(x) for x in (found['cycle']['T_exhaust'][0], found['cycle']['p_exhaust'][0], found['chamber']['p_back'][0]))
    wheels = replace(Wheels().scaled(float(np.sqrt(flow / Wheels().flow))), flow=flow, throat=1.0, swallows=0.9 * 1.08 * flow * np.sqrt(hot) / np.sqrt(before**2 - back**2))
    return {'wheels': wheels, 'target': float(found['chamber']['p_plenum'][0]), 'hot': hot, 'rpm': speeds, 'pm': pms, 'px': pxs, 'power': watts.reshape(shape), 'air': (c['gas_in'] * q.cylinders * rpm / 120).reshape(shape), 'T': c['T_exhaust'].reshape(shape)}


@njit(cache=True)
def compressor(w, omega, flow):
    """(pressure ratio, W) of a compressor at ``omega`` with ``flow`` kg/s. ``w``: radius, inertia, flow, lift, efficiency ... as in ``Setup.numbers``."""
    u = omega * w[0]
    x = flow / w[2] * w[8] / max(omega, 1.0)
    psi = w[3] * (1.17 - 0.17 * x * x - (2.0 * (x - 1.08) ** 2 if x > 1.08 else 0.0))
    psi = max(psi, 0.05 * w[3])
    good = max(w[4] * (1.03 - 0.45 * (x - 0.9) ** 2), 0.25)
    work = psi * u * u
    return (1 + good * work / (CP * T1)) ** 3.5, work * flow


@njit(cache=True)
def turbine(w, omega, flow, T, ratio):
    """W that a turbine gives its shaft when it expands ``flow`` kg/s of ``T`` K by ``ratio``."""
    if ratio <= 1.0005:
        return 0.0
    drop = CPX * T * (1 - ratio**-EX)
    x = omega * w[0] / np.sqrt(2 * drop) / w[6] - 1
    return 0.97 * flow * drop * w[5] * max(1 - x * x, -0.5)


@njit(cache=True)
def chart(row, pms, pxs, pm, px):
    """Power, air and exhaust temperature, between the points of the map. ``row``: 3 x pressures before the cylinders x pressures before the turbines."""
    j = 0
    while j < len(pms) - 2 and pms[j + 1] < pm:
        j += 1
    h = 0
    while h < len(pxs) - 2 and pxs[h + 1] < px:
        h += 1
    u = (pm - pms[j]) / (pms[j + 1] - pms[j])
    w = (px - pxs[h]) / (pxs[h + 1] - pxs[h])
    a = row[:, j, h] * (1 - w) + row[:, j, h + 1] * w
    b = row[:, j + 1, h] * (1 - w) + row[:, j + 1, h + 1] * w
    return a[0] * (1 - u) + b[0] * u, a[1] * (1 - u) + b[1] * u, a[2] * (1 - u) + b[2] * u


# what is carried from step to step
OMEGA, PLENUM, BEFORE, GATE, OMEGA_S, DRAWN, MADE, EXTRA, PULLS = range(9)


@njit(cache=True)
def turn(z, q, row, pms, pxs, load, dt, spare):
    """The shafts go on for ``dt`` s. ``z``: their state; ``q``: ``Setup.numbers``; ``load``: of the power that is there, what the driver takes, 0 on the brakes; ``spare``: W that the battery has for the motors."""
    big, sm = q[0:9], q[9:18]
    two, drives, makes, good, torque_to, holds, target, back, volume, cut, spill, fires = q[18], q[19], q[20], q[21], q[22], q[23], q[24], q[25], q[26], q[27], q[28], q[29]
    on = load > 0.01
    held = min(z[PLENUM], target)
    if on:
        if cut > 0:
            _, air, T = chart(row, pms, pxs, held, z[BEFORE])
            T = load * T + (1 - load) * 450.0
        else:
            _, air, T = chart(row, pms, pxs, 0.25e5 + (held - 0.25e5) * load, z[BEFORE])
    else:
        _, air, T = chart(row, pms, pxs, 0.4e5, 1.05e5)
        air, T = 0.7 * air, 650.0
        if fires > 0:
            _, full, _ = chart(row, pms, pxs, target, 2.4e5)
            burnt = max(fires * full - air, 0.0)
            z[EXTRA] += burnt / 14.5 * dt
            air, T = air + burnt, 1300.0
    air = max(air, 0.01)
    omega, root = z[OMEGA], np.sqrt(T)
    gas = air * (1.08 if on else 1.02) / 2
    # the air
    least = spill * big[2] * omega / big[8]
    ratio, _ = compressor(big, omega, max(air / 2, least))
    out, need_small = ratio * P1 / COOLER, False
    if two > 0:
        need_small = on and out < 0.97 * target
        warm = 1 + (ratio**0.2857 - 1) / 0.72
        thick = ratio / warm  # the second stage breathes what the first has made dense and warm
        small_flow = max(air / 2 / (ratio / np.sqrt(warm)), 0.4 * sm[2] * z[OMEGA_S] / sm[8])
        more, takes_s = compressor(sm, z[OMEGA_S] / np.sqrt(warm), small_flow)
        takes_s *= ratio * np.sqrt(warm)
        if need_small or out < z[PLENUM]:
            out = max(out, out * more)
    rise = (out - z[PLENUM]) / FILL
    filling = volume / (R * 330.0)
    rise = max(rise, -air / filling)
    flow = (air + filling * rise) / 2
    limit = 1.25 * big[2] * max(omega / big[8], 0.25)  # no more goes through the wheel
    if flow > limit:
        flow = limit
        rise = (2 * flow - air) / filling
    z[PLENUM] = min(max(z[PLENUM] + rise * dt, 0.95e5), 1.02 * target)
    _, takes = compressor(big, omega, max(flow, least))
    drag = 1700.0 * (omega / 8846.0) ** 2 * (big[0] / 0.056) ** 2  # bearings and seals
    # the exhaust
    over_by = max(out / target, omega / (0.9995 * big[8])) - 1  # boost, or a shaft at its greatest speed: the gate holds whichever comes first
    enough = over_by > -0.005
    middle = np.sqrt((gas * root / big[7]) ** 2 + back * back)
    hottest, gives_s, z[BEFORE] = T, 0.0, middle
    if need_small:
        before, part = np.sqrt((gas * root / sm[7]) ** 2 + middle * middle), gas
        top = max(1.2 * held, 1.1 * middle)
        if before > top:  # a flap lets gas past the small turbine
            before, part = top, sm[7] * np.sqrt(top * top - middle * middle) / root
        gives_s = turbine(sm, z[OMEGA_S], part, T, before / middle)
        hottest = T - gives_s / (gas * CPX)
        z[BEFORE] = before
    gives = turbine(big, omega, gas, hottest, middle / back)
    # the motor, and the gate that lets gas past the turbine when there is more than enough
    pulls = 0.0
    able = min(drives * min(omega / torque_to, 1.0), max(spare, 0.0) * good / 2)
    z[GATE] = 1.0
    ask = min(max((load - 0.85) / 0.1, 0.0), 1.0)  # the motor comes in when the driver wants nearly all that there is
    if on and enough:
        over = gives - takes - drag
        if over <= 0:
            pulls = min(-over, able) * ask
        else:
            back_to = min(over, makes)
            want = (takes + drag) * (1 - min(8 * over_by, 0.1)) + back_to
            low, high = 0.2, 1.0
            for _ in range(14):
                some = 0.5 * (low + high)
                p = np.sqrt((some * gas * root / big[7]) ** 2 + back * back)
                if turbine(big, omega, some * gas, hottest, p / back) > want:
                    high = some
                else:
                    low = some
            z[GATE], middle = high, p
            z[BEFORE] = p
            gives, pulls = min(want, gives), -back_to
    elif on:
        pulls = able * ask
    if pulls >= 0 and omega < holds * big[8]:  # what it takes to stay at that speed
        pulls = max(pulls, min(able, max(takes + drag - gives, 0.0)))
    z[PULLS] = 2 * (pulls / good if pulls > 0 else pulls * good)
    z[DRAWN] += max(z[PULLS], 0.0) * dt
    z[MADE] += max(-z[PULLS], 0.0) * dt
    omega += (gives - takes - drag + pulls) / (big[1] * max(omega, 400.0)) * dt
    z[OMEGA] = min(max(omega, 300.0), big[8])
    if two > 0:
        if not need_small:
            takes_s = 0.05 * sm[2] * (z[OMEGA_S] * sm[0]) ** 2  # it turns along in a bypass
            gives_s = 0.0
        z[OMEGA_S] = min(max(z[OMEGA_S] + (gives_s - takes_s) / (sm[1] * max(z[OMEGA_S], 1500.0)) * dt, 800.0), sm[8])


@njit(cache=True)
def _ready(z, q, row, pms, pxs, full):
    """W at the crankshaft that the plenum's pressure gives now."""
    return full if q[30] > 0 else chart(row, pms, pxs, min(z[PLENUM], q[24]), z[BEFORE])[0]


@njit(cache=True)
def _round(z, q, rows, pms, pxs, order, lim, bend, ds, tabs, cut, spare, passes, heavy, trace):
    """Once round the track, forwards, with the shafts' state. ``lim``: m/s that bends and the brakes ahead allow. ``tabs``: over whole m/s, side, back, hold front, hold rear, front and rear push without and with the battery, the engine's whole power; all but the last in m/s2."""
    n = len(order) - 1
    v = np.empty(n + 1)
    x = lim[order[0]]
    for m in range(n):
        a, b = order[m], order[m + 1]
        v[m] = x
        i = min(max(int(x) - 1, 0), 158)
        w = x - 1 - i
        at = tabs[:, i] + (tabs[:, i + 1] - tabs[:, i]) * w
        ay = x * x * bend[a]
        left = np.sqrt(max(1 - (ay / max(at[0], 1e-6)) ** 2, 0.0))
        slide = ay * road_SLIPS * 0.6
        plus = x < cut
        front = min(at[6] if plus else at[4], at[2] * left)
        watts = _ready(z, q, rows[i], pms, pxs, at[8])
        if plus and q[31] > 0:
            front = max(front - max(z[PULLS], 0.0) * 0.91 / x / (heavy[i] + (heavy[i + 1] - heavy[i]) * w), 0.0)
        here = heavy[i] + (heavy[i + 1] - heavy[i]) * w
        able = max(watts, 0.0) * passes / x / here
        most = min(at[7] if plus else at[5], at[3] * left)  # with what tyres hold
        rear = min(most, able)
        new = np.sqrt(max(x * x + 2 * (front + rear - at[1] - slide) * ds[a], 1.0))
        load = 1.0
        if new > lim[b]:
            new = lim[b]
            needs = (new * new - x * x) / 2 / ds[a] + at[1] + slide  # m/s2 that the wheels have to push
            load = 0.0 if needs <= 0 else min(needs * rear / max(front + rear, 1e-9) / max(able, 1e-9), 1.0)
        else:
            load = min(rear / max(able, 1e-9), 1.0)
        t = 2 * ds[a] / (x + new)
        steps = max(int(np.ceil(t / STEP)), 1)
        for _ in range(steps):
            turn(z, q, rows[i], pms, pxs, load, t / steps, spare)
        if trace is not None:
            trace[a, 0], trace[a, 1], trace[a, 2], trace[a, 3], trace[a, 4], trace[a, 5], trace[a, 6], trace[a, 7], trace[a, 8] = x, t, load, z[OMEGA], z[PLENUM], z[BEFORE], z[PULLS], able, at[8] * passes / x / here
        x = new
    v[n] = x
    return v


road_SLIPS = road.SLIPS


@njit(cache=True)
def _brakes(order, limit, bend, ds, side, brake, back):
    """m/s at every point that leaves room to brake for what comes."""
    v = limit.copy()
    for m in range(len(order) - 1, 0, -1):
        a, b = order[m], order[m - 1]
        x = v[a]
        i = min(max(int(x) - 1, 0), 158)
        w = x - 1 - i
        ay, top = x * x * bend[a], side[i] + (side[i + 1] - side[i]) * w
        left = np.sqrt(max(1 - (ay / max(top, 1e-6)) ** 2, 0.0))
        slow = (brake[i] + (brake[i + 1] - brake[i]) * w) * left + (back[i] + (back[i + 1] - back[i]) * w) * (1 - left)
        v[b] = min(v[b], np.sqrt(x * x + 2 * slow * ds[b]))
    return v


def _speeds(car: road.Runner, table, gear):
    """rpm at each of ``table``'s speeds, in the gear that gives the most with full boost."""
    return np.maximum(table / car.tyre_rear.rolling * 30 / np.pi * np.asarray(car.gears)[gear], 0.62 * car.curve[0][-1])


def charted(m: dict, rpm, lost=0.0) -> np.ndarray:
    """The engine's map at the speeds ``rpm``: speeds x 3 x pressures before the cylinders x pressures before the turbines. ``lost``: W that hang on its shaft besides, like a fan's."""
    k = np.interp(rpm, m['rpm'], np.arange(len(m['rpm'])))
    i = np.minimum(k.astype(int), len(m['rpm']) - 2)
    w = (k - i)[:, None, None]
    out = np.stack([m[q][i] * (1 - w) + m[q][i + 1] * w for q in ('power', 'air', 'T')], axis=1)
    out[:, 0] -= lost
    return np.ascontiguousarray(out)


def start(q, omega=0.6) -> np.ndarray:
    z = np.zeros(9)
    z[OMEGA], z[PLENUM], z[BEFORE], z[GATE], z[OMEGA_S] = omega * q[8], 1.5e5, 1.5e5, 1.0, omega * q[17]
    return z


_DRIVEN: dict = {}


def _once(drive):
    """Keeps the last few laps and sprints: a car that is held against several answers of its air at top speed drives the same lap every time."""
    @wraps(drive)
    def f(car, *args, **more):
        key = (drive.__name__, replace(car, slip=0.0, keeps=0.0, down_fast=None) if not more.get('fast') else car, *(id(a) for a in args), *sorted(more.items()))
        if key not in _DRIVEN:
            if len(_DRIVEN) > 12:
                _DRIVEN.clear()
            _DRIVEN[key] = drive(car, *args, **more), args  # with the track, so that its id stays its own
        return dict(_DRIVEN[key][0])
    return f


@_once
def lap(car: road.Runner, s, bend, *, detail=False, last=False) -> dict:
    """``road.lap`` of a hybrid with turbochargers that take their time (``car.shafts``), and with their motors on the same battery."""
    setup, m = car.shafts.setup, car.shafts.map
    q = setup.numbers()
    table, side, brake, back, ratio = road._tables(car)
    strong, plain = road.shares(car, table), road.shares(car, table, boost=False)
    heavy = np.broadcast_to(car.mass * road.inertia(car, strong['gear']), table.shape).astype(float)
    hold_f, hold_r = road.holds(car, table)
    k = np.abs(np.asarray(bend, float))
    limit = np.minimum(np.where(k < ratio[-1], table[-1], np.interp(-k, -ratio, table)), car.lap_top)
    n, ds = len(s), np.diff(np.append(s, s[-1] + (s[1] - s[0])))
    first = int(np.argmin(limit))
    order = np.array([(first + i) % n for i in range(n + 1)])
    lim = _brakes(order, limit, k, ds, side, brake, back / heavy)
    full = np.interp(_speeds(car, table, strong['gear']), car.curve[0], car.curve[1])
    rows = car.shafts.rows(car, _speeds(car, table, strong['gear']))
    more = {}
    for name, w in (('plain', plain), ('strong', strong)):  # what the tyres hold, whatever the engine gives: with full power the table may hold less than that
        more[name] = np.where(w['rear'] < np.minimum(hold_r, 1e12) - 1.0, np.where(w['rear'] * table / car.passes >= 0.995 * full, 1e9, w['rear']), w['rear'])
    tabs = np.ascontiguousarray(np.stack([side, back / heavy, road.LAPS * hold_f / car.mass, road.LAPS * hold_r / car.mass, plain['front'] / heavy, more['plain'] / heavy, strong['front'] / heavy, more['strong'] / heavy, full]))
    pms, pxs = np.asarray(m['pm'], float), np.asarray(m['px'], float)
    z = start(q)
    trace = np.zeros((n, 9))

    def drive(cut, rounds):
        nonlocal z
        for _ in range(rounds):
            z[[DRAWN, MADE, EXTRA]] = 0.0
            v = _round(z, q, rows, pms, pxs, order, lim, k, ds, tabs, cut, 1e9, car.passes, heavy, trace)
        out = np.empty(n)
        out[order[:-1]] = v[:-1]
        return out

    def account(v, cut):
        after = np.roll(v, -1)
        t = 2 * ds / (v + after)
        ax = (after**2 - v**2) / 2 / ds
        force = np.interp(v, table, heavy) * ax + np.interp(v, table, back)
        on = force > 0
        see = lambda key: np.where(v < cut, np.interp(v, table, strong[key]), np.interp(v, table, plain[key]))  # noqa: E731
        rear = np.minimum(see('rear'), trace[:, 7] * np.interp(v, table, heavy))
        share = np.clip(np.maximum(force, 0) / np.maximum(see('front') + rear, 1.0), 0, 1)
        draw = see('draw') * share
        if setup.shared:
            draw = np.where(v < cut, np.maximum(draw - np.maximum(trace[:, 6], 0), np.minimum(draw, 0)), draw)
        braking = np.maximum(-car.mass * ax - np.interp(v, table, back), 0) * v
        load_f, load_r = road.loads(car, v, ax)
        lean = load_f / np.maximum(load_f + load_r, 1.0)
        room = (car.battery_in + np.maximum(trace[:, 6], 0)) / GOOD  # what the shafts take need not go through the battery
        torque = np.where(v <= car.motors_end, np.minimum(car.motors, car.motors_torque / car.tyre_front.rolling * v), 0.0)
        got_f = np.minimum(np.minimum(torque, braking * lean * 0.9 * GEARS), room)
        flow = np.where(on, draw, -got_f * GOOD) + trace[:, 6]
        return {'t': t, 'ax': ax, 'force': force, 'share': share, 'flow': flow, 'braking': braking, 'got_f': got_f / GEARS, 'motor': np.where(on, see('motor') * share, got_f), 'engine': np.where(on, rear * share * v / car.passes, 0.0), 'left': float(-(flow * t).sum())}

    allowed = -car.battery if last else 0.0
    cut, low, high = float(table[-1]), 0.0, float(table[-1])
    v = drive(cut, 2)
    a = account(v, cut)
    for _ in range(9):  # the front motors help up to the speed at which the battery ends as it began
        taken = float((np.maximum(a['flow'], 0) * a['t']).sum())
        if abs(a['left'] - allowed) < 0.004 * max(taken, 1e5) or (a['left'] > allowed and cut >= high):
            break
        low, high = (cut, high) if a['left'] > allowed else (low, cut)
        used = np.where(v < cut, np.maximum(a['flow'] * a['t'], 0), 0)
        rank = np.argsort(v)
        total = np.cumsum(used[rank])
        want = total[-1] + a['left'] - allowed
        guess = float(np.interp(want, total, v[rank])) if 0 < want < total[-1] else 0.5 * (low + high)
        cut = float(np.clip(guess, low + 0.03 * (high - low), high - 0.03 * (high - low) if high < table[-1] else high))
        v = drive(cut, 2)
        a = account(v, cut)
    t, whole = a['t'], float(a['t'].sum())
    held, cells, mean = np.cumsum(-(a['flow'] * t)), road.heats_cells(car, a['flow']), lambda x: float((x * t).sum() / whole)
    return {'time': whole, 'v': v, 't': t, 'ax': a['ax'], 'ay': v**2 * bend, 'push_j': float((a['engine'] * t).sum() * car.passes), 'brake_w': a['braking'], 'regen_front_w': a['got_f'], 'regen_rear_w': 0 * v, 'duty': float((a['engine'] * t).sum() / whole / car.power),
            'fastest': float(v.max()), 'slowest': float(v.min()), 'cut': cut, 'left': a['left'], 'swing': float(max(held.max(), 0.0) - min(held.min(), 0.0)), 'flow': a['flow'], 'cells_w': mean(cells),
            'machines_w': mean(a['motor'] * (1 / GOOD - 1)) + mean(np.abs(trace[:, 6])) * 0.07, 'motor_rms': mean(a['motor'] ** 2) ** 0.5, 'mate_rms': 0.0, 'made_j': float(z[MADE]), 'drawn_j': float(z[DRAWN]), 'extra_kg': float(z[EXTRA]), 'regen_j': float((a['got_f'] * GEARS * GOOD * t * (a['force'] <= 0)).sum()),
            'used_j': float((np.maximum(a['flow'], 0) * t).sum()), 'turbo_rms': mean(trace[:, 6] ** 2) ** 0.5 / 2, **({'trace': trace.copy()} if detail else {})}


def settled(setup: Setup, m: dict, rpm, *, load=1.0) -> dict:
    """The engine at full load for good, without its motors' help: W, Pa before the cylinders and before the turbines, share of the gas through the turbines, share of the shafts' greatest speed."""
    q = replace(setup, drives=0.0, makes=0.0, instant=False).numbers()
    pms, pxs, out = np.asarray(m['pm'], float), np.asarray(m['px'], float), []
    for row in charted(m, np.asarray(rpm, float)):
        z, seen = start(q, 0.97), []
        z[PLENUM] = setup.target
        _stand(z, q, row, pms, pxs, load, 2500)
        for _ in range(60):
            _stand(z, q, row, pms, pxs, load, 1)
            seen.append([_ready(z, q, row, pms, pxs, 0.0), min(z[PLENUM], setup.target), z[BEFORE], z[GATE], z[OMEGA] / q[8]])
        out.append(np.mean(seen, axis=0))
    found = dict(zip(('power', 'pm', 'px', 'gate', 'omega'), np.array(out).T))
    rows = charted(m, np.asarray(rpm, float))
    found['T'] = np.array([chart(r, pms, pxs, a, b)[2] for r, a, b in zip(rows, found['pm'], found['px'])])
    return found


@njit(cache=True)
def _stand(z, q, row, pms, pxs, load, steps):
    for _ in range(steps):
        turn(z, q, row, pms, pxs, load, STEP, 0.0)


def wakes(setup: Setup, m: dict, rpm: float, omega: float, *, to=0.95, battery=1e9) -> float:
    """s from ``omega`` (of the greatest speed) until the plenum holds ``to`` of the boost, throttle open, engine held at ``rpm``."""
    q = setup.numbers()
    row, z, t = charted(m, np.array([rpm]))[0], start(q, omega), 0.0
    pms, pxs = np.asarray(m['pm'], float), np.asarray(m['px'], float)
    z[PLENUM] = z[BEFORE] = 1.1e5
    while t < 15 and z[PLENUM] - 1e5 < to * (setup.target - 1e5):
        turn(z, q, row, pms, pxs, 1.0, 0.005, battery)
        t += 0.005
    return t


@njit(cache=True)
def _sprint(z, q, rows, pms, pxs, tabs, gears, back_only, heavy, passes, shift, battery, warms, to, trace):
    """Flat out from standing. ``tabs``: over ``road.TABLE``: front and rear push with and without battery in N, what holds the car back in N, W out of the battery, the engine's whole power."""
    v, t, x, wait, now, left, warm, up, n = 0.0, 0.0, 0.0, 0.0, 0, battery, 0.0, -1.0, 0
    dt = 0.004
    while t < 90.0:
        i = min(max(int((v - 0.5) * 2) if v < 40 else 79 + int(v - 40), 0), tabs.shape[1] - 2)
        lo, hi = back_only[i], back_only[i + 1]
        w = min(max((v - lo) / (hi - lo), 0.0), 1.0)
        at = tabs[:, i] + (tabs[:, i + 1] - tabs[:, i]) * w
        front, rear = (at[0], at[1]) if left > 0 else (at[2], at[3])
        if left > 0 and q[31] > 0:
            front = max(front - max(z[PULLS], 0.0) * 0.91 / max(v, 1.0), 0.0)
        watts = max(_ready(z, q, rows[i], pms, pxs, at[6]), 0.0)
        able = watts * passes / max(v, 0.5) if v > 15 else 1e9  # the clutch slips below that, and the tyres decide
        if gears[i] > now:
            now, wait = gears[i], shift
        push, load = min(rear, able), min(rear / max(able, 1e-9), 1.0)
        if v <= 15:
            load = 0.8
        coasts = wait > 0
        if coasts:
            wait -= dt
            push = 0.0
            load = 0.9  # cylinders are cut for a moment and the air keeps going
        if left <= 0 and at[5] > 0:
            front = at[2]
        a = (front + push - at[4]) / (heavy[i] + (heavy[i + 1] - heavy[i]) * w)
        turn(z, q, rows[i], pms, pxs, load, dt, 1e9)
        draw = (at[5] if left > 0 else 0.0) + z[PULLS]
        left = min(left - draw * dt, battery)
        warm += warms * draw**2 * dt
        v2 = max(v + a * dt, 0.0)
        x += (v + v2) / 2 * dt
        t += dt
        if n < len(trace):
            trace[n, 0], trace[n, 1], trace[n, 2], trace[n, 3], trace[n, 4], trace[n, 5], trace[n, 6] = t, v2, z[OMEGA], z[PLENUM], load, z[PULLS], x
            n += 1
        v = v2
        if v >= to:
            up = t
            break
        if a < 0.004 and v > 20 and not coasts:
            break
    return up, v, x, left, warm, n


@_once
def sprint(car: road.Runner, *, to: float = 400.0, fast: bool = False, awake: float | None = None) -> dict:
    """``road.sprint`` with the shafts' own speed. ``awake``: of their greatest speed at the start; by default 0.5 for plain ones, which a launch control brings up with late sparks, and whole for those with motors."""
    setup, m, table = car.shafts.setup, car.shafts.map, road.TABLE
    q = setup.numbers()
    strong, plain = road.shares(car, table, fast), road.shares(car, table, fast, boost=False)
    gear = strong['gear']
    rpm = _speeds(car, table, gear)
    full = np.interp(rpm, car.curve[0], car.curve[1])
    whole = [np.where(w['rear'] * table / car.passes >= 0.995 * full, 1e9, w['rear']) for w in (strong, plain)]
    tabs = np.ascontiguousarray(np.stack([strong['front'], whole[0], plain['front'], whole[1], road.resists(car, table, fast), strong['draw'], full]))
    awake = (1.0 if setup.drives > 0 else 0.5) if awake is None else awake
    z = start(q, awake)
    z[PLENUM] = setup.target * min(awake, 1.0) ** 3 if awake > 0.7 else 1.2e5
    trace = np.zeros((23000, 7))
    warms = electric.LOSES / max(car.battery_out, 1.0)
    _, v, x, left, warm, n = _sprint(z, q, car.shafts.rows(car, rpm), np.asarray(m['pm'], float), np.asarray(m['px'], float), tabs, gear.astype(np.int64), table, car.mass * road.inertia(car, gear), car.passes, car.shift, car.battery, warms, to / 3.6, trace)
    way = np.concatenate([np.zeros((1, 7)), trace[:n]])
    t, fast_, far = way[:, 0], np.maximum.accumulate(way[:, 1]), way[:, 6]
    clock = float(np.interp(car.launch, far, t))  # an American clock starts a foot late
    seen = [k for k in road.SPEEDS if k <= fast_[-1] * 3.6]
    at = {k: int(np.searchsorted(fast_, k / 3.6)) for k in seen}
    out = {'speed': {k: float(t[i]) - clock for k, i in at.items()}, 'far': {k: float(far[i]) - car.launch for k, i in at.items()}, 'trace': [(round(float(a), 3), float(b), float(c) - car.launch) for a, b, c in way[25::25][:, [0, 1, 6]]]}
    if far[-1] - car.launch >= 402.3:
        out['400 m'] = float(np.interp(402.3 + car.launch, far, t)) - clock
    out.update(v=v, x=x - car.launch, t=float(t[-1]) - clock, left=left / max(car.battery, 1.0), used=car.battery - left, warmer=warm / max(car.battery_kg * electric.WARMS, 1.0), shafts=trace[:n])
    return out


# ---------------------------------------------------------------- in a whole car
@dataclass(frozen=True, eq=False)
class Shafts:
    """What a ``road.Runner`` carries so that its laps and sprints wait for the turbochargers."""
    setup: Setup
    map: dict
    lost: float = 0.0  # W that hang on the engine's shaft besides, like a fan's
    rpm: float = 0.0
    whole: float = 1.0  # W less ``lost`` at ``rpm`` once the boost is there

    def __eq__(self, other):
        return isinstance(other, Shafts) and hash(self) == hash(other)

    def __hash__(self):
        return hash((self.setup, id(self.map), float(self.lost), float(self.rpm), float(self.whole)))

    def rows(self, car: road.Runner, rpm) -> np.ndarray:
        """``charted`` for the engine that ``car`` has today: a weaker one on a bad day is weaker everywhere."""
        out = charted(self.map, rpm, self.lost)
        out[:, 0] *= float(np.interp(self.rpm, *car.curve)) / self.whole
        return out


_SETTLED = {}


def _for_good(setup: Setup, m: dict, rpm: tuple) -> dict:
    """``settled``, kept: of the many cars that a search looks at, most differ in something else."""
    key = (id(m), setup.wheels, setup.small, setup.target, setup.back, setup.spill, rpm)
    if key not in _SETTLED:
        if len(_SETTLED) > 400:
            _SETTLED.clear()
        _SETTLED[key] = (settled(setup, m, rpm), m)  # with the map, so that its id stays its own
    return _SETTLED[key][0]


def chosen(card: dict, v: dict, straight: bool) -> Setup:
    """The turbochargers that a car's open numbers ask for. The front motors share their battery with the ones on the shafts."""
    m = card['map']
    drives = v['shaft_motor'] * 1e3 if v['shaft_motor'] > 1.0 else 0.0  # a motor that gives next to nothing stays away
    return Setup(wheels=replace(m['wheels'], throat=1.0 - v['small_turbines']), drives=drives, makes=drives * v['shaft_back'], holds=v['shaft_hold'] if drives else 0.0, target=m['target'], back=motor.OPEN_PIPE if straight else 1.20e5, cut=True, shared=True)


def fitted(card: dict, v: dict, straight: bool) -> dict:
    """The card of an engine with the turbines that the car's numbers ask for: what it gives for good, how hot its exhaust gets, and the setup itself as ``turbos``. ``card``: with its ``map``."""
    setup, m = chosen(card, v, straight), card['map']
    rpm = tuple(float(r) for r, _ in card['curve'])
    now, was = (_for_good(u, m, rpm) for u in (setup, replace(setup, wheels=m['wheels'])))
    whole = (now['pm'] > 0.98 * setup.target) & (was['pm'] > 0.98 * setup.target)  # slower than that no turbine of this size holds the boost by itself, and the lap's own shafts show what that costs
    if not whole.any():
        whole = np.arange(len(rpm)) == int(np.argmax(now['power']))
    less = np.interp(rpm, np.array(rpm)[whole], (now['power'] / was['power'])[whole])
    peak = float(np.interp(card['rpm'], rpm, less))
    hot = float(np.interp(card['rpm'], rpm, now['T']) - np.interp(card['rpm'], rpm, was['T'])) + m['hot']
    return {**card, 'made': 0.0, 'turbos': setup, 'exhaust_hot': hot, 'settled': float(np.interp(card['rpm'], rpm, now['power'])), 'curve': [[r, p * float(k)] for (r, p), k in zip(card['curve'], less)], **{k: card[k] * peak for k in ('power', 'low', 'high')}}


def shafts(card: dict, lost: float) -> Shafts:
    return Shafts(card['turbos'], card['map'], lost, card['rpm'], max(card['settled'] - lost, 1e3))


__all__ = ['Setup', 'Shafts', 'Wheels', 'charted', 'chosen', 'fitted', 'lap', 'mapped', 'settled', 'shafts', 'sprint', 'there_and_back', 'wakes']
