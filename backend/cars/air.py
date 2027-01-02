"""The air: what it takes and what it gives, in the setting for the track and in the one for top speed.

What a shell with its wheels feels was learned from 3D solutions (``learned.py``), and ``flow.py`` is the 3D solution itself. Panels, which do well for the closed drops of ``backend/dragsters``, were tried first:
for the lift of a car they were wrong by more than the lift itself, because the air leaves a car's tail and rolls up at its sides. Wing, flaps, radiators with their grilles and ducts, and the fan are sums on paper."""
from __future__ import annotations

import numpy as np

from .electric import HOT

RHO = 1.20
G = 9.81
DOUBT = 0.8  # spreads of not knowing that count against a car


def walled(car, fast=False) -> bool:
    """Does a wall under the nose and skirts keep the wind from under the car in this setting? Then its air is another one, and learned on its own."""
    return bool(car.plan.fan and car.plan.dam and not fast)


def body(car, fast=False, doubt: float = DOUBT, extra: tuple = ()) -> dict:
    """Drag, downforce on both axles (m2) of the shell with its wheels: the worse end of what the learned model holds for likely."""
    from .learned import known, shut_traits, traits
    shut = walled(car, fast)
    say = known(tuple(r for r in extra if bool(r[4:] and r[4]) == shut), shut).say(shut_traits(car) if shut else traits(car, fast))
    (drag, d1), (down, d2), (turn, d3) = say['drag'], say['down'], say['turn']
    low, side = down - doubt * d2, 0.7 * doubt * d3  # at both ends, since nobody knows to which of them the air is unkind
    return {'skirts': shut, 'drag': max(drag + doubt * d1, 0.15), 'down': low - 2 * side, 'front': low / 2 - turn - side, 'rear': low / 2 + turn - side, 'likely': {'drag': drag, 'down': down, 'front': down / 2 - turn, 'rear': down / 2 + turn}, 'unsure': {'drag': d1, 'down': d2, 'turn': d3}}


def wing(car, fast=False) -> dict:
    v = car.v
    span, chord = v['span'] * v['wide'], v['chord']
    area = span * chord
    if not car.wing:
        return {'down': 0.0, 'drag': 0.0, 'area': 0.0}
    q = 0.82  # of the speed's pressure arrives behind the canopy
    slim = span / chord * 1.35  # plates at the ends make it act longer
    lift = (v['lift_fast'] if fast else v['lift']) * slim / (slim + 2) * 1.25  # for top speed the wing lies flatter
    drag = 0.010 + 0.012 * lift**2 / 4 + lift**2 / (np.pi * slim * 0.92)
    return {'down': q * lift * area, 'drag': q * drag * area + 0.005, 'area': area}


CORE = 9.0  # pressure that a radiator 50 mm deep takes, over the pressure of the air's speed through its face
RAMS, LEAVES = 0.62, -0.12  # pressure coefficients at a grille beside the cockpit and at an outlet behind the wheels


def duct(face: float, grille: float, speed, share=1.0) -> dict:
    """Air through a radiator of ``face`` m2 behind openings of ``grille`` times that area (a mesh leaves 72 % of an opening). ``share``: how far the flaps behind it are open."""
    loss = CORE / share**2 + 0.5 * (1 / (grille * 0.72)) ** 2 + 0.6
    ratio = np.sqrt((RAMS - LEAVES) / loss)
    through = ratio * speed
    leaves = np.sqrt(max(1 - RAMS + RAMS - (loss * ratio**2) - LEAVES, 0.02))
    return {'speed': through, 'flow': face * through, 'drag': 2 * face * ratio * (1 - 0.92 * min(leaves, 1.0))}


def takes(face: float, through, hot: float, outside: float = 35.0):
    """W that a radiator gives to the air; slower air leaves warmer."""
    units = 1.05 * (10.0 / np.maximum(through, 0.5)) ** 0.38
    return (1 - np.exp(-units)) * 1.15 * face * through * 1007 * (hot - outside)


def cooling(car, speed, share_of_power, *, fast=False, electric: float = 0.0) -> dict:
    """Water, oil and charge air at a speed and a share of full power, and the ``electric`` loop of a hybrid with so many W: heat to take, heat that the radiators can take, and the drag of doing it."""
    v, c, n = car.v, car.card, car.plan.engines
    rows, drag = {}, 0.0
    water, oil, charge = (c[k] * n * share_of_power for k in ('water', 'oil', 'charge'))
    for name, heat, face, hot in (('water', water, v['radiator'] * 0.76, 105.0), ('oil', oil, v['radiator'] * 0.24, 125.0), ('charge air', charge, v['cooler'] if c['turbo'] else 0.0, 0.5 * (c['charge_before'] - 273) + 0.5 * 60), ('battery and motors', max(electric, 1.0) if car.plan.hybrid else 0.0, v['chill'], HOT)):
        if heat <= 0:
            continue
        open_ = 1.0
        d = duct(face, v['grille'], speed)
        can = float(takes(face, d['speed'], hot))
        if fast and can > heat:  # flaps close to what is needed
            lo, hi = 0.05, 1.0
            for _ in range(20):
                open_ = (lo + hi) / 2
                d = duct(face, v['grille'], speed, open_)
                lo, hi = (lo, open_) if takes(face, d['speed'], hot) > heat else (open_, hi)
            can = float(takes(face, d['speed'], hot))
        rows[name] = {'heat': heat, 'can': can, 'flow': d['flow'], 'open': open_, 'face': face}
        drag += d['drag']
    return {'rows': rows, 'drag': drag, 'short': max((r['heat'] / max(r['can'], 1) - 1 for r in rows.values()), default=0.0)}


