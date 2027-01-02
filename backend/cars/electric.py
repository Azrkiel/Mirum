"""The electric half of a hybrid: motors at the front wheels or at the gearbox, a generator on the shaft of each turbocharger, and the traction battery between them.

Weights and limits follow machines that are built and published (docs/cars/sources.md), not the best of the laboratories. What a race team might reach beyond them is a question for ``prove``, not for the search."""
from __future__ import annotations

import numpy as np

MOTORS = ('front', 'gearbox', 'both')  # one at each front wheel; one on the gearbox's input shaft; all three
PACKS = ('back', 'knees')  # between the seats and the tank, or under the knees in two halves

MOTOR = 39.0 / 597.0  # kg per kW at its peak: Koenigsegg's Dark Matter
INVERTER = 15.0 / 750.0  # Koenigsegg's David
FRONT = 0.028, 9.0  # kg per kW and kg: gears, housing and mounts of the two at the front wheels
REAR = 0.013, 3.0  # the same for one that sits on a shaft that is there anyway
TURNS = 0.080, 2.0  # kg per kW and for each turbocharger: a generator of 22 kW per kg, its inverter and its housing
WIDE = 2.0  # over how much speed such a motor holds its peak power: 1250 Nm and 597 kW, to 8500 rpm
GOOD = 0.94  # motor and inverter, from the battery's leads to the shaft or back
GEARS = 0.97
STEADY = 0.55  # of its peak that a motor holds for good, as the mean of squares: YASA says 350 to 400 of 750 kW
VOLTS = 650.0

# Two kinds of pack, whole and with their liquid. kW per kg for ten seconds, kWh per kg, kW per kg while charging
POWER_PACK = 500.0 / 75.0, 4.5 / 75.0, 200.0 / 75.0  # Koenigsegg's 800 V pack
ENERGY_PACK = 0.60 * 0.180 / 0.071, 0.60 * 0.018 / 0.071, 0.60 * 0.097 / 0.071  # of Molicel's P50B cells, 60 % of the pack's weight
USED = 0.80  # of the energy between full and empty
LOSES = 0.21  # of the power at its peak becomes heat in the cells: 60 A through 12.8 mOhm at 3.6 V, and about the same from the voltages of Koenigsegg's pack
WARMS = 0.60 * 1000.0  # J/K for a kilogram of pack: only the cells take part in ten seconds
RISES = 30.0  # K that they may warm in one go, from 40 C
HOT = 60.0  # C of the liquid that cools cells, motors and inverters
LITRE = 1.9  # kg
KNEES = 25.0  # litres that fit under the knees of two people, or under those of one in a narrow tub when the battery takes the shape of what the legs leave


def pack(kw: float, kwh: float) -> dict:
    """The lightest traction battery that gives ``kw`` and holds ``kwh``: of either kind of cell, or of something between the two."""
    (p1, e1, i1), (p2, e2, i2) = POWER_PACK, ENERGY_PACK
    ways = [(max(kw / p1, kwh / e1), 0.0), (0.0, max(kw / p2, kwh / e2))]
    b = (kwh - kw * e1 / p1) / (e2 - p2 * e1 / p1)
    a = (kw - b * p2) / p1
    if a >= 0 and b >= 0:
        ways.append((a, b))
    a, b = min(ways, key=sum)
    kg = max(a + b, 1e-6)
    return {'kg': a + b, 'kwh': a * e1 + b * e2, 'joules': (a * e1 + b * e2) * 3.6e6 * USED, 'out': (a * p1 + b * p2) * 1e3, 'in': (a * i1 + b * i2) * 1e3, 'litres': (a + b) / LITRE, 'power_cells': a / kg}


def radius(kw: float) -> float:
    """m of one of two front motors that give ``kw`` together."""
    return float(np.clip(70 + 0.16 * kw, 75, 130)) / 1e3


def around(kw: float, room: float) -> tuple[float, float]:
    """(m of radius, m along the shaft) of the motor at the gearbox. Where the shaft lies too near to the road for a disc as wide as it would like to be, it gets discs one behind the other: torque goes with area and length."""
    wide = float(np.clip(95 + 0.15 * kw, 105, 150)) / 1e3
    fits = float(np.clip(room, 0.085, wide))
    return fits, 0.076 * (wide / fits) ** 2


def spun(watts: float) -> tuple[float, float]:
    """(m of radius, m along the shaft) of a motor on a turbocharger's shaft: a rotor of 44 mm that pulls with 25 kPa in its gap, full torque up to 57,000 rpm, and 12 mm of winding at each end."""
    return 0.045, float(watts) / 6000.0 / (2 * np.pi * 0.022**2 * 25e3) + 0.024


def cable(watts: float, long: float) -> dict:
    """There and back at some 650 V: 8 A for every mm2, since the peak lasts seconds."""
    size = max(watts / VOLTS / 8.0, 4.0)
    return {'mm2': size, 'kg': 2 * long * size * 8.96e-3 * 1.28}


def equip(car) -> dict:
    """Everything electric of one hybrid, in W, kg, m. A petrol car has none."""
    p, v = car.plan, car.v
    if not p.hybrid:
        return {}
    front = v['motors'] * 1e3 if p.motors in ('front', 'both') else 0.0
    rear = v['motor_rear'] * 1e3 if p.motors in ('gearbox', 'both') else 0.0
    made = car.card.get('made', 0.0) * p.engines
    turbos = car.card.get('turbos')
    shafts = max(turbos.drives, turbos.makes) * p.engines if turbos else 0.0  # W on each side; their battery is the front motors', which give way
    cells = pack(max((front + rear) / GOOD - made, 20e3) / 1e3, v['battery'])
    return {'front': front, 'rear': rear, 'made': made, 'pack': cells, 'front_kg': (MOTOR + INVERTER + FRONT[0]) * front / 1e3 + FRONT[1] if front else 0.0, 'rear_kg': (MOTOR + INVERTER + REAR[0]) * rear / 1e3 + REAR[1] if rear else 0.0,
            'shafts': shafts, 'shafts_kg': TURNS[0] * 2 * shafts / 1e3 + 2 * p.engines * TURNS[1] if shafts else 0.0, 'made_kg': TURNS[0] * made / 1e3 + 2 * p.engines * TURNS[1] if made else 0.0}


def warmth(run: dict, car) -> dict:
    """W into the cooling loop as the mean of a lap: ``run`` from ``road.lap`` of a hybrid."""
    return {'cells': run['cells_w'], 'machines': run['machines_w'], 'all': run['cells_w'] + run['machines_w']}


__all__ = ['GEARS', 'GOOD', 'MOTORS', 'PACKS', 'STEADY', 'around', 'cable', 'equip', 'pack', 'radius', 'warmth']
