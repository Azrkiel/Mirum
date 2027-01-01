"""A whole engine: from its numbers to what it gives, what it weighs and what it breaks. Many engines of one layout at once.

An engine is a ``Layout`` and the open numbers in ``OPEN``. ``judge`` runs the chamber at full power and at half that speed, sizes every part for the
highest speed and pressure, takes off friction, adds up the weight and holds the result against the limits. Limits are misses in shares of the limit; 0 means kept."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from . import car, cycle, friction, heat, motion, parts, twist
from .gas import FUELS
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


@dataclass(frozen=True)
class Brief:
    """What the engine is for."""
    power: float = 600e3  # W, at least
    most: float = 1500e3  # W: more than a car on two or four tyres can use; the strongest cars on sale have 1100 to 1400 kW
    fuel: str = 'petrol'  # what it runs on, or 'any'
    grade: str = 'supercar'
    air: str = 'any'  # natural, turbo or any
    room: tuple = (0.95, 0.95, 0.70)  # m, longest, widest and tallest that the car has a place for, see car.py
    goal: str = 'power-to-weight'
    engines: int = 1  # sharing the power
    tumble: float = 1.0
    limits: dict = field(default_factory=dict)
    car: car.Car = car.Car()

    def limit(self, key):
        return {**LIMITS, **self.limits}[key]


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
}


def names(kind: str) -> list[str]:
    return [row[0] for row in OPEN[kind]]


def decode(u: np.ndarray, q: Layout, brief: Brief, turbo: bool) -> dict:
    """Open numbers from points of the unit cube, one engine per row."""
    u = np.clip(np.atleast_2d(u), 0, 1)
    v = {row[0]: row[1] + (row[2] - row[1]) * u[:, k] for k, row in enumerate(OPEN[q.kind])}
    if not turbo:
        v['pressure'] = np.full(len(u), 1.0)
    return v


def encode(v: dict, q: Layout) -> np.ndarray:
    return np.stack([(np.asarray(v[row[0]], float) - row[1]) / (row[2] - row[1]) for row in OPEN[q.kind]], axis=-1)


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


def judge(v: dict, q: Layout, turbo: bool, brief: Brief, *, fuel: int | None = None, pipes=None, cycles: int = 6, detail: bool = False, second: bool = True, trace: bool = False) -> dict:
    """Power, weight and misses of many engines of one layout."""
    from . import waves
    fuel = FUELS.index(brief.fuel) if fuel is None else fuel
    grade = parts.GRADES[brief.grade]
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
    if second and not pipes and not trace:  # both speeds in one go, which takes no longer than one
        both = {k: np.concatenate([np.broadcast_to(e[k], n), np.broadcast_to(e2[k], n)]) for k in e}
        r = cycle.run(tables(both, q, 1.0), both, np.concatenate([rpm, slow]), cycles=cycles)
        r, r2 = ({k: x[part] for k, x in r.items()} for part in (slice(0, n), slice(n, None)))
    else:
        step = waves.step_for(rpm.min()) if pipes else 1.0
        r = cycle.run(tables(e, q, step), e, rpm, cycles=cycles, pipes=pipes, trace=trace)
        r2 = cycle.run(tables(e2, q, 1.0 if not pipes else waves.step_for(slow.min())), e2, slow, cycles=cycles, pipes=pipes) if second else None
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
    if second:
        torque2 = r2['imep'] - friction.fmep(rub, slow)['all'] * (0.5 if q.two_stroke else 1)
        miss['pull at half speed'] = 1 - torque2 / np.maximum(power / (volume * rpm / turns), 1e4) / brief.limit('half_torque')
    used = r['fuel'] * q.cylinders * rpm / turns
    out = {'power': power, 'mass': weight['all'], 'per_kg': total / mass, 'rpm': rpm, 'torque': power / (rpm * np.pi / 30), 'bmep': power / (volume * rpm / turns), 'efficiency': power / np.maximum(r['energy'] * q.cylinders * rpm / turns, 1),
           'litres': volume * 1e3, 'air': air, 'fuel_kg_s': used, 'fmep': f['all'], 'flux': flux, 'metal': metal, 'shake': shake, 'shake_limit': np.full(n, brief.limit('shake')), 'misses': {k: np.broadcast_to(m, n) for k, m in miss.items()}}
    bad = sum(np.maximum(np.nan_to_num(m, nan=9.0), 0) for m in out['misses'].values())
    out['bad'] = np.broadcast_to(bad, n)
    if detail:
        out.update(cycle=r, sized=sized, weight=weight, friction=f, chamber=e, turning=turn, name=name(q))
        if second:
            out['half'] = {'cycle': r2, 'torque': torque2 * volume / (2 * np.pi * turns / 60)}
    return out


def value(found: dict, brief: Brief) -> np.ndarray:
    """What the search makes small. Any engine that breaks a limit is worse than its share of the goal would make it."""
    if brief.goal == 'power-to-weight':
        good = -found['per_kg'] / 1e3
    elif brief.goal == 'economy':
        good = -10 * found['efficiency']
    else:
        good = -0.5 * found['per_kg'] / 1e3 - 5 * found['efficiency']
    out = good + 6 * found['bad'] + 4 * np.minimum(found['bad'] * 1e3, 1) * 0.02
    return np.where(np.isfinite(out), out, 1e3)


def record(v: dict, k: int, q: Layout, turbo: bool, brief: Brief, fuel: int = 0) -> dict:
    """One engine as plain numbers, to save, to change by hand and to judge again."""
    return {'layout': q.record(), 'turbo': bool(turbo), 'fuel': FUELS[fuel], 'grade': brief.grade, 'numbers': {row[0]: round(float(v[row[0]][k]), 6) for row in OPEN[q.kind]}}


def read(data: dict) -> tuple[dict, Layout, bool, int]:
    """(numbers as arrays, layout, turbo, fuel) of a saved engine; ValueError in words when it is none."""
    try:
        q = Layout(**data['layout'])
        numbers = {row[0]: np.array([float(data['numbers'][row[0]])]) for row in OPEN[q.kind]}
        fuel = FUELS.index(data['fuel'])
        turbo = bool(data['turbo'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'Not an engine that Mirum saved: {type(exc).__name__} {exc}') from None
    for row in OPEN[q.kind]:
        x = numbers[row[0]][0]
        if not row[1] - 1e-6 <= x <= row[2] + 1e-6:
            raise ValueError(f'{row[3]}: {x:g} is outside {row[1]:g} to {row[2]:g}')
    return numbers, q, turbo, fuel


def dumps(data: dict) -> str:
    return json.dumps(data, indent=1, allow_nan=False)
