"""The moving and still parts of an engine, sized by what they carry, and what they weigh.

Nothing here is a free number of the search: pistons, pins, rods, journals, webs and walls get the least size that carries the loads at the highest speed and pressure,
with the reserve stated below. The allowed stresses are those of sports and racing engines as built: ``published.py`` compares the results with the published weights of the
Honda RA005E's, Koenigsegg Jesko's, BMW S54's and other parts. SI units, arrays over many engines of one layout."""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .layout import Layout, Turning, fits, reach, turning

ALUMINIUM, STEEL, TITANIUM, TUNGSTEN = 2700.0, 7850.0, 4430.0, 17500.0  # kg/m3


@dataclass(frozen=True)
class Grade:
    """How far the materials are pushed. Pa of nominal stress unless said otherwise."""
    name: str
    piston: float  # kg/m3 of bore cubed at 95 bar, with pin and rings
    rod_pull: float  # tension at the highest speed
    rod_push: float  # compression at the highest pressure
    rod_density: float
    bearing: float  # peak pressure on pins
    crank_strength: float  # tensile strength of the shaft's steel; its fatigue strength follows from it
    wall: float  # m of a cast wall
    still: float  # what is bolted on, against the least that racing engines get away with, see ``still_parts``
    valve_density: float
    reserve: float = 1.15  # of the crankshaft's fatigue strength, as classification societies ask of ship's engines


GRADES = {
    'race': Grade('race', 330.0, 150e6, 270e6, TITANIUM, 110e6, 1300e6, 0.0032, 1.0, TITANIUM, 1.15),
    'supercar': Grade('supercar', 380.0, 150e6, 270e6, TITANIUM, 100e6, 1200e6, 0.0040, 2.0, TITANIUM),
    'steel': Grade('steel', 380.0, 210e6, 480e6, STEEL, 100e6, 1200e6, 0.0042, 2.0, STEEL),
    'road': Grade('road', 760.0, 150e6, 300e6, STEEL, 80e6, 950e6, 0.0050, 2.65, STEEL),
}


def stronger(grade: Grade, by) -> Grade:
    """The same materials with ``by`` times less stress in them: for engines that have to last."""
    return replace(grade, piston=grade.piston * by**0.7, rod_pull=grade.rod_pull / by, rod_push=grade.rod_push / by, bearing=grade.bearing / by, reserve=grade.reserve * by**0.5)


def _fillet(pin, main, web, width, radius, throw):
    """(bending, torsion) stress factors at the pin's fillet: UR M53, items 3.1 and 3.2."""
    s = np.clip(((pin + main) / 2 - throw) / pin, -0.5, 0.7)
    w, b, r = np.clip(web / pin, 0.2, 0.8), np.clip(width / pin, 1.1, 2.2), np.clip(radius / pin, 0.03, 0.13)
    t = 1 - s
    f = (-4.1883 + 29.2004 * w - 77.5925 * w**2 + 91.9454 * w**3 - 40.0416 * w**4 + t * (9.5440 - 58.3480 * w + 159.3415 * w**2 - 192.5846 * w**3 + 85.2916 * w**4)
         + t**2 * (-3.8399 + 25.0444 * w - 70.5571 * w**2 + 87.0328 * w**3 - 39.1832 * w**4))
    bend = 2.6914 * f * 2.1790 * w**0.7171 * (0.6840 - 0.0077 * b + 0.1473 * b**2) * 0.2081 * r**-0.5231
    twist = 0.8 * r ** (-0.322 + 0.1015 * t) * (7.8955 - 10.654 * b + 5.3482 * b**2 - 0.857 * b**3) * w**-0.145
    return bend, twist


NITRIDED = 1.35  # what a hard skin under pressure adds in the fillet; UR M53 wants it shown by test, engine makers count on 1.3 to 1.6


