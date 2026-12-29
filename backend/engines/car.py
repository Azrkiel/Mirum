"""The engine in the car: what every link between the two has to carry, and whether it can.

A car here is a handful of numbers, a two-seater with the engine behind the seats by default. Each link gets rows of (what, value, unit, limit, kept). The rules of thumb behind them are named; a link
that is only sized and not checked says so. The car itself is not designed here."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .cycle import compressed

G = 9.81


@dataclass(frozen=True)
class Car:
    """A light two-seater. Sizes from the published ones of the GMA T.50 and the Koenigsegg Jesko, as typical of the kind."""
    name: str = 'light mid-engined two-seater'
    empty: float = 780.0  # kg without engine, gearbox, fluids and driver
    driver: float = 75.0
    wheelbase: float = 2.70
    centre: float = 0.44  # m, height of the balance point
    front_share: float = 0.47  # of the empty car's weight
    drag: float = 0.75  # m2 of drag area
    down: float = 1.0  # m2 of downforce area
    tyre: float = 0.36  # m, rolling radius of the driven wheels
    grip: float = 1.45
    all_wheels: bool = False
    bay: tuple = (0.95, 0.95, 0.70)  # m, room for the engine alone: along, across and up
    behind: float = 0.62  # m from the engine's rear to the bumper, holds gearbox and crush space
    crash_g: float = 40.0  # what engine mounts have to hold in a frontal crash
    tank: float = 80.0  # litres
    radiator: float = 0.62  # m2 of radiator that fits
    cooler: float = 0.35  # m2 for charge coolers


def heats(walls, burned, friction):
    """W into the water and into the oil at full power: walls, exhaust ports (5 % of what burns) and friction."""
    return 0.80 * walls + 0.05 * burned, 0.20 * walls + 0.75 * friction


THROUGH = 0.22 * 45.0  # m/s of air through a radiator at 160 km/h
STEADY = 0.45  # share of full power that a car can use for minutes on a track before it has to brake


def radiator(water):
    """m2 of radiator for a lap on a track: air at 35 C, water at 105 C."""
    return water * STEADY / (1.15 * THROUGH * 1007 * (105 - 35) * 0.62)


def charge_cooler(air, before, after):
    """(m2 of cooler, W it takes) to bring ``air`` kg/s from ``before`` to ``after`` K at full power."""
    taken = air * 1005 * (before - after)
    return taken / (1.15 * THROUGH * 1007 * np.maximum(before - 308, 1) * 0.60), taken


def electrics(cylinders, fires, engines=1):
    """(W for coils and injectors, W for engine and car). ``fires``: cycles a second of one cylinder."""
    coils = cylinders * engines * 0.5 * 3.0e-3 * 7.0**2 * fires * 1.6
    injectors = cylinders * engines * 0.35 * fires  # J each time: 65 V up to 13 A, 5.3 A for 0.6 ms, then 2.6 to 3.6 A at 12 V (Bosch HDEV 6), and the loss of the converter
    return coils + injectors, coils + injectors + 220 * engines + 900 + 650  # control unit and sensors, water and oil pumps, the car


def gearbox_kg(torque):
    """Of the gearbox with its housing, for the greatest torque at its input, Nm; the T.50's holds 467 Nm and weighs 80.5 kg."""
    return 38.0 + 0.055 * torque


def balance(car: Car, engine_kg, long, box_kg):
    """(kg of the car with driver and half a tank, share of it on the front wheels, m from the front axle to the engine). ``long``: room along the car that the engines take."""
    engine_at = car.wheelbase - 0.18 - long / 2  # its middle, from the front axle; the gearbox sits behind it
    whole = car.empty + engine_kg + box_kg + 35 + car.driver + 45
    held = car.empty * (1 - car.front_share) * car.wheelbase + engine_kg * engine_at + (box_kg + 35) * (car.wheelbase + 0.10) + car.driver * 1.25 + 45 * 1.6
    return whole, 1 - held / whole / car.wheelbase, engine_at - long / 2


