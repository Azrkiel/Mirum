"""What holds the car together, and what happens to the people in a crash. Quick rules for the search; ``shells.py`` solves the finished tub with finite elements."""
from __future__ import annotations

import numpy as np

from .electric import radius

CARBON, CORE = 1550.0, 60.0  # kg/m3 of laid cloth and of honeycomb with its glue films
THICK = 0.020  # m of core
SHEAR = 21e9  # Pa: shear stiffness of a laminate with most plies at 45 degrees
WORKS = (1.118, 1.227, 0.172, 0.335)  # how much of the sums below the sills in twist, the tunnel in twist, the pair of sills in bending and the box round the legs really give, against shells.py on 26 random tubs: spread of 11 %
EATS = 45e3  # J that a kilogram of crushed carbon tube takes
NEEDS = 40e3  # Nm per degree between the axles, the least


def tub(car) -> dict:
    """Sills, floor, tunnel and the two walls of a tub of carbon sandwich: its weight, and its stiffness as closed thin-walled tubes side by side."""
    from .car import SIDE
    v, a = car.v, car.at
    t = v['ply'] / 1e3
    long = a['wall'] - a['feet'] + 0.06
    begins = float(np.clip(a['front'] + car.tyres[0].outer / 2 + 0.09, a['feet'] - 0.06, a['hip'] - 0.35))  # sills cannot begin before the front wheels end
    narrow = begins - (a['feet'] - 0.06)
    half = SIDE[car.plan.seats] + 0.27
    legs = SIDE[car.plan.seats] + 0.195
    wide = 2 * (half + v['sill_wide'])
    high, sill = v['sill'], v['sill_wide']
    tunnel = (0.16, 0.31 if 'front_engine' in a or car.plan.drive == 'all' else 0.24)  # m wide and high: higher where a shaft runs through it, over the battery
    front, back = 0.36, 0.75
    seats = car.plan.seats == 'line'
    area = (long - narrow) * wide + narrow * 2 * legs + 2 * (long - narrow) * (2 * high + sill) + (0 if seats else long * (2 * tunnel[1] + tunnel[0])) + 2 * legs * front + 2 * half * back + 2 * sill * high + (narrow + 0.25) * (2 * legs + 4 * front)  # floor, sills, tunnel, walls, box round the legs
    face = 2 * t * CARBON + THICK * CORE + 0.55
    mass = area * face * 1.18 + 6.0  # plies on top where loads enter; screws and inserts
    # Bredt: a closed tube twists by its enclosed area. Each sill, and the tunnel; between them the sills also work against each other through floor and walls
    both = 2 * t
    sills = long - narrow
    one = 4 * (sill * high) ** 2 * both * SHEAR / (2 * (sill + high))
    middle = 0.0 if seats else 4 * (tunnel[0] * tunnel[1]) ** 2 * both * SHEAR / (2 * sum(tunnel))  # with seats in line there is no tunnel
    flex = 38.5e9 * both * (high**3 / 6 + high**2 * sill / 2)  # bending stiffness of a sill as a box
    pair = 6 * flex * (wide - sill) ** 2 / sills**2  # sills bend in opposite ways while the walls stay flat
    ahead = 4 * (2 * legs * front) ** 2 * both * SHEAR / (2 * (2 * legs + front))  # the closed box round the legs
    w = WORKS
    whole = 1 / (narrow / (w[3] * ahead + w[1] * middle) + sills / (w[0] * 2 * one + w[1] * middle + w[2] * pair)) * np.pi / 180
    return {'mass': mass, 'stiff': whole, 'area': area, 'long': long, 'wide': wide, 'face': face, 'half': half, 'legs': legs, 'wide_from': begins, 'tunnel': tunnel, 'sums': (2 * one, middle, pair, ahead, narrow, sills)}


def crash(car) -> dict:
    """Head on at 56 km/h into a wall, 50 km/h from behind, and rolled over. Energy that has to go into tubes, over the length that is free for it."""
    a, p = car.at, car.plan
    guess = 1250.0 + 210 * (p.engines - 1)  # the weight depends on the crash and the crash on the weight: near enough here, judged with the real one in ``people``
    e = car.electric
    if e:  # what a hybrid carries on top has to be stopped too
        guess += e['pack']['kg'] + e['front_kg'] + e['rear_kg']
    front = 0.5 * guess * 15.56**2
    free = a['front_engine'][0] - 0.02 if 'front_engine' in a else a['feet'] - 0.08
    hard = 0.12  # cooler, lamps, what does not fold
    if car.electric.get('front'):
        hard += 2 * radius(car.v['motors'])  # nor do motors
    crush = max(free - hard, 0.05) * 0.78
    last = max(a['gearbox'][1], a.get('rear_engine', (0, 0))[1])
    behind = max(a['end'] - last - 0.03, 0.02) * 0.78
    return {'front_kg': front * 0.80 / EATS * 1.3, 'rear_kg': 0.25 * 0.5 * guess * 13.9**2 / EATS * 1.3, 'crush': crush, 'behind': behind}


def people(car, mass: float) -> dict:
    """Mean pull on the people head on, in g: a real pulse has a peak about 1.5 times as high."""
    c = car.crash
    return {'front_g': 15.56**2 / 2 / c['crush'] / 9.81, 'rear_m': c['behind'], 'roof_n': 3.0 * mass * 9.81}
