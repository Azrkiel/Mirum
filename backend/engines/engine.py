"""A whole engine: from its numbers to what it gives, what it weighs and what it breaks. Many engines of one layout at once.

An engine is a ``Layout`` and the open numbers in ``OPEN``. ``judge`` runs the chamber at full power and at half that speed, sizes every part for the
highest speed and pressure, takes off friction, adds up the weight and holds the result against the limits. Limits are misses in shares of the limit; 0 means kept."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from . import car, cycle, friction, heat, life, motion, parts, twist
from .gas import FUELS, LHV
from .layout import Layout, name, turning

# (name, low, high, in words). Lengths in m, angles in degrees of the shaft. Wide on purpose: physics decides, not this table.
OPEN = {
    'crank': (
        ('bore', 0.050, 0.120, 'bore'), ('stroke', 0.030, 0.120, 'stroke'), ('rod_ratio', 1.35, 2.9, 'rod length over stroke'), ('ratio', 7.5, 15.5, 'compression ratio'),
        ('speed', 15.0, 27.0, 'mean piston speed at full power, m/s'), ('valve_share', 0.56, 0.765, 'intake and exhaust valve over the bore'), ('valve_split', 0.50, 0.60, 'intake valve\'s part of that'),
        ('lift_in', 0.22, 0.36, 'intake lift over valve diameter'), ('lift_ex', 0.22, 0.40, 'exhaust lift over valve diameter'), ('open_in', 200, 340, 'intake open'), ('open_ex', 200, 340, 'exhaust open'),
        ('mid_in', 85, 130, 'middle of the intake'), ('mid_ex', 85, 130, 'middle of the exhaust'), ('length_in', 0.03, 0.40, 'intake pipe'), ('pipe_in', 0.75, 1.20, 'intake pipe over its valves'),
        ('length_ex', 0.10, 0.80, 'exhaust pipe'), ('pipe_ex', 0.85, 1.35, 'exhaust pipe over its valves'), ('flare', 1.0, 1.4, 'trumpet'), ('phi', 0.95, 1.28, 'mixture (1 is just enough air)'), ('pressure', 1.0, 3.7, 'pressure before the engine, bar'),
    ),
    'opposed': (
        ('bore', 0.050, 0.110, 'bore'), ('stroke', 0.035, 0.110, 'stroke of each piston'), ('rod_ratio', 1.35, 2.6, 'rod length over stroke'), ('ratio', 7.5, 15.5, 'compression ratio'),
        ('speed', 10.0, 25.0, 'mean piston speed at full power, m/s'), ('port_in', 0.10, 0.34, 'intake ports over the stroke'), ('port_ex', 0.12, 0.40, 'exhaust ports over the stroke'), ('lead', 0, 30, 'exhaust piston ahead'),
        ('length_in', 0.03, 0.30, 'intake pipe'), ('pipe_in', 0.35, 0.9, 'intake pipe over the bore'), ('length_ex', 0.08, 0.80, 'exhaust pipe'), ('pipe_ex', 0.35, 0.9, 'exhaust pipe over the bore'), ('flare', 1.0, 1.4, 'trumpet'),
        ('phi', 0.95, 1.28, 'mixture (1 is just enough air)'), ('pressure', 1.2, 3.7, 'pressure before the engine, bar'),
    ),
}
OPEN['ring'] = OPEN['crank']
STOUT = ('stout', 1.0, 2.2, 'parts stronger than the loads ask')  # open too when the score counts how long the engine lasts, see ``score``


@dataclass(frozen=True)
class Brief:
    """What the engine is for."""
    power: float = 600e3  # W, at least
    most: float = 1500e3  # W: more than a car on two or four tyres can use; the strongest cars on sale have 1100 to 1400 kW
    fuel: str = 'petrol'  # what it runs on, or 'any'
    grade: str = 'supercar'
    air: str = 'any'  # natural, turbo or any
    room: tuple = (0.95, 0.95, 0.70)  # m, longest, widest and tallest that the car has a place for, see car.py
    goal: str = 'power-to-weight'  # that alone, or a mix of everything in ``GOALS``: 'all' or 'economy'
    weights: tuple = ()  # ((factor, weight), ...) in place of the goal's own
    duty: str = 'sports'  # what it does all day, see life.py
    engines: int = 1  # sharing the power
    tumble: float = 1.0
    limits: dict = field(default_factory=dict)
    car: car.Car = car.Car()

    def limit(self, key):
        return {**LIMITS, **self.limits}[key]

    @property
    def mix(self) -> dict | None:
        """Factor to weight, adding up to 1; None when only power for weight counts."""
        if self.goal == 'power-to-weight' and not self.weights:
            return None
        if self.goal not in GOALS and not self.weights:
            raise ValueError(f'No such goal: {self.goal}')
        mix = dict(self.weights) or GOALS[self.goal]
        if set(mix) - set(YARD) or min(mix.values()) < 0 or not sum(mix.values()) > 0:
            raise ValueError(f'Weights: any of {", ".join(YARD)}, 0 or more, not all 0')
        return {k: mix.get(k, 0.0) / sum(mix.values()) for k in YARD}


# What the score counts, and the value of each that scores 100. The score is their product, each to the power of its weight, so a weight says what a share is worth: at 0.40 and 0.10, 1 % more power for
# the weight pays for 4 % more fuel. The yardsticks are round numbers and change no order.
YARD = {
    'weight': 5000.0,  # W/kg: full power over the engine's weight
    'curve': 0.70,  # mean power from 40 % of full speed up, over full power: 0.70 is the same torque all the way
    'fuel': 0.30,  # share of the fuel's heat that becomes work at full power
    'use': 0.30,  # the same over a whole day of its duty
    'life': 0.50,  # h / (h + HOURS): hours to an overhaul on its duty, worth less the more there are
}
HOURS = 300.0
GOALS = {'all': {'weight': 0.40, 'curve': 0.15, 'fuel': 0.10, 'use': 0.15, 'life': 0.20}, 'economy': {'weight': 0.15, 'curve': 0.10, 'fuel': 0.20, 'use': 0.40, 'life': 0.15}}


JOIN = 18.0  # kg of clutch, gears and housing that bring a second engine's power to the same gearbox; an estimate from the gearbox line in car.py
LIMITS = {
    'speed_top': 27.0,  # m/s mean piston speed at the highest speed: 27.0 in the Koenigsegg Jesko, 25.9 in the BMW S85, 26.3 in Honda's RA806E
    'exhaust_T': 1323.0,  # K before a turbine: what car turbines stand
    'spring': 9000.0,  # m/s2 that steel valve springs hold at the nose of the cam; more needs air springs
    'air_spring': 29000.0,  # what Honda's RA005E needs by the same sum
    'piston_T': 623.0,  # K at the crown's hottest place: 350 C, between the 300 C that a guideline for petrol pistons of aluminium names and the 400 C of a maker of diesels (docs/engines/heat.md)
    'head_T': 523.0,  # K between the exhaust valves: 250 C, where cast aluminium loses its strength
    'half_torque': 0.60,  # torque at half the speed over the torque at full power
    'shake': 25.0,  # m/s2 of the whole engine from what counterweights cannot hold, rms
    'pressure_ratio': 3.7,  # one stage of compressor
    'twist': 1.6,  # first own frequency of the shaft's twist over its turns per second: the strong orders up to 1.5 stay above all speeds. twist.py looks at the others for a finalist
    'film': life.FILM,  # m of oil, at the thinnest, in the bearings of the shaft; only where the score counts life
}


def rows(kind: str, more: bool = False) -> tuple:
    return OPEN[kind] + ((STOUT,) if more else ())


def names(kind: str) -> list[str]:
    return [row[0] for row in OPEN[kind]]


def width(q: Layout, brief: Brief) -> int:
    """How many open numbers a search has."""
    return len(rows(q.kind, brief.mix is not None))


def decode(u: np.ndarray, q: Layout, brief: Brief, turbo: bool) -> dict:
    """Open numbers from points of the unit cube, one engine per row."""
    u = np.clip(np.atleast_2d(u), 0, 1)
    v = {row[0]: row[1] + (row[2] - row[1]) * u[:, k] for k, row in enumerate(rows(q.kind, u.shape[1] > len(OPEN[q.kind])))}
    if not turbo:
        v['pressure'] = np.full(len(u), 1.0)
    return v


def encode(v: dict, q: Layout) -> np.ndarray:
    return np.stack([(np.asarray(v[row[0]], float) - row[1]) / (row[2] - row[1]) for row in rows(q.kind, 'stout' in v)], axis=-1)


def chamber(v: dict, q: Layout, turbo: bool, fuel: int, brief: Brief) -> dict:
    """SI numbers for the cycle."""
    e = {'bore': v['bore'], 'stroke': v['stroke'], 'rod': v['rod_ratio'] * v['stroke'], 'ratio': v['ratio'], 'phi': v['phi'], 'flare': v['flare'], 'length_in': v['length_in'], 'length_ex': v['length_ex']}
    ones = np.ones_like(v['bore'])
    face = np.pi / 4 * v['bore'] ** 2
    if q.kind == 'opposed':
        e.update(port_height_in=v['port_in'] * v['stroke'], port_height_ex=v['port_ex'] * v['stroke'], lead=v['lead'], pipe_in=v['pipe_in'] * v['bore'], pipe_ex=v['pipe_ex'] * v['bore'], head_area=0 * ones,
                 crown_area=2.1 * ones, stratify=1.6 * ones, valve_in=0 * ones, valve_ex=0 * ones, lift_in=0 * ones, lift_ex=0 * ones, open_in=0 * ones)
    else:
        big = v['valve_share'] * v['bore']
        vi, ve = big * v['valve_split'], big * (1 - v['valve_split'])
        e.update(valve_in=vi, valve_ex=ve, lift_in=v['lift_in'] * vi, lift_ex=v['lift_ex'] * ve, open_in=v['open_in'], open_ex=v['open_ex'], mid_in=v['mid_in'], mid_ex=v['mid_ex'],
                 pipe_in=v['pipe_in'] * vi * np.sqrt(2), pipe_ex=v['pipe_ex'] * ve * np.sqrt(2), drive=ones * (q.kind == 'ring'))
    if 'stout' in v:
        e['crown_by'] = np.sqrt(v['stout'])
    e.update(port_in=face * v['bore'] * 0.12, port_ex=face * v['bore'] * 0.07, fuel=ones * fuel, direct=ones)
    if turbo:
        hot = cycle.compressed(v['pressure'] * 1e5)
        e.update(p_plenum=v['pressure'] * 1e5, T_plenum=np.maximum(cycle.AMBIENT_T + 0.2 * (hot - cycle.AMBIENT_T), 303.0), boost=ones, through_turbine=0.9 * ones, p_back=ones * 1.20e5)  # a cooler that takes out 80 %
    else:
        e.update(p_plenum=ones * 0.99e5, T_plenum=ones * 303.0, boost=0 * ones, p_back=ones * 1.12e5)
    e.update({k: ones * x for k, x in v.get('given', {}).items()})  # what is known of a real engine, see published.py
    return e


def tables(e: dict, q: Layout, step: float) -> dict:
    return motion.two_stroke(e, step) if q.kind == 'opposed' else motion.four_stroke(e, step)


def judge(v: dict, q: Layout, turbo: bool, brief: Brief, *, fuel: int | None = None, pipes=None, cycles: int = 6, detail: bool = False, second: bool = True, trace: bool = False, use: bool | None = None) -> dict:
    """Power, weight and misses of many engines of one layout. ``use``: also what a day of its duty costs in fuel and life; without a word, where the brief's score counts it."""
    from . import waves
    fuel = FUELS.index(brief.fuel) if fuel is None else fuel
    grade = plain = parts.GRADES[brief.grade]
    if 'stout' in v:
        grade = parts.stronger(grade, v['stout'])
    mix = brief.mix
    use = mix is not None if use is None else use
    e = chamber(v, q, turbo, fuel, brief)
    n, turn = len(v['bore']), turning(q)
    hot = cycle.compressed(e['p_plenum'])
    rpm = v['speed'] * 30 / v['stroke']
    if pipes == 'waves':
        pipes = waves.Waves
    slow, e2 = rpm / 2, dict(e)
    if q.kind != 'opposed':  # both cams can turn against the shaft, as in any modern engine: at half speed the overlap goes
        e2.update(mid_in=np.minimum(e['mid_in'] + 12, 130), mid_ex=np.minimum(e['mid_ex'] + 12, 130))
    if turbo:
        e2['p_plenum'] = np.minimum(e['p_plenum'], 1.0e5 + (e['p_plenum'] - 1.0e5) * 0.85)
    # the points of its duty: those at full load by the same method, those at part load always by the quick one
    points = [(e2, slow)] * second + [_point(e, v, turbo, rpm, s, 1.0) for _, s, load in life.DUTIES[brief.duty].points if use and load == 1 and s < 1]
    light = [_point(e, v, turbo, rpm, s, load) for _, s, load in life.DUTIES[brief.duty].points if use and load < 1]
    if not pipes and not trace:  # all in one go, which takes hardly longer than one
        r, *more = _runs([(e, rpm), *points, *light], q, 1.0, cycles)
    else:
        step = waves.step_for(rpm.min()) if pipes else 1.0
        r = cycle.run(tables(e, q, step), e, rpm, cycles=cycles, pipes=pipes, trace=trace)
        more = _runs(points, q, 1.0 if not pipes else waves.step_for(min(x.min() for _, x in points)), cycles, pipes) if points else []
        more += _runs(light, q, 1.0, 6) if light else []
    r2 = more[0] if second else None
    ends = 2 if q.kind == 'opposed' else 1
    volume = np.pi / 4 * e['bore'] ** 2 * e['stroke'] * ends * q.cylinders
    turns = 120.0 if not q.two_stroke else 60.0
    top = 1.05 * rpm
    sized = parts.size(q, {**e, 'p_max': r['p_max'] * 1.12, 'rpm_max': top, 'bmep': np.maximum(r['imep'], 1e5)}, grade, turn=turn)
    if q.kind != 'ring':
        sized['twist_hz'] = twist.first(q, sized, e, grade.name)
    rub = {'bore': e['bore'], 'stroke': e['stroke'], 'cylinders': q.cylinders * ends, 'main': sized['main'], 'main_width': sized['main_width'], 'mains': sized['mains'], 'pin': sized['pin'], 'pin_width': sized['rod_width'],
           'pins': q.cylinders * ends, 'seals': q.shafts, 'ratio': e['ratio'], 'inlet': e['p_plenum'] / 1.013e5, 'lift': np.maximum(e['lift_in'], 1e-4), 'valves': 0 if q.kind == 'opposed' else 4 * q.cylinders,
           'cam_bearings': 2 * q.cylinders + 2 * q.spokes * q.shafts, 'follower': 'dlc'}
    f = friction.fmep(rub, rpm)
    lost = f['all'] * volume * rpm / 120
    shaft = r['imep'] * volume * rpm / turns
    power = shaft - lost
    air = r['gas_in'] * q.cylinders * rpm / turns
    weight = parts.weigh(q, sized, grade, np.maximum(power, 1e4), air, 1.0 if turbo else 0.0)
    # valve springs
    miss = {}
    if q.kind != 'opposed':
        nose = np.maximum(motion.CAM_NOSE * e['lift_in'] / np.radians(e['open_in'] / 4) ** 2, motion.CAM_NOSE * e['lift_ex'] / np.radians(e['open_ex'] / 4) ** 2) * (top * np.pi / 60) ** 2
        air_spring = nose > brief.limit('spring')
        weight['air springs'] = np.where(air_spring, 2.0 + 0.10 * q.cylinders, 0.0)
        weight['all'] = weight['all'] + weight['air springs']
        miss['valve springs'] = nose / brief.limit('air_spring') - 1
        at_top = motion.lift_shape((0 - e['mid_in']) / (e['open_in'] / 2)) * e['lift_in']
        gap = e['stroke'] / (e['ratio'] - 1)
        miss['valve meets piston'] = (at_top - 0.75 * gap - 0.0035) / 0.01
        miss['two intake valves side by side'] = 2 * e['valve_in'] / e['bore'] / 0.86 - 1
    faces = (e.get('head_area', 1.15) + e.get('crown_area', 1.05)) * np.pi / 4 * e['bore'] ** 2
    flux = r['heat'] * rpm / turns / (faces + np.pi * e['bore'] * e['stroke'] * ends * 0.35)
    shake = np.hypot(sized['shake_primary'], sized['shake_secondary']) / np.sqrt(2) / np.maximum(weight['all'], 1)
    metal = heat.walls(e, r['film'], r['film_T'], r['p_max'])
    mass = weight['all'] * brief.engines + JOIN * (brief.engines - 1)
    total = power * brief.engines
    miss.update({
        'power': 1 - total / brief.power,
        'too much power': total / brief.most - 1,
        'piston speed': 2 * e['stroke'] * top / 60 / brief.limit('speed_top') - 1,
        'knock': np.maximum(r['knock'] - 1.05, (r['ca50'] - 32) / 20),
        'piston too hot': (metal['crown_middle'] + heat.LOW - brief.limit('piston_T')) / 100,
        'head too hot': (metal['head_spot'] - brief.limit('head_T')) / 100 if q.kind != 'opposed' else np.full(n, -1.0),
        'room between cylinders': -sized['spokes_clear'] / 0.02,
        'shaft and rods pass bores and pistons': -np.minimum(sized['rod_clear'], sized['skirt_clear']) / 0.01,
        'length': sized['length'] / (brief.room[0] / brief.engines) - 1, 'width': sized['width'] / brief.room[1] - 1, 'height': sized['tall'] / brief.room[2] - 1,
        'shaft strength': 1 - sized['crank_reserve'] / grade.reserve - 0.02,
        'shaft twist': 1 - sized['twist_hz'] / (brief.limit('twist') * top / 60),
        'shaking': shake / brief.limit('shake') - 1,
    })
    # the exhaust must not open on a flame: from half burned to all burned takes about 0.8 of the time from 10 to 90 %, and 1.4 of it with a third less turbulence
    opens = (180 - v['port_ex'] * 180 - 10) if q.kind == 'opposed' else 360 - e['mid_ex'] - e['open_ex'] / 2
    miss['burned before the exhaust opens'] = (r['ca50'] + 1.4 * r['length'] - opens) / 40
    water, _ = car.heats(r['heat'] * q.cylinders * rpm / turns, r['energy'] * q.cylinders * rpm / turns, lost)
    miss['radiators'] = car.radiator(water) * brief.engines / brief.car.radiator - 1
    cycles_s = rpm / turns
    _, electric = car.electrics(q.cylinders, cycles_s, brief.engines)
    miss['electrics'] = electric / car.WATTS - 1
    long = sized['length'] * brief.engines
    _, front, seats = car.balance(brief.car, weight['all'] * brief.engines, long, car.gearbox_kg(1.12 * np.maximum(power, 0) * brief.engines / (rpm * np.pi / 30)))
    miss['balance of the car'] = (car.FRONT + 0.001 - front) * 20
    miss['room for the seats'] = (car.SEATS - seats) * 5
    miss['tank'] = 1.01 * car.MINUTES / car.tank_minutes(brief.car, r['fuel'] * q.cylinders * cycles_s * brief.engines, FUELS[fuel]) - 1
    if turbo:
        miss['charge coolers'] = car.charge_cooler(air * brief.engines, hot, e['T_plenum'])[0] / brief.car.cooler - 1
        miss['exhaust heat'] = r['T_exhaust'] / brief.limit('exhaust_T') - 1
        miss['compressor'] = v['pressure'] * 1.04 / 0.99 / brief.limit('pressure_ratio') - 1
    if use:
        done = _use(q, brief, plain, v.get('stout', 1.0), {k: x for k, x in rub.items() if k != 'inlet'}, sized, volume, turns, fuel, [(e, rpm, r), *((x, y, z) for (x, y), z in zip([*points, *light], more))], second, power, metal)
        if mix is not None:
            miss['oil film'] = 1 - done['film'] / brief.limit('film')
    if second:
        torque2 = r2['imep'] - friction.fmep(rub, slow)['all'] * (0.5 if q.two_stroke else 1)
        miss['pull at half speed'] = 1 - torque2 / np.maximum(power / (volume * rpm / turns), 1e4) / brief.limit('half_torque')
    used = r['fuel'] * q.cylinders * rpm / turns
    out = {'power': power, 'mass': weight['all'], 'per_kg': total / mass, 'rpm': rpm, 'torque': power / (rpm * np.pi / 30), 'bmep': power / (volume * rpm / turns), 'efficiency': power / np.maximum(used * LHV[fuel], 1), 'efficiency_burned': power / np.maximum(r['energy'] * q.cylinders * rpm / turns, 1),
           'litres': volume * 1e3, 'air': air, 'fuel_kg_s': used, 'fmep': f['all'], 'flux': flux, 'metal': metal, 'shake': shake, 'shake_limit': np.full(n, brief.limit('shake')), 'misses': {k: np.broadcast_to(m, n) for k, m in miss.items()}}
    bad = sum(np.maximum(np.nan_to_num(m, nan=9.0), 0) for m in out['misses'].values())
    out['bad'] = np.broadcast_to(bad, n)
    if use:
        out['use'] = done
        out['score'] = score(out, mix or GOALS['all'])
    if detail:
        out.update(cycle=r, sized=sized, weight=weight, friction=f, chamber=e, turning=turn, name=name(q))
        if second:
            out['half'] = {'cycle': r2, 'torque': torque2 * volume / (2 * np.pi * turns / 60)}
    return out