def tank_minutes(car: Car, burn, fuel):
    """At full power, for ``burn`` kg/s."""
    return car.tank * {'petrol': 0.745, 'e85': 0.781}[fuel] / np.maximum(burn, 1e-9) / 60


FRONT, SEATS, WATTS, MINUTES = 0.36, 1.45, 4000.0, 8.0  # least share on the front wheels, m for seats and bulkhead, most electric power without 48 V, least time at full power on a tank


def _row(what, value, unit, limit=None, kept=None, how=''):
    return {'what': what, 'value': value, 'unit': unit, 'limit': limit, 'kept': None if kept is None else bool(kept), 'how': how}


def fit(found: dict, k: int = 0, car: Car = Car(), *, engines: int = 1, fuel: str = 'petrol', turbo: bool = False, across: bool = False) -> dict:
    """Every link for engine ``k`` of what ``engine.judge(detail=True)`` found. ``across``: the engine lies across the car."""
    s, c = found['sized'], found['cycle']

    def one(x):
        return float(np.ravel(x)[k if np.size(x) > 1 else 0])
    power, torque, rpm, mass = one(found['power']), one(found['torque']), one(found['rpm']), one(found['mass'])
    top = 1.05 * rpm
    long, wide, tall, below = one(s['length']), one(s['width']), one(s['tall']), one(s['below'])
    turbo_room = 0.16 if turbo else 0.0
    links = {}
    # ---- room
    room = (long, wide + turbo_room, tall + 0.16) if not across else (wide + turbo_room, long, tall + 0.16)  # 160 mm for the intake above
    fits_in = [a * (engines if n == 0 else 1) <= b for n, (a, b) in enumerate(zip(room, car.bay))]
    links['room'] = [_row(n, a, 'm', b, ok, h) for (n, a, b, ok, h) in zip(('along the car', 'across the car', 'upwards, with the intake'), room, car.bay, fits_in,
                     ('from the cam drive to the clutch', 'with turbochargers beside it' if turbo else '', 'from under the shaft to the top'))]
    links['room'].append(_row('shaft above the lowest point', below, 'm', None, None, 'the T.50 has 0.085'))
    # ---- gearbox
    top_speed = (2 * power * engines * 0.90 / (1.2 * car.drag)) ** (1 / 3)
    wheel = top_speed / car.tyre * 30 / np.pi
    final = rpm / wheel
    peak = torque * 1.12
    gearbox = gearbox_kg(peak * engines)
    whole, front, seats = balance(car, mass * engines, room[0] * engines, gearbox)
    plates = 3
    clutch = 2 * (3 * peak * 1.4 / (4 * np.pi * plates * 2 * 0.30 * 0.4e6 * (1 - 0.65**3))) ** (1 / 3) * (2 / 3) ** (1 / 3) if peak > 0 else 0.0
    first = top / (95 / 3.6 / car.tyre * 30 / np.pi)  # 95 km/h at the highest speed, as most fast cars have it: a clutch cannot slip for longer
    spins = car.grip * whole * G * (0.62 if not car.all_wheels else 1.0) * car.tyre / max(peak * engines, 1)
    links['gearbox'] = [_row('greatest torque at the clutch', peak, 'Nm', None, None, 'the mean with 12 % on top'), _row('highest speed at the input', top, 'rpm', None, None, ''),
                        _row('clutch, three plates', clutch * 1e3, 'mm', 215, clutch < 0.215, 'carbon, 0.4 MPa, slips at 1.4 times the torque; the T.50 has 184'),
                        _row('whole reduction in the highest gear', final, '', None, None, f'for {top_speed * 3.6:.0f} km/h, where power meets drag'),
                        _row('whole reduction in first gear', first, '', None, None, f'95 km/h at the highest speed; {spins:.1f} already spins the tyres'),
                        _row('gears, 0.76 apart', float(np.ceil(np.log(max(first / final, 1.01)) / np.log(1 / 0.76)) + 1), '', 9, np.log(max(first / final, 1.01)) / np.log(1 / 0.76) + 1 <= 9, ''),
                        _row('weight, estimated', gearbox, 'kg', None, None, "the T.50's holds 467 Nm and weighs 80.5 kg with its housing")]
    # ---- mounts
    reach = max(wide * 0.8, 0.35)
    twist = peak * first  # what the housing feels when engine and gearbox are one block, through four mounts
    crash = mass * car.crash_g * G
    each = np.hypot(crash / 4, mass * 2.0 * G / 4 + twist / reach / 2)
    bolt = np.sqrt(each * 1.5 / (0.6 * 900e6) * 4 / np.pi)
    links['mounts'] = [_row('weight carried', mass, 'kg', None, None, ''), _row('load of each of four mounts in a crash', each / 1e3, 'kN', None, None, f'{car.crash_g:.0f} g forwards, torque in first gear'),
                       _row('screw for it, 10.9 steel', float(np.ceil(bolt * 1e3 / 2) * 2), 'mm', 14, bolt < 0.014, 'one each, in shear'),
                       _row('shaking that is left', one(found['shake']), 'm/s2', one(found['shake_limit']), one(found['misses']['shaking']) <= 0, 'of the engine alone, at full speed')]
    # ---- heat
    turns = 60.0 if _two(found) else 120.0
    n = round(one(s['litres']) / 1e3 / one(c['swept']))
    burned = one(c['energy']) * n * rpm / turns
    walls = one(c['heat']) * n * rpm / turns
    friction = one(found['fmep']) * one(s['litres']) / 1e3 * rpm / 120
    water, oil = heats(walls, burned, friction)
    flow = water / (3600.0 * 8)
    face = radiator(water)
    face_oil = oil * STEADY / (1.15 * THROUGH * 1007 * (120 - 35) * 0.55)
    links['cooling'] = [_row('heat into the water at full power', water * engines / 1e3, 'kW', None, None, 'walls and exhaust ports'), _row('water flow', flow * engines * 60, 'kg/min', None, None, '8 K warmer on its way'),
                        _row('radiator face for a track lap', face * engines, 'm2', car.radiator, face * engines < car.radiator, '45 % of full power on average, air at 35 C, 160 km/h'),
                        _row('heat into the oil at full power', oil * engines / 1e3, 'kW', None, None, 'pistons, bearings and friction'), _row('oil cooler face', face_oil * engines, 'm2', None, None, '')]
    links['oil'] = [_row('oil flow', oil * engines / (2100 * 870 * 25) * 6e4, 'l/min', None, None, '25 K warmer on its way'), _row('tank of the dry sump', max(6.0, 0.012 * power * engines / 1e3 + 4), 'l', None, None, 'a wet sump runs dry at 1.5 g of cornering, so there is a tank')]
    # ---- air, exhaust
    air = one(found['air']) * engines
    links['air'] = [_row('air at full power', air, 'kg/s', None, None, ''), _row('snorkel', np.sqrt(air / 1.15 / 60 / (np.pi / 4)) * 1e3, 'mm', None, None, 'one round one at 60 m/s'), _row('filter', air / 1.15 / 2.2, 'm2', None, None, 'of folded paper, 2.2 m/s')]
    if turbo:
        p_in = one(found['chamber']['p_plenum'])
        hot = compressed(p_in)
        cooler, taken = charge_cooler(air, hot, one(found['chamber']['T_plenum']))
        links['air'].append(_row('charge cooler face', cooler, 'm2', car.cooler, cooler < car.cooler, f'takes {taken / 1e3:.0f} kW out of the air at full power'))
    gas = air * 1.07
    links['exhaust'] = [_row('gas at full power', gas, 'kg/s', None, None, f'{one(c["T_exhaust"]) - 273:.0f} C at the valves'), _row('tail pipes, two', np.sqrt(gas * 287 * 900 / 1.05e5 / 110 / (np.pi / 4) / 2) * 1e3, 'mm', None, None, '110 m/s'),
                        _row('catalysts', one(s['litres']) * engines * (1.0 if not turbo else 1.4), 'l', None, None, 'one litre a litre; whether it passes a test is not simulated')]
    # ---- fuel, electrics
    burn = one(found['fuel_kg_s']) * engines
    density = {'petrol': 0.745, 'e85': 0.781}[fuel]
    links['fuel'] = [_row('fuel at full power', burn * 3600 / density, 'l/h', None, None, ''), _row('time at full power on a tank', tank_minutes(car, burn, fuel), 'min', MINUTES, tank_minutes(car, burn, fuel) > MINUTES, f'{car.tank:.0f} l'),
                     _row('lines', 8.0, 'mm', None, None, 'steel, on the other side of the tunnel from exhaust and turbochargers; see fuel.py for flow and pressure')]
    small, electric = electrics(n, rpm / turns, engines)
    crank = 22 * one(s['litres']) + 15
    links['electrics'] = [_row('power for engine and car', electric / 1e3, 'kW', WATTS / 1e3, electric < WATTS, 'coils, injectors, pumps, control unit, lights and climate; more needs 48 V'), _row('coils and injectors alone', small / 1e3, 'kW', None, None, ''),
                          _row('torque to start it', crank, 'Nm', None, None, '22 Nm a litre and cold oil')]
    # ---- balance, crash
    links['balance'] = [_row('car with driver and half a tank', whole, 'kg', None, None, ''), _row('weight on the front wheels', front * 100, '%', FRONT * 100, front > FRONT, 'under 36 % the front pushes wide'), _row('engine starts behind the front axle', seats, 'm', SEATS, seats > SEATS, 'seats and bulkhead need the first 1.45 m')]
    links['crash'] = [_row('crush space behind the engine', car.behind, 'm', 0.50, car.behind >= 0.50, 'for the 50 km/h rear crash of UN R153, gearbox included'), _row('engine pushed at the bulkhead', crash * engines / 1e3, 'kN', None, None, f'{car.crash_g:.0f} g, the mounts hold it')]
    run = drive(car, whole, power * engines, front)
    links['on the road'] = [_row('0 to 100 km/h', run['100'], 's', None, None, 'grip, drag and gear changes of 0.05 s; no turbo lag'), _row('0 to 200 km/h', run['200'], 's', None, None, ''), _row('0 to 300 km/h', run['300'], 's', None, None, ''),
                            _row('400 m from standing', run['400 m'], 's', None, None, ''), _row('top speed', top_speed * 3.6, 'km/h', None, None, 'if the tyres allow it')]
    kept = [r for rows in links.values() for r in rows if r['kept'] is not None]
    return {'links': links, 'kept': all(r['kept'] for r in kept), 'missed': [r['what'] for r in kept if not r['kept']], 'car_kg': whole, 'kw_per_kg_car': power * engines / 1e3 / whole, 'run': run}


