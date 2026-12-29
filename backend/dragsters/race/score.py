"""What one car should do: weight, air, balance and time, from its data alone, in about a second.

The air of the bare body comes from ``smooth.panels``. What wheels, wheel wells, eyes and the cartridge add comes from the
3D flow solutions in ``docs/dragsters/race.md``, as the few numbers in ``ADDED``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from smooth.panels import air

from .car import CarSpec
from .run import Car, Cartridge, race

CARTRIDGE_AREA = np.pi * 18.6**2 / 4  # it sticks out of the tail and fills that much of it


@dataclass(frozen=True)
class Added:
    """Drag area (mm2) per mm2 of ... , fitted to 3D flow solutions."""
    outside_wheel: float = 0.55  # frontal area (diameter x width) of a wheel in the open
    outside_disc: float = 0.006  # both faces of it
    open_well: float = 0.10  # opening of a wheel well in the bottom
    eye: float = 1.0  # frontal area of the wire of a screw eye
    cartridge: float = 0.12  # its own cross section, behind the tail


ADDED = Added()


def drag(car: CarSpec, *, trip_mm: float | None = None, detail: tuple = (44, 12), added: Added = ADDED) -> dict:
    found = air(car.body, trip_mm=trip_mm, along=detail[0], around=detail[1], tail_open=CARTRIDGE_AREA)
    rows = {'skin friction': found.friction, 'shape': found.form + found.separated, 'flat tail': found.base, 'cartridge': added.cartridge * CARTRIDGE_AREA}
    for w in car.wheels():
        k, name = w['wheel'], w['axle']
        if w['inside']:
            z = float(car.body.at(w['x'])['bottom'])
            chord = 2 * np.sqrt(max((k.diameter / 2 + car.arch_gap) ** 2 - max(w['z'] - z, 0) ** 2, 0)) if z > 0 else k.diameter
            rows[f'{name} wheel wells'] = 2 * added.open_well * chord * (k.width + 2 * car.gap)
        else:
            rows[f'{name} wheels'] = 2 * (added.outside_wheel * k.diameter * k.width + added.outside_disc * 2 * np.pi * k.diameter**2 / 4)
    h = car.hardware
    rows['screw eyes'] = 2 * added.eye * h.eye_wire * 2 * (h.eye_inside + h.eye_wire)
    return {'drag_area': float(sum(rows.values())), 'parts': {k: float(v) for k, v in rows.items()}, 'lift_area': found.lift_area, 'pitch_volume': found.pitch_volume,
            'friction': found.friction, 'let_go': found.let_go, 'separated': found.separated}


def as_runner(car: CarSpec, aero: dict, mass_g: float | None = None) -> Car:
    w, h = car.weigh(), car.hardware
    front = car.front_axle_x
    return Car(mass_g=w['mass_g'] if mass_g is None else mass_g, rolling_mass_g=w['rolling_mass_g'], drag_area=aero['drag_area'], lift_area=aero['lift_area'],
               # about the front contact point, from about the origin
               pitch_volume=aero['pitch_volume'] + aero['lift_area'] * front, friction_share=min(aero['friction'] / max(aero['drag_area'], 1e-9), 1.0),
               axle_over_wheel=h.axle_diameter / min(car.front.diameter, car.rear.diameter), wheelbase=car.rear_axle_x - front, front_axle_x=front, cg_x=w['x'], cg_z=w['z'],
               cartridge_x=car.length - car.pocket_depth + 33.0, thrust_z=car.pocket_z)


def score(car: CarSpec, cartridge: Cartridge = Cartridge(), **options) -> dict:
    """Time with the skin's layer turbulent from the nose, with it laminar as long as theory allows, and their mean, which the search uses."""
    rough, calm = drag(car, trip_mm=4.0, **options), drag(car, **options)
    mean = {k: (rough[k] + calm[k]) / 2 for k in ('drag_area', 'lift_area', 'pitch_volume', 'friction', 'let_go', 'separated')}
    runs = [race(as_runner(car, a), cartridge) for a in (rough, calm, mean)]
    return {'time_s': runs[2]['time_s'], 'time_rough_s': runs[0]['time_s'], 'time_calm_s': runs[1]['time_s'], 'run': runs[2], 'aero': mean, 'rough': rough, 'calm': calm,
            'weight': car.weigh()}


__all__ = ['ADDED', 'Added', 'as_runner', 'drag', 'replace', 'score']
