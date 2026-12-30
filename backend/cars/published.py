"""Real cars, to see how far the simulator is off. They are only ever compared with, never started from.

Figures are the makers' or measured ones (docs/cars/sources.md). What nobody publishes is guessed in the open: ``guessed`` names it."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from .road import Runner, corners, lap, sprint, stop, top_speed
from .tyres import ROAD, TRACK, Tyre

INCH = 0.0254
KG = 9.81


def tyre(width, share, rim) -> Tyre:
    return Tyre(width / 1e3, rim * INCH + 2 * width * share / 1e5, rim * INCH)


def pressed(kg, kmh) -> float:
    """m2 of downforce area from kg at a speed."""
    return kg * KG / (0.6 * (kmh / 3.6) ** 2)


@dataclass(frozen=True)
class Real:
    name: str
    runner: Runner
    says: dict = field(default_factory=dict)  # what was measured or claimed
    guessed: str = ''
    quick: Runner | None = None  # as set for its record of speed


def _car(kerb, power, front, wheelbase, height, track, cda, down, split, tyres, drive, **more) -> Runner:
    return Runner(mass=kerb + 80, front=front, height=height, wheelbase=wheelbase, track=track, drag=cda, down_front=down * split, down_rear=down * (1 - split), tyre_front=tyres[0], tyre_rear=tyres[1], power=power, drive=drive, **more)


def geared(top, speeds, wheel: Tyre) -> tuple:
    """Whole reductions from the speed (km/h) that each gear reaches at ``top`` rpm."""
    return tuple(top * np.pi / 30 * wheel.rolling / (v / 3.6) for v in speeds)


def _torque(rows) -> tuple:
    return tuple(r for r, _ in rows), tuple(nm * r * np.pi / 30 for r, nm in rows)


CHIRON = _car(1995, 1177e3, 0.44, 2.711, 0.45, 1.705, 0.41 * 2.07, 0.26 * 2.07, 0.23, (tyre(285, 30, 20), tyre(355, 25, 21)), 'all', slip=0.06 * 2.07, keeps=0.2, brake_area=0.18 * 2.07, lag=0.6, shift=0.03, compound=ROAD,
              curve=_torque(((1000, 700), (2250, 1600), (7000, 1600), (7100, 1560), (7400, 1300))), gears=geared(7100, (100, 160, 210, 280, 340, 415, 505), tyre(355, 25, 21)))
JESKO = _car(1420, 1177e3, 0.44, 2.700, 0.44, 1.69, 0.43 * 1.88, pressed(1000, 290), 0.42, (tyre(265, 35, 20), tyre(325, 30, 21)), 'rear', shift=0.02, compound=TRACK, lag=0.35, held=0.92,
             curve=_torque(((1000, 500), (2700, 1000), (5100, 1500), (7800, 1441), (8500, 1250))), gears=geared(8500, (90, 125, 165, 212, 266, 326, 392, 462, 540), tyre(325, 30, 21)))
ABSOLUT = replace(JESKO, mass=1390 + 80, drag=0.278 * 1.88, down_front=pressed(20, 250), down_rear=pressed(20, 250), brake_area=0.0)
AGERA = _car(1395, 1014e3, 0.44, 2.662, 0.44, 1.68, 0.37 * 1.873, pressed(485, 250), 0.40, (tyre(265, 35, 19), tyre(345, 30, 20)), 'rear', shift=0.10, lag=0.6, held=0.92, slip=0.04 * 1.873, keeps=0.5, compound=TRACK)
NEVERA = _car(2300, 1408e3, 0.48, 2.745, 0.42, 1.68, 0.30 * 2.11, pressed(326, 250) * 0.5, 0.4, (tyre(275, 35, 20), tyre(325, 30, 20)), 'all', lag=0.0, shift=0.0, compound=TRACK, launch=0.305, loss=0.06, brake_area=0.25)
P1 = _car(1490, 674e3, 0.42, 2.670, 0.44, 1.63, 0.38 * 1.98, pressed(600, 257), 0.42, (tyre(245, 35, 19), tyre(315, 30, 20)), 'rear', shift=0.05, lag=0.3, held=0.92, compound=TRACK, brake_area=0.2)
ONE = _car(1695, 782e3, 0.42, 2.720, 0.42, 1.66, 0.42 * 2.0, pressed(750, 250), 0.42, (tyre(285, 35, 19), tyre(335, 30, 20)), 'all', shift=0.08, lag=0.1, held=0.9, compound=TRACK)
GT3RS = _car(1450, 386e3, 0.40, 2.457, 0.46, 1.60, 0.42 * 2.1, pressed(860, 285), 0.30, (tyre(275, 35, 20), tyre(335, 30, 21)), 'rear', shift=0.03, lag=0.0, held=0.95, compound=TRACK)
F1 = _car(1140, 461e3, 0.42, 2.718, 0.43, 1.52, 0.57, 0.05, 0.4, (tyre(235, 45, 17), tyre(315, 45, 17)), 'rear', shift=0.25, lag=0.0, held=0.75, compound=replace(ROAD, name='road tyre of 1993', grip=1.05))
CZINGER = _car(1240, 932e3, 0.43, 2.720, 0.42, 1.68, 0.42 * 1.9, pressed(1000, 290), 0.42, (tyre(265, 35, 20), tyre(325, 30, 21)), 'all', shift=0.05, lag=0.2, held=0.9, compound=TRACK)

CARS = (
    Real('Bugatti Chiron Super Sport 300+', CHIRON, {100: 2.4, 200: 5.8, 300: 12.1, 400: 28.6, '400-0 s': 10.6, '400-0 m': 520, '300-0 m': 270, '100-0 m': 33, 'side g': 1.5, 'top km/h': 490.5}, 'frontal area, balance'),
    Real('Koenigsegg Jesko Absolut', ABSOLUT, {400: 16.77, '400-0 s': 8.44, 'top km/h': None}, 'balance; road was damp', ),
    Real('Koenigsegg Agera RS, 1 MW', AGERA, {'top km/h': 447.2}, 'drag, balance'),
    Real('Rimac Nevera', NEVERA, {100: 1.82, 200: 4.42, 300: 9.23, 400: 21.32, '400-0 s': 8.62, '100-0 m': 29.1, '400 m': 8.26}, 'downforce, frontal area'),
    Real('McLaren P1', P1, {100: 2.8, 200: 6.8, 300: 16.5, '300-0 m': 246, '300-0 s': 6.2, '400 m': 9.8, 'Austin': 137.12}, 'drag with the wing up, balance'),
    Real('Mercedes-AMG ONE', ONE, {100: 2.9, 200: 7.0, 300: 15.6, 'Monza': 103.902, 'Hockenheim': 98.563, 'Spielberg': 86.846, 'Nuerburgring': 116.096}, 'drag, downforce, balance'),
    Real('Porsche 911 GT3 RS (992)', GT3RS, {100: 3.2, 'top km/h': 296}, 'drag, balance'),
    Real('McLaren F1', F1, {'top km/h': 386.4}, 'grip of its tyres'),
    Real('Czinger 21C', CZINGER, {'Austin': 131.33}, 'drag, downforce, balance'),
)


def compare(real: Real, tracks: dict | None = None) -> dict:
    """What the simulator gives for everything that is published of one car: {what: (found, published)}."""
    out, car = {}, real.runner
    run = sprint(car, to=402)
    for key, value in real.says.items():
        if isinstance(key, int):
            out[f'0 to {key} km/h, s'] = (run['speed'].get(key, np.nan), value)
        elif key == '400 m':
            out['400 m, s'] = (run['400 m'], value)
        elif key == 'side g':
            out['sideways, g'] = (float(corners(car, np.array([25.0]))[0]) / KG, value)
        elif key == 'top km/h':
            out['top speed, km/h'] = (top_speed(car) * 3.6, value)
        elif '-0' in key:
            t, x = stop(car, float(key.split('-')[0]) / 3.6)
            out[f'{key.split("-")[0]} to 0 km/h, {key[-1]}'] = (t if key.endswith('s') else x, value)
        elif tracks and key in tracks:
            out[f'lap of {key}, s'] = (lap(car, *tracks[key]), value)
    return out