def fatigue_strength(strength, pin, radius, factor=1.05 * NITRIDED):
    """Pa that a forged and nitrided shaft's fillet stands for ever: UR M53, item 6, for continuous grain flow."""
    sb, d = strength / 1e6, pin * 1e3
    return factor * (0.42 * sb + 39.3) * (0.264 + 1.073 * d**-0.2 + (785 - sb) / 4900 + 196 / sb * np.sqrt(1 / (radius * 1e3))) * 1e6


def size(q: Layout, e: dict, grade: Grade, *, turn: Turning | None = None) -> dict:
    """Every part of the engine. ``e``: bore, stroke, rod (centres), p_max, rpm_max, valve_in, valve_ex, lift_in, lift_ex, open_in, ratio, bmep, and optional ``bridge``."""
    turn = turn or turning(q)
    B, S, L = e['bore'], e['stroke'], e['rod']
    omega, area, p = e['rpm_max'] * np.pi / 30, np.pi / 4 * B**2, e['p_max']
    lam = S / 2 / L
    ends = 2 if q.kind == 'opposed' else 1  # pistons in a bore
    n = q.cylinders
    out = {}
    # piston with pin and rings: as thick as the pressure asks
    piston = grade.piston * B**3 * np.maximum(p / 95e5, 0.75)
    pin_d = np.maximum(0.185 * B * np.sqrt(np.maximum(p / 95e5, 0.75)), 0.014)
    height = 0.26 * B + 0.5 * pin_d * 0.35  # pin's middle to crown
    pull = piston * S / 2 * omega**2 * (1 + lam)
    push = p * area
    shank = np.maximum(pull * 1.25 / grade.rod_pull, push / grade.rod_push)
    # crank pin: carries gas at firing and the pistons at the highest speed. Two or more rods sit side by side on it.
    # an estimate of the big end's own pull is in the factor
    load = np.maximum(push - 0.35 * pull, 1.45 * pull)
    share = 0.46  # width over diameter of one rod's bearing
    pin = np.sqrt(load / (share * grade.bearing))
    rods_on_pin = q.spokes if q.kind == 'crank' and q.spokes <= 3 else (1 if q.kind != 'crank' or q.spokes == 1 else 2)
    for _ in range(3):
        rod = grade.rod_density * (shank * (L - 0.5 * pin) + 3.8 * shank * pin)
        big = 0.68 * rod
        inertia = pull + big * S / 2 * omega**2
        load = np.maximum(push - 0.35 * inertia, 1.05 * inertia)
        pin = np.maximum(np.sqrt(load / (share * grade.bearing)), 0.8 * pin_d + 0.008)
    if rods_on_pin > 1 and q.spokes > 3:  # a star: one master rod carries the others, its bearing carries them all
        pin = pin * (1 + 0.06 * (q.spokes - 1))
        rod = rod * (1 + 0.35)
    rod_width = share * pin
    pin_width = rod_width * rods_on_pin * 1.06 + 0.001
    throws = q.rows
    torque_mean = e['bmep'] * area * S * ends * n / ((2 if q.two_stroke else 4) * np.pi) / q.shafts
    twist = 0.5 * push * S / 2 * 1.15 + torque_mean  # half the swing of the last journal's torque
    main, web = pin * 1.30, pin * 0.30
    radius = np.clip(0.055 * pin, 0.0018, 0.004)
    mains = throws + 1
    for _ in range(9):
        main_width = np.maximum(0.36 * main, 0.5 * rod_width * rods_on_pin * pin / main)
        bend_moment = 0.5 * load * (0.5 * main_width + 0.5 * web) * 0.9 * (1 if rods_on_pin == 1 else 1.15)
        face = pin * 1.9
        modulus = face * web**2 / 6
        k_bend, k_twist = _fillet(pin, main, web, pin_width, radius, S / 2)
        sigma, tau = k_bend * bend_moment / modulus, k_twist * twist / (np.pi / 16 * pin**3)
        stress = np.sqrt((sigma + 10e6) ** 2 + 3 * tau**2)
        reserve = fatigue_strength(grade.crank_strength, pin, radius) / stress
        lack = np.clip(grade.reserve / reserve, 0.85, 1.3)
        bending = (sigma**2) / (sigma**2 + 3 * tau**2)
        web = np.clip(web * lack ** (0.55 * (0.4 + bending)), 0.0075, 0.8 * pin)
        pin = np.maximum(pin * lack ** (0.33 * (1.2 - bending)), np.sqrt(load / (share * grade.bearing)))
        main = np.maximum(main * lack**0.10, 1.25 * pin)
        rod_width = np.minimum(share * pin, load / (pin * grade.bearing) * 1.0 + 0.002)
        pin_width = rod_width * rods_on_pin * 1.06 + 0.001
        radius = np.clip(0.055 * pin, 0.0018, 0.004)
    out.update(crank_reserve=reserve)
    rod = grade.rod_density * (shank * (L - 0.5 * pin) + 3.8 * shank * pin)
    big, small = 0.68 * rod, 0.32 * rod
    hub = 0.70 * pin  # radius that the big end sweeps round the crank pin
    if q.spokes > 3 and q.kind == 'crank':  # the master rod's two flanges hold the pins of the others
        link_pin = 0.80 * pin_d
        ear, knuckle = 0.82 * link_pin, 0.66 * pin + 0.82 * link_pin + 0.001
        hub = knuckle + ear
        flanges = grade.rod_density * (pin_width - 1.06 * rod_width) * 0.85 * (np.pi * (knuckle**2 - pin**2 / 4) + (q.spokes - 1) * np.pi / 2 * ear**2)
        link = grade.rod_density * (shank * (L - knuckle) + 3.0 * shank * link_pin)
        whole = rod + flanges + (q.spokes - 1) * (link + 7850 * np.pi / 4 * link_pin**2 * pin_width * 0.75)
        turns_with = big + flanges + (q.spokes - 1) * (0.55 * link + 7850 * np.pi / 4 * link_pin**2 * pin_width * 0.75)
        rod, big, small = whole / q.spokes, turns_with / q.spokes, (whole - turns_with) / q.spokes
        out.update(knuckle=knuckle, ear=ear, link_pin=link_pin)
    # how far apart the rows are: bores with a wall between them, or the shaft's own throws
    bridge = e.get('bridge', np.maximum(0.006, 0.075 * B * np.sqrt(np.maximum(p / 100e5, 0.7))))
    pitch = np.maximum(B + bridge, main_width + 2 * web + pin_width)
    if q.kind == 'ring':
        return _ring(q, e, grade, out, piston, rod, shank, pin_d, bridge, height, push, torque_mean)
    # the room that the shaft has to turn in: the foot of the bores, the pins' bosses under the pistons, and the skirts
    skirt = 0.42 * B
    foot, bores_end = L - S / 2 - (skirt - height), L - S / 2 - (0.8 * skirt - height)
    around = np.minimum(np.minimum(bores_end, L - S / 2 - 0.85 * pin_d), np.hypot(foot, 0.37 * B)) - 0.0015
    cheek = pin * 1.75 * (S / 2 + 0.5 * (pin + main) / 2)  # area of one web without its weight
    turning_mass = np.pi / 4 * pin**2 * pin_width * STEEL * 0.75 + 2 * cheek * web * STEEL * 0.35 + rods_on_pin * (q.spokes / rods_on_pin) * big
    held = turning_mass + 0.5 * q.spokes * (piston + small) * (1.0 if q.spokes > 1 else 0.7)
    swing = np.minimum(0.92 * S / 2 + 0.62 * pin + 0.012, 0.74 * S + 0.012)  # radius of the counterweights
    swing = np.minimum(swing, np.maximum(around, np.maximum(0.62 * main, 0.75 * swing)))  # smaller and of tungsten where a short rod leaves little room
    weight_radius = 0.62 * swing
    inside = 1.0 if q.rows <= 3 or q.spokes > 2 else 0.72  # throws that pull against each other need less
    counter = inside * held * S / 2 / weight_radius
    fits_steel = np.pi / 2 * swing**2 * 0.75 * 2 * web * STEEL
    heavy = np.clip(counter / fits_steel - 1, 0, 2.0)  # what does not fit as steel is tungsten
    shaft = (np.pi / 4 * main**2 * main_width * mains * 0.86 + throws * (np.pi / 4 * pin**2 * pin_width * 0.80 + 2 * cheek * web)) * STEEL + throws * counter * np.where(heavy > 0, 0.9, 1.0) + 0.6 * (main / 0.05) ** 2
    pistons_kg, rods_kg = n * ends * piston, n * ends * rod
    crank_kg = q.shafts * shaft
    length = throws * pitch + 0.045 + 0.35 * main + 0.6 * main_width  # with the drive of the cams at one end and the last bearing
    deck = L + S / 2 + height
    barrel = B + 2 * (grade.wall * 1.1 + 0.0045)
    out['spokes_clear'] = fits(q, barrel, foot) if q.kind == 'crank' else np.full_like(B, 1.0)
    # big ends pass the edge of the bore, that of the skirt, and so do the webs beside the crank pin, which meet a narrower part of the bore
    beside = np.sqrt(np.maximum((B / 2) ** 2 - (pin_width / 2 + web) ** 2, 0))
    out['rod_clear'] = np.minimum(np.minimum(np.hypot(B / 2, bores_end) - S / 2 - hub, np.hypot(L - (skirt - height), 0.37 * B) - hub), np.hypot(beside, bores_end) - np.hypot(0.62 * pin, S / 2 + 0.6 * pin)) - 0.0015
    out['skirt_clear'] = around - swing
    # still parts
    wall = grade.wall
    barrel_kg = np.pi * B * (S + 0.35 * B) * (wall * 1.25 + 0.0018) * ALUMINIUM * 1.9  # bore, jacket and what joins them
    bulk = mains * (main_width * 0.55) * (2.1 * swing) ** 2 * 0.55 * ALUMINIUM
    round_ = np.pi * 2 * (swing + 0.006) * length * wall * 1.7 * ALUMINIUM
    deck_plate = B * pitch * 0.008 * ALUMINIUM * 0.6
    caps = mains * (1.25 * main) ** 2 * main_width * 0.7 * STEEL * 0.55
    block = n * (barrel_kg + deck_plate) + q.shafts * (bulk + round_ + caps) + n * np.clip(deck - skirt - S - swing, 0, None) * np.pi * B * wall * 1.6 * ALUMINIUM
    block = block * (p / 100e5) ** 0.22 * (wall / 0.0032) ** 1.3
    if q.kind == 'opposed':
        heads = np.zeros_like(B)
        valves = np.zeros_like(B)
        tip = deck
        jacket = n * np.pi * B * 0.5 * S * 0.006 * ALUMINIUM * 2  # port belts
        block = block + jacket
        gear = 1.2 + 25 * main * (2 * deck) * 4  # train of gears between the shafts
    else:
        high = 1.05 * B + e['lift_in'] * 2.5
        fill = 0.45 * (wall / 0.005) ** 2.6  # metal in the head's box
        heads = n * pitch * np.maximum(1.55 * B, 0.12) * high * fill * ALUMINIUM * (p / 100e5) ** 0.15
        v = 4 * (0.9 * e['valve_in'] ** 2 * 0.0042 + np.pi / 4 * 0.0055**2 * 1.1 * B) * grade.valve_density * 1.15
        spring = 4 * 0.030 * (e['rpm_max'] / 9000) * (B / 0.09)
        cams = 2 * np.pi / 4 * 0.026**2 * 0.62 * pitch * STEEL + 4 * 0.03 * (B / 0.09) ** 2 + 4 * 0.022
        valves = n * (v + spring + cams)
        tip = deck + high
        gear = q.spokes * q.shafts * (0.9 + 5.5 * B) + np.where(q.shafts > 1, 6.0 * (main / 0.055) ** 2 * (q.shafts - 1), 0)
    height_, width, below = reach(q, barrel if q.kind == 'opposed' else np.maximum(1.55 * B, 0.12), deck, tip, swing + wall + 0.012)
    if q.shafts > 1 and q.kind == 'crank':  # side by side, as near as the crankcases and heads allow
        apart = np.maximum(2 * (swing + wall + 0.012), width if q.spokes > 1 and q.angle < 179 else np.maximum(1.62 * B, 2 * swing))
        if q.spokes == 2 and abs(q.angle - 180) < 1:
            height_ = height_ + (q.shafts - 1) * np.maximum(1.62 * B, 2 * (swing + wall))
        else:
            width = width + (q.shafts - 1) * apart
    if q.kind == 'opposed':
        width, height_ = q.spokes * barrel + 0.05, 2 * deck + 2 * (swing + wall)
    litres = area * S * ends * n * 1e3
    out.update(piston_kg=pistons_kg, rods_kg=rods_kg, crank_kg=crank_kg, block_kg=block, heads_kg=heads, valves_kg=valves, drive_kg=gear, one_piston=piston, one_rod=rod, one_crank=shaft,
               pin=pin, main=main, web=web, main_width=main_width, pin_width=pin_width, rod_width=rod_width, wrist=pin_d, shank=shank, pitch=pitch, deck=deck, height=height, skirt=skirt, foot=foot,
               barrel=barrel, swing=swing, tip=tip, length=length, width=width, tall=height_, below=below, litres=litres, mains=np.full_like(B, float(mains * q.shafts)), counter=counter,
               pull=pull, push=push, heavy=heavy, fillet=radius, p_design=p)
    big_r = S / 2
    w2 = omega**2
    both = piston + small
    out['shake_primary'] = turn.primary * both * big_r * w2
    out['shake_secondary'] = turn.secondary * both * big_r * w2 * lam
    out['shake_moment'] = (turn.primary_moment + turn.secondary_moment * lam) * both * big_r * w2 * pitch
    # twist: the shaft as springs and discs, held at the flywheel. One number: its first own frequency
    inertia = throws * ((turning_mass + 0.5 * q.spokes * both) * (S / 2) ** 2 + 0.5 * counter * swing**2)
    twist_length = throws * (main_width + 1.1 * pin_width * (main / pin) ** 4 + 1.6 * web * (main / pin) ** 1.0)
    spring_ = 80e9 * np.pi / 32 * main**4 / twist_length
    out['twist_hz'] = 0.25 * np.sqrt(spring_ / inertia)
    return out