def _two(found) -> bool:
    return 'two-stroke' in found.get('name', '')


def drive(car: Car, mass: float, power: float, front: float, *, step: float = 0.002) -> dict:
    """Flat out from standing. The engine is held near full power by close gears; the tyres carry what weight and downforce put on them."""
    v, x, t = 0.0, 0.0, 0.0
    out = {'100': np.inf, '200': np.inf, '300': np.inf, '400 m': np.inf}
    a = 0.0
    while t < 60 and (out['300'] == np.inf or out['400 m'] == np.inf):
        down = 0.6 * car.down * v * v
        rear = (1 - front) + a / G * car.centre / car.wheelbase
        load = (mass * G * (1.0 if car.all_wheels else min(rear, 1.0)) + down * (1.0 if car.all_wheels else 0.6))
        push = min(power * 0.88 * 0.94 / max(v, 1.0), car.grip * load)
        a = (push - 0.6 * car.drag * v * v - 0.013 * mass * G) / (mass * 1.05)
        if a < 1e-3:
            break
        v, x, t = v + a * step, x + v * step, t + step
        for key, there in (('100', v >= 27.78), ('200', v >= 55.56), ('300', v >= 83.33), ('400 m', x >= 402.3)):
            if there and out[key] == np.inf:
                out[key] = t
    return out
