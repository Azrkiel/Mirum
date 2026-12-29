"""What one car should do: weight, air, balance and time, from its data alone, in about a second.

The air of the bare body comes from ``smooth.panels``. What wheels, wheel wells, eyes and the cartridge add comes from the
3D flow solutions in ``docs/dragsters/race.md``, as the few numbers in ``ADDED``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from smooth.panels import airs, vortices

from .car import CarSpec
from .run import Car, Cartridge, race

CARTRIDGE_MIDDLE = 31.0  # mm from its round bottom to its balance point
CARTRIDGE_AREA = np.pi * 18.6**2 / 4  # it sticks out of the tail and fills that much of it


@dataclass(frozen=True)
class Added:
    """What wheels, wells and small parts do, fitted to 3D flow solutions (``docs/dragsters/race.md``). Drag areas in mm2."""
    outside_wheel: float = 1.28  # of the frontal area (diameter x width) of a wide wheel in the open, with what it does to the body beside it
    outside_thin: float = 1.19  # how much less for a very thin one
    outside_width: float = 1.76  # mm of width over which that fades
    inside_edge: float = 7.5  # for each mm of width of a wheel inside the body, however low the belly
    inside_wheel: float = 0.7  # more for each mm that it shows below the belly just ahead of it
    eye: float = 1.0  # frontal area of the wire of a screw eye outside the channel
    cartridge: float = 0.12  # its own cross section, behind the tail
    lift_inside: float = 900.0  # the rear wheels dam up the air under the belly, and that lifts the car
    lift_outside: float = 1250.0
    lift_ahead: float = 60.0  # mm in front of the rear axle, where that push acts


ADDED = Added()


def drag(car: CarSpec, *, detail: tuple = (44, 12), added: Added = ADDED, **options) -> tuple[dict, dict]:
    """The air's hold on the car with a skin that is turbulent from the nose (sealed and sanded by hand) and one that is laminar as long as theory allows."""
    return tuple(_add(car, found, added) for found in airs(car.body, (4.0, None), along=detail[0], around=detail[1], tail_open=CARTRIDGE_AREA, **options))


def _add(car: CarSpec, found, added: Added) -> dict:
    rear = car.wheels()[1]
    dammed = added.lift_inside if rear['inside'] else added.lift_outside
    lift = found.lift_area + dammed
    rows = {'skin friction': found.friction, 'shape': found.form, 'flat tail': found.base, 'cartridge': added.cartridge * CARTRIDGE_AREA, 'lift': vortices(lift, found.width)}
    for w in car.wheels():
        k, name = w['wheel'], w['axle']
        if w['inside']:
            rows[f'{name} wheels'] = 2 * k.width * (added.inside_edge + added.inside_wheel * shows(car, w))
        else:
            rows[f'{name} wheels'] = 2 * (added.outside_wheel - added.outside_thin * np.exp(-k.width / added.outside_width)) * k.diameter * k.width
    h = car.hardware
    out = [np.clip((float(car.body.at(x)['bottom']) - (car.line_z - car.ring / 2)) / car.ring, 0, 1) for x in car.eyes]
    rows['screw eyes'] = added.eye * h.eye_wire * 2 * (h.eye_inside + h.eye_wire) * float(sum(out))
    return {'drag_area': float(sum(rows.values())), 'parts': {k: float(v) for k, v in rows.items()}, 'lift_area': lift, 'pitch_volume': found.pitch_volume - dammed * (rear['x'] - added.lift_ahead),
            'friction': found.friction, 'let_go': found.let_go}


def shows(car: CarSpec, w: dict) -> float:
    """How far a wheel inside the body stands out below the belly where the air meets it: just ahead of its well, and at the well."""
    ahead = w['x'] - w['wheel'].diameter / 2 - car.arch_gap
    return float(np.mean(car.body.at(np.clip([ahead - 6, ahead, w['x'] - w['wheel'].diameter / 3], 0, car.length))['bottom']))


def as_runner(car: CarSpec, aero: dict, mass_g: float | None = None) -> Car:
    w, h = car.weigh(), car.hardware
    front = car.front_axle_x
    return Car(mass_g=w['mass_g'] if mass_g is None else mass_g, rolling_mass_g=w['rolling_mass_g'], drag_area=aero['drag_area'], lift_area=aero['lift_area'],
               # about the front contact point, from about the origin
               pitch_volume=aero['pitch_volume'] + aero['lift_area'] * front, friction_share=min(aero['friction'] / max(aero['drag_area'], 1e-9), 1.0),
               axle_over_wheel=h.axle_diameter / min(car.front.diameter, car.rear.diameter), wheelbase=car.rear_axle_x - front, front_axle_x=front, cg_x=w['x'], cg_z=w['z'],
               cartridge_x=car.length - car.pocket_depth + CARTRIDGE_MIDDLE, thrust_z=car.pocket_z)


def standing(car: CarSpec, cartridge: Cartridge = Cartridge()) -> float:
    """Share of the weight on the front axle when the car stands at the start with a full cartridge. Below 0 it sits on its tail."""
    w, full = car.weigh(), cartridge.shell_g + cartridge.gas_g
    middle = (w['mass_g'] * w['x'] + full * (car.length - car.pocket_depth + CARTRIDGE_MIDDLE)) / (w['mass_g'] + full)
    return float((car.rear_axle_x - middle) / (car.rear_axle_x - car.front_axle_x))


def score(car: CarSpec, cartridge: Cartridge = Cartridge(), solved: dict | None = None, **options) -> dict:
    """Time with the skin's layer turbulent from the nose, with it laminar as long as theory allows, and their mean, which the search uses.

    ``solved`` is what a 3D flow solution of this very car says (drag, lift, moment, friction; its skin is turbulent from the nose).
    It takes the place of the estimate, and the estimate only says how much a laminar skin would save.
    """
    rough, calm = drag(car, **options)
    if solved:
        saved = {k: calm[k] - rough[k] for k in ('drag_area', 'friction')}
        eyes = rough['parts']['screw eyes']  # not in the 3D solution
        rough = {**rough, 'drag_area': solved['drag_area'] + eyes, 'lift_area': solved['lift_area'], 'pitch_volume': solved['pitch_volume'], 'friction': solved['friction'],
                 'parts': {**solved['parts'], 'screw eyes': eyes}}
        calm = {**rough, **{k: rough[k] + min(v, 0.0) for k, v in saved.items()}}
    mean = {k: (rough[k] + calm[k]) / 2 for k in ('drag_area', 'lift_area', 'pitch_volume', 'friction', 'let_go')}
    runs = [race(as_runner(car, a), cartridge) for a in (rough, calm, mean)]
    return {'time_s': runs[2]['time_s'], 'time_rough_s': runs[0]['time_s'], 'time_calm_s': runs[1]['time_s'], 'run': runs[2], 'aero': mean, 'rough': rough, 'calm': calm,
            'weight': car.weigh(), 'solved': bool(solved)}


__all__ = ['ADDED', 'Added', 'as_runner', 'drag', 'replace', 'score', 'standing']