SKIRT = 0.0035  # m that a sliding skirt stands above the road on the mean
FANS = 0.36  # of the electric power that arrives in the air: McMurtry's two are said to take 50 to 60 kW for some 1.5 m3/s at 13 kPa
BUILT = 13.1e3  # Pa under the floor: 2,000 kg on about 1.5 m2 at a standstill, the most that a car has shown (McMurtry Speirling)
THICK, STANDS, LEVEL = 0.020, 250e6, 200.0  # the panel that the air pulls down: m of honeycomb, Pa in its carbon, and the share of its span that it may give way


def panel(press: float, span: float) -> float:
    """kg/m2 of a floor that is held at both edges and along its middle, and that ``press`` Pa pull down: carbon on both faces of a honeycomb, as thick as strength and stiffness ask."""
    free = span / 2
    strong = press * free**2 / 8 / THICK / STANDS
    stiff = 5 * press * free**3 * LEVEL / (384 * 55e9) * 2 / THICK**2
    return 2 * max(strong, stiff, 0.35e-3) * 1550.0 + THICK * 60.0 + 0.55




def fan(car) -> dict:
    """A fan under the engine cover sucks air from a chamber between floor, road and skirts."""
    v, a = car.v, car.at
    f, r = car.tyres
    long = max(a['wheelbase'] - (f.outer + r.outer) / 2 - 0.10, 0.2)
    wide = car.v['wide'] - 2 * max(f.width, r.width) - 0.12
    force = v['suck'] * 1e3
    area = long * wide
    press = force / area
    leak = 0.62 * SKIRT * 2 * (long + wide) * np.sqrt(2 * press / RHO)
    watts = leak * press / FANS
    tub = float(np.clip(a['wall'] - max(car.tub['wide_from'], a['front'] + f.outer / 2 + 0.05), 0, long))  # there the tub is the floor
    held = max(panel(press, wide) - 2.35, 0.0) * wide * (long - tub) + 1.0 + 0.15 * force / 1e3  # more than the shell's floor weighs anyway, and what it hangs on
    return {'force': force, 'press': press, 'flow': leak, 'watts': watts, 'area': area, 'long': long, 'wide': wide, 'kg': 5.0 + 0.55 * watts / 1e3 + 0.35 * watts / 1e3, 'skirt_kg': 3.0 + 2.2 * (long + wide), 'floor_kg': held, 'middle': a['front'] + f.outer / 2 + 0.05 + long / 2}


def whole(car, fast=False, solved: dict | None = None) -> dict:
    """The car in one setting: m2 of drag, m2 of downforce on each axle. ``solved``: drag, front and rear of the body from the 3D solution, in place of the learned ones, or 'extra': solutions of other bodies that the learned ones do not know yet, and 'off': what they are still off by for the one that the search starts from."""
    a, v = car.at, car.v
    shell = car.shell(fast)
    if solved and 'drag' in solved:
        base = {'down': solved['front'] + solved['rear'], **solved}
    else:
        base = body(car, fast, solved.get('doubt', DOUBT), solved['extra']) if solved else body(car, fast)
        if solved and 'off' in solved:
            base = {**base, **{k: base[k] + solved['off'][k] for k in ('drag', 'front', 'rear')}}
            base['down'] = base['front'] + base['rear']
    w = wing(car, fast)
    flap = v['flap_fast'] if fast else 0.0 if walled(car, fast) else v['flap']  # behind a wall under the nose no wind reaches a flap
    height = shell.hull(a['end'])['top'] + v['above']
    front, rear = base['front'], base['rear']
    if car.plan.fan and not fast and not base.get('skirts'):  # the skirts keep the air that the floor's own shape would use; a 3D solution that had them in it knows that already
        front, rear = (0.4 * q if q > 0 else q for q in (front, rear))
    parts = {'body and wheels': base['drag'], 'wing': w['drag'], 'flaps': flap / 7.0, 'fin': 0.011 * v['fin'], 'mirrors, gaps, lamps': 0.012}
    heat = cooling(car, 147.2 if fast else 55.0, 1.0 if fast else 0.45, fast=fast, electric=0.13 * car.electric.get('made', 0.0) if fast else 0.0)  # at top speed what the exhaust gives goes straight to the motors
    parts['cooling'] = heat['drag']
    parts['brake ducts'] = 0.0 if fast else 1.2 * v['brake_air']  # the air that they take stops in them, but for what leaves through the wheels
    drag = sum(parts.values())
    tip = (drag - base['drag']) * 0.42 / a['wheelbase']  # drag acts above the road and leans on the rear axle; in the solved body this is included
    wing_x = a['end'] - v['chord'] / 2
    rear += w['down'] * (wing_x - a['front']) / a['wheelbase'] - flap * 0.25 + tip + w['drag'] * (height - 0.42) / a['wheelbase']
    front += w['down'] * (a['rear'] - wing_x) / a['wheelbase'] + flap * 1.25 - tip - w['drag'] * (height - 0.42) / a['wheelbase']
    return {'drag': drag, 'front': front, 'rear': rear, 'parts': parts, 'body': base, 'wing': w, 'cooling': heat, 'size': shell.sized}