def _point(e: dict, v: dict, turbo: bool, rpm, speed: float, load: float) -> tuple[dict, np.ndarray]:
    """The chamber and the speed at a share of full speed and load, with maps as ``dyno.first_tune`` draws them: boost that has built up at 42 % of full speed, rich only near full load and speed, the overlap gone when slow."""
    full = e['p_plenum']
    boost = 0.99e5 + (full - 0.99e5) * np.clip((speed - 0.10) / 0.32, 0, 1) if turbo else full
    late = 20.0 * np.clip(1.15 - speed, 0, 0.7)
    out = {**e, 'p_plenum': 0.20e5 + (boost - 0.20e5) * load, 'phi': e['phi'] if load >= 0.8 and speed >= 0.65 else 1 + (e['phi'] - 1) * np.clip((speed - 0.25) / 0.4, 0, 1) * (load >= 0.8)}
    out['p_back'] = 1.0e5 + (e['p_back'] - 1.0e5) * (speed * out['p_plenum'] / full) ** 1.8
    if 'mid_in' in e:
        out.update(mid_in=np.minimum(e['mid_in'] + late, 135), mid_ex=np.minimum(e['mid_ex'] + late, 135))
    return out, rpm * speed


def _runs(points: list, q: Layout, step: float, cycles: int, pipes=None) -> list[dict]:
    """The cycle at several points of the same engines, in one go."""
    n = len(points[0][1])
    every = {k: np.concatenate([np.broadcast_to(e[k], n) for e, _ in points]) for k in points[0][0]}
    r = cycle.run(tables(every, q, step), every, np.concatenate([x for _, x in points]), cycles=cycles, pipes=pipes)
    return [{k: x[i * n:(i + 1) * n] for k, x in r.items()} for i in range(len(points))]