def _ring(q, e, grade, out, piston, rod, shank, pin_d, bridge, height, push, torque):
    """A wobble plate on a slanted journal, with the cylinders in a ring round the shaft."""
    B, S, L, n = e['bore'], e['stroke'], e['rod'], q.cylinders
    ring = np.maximum(n * (B + bridge) / 2 / np.pi, S / 2 / np.tan(np.radians(22)))  # the plate leans 22 degrees at most
    lean = np.arctan(S / 2 / ring)
    tilt = push * ring  # one firing cylinder tips the shaft
    main = (32 * tilt * 1.4 / np.pi / (0.30 * grade.crank_strength)) ** (1 / 3)
    plate_h = np.sqrt(6 * push * (ring - 0.8 * main) / (0.35 * B * 260e6))
    plate = np.pi * ring**2 * plate_h * 0.42 * STEEL
    long = 2.2 * ring * np.tan(lean) + 2.6 * main
    shaft = np.pi / 4 * main**2 * (long + S + 0.12) * 0.7 * STEEL + 0.6 * plate * np.sin(lean)
    wall = grade.wall
    around = ring + B / 2 + wall + 0.012
    barrels = n * np.pi * B * (S + 0.35 * B) * (wall * 1.25 + 0.0018) * ALUMINIUM * 1.9
    case = 2 * np.pi * around * (long + L * 0.55) * wall * 1.8 * ALUMINIUM + 2 * np.pi * around**2 * 0.012 * ALUMINIUM
    barrels, case = barrels * (wall / 0.0032) ** 1.3, case * (wall / 0.0032) ** 1.3
    high = 1.05 * B + e['lift_in'] * 2.5
    heads = np.pi * (around**2 - (ring - B / 2) ** 2) * high * 0.45 * (wall / 0.005) ** 2.6 * ALUMINIUM
    v = 4 * (0.9 * e['valve_in'] ** 2 * 0.0042 + np.pi / 4 * 0.0055**2 * 1.1 * B) * grade.valve_density * 1.15
    valves = n * (v + 4 * 0.030 * (e['rpm_max'] / 9000) * (B / 0.09) + 0.35 * (B / 0.09))
    ones = np.ones_like(B)
    out.update(piston_kg=n * piston, rods_kg=n * rod, crank_kg=shaft + plate, block_kg=barrels + case, heads_kg=heads, valves_kg=valves, drive_kg=2.0 * ones, one_piston=piston, one_rod=rod,
               one_crank=shaft + plate, pin=main * 1.15, main=main, web=plate_h, main_width=0.7 * main, pin_width=0.5 * main, rod_width=0.5 * pin_d, wrist=pin_d, shank=shank, pitch=B + bridge,
               deck=L + S / 2 + height, height=height, skirt=0.42 * B, foot=L - S / 2, barrel=B + 0.02, swing=ring, tip=L + S / 2 + height + high, length=long + L + S + height + high,
               width=2 * around, tall=2 * around, below=around, litres=np.pi / 4 * B**2 * S * n * 1e3, mains=3 * ones, counter=0 * ones, pull=piston * S / 2 * (e['rpm_max'] * np.pi / 30) ** 2, push=push,
               heavy=0 * ones, fillet=0.004 * ones, p_design=e['p_max'], spokes_clear=ones, rod_clear=ones, skirt_clear=ones, crank_reserve=grade.reserve * ones, shake_primary=0 * ones, shake_secondary=0 * ones,
               shake_moment=0 * ones, twist_hz=2000 * ones, ring=ring, lean=lean)
    del torque
    return out