def _use(q, brief, grade, stout, rub, sized, volume, turns, fuel, runs, second, power, metal) -> dict:
    """What a day of the duty costs, and the shape of the power curve. ``runs``: (chamber, speed, cycle) at full power, at half speed where ``second``, then at the duty's points in the order in which ``judge`` ran them."""
    duty = life.DUTIES[brief.duty]
    inner = [p for p in duty.points if p[2] == 1 and p[1] < 1] + [p for p in duty.points if p[2] < 1]
    (e, rpm, r), rest = runs[0], runs[1:]
    at = [(1.0, 1.0, runs[0])] + [(0.5, 1.0, rest[0])] * second + [(s, load, run) for (_, s, load), run in zip(inner, rest[int(second):])]
    given, burned, curve = [], [], {}
    for speed, load, (e, rpm, r) in at:
        lost = friction.fmep({**rub, 'inlet': e['p_plenum'] / 1.013e5}, rpm)['all'] * volume * rpm / 120
        given.append(r['imep'] * volume * rpm / turns - lost)
        burned.append(r['fuel'] * q.cylinders * rpm / turns)
        if load == 1:
            curve[speed] = given[-1] / speed  # torque, times full speed
    x = np.linspace(0.4, 1.0, 25)
    k = np.array(sorted(curve))
    steps = np.stack([curve[s] for s in k])
    pull = np.array([np.interp(x, k, steps[:, i]) * x for i in range(steps.shape[1])]).mean(axis=1) / np.maximum(power, 1e4)
    share = {(s, load): w for w, s, load in duty.points}
    n, m = len(power), len(at)
    keep = [i for i, (s, load, _) in enumerate(at) if (s, load) in share]
    work, fed = sum(share[at[i][:2]] * np.maximum(given[i], 0) for i in keep), sum(share[at[i][:2]] * burned[i] for i in keep)
    # wear at every point in one go
    many = lambda z: np.tile(np.broadcast_to(z, n), len(keep))  # noqa: E731
    big = {key: many(z) for key, z in sized.items() if np.ndim(z) <= 1}
    es = {key: np.concatenate([np.broadcast_to(at[i][2][0][key], n) for i in keep]) for key in ('bore', 'stroke', 'rod', 'valve_in', 'p_plenum', 'crown_by') if key in e}
    rs = {key: np.concatenate([at[i][2][2][key] for i in keep]) for key in ('pressure', 'p_max', 'film', 'film_T')}
    hot = heat.walls(es, rs['film'], rs['film_T'], rs['p_max'])
    found = life.rates(q, big, es, rs, hot, np.concatenate([at[i][2][1] for i in keep]), grade, stout=many(stout))
    w = np.array([share[at[i][:2]] for i in keep])[:, None]
    lost = {key: (np.reshape(z, (len(keep), n)) * w).sum(axis=0) for key, z in found['lost'].items()}
    lost['head'] = duty.starts * life.warming(metal['head_spot']) if q.kind != 'opposed' else np.zeros(n)
    hours = life.together(lost)
    del m
    return {'pull': pull, 'efficiency': work / np.maximum(fed * LHV[fuel], 1), 'fuel_kg_h': fed * 3600, 'hours': hours, 'parts': {key: 1 / np.maximum(z, 1e-9) for key, z in lost.items()},
            'film': np.reshape(found['film'], (len(keep), n)).min(axis=0), 'film_T': np.reshape(found['film_T'], (len(keep), n)).max(axis=0)}


def factors(found: dict) -> dict:
    """What the score counts, of engines judged with ``use``."""
    use = found['use']
    return {'weight': found['per_kg'], 'curve': use['pull'], 'fuel': found['efficiency'], 'use': use['efficiency'], 'life': use['hours'] / (use['hours'] + HOURS)}


def score(found: dict, mix: dict) -> np.ndarray:
    """100 for an engine that is as good as every yardstick in ``YARD``."""
    return 100 * np.exp(sum(w * np.log(np.maximum(factors(found)[k] / YARD[k], 1e-3)) for k, w in mix.items() if w > 0))


def value(found: dict, brief: Brief) -> np.ndarray:
    """What the search makes small. Any engine that breaks a limit is worse than its share of the goal would make it."""
    good = -found['per_kg'] / 1e3 if brief.mix is None else -0.06 * found['score']
    out = good + 6 * found['bad'] + 4 * np.minimum(found['bad'] * 1e3, 1) * 0.02
    return np.where(np.isfinite(out), out, 1e3)


def record(v: dict, k: int, q: Layout, turbo: bool, brief: Brief, fuel: int = 0) -> dict:
    """One engine as plain numbers, to save, to change by hand and to judge again."""
    return {'layout': q.record(), 'turbo': bool(turbo), 'fuel': FUELS[fuel], 'grade': brief.grade, 'numbers': {row[0]: round(float(v[row[0]][k]), 6) for row in rows(q.kind, 'stout' in v)}}


def read(data: dict) -> tuple[dict, Layout, bool, int]:
    """(numbers as arrays, layout, turbo, fuel) of a saved engine; ValueError in words when it is none."""
    try:
        q = Layout(**data['layout'])
        open_ = rows(q.kind, 'stout' in data['numbers'])
        numbers = {row[0]: np.array([float(data['numbers'][row[0]])]) for row in open_}
        fuel = FUELS.index(data['fuel'])
        turbo = bool(data['turbo'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'Not an engine that Mirum saved: {type(exc).__name__} {exc}') from None
    for row in open_:
        x = numbers[row[0]][0]
        if not row[1] - 1e-6 <= x <= row[2] + 1e-6:
            raise ValueError(f'{row[3]}: {x:g} is outside {row[1]:g} to {row[2]:g}')
    return numbers, q, turbo, fuel


def dumps(data: dict) -> str:
    return json.dumps(data, indent=1, allow_nan=False)