def still_parts(q: Layout, sized: dict, grade: Grade, power, air, boost) -> dict:
    """Everything bolted on, kg. ``power``: W, ``air``: kg/s, ``boost``: share of the engine that breathes through turbochargers (0 or 1)."""
    kw = power / 1e3
    n = q.cylinders
    B = np.sqrt(sized['litres'] / 1e3 / n / 0.785 / 0.09)  # a typical size only
    parts = {
        'pumps': 2.2 + 0.0075 * kw + 0.5 * sized['litres'] ** 0.5,
        'covers and sump': sized['length'] * (sized['width'] + 0.12) * 0.013 * 1000 + 0.6,
        'intake': 0.35 * n * (B / 0.09) + 1.2 + np.where(boost > 0, 1.0, 0.0),
        'exhaust': (0.42 * n + 7.0 * np.maximum(air, 0.05)) * np.where(boost > 0, 1.35, 1.0),
        'fuel and spark': 0.32 * n + 1.6 + 0.0012 * kw,
        'wires and sensors': 1.6 + 0.10 * n,
        'flywheel, starter, generator': 1.6 + 0.0028 * kw,
    }
    parts = {k: v * grade.still for k, v in parts.items()}
    parts['screws and seals'] = 0.030 * (sized['block_kg'] + sized['heads_kg'] + sized['crank_kg']) + 0.6
    parts['turbochargers'] = np.where(boost > 0, 3.0 + 19.0 * air, 0.0)
    return parts


MOVING = ('piston_kg', 'rods_kg', 'crank_kg', 'block_kg', 'heads_kg', 'valves_kg', 'drive_kg')


def weigh(q: Layout, sized: dict, grade: Grade, power, air, boost=0.0) -> dict:
    parts = {k[:-3].replace('_', ' '): sized[k] for k in MOVING}
    parts.update(still_parts(q, sized, grade, power, air, boost))
    parts['drive'] = parts['drive'] * grade.still
    parts['valves'] = parts['valves'] * grade.still**0.5
    return {**parts, 'all': sum(parts.values())}
