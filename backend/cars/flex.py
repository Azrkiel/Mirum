"""How far the air bends the body at top speed: every large panel of the skin, the floor and the wing.

Each panel is a flat plate that rests on its edges, pulled by the strongest suction that its place on a car can see. Flat is the unkind case, but with panels held this closely their roundness hardly helps. Where the plain skin gives way too much, the sum asks for a core of honeycomb
or for more lines along which short stays hold it to the tub and the frames, whichever weighs least, and the car carries that weight.

The skin is 2.5 mm thick and weighs 2.35 kg/m2: two faces of carbon cloth of 0.5 mm with a mat between them that drinks resin. It is as stiff as a solid sheet of 2.3 mm would be and 1.2 kg/m2 lighter.

Not in it: how the air changes when a panel moves (only what a lower floor does), flutter, hinges and glue, the glass. The suctions are a table and no measurement, and the largest doubt of all."""
from __future__ import annotations

from functools import lru_cache

import numpy as np

YOUNG, NU, STANDS = 52e9, 0.30, 250e6  # Pa: as in shells.py and air.py
FACE, MAT = 0.5e-3, 1.5e-3  # m: of each face, and of the mat between them
SKIN = 2.35  # kg/m2 of the plain skin
CORES = np.array([0.0015, 0.005, 0.010, 0.015, 0.020, 0.025])  # m between the faces; the first is the mat of the plain skin
COMB, FILM = 60.0, 0.55  # kg/m3 of honeycomb and kg/m2 of the glue on it
STAY = 0.6  # kg for a metre along which stays hold a panel
LINES = 4  # the most of such lines
LEVEL = 200.0  # a panel may give way by this share of its free width, as the floor over a fan in air.py
WING = 0.010  # m that a wing may bend: what Formula 1 allows a front wing under 100 kg in 2025
LEFT = 0.010  # m of air that has to be left under the floor at top speed
SOUND = 343.0  # m/s
PULLS = {  # suction over the pressure of the speed: low, likely, high. From how air goes round cars in general; no source gives numbers for this car
    'hood': (0.5, 0.8, 1.2), 'front fender': (0.8, 1.1, 1.5), 'roof': (0.7, 1.0, 1.3), 'door': (0.3, 0.5, 0.9), 'side behind the door': (0.4, 0.7, 1.1), 'engine cover': (0.3, 0.6, 0.9), 'rear fender': (0.8, 1.1, 1.5),
    'floor ahead of the tub': (0.5, 0.9, 1.5), 'floor behind the tub': (0.5, 0.9, 1.5), 'diffuser': (0.6, 1.2, 2.0)}


# ---------------------------------------------------------------- one plate
def stiff(core) -> np.ndarray:
    """Nm: how hard a metre of the sandwich is to bend."""
    return YOUNG / (1 - NU**2) * (FACE * (np.asarray(core) + FACE) ** 2 / 2 + FACE**3 / 6)


@lru_cache(maxsize=None)
def _series(n: int = 79) -> tuple:
    """(long over wide, move of the middle over p b^4 / D, bending of the middle over p b^2) of a plate that rests on four edges: Navier's double sine series."""
    k = np.arange(1, n + 1, 2)
    odd = (-1.0) ** ((k - 1) // 2)
    m, q = np.meshgrid(k, k, indexing='ij')
    sign = np.outer(odd, odd)
    ratio = np.concatenate([np.linspace(1, 4, 61), np.linspace(4.5, 12, 16)])
    moves, bends = [], []
    for r in ratio:  # long side r, short side 1
        a = 16 / np.pi**6 * sign / (m * q * ((m / r) ** 2 + q**2) ** 2)
        moves.append(a.sum())
        bends.append((a * np.pi**2 * (q**2 + NU * (m / r) ** 2)).sum())
    return ratio, np.array(moves), np.array(bends)


def plate(press, wide, long, core) -> tuple:
    """(m that the middle moves, Pa in the faces) of a flat panel that rests on its edges under ``press`` Pa."""
    b, a = np.minimum(wide, long), np.maximum(wide, long)
    ratio, moves, bends = _series()
    r = np.clip(a / b, 1, ratio[-1])
    return np.interp(r, ratio, moves) * press * b**4 / stiff(core), np.interp(r, ratio, bends) * press * b**2 / (FACE * (np.asarray(core) + FACE))


def bulges(press: float, wide: float, long: float, core: float = MAT) -> float:
    """m that the middle of a panel with held edges moves once it moves by more than its thickness: then it carries like a sail too. A strip's sail is added to the plate's bending."""
    bend = 1 / float(plate(1.0, wide, long, core)[0])
    sail = 64 * YOUNG * 2 * FACE / 3 / (1 - NU**2) / min(wide, long) ** 4
    low, high = 0.0, press / bend
    for _ in range(60):
        m = (low + high) / 2
        low, high = (m, high) if bend * m + sail * m**3 < press else (low, m)
    return high


def pulls(speed: float) -> float:
    """Pa for a suction of 1 at ``speed``: suctions grow as the air comes nearer to the speed of sound (Prandtl and Glauert)."""
    return 0.6 * speed**2 / np.sqrt(1 - min(speed / SOUND, 0.7) ** 2)


# ---------------------------------------------------------------- the panels of a car
def panels(car) -> list[dict]:
    """Every large panel: name, how many of it, its width and length between what holds it, m, and how round it is across."""
    a, v, (f, r) = car.at, car.v, car.tyres
    shell = car.shell(True)
    c = shell.canopy
    ahead, behind = (car.tracks[k] / 2 - t.width / 2 - 0.02 for k, t in ((0, f), (1, r)))  # half the room between the wheels
    glass = c.start + 0.30 * (c.peak - c.start)
    d0, d1 = max(a['front'] + f.outer / 2 + 0.11, a['hip'] - 0.62), min(a['wall'] + 0.03, a['rear'] - r.outer / 2 - 0.12)
    sill = a['floor'] + min(v['sill'], 0.30) * 0.55
    hull = shell.hull(np.array([a['hip'], (a['wall'] + a['rear']) / 2]))
    begins = min(car.tub['wide_from'], a['front'] + f.outer / 2 + 0.05)
    rows = [('hood', 1, 2 * ahead, glass - 0.20), ('front fender', 2, f.width + 0.15, f.outer + 0.24), ('roof', 1, 1.4 * c.half, a['wall'] - c.peak + 0.10 * (c.peak - c.start)), ('door', 2, float(hull['top'][0]) - sill, d1 - d0),
            ('side behind the door', 2, float(hull['top'][1] - hull['bottom'][1]), a['rear'] - r.outer / 2 - d1), ('engine cover', 1, 2 * behind, a['end'] - 0.05 - a['wall'] - 0.10), ('rear fender', 2, r.width + 0.15, r.outer + 0.24)]
    if not car.plan.fan:  # the floor over a fan is made in air.py for much more
        rows += [('floor ahead of the tub', 1, 2 * ahead, begins - 0.10), ('floor behind the tub', 1, 2 * behind, a['rear'] - r.outer / 2 - a['wall'])]
    rows += [('diffuser', 1, 2 * behind, a['end'] - a['rear'] + r.outer / 2)]
    return [{'name': n, 'count': k, 'wide': float(w), 'long': float(long)} for n, k, w, long in rows if w > 0.05 and long > 0.05]


def built(row: dict, speed: float) -> dict:
    """The lightest way to hold one panel: its core, lines of stays across its longer side, how far it then moves and what it weighs more than plain skin."""
    unit = pulls(speed)
    low, likely, high = PULLS[row['name']]
    long, wide = max(row['long'], row['wide']), min(row['long'], row['wide'])
    lines, core = np.meshgrid(np.arange(LINES + 1), CORES, indexing='ij')
    bay = long / (lines + 1)
    moves, pull = plate(high * unit, wide, bay, core)
    free = np.minimum(wide, bay)
    kg = row['wide'] * row['long'] * np.where(core > MAT, COMB * core + FILM - (SKIN - 2 * FACE * 1550), 0.0).clip(0) + lines * wide * STAY
    good = (moves <= free / LEVEL) & (pull <= STANDS)
    at = np.unravel_index(np.argmin(np.where(good, kg, np.where(good.any(), np.inf, moves))), kg.shape)
    return {**row, 'core': float(core[at]), 'lines': int(lines[at]), 'bay': float(bay[at]), 'kg': float(kg[at]) * row['count'], 'moves': [float(q / high * moves[at]) for q in (low, likely, high)], 'free': float(free[at]), 'pull': float(pull[at]), 'press': high * unit, 'held': bool(good[at])}


def skin(car) -> dict:
    """All panels of a car at the speed that its tyres are rated for, and the kg that holding them takes."""
    rows = [built(q, car.make.rated) for q in panels(car)]
    return {'rows': rows, 'kg': sum(q['kg'] for q in rows)}


# ---------------------------------------------------------------- the wing
def wing(car, fastest: float = 100.0) -> dict | None:
    """The wing as a hollow beam of 1 mm of carbon on its two struts: m that it bends at most, on the track at its ``fastest`` m/s and at top speed."""
    if not car.wing:
        return None
    from . import air
    v = car.v
    span, chord = v['span'] * v['wide'], v['chord'] * (0.74 if v['lift'] > 1.3 else 1.0)
    s = np.linspace(0, 1, 200)
    half = 5 * 0.13 * (0.2969 * np.sqrt(s) - 0.1260 * s - 0.3516 * s**2 + 0.2843 * s**3 - 0.1036 * s**4) * chord
    z, x = (half[1:] + half[:-1]) / 2, s * chord
    second = 2 * 1e-3 * float((z**2 * np.hypot(np.diff(half), np.diff(x))).sum())
    down = max(air.wing(car, fast)['down'] * 0.6 * min(speed, car.make.rated) ** 2 for fast, speed in ((False, fastest), (True, car.make.rated)))
    y = np.linspace(0, span / 2, 400)
    foot = min(0.22 * span, 0.45 * float(car.shell().hull(np.array([car.at['end'] - 0.2]))['half'][0]))  # as solids_body.py draws the struts
    each = down / span
    shear = each * (span / 2 - y) - np.where(y < foot, down / 2, 0.0)  # N at every place, from the tip inwards
    step = y[1]
    moment = np.concatenate([np.cumsum((shear[::-1][1:] + shear[::-1][:-1]) / 2 * step)[::-1], [0.0]])
    turn = np.concatenate([[0.0], np.cumsum((moment[1:] + moment[:-1]) / 2 * step)]) / YOUNG / second
    sinks = np.concatenate([[0.0], np.cumsum((turn[1:] + turn[:-1]) / 2 * step)])
    sinks -= np.interp(foot, y, sinks)
    return {'moves': float(np.abs(sinks).max()), 'down': down, 'span': span, 'foot': foot}


# ---------------------------------------------------------------- what it means for the car
def bent(car, detail: dict) -> dict:
    """The panels and the wing, the air that is left under the floor at top speed, and what the lower floor does to drag and downforce."""
    from dataclasses import replace

    from . import road
    from .air import body
    found, w = car.held, wing(car, detail['lap_run']['fastest'])
    floor = {q['name']: q['moves'] for q in found['rows'] if 'floor' in q['name'] or q['name'] == 'diffuser'}
    q = 0.6 * car.make.rated**2
    left = {}
    for end, share, hz, high in (('front', car.on_front, car.v['stiff_front'], car.v['ride']), ('rear', 1 - car.on_front, car.v['stiff_rear'], car.v['ride'] + car.v['rake'])):
        sinks = max(detail['fast'][end], 0.0) * q * 0.75 / ((2 * np.pi * hz) ** 2 * car.mass * share)
        left[end] = high - sinks - max(floor.get('floor ahead of the tub' if end == 'front' else 'floor behind the tub', [0.0])[-1:])
    mean = [0.4 * np.mean([m[k] for m in floor.values()]) if floor else 0.0 for k in range(3)]  # a plate moves on the mean by 0.4 of what its middle does
    lower = type(car)(car.plan, {**car.v, 'ride': car.v['ride'] - mean[2]})
    before, after = body(car, True)['likely'], body(lower, True)['likely']
    change = {k: after[k] - before[k] for k in ('drag', 'front', 'rear')}
    run = detail['quick']
    top = road.top_speed(replace(run, drag=run.drag + change['drag']))
    return {**found, 'wing': w, 'left': left, 'sinks': mean, 'change': change, 'top': top, 'was': detail['top'], 'speed': car.make.rated}


def checks(found: dict) -> list:
    rows, left = found['rows'], found['left']
    worst = max(rows, key=lambda q: q['moves'][2] / q['free'])
    out = [{'name': f'No panel of the body bends by more than 1/{LEVEL:.0f} of its free width at {found["speed"] * 3.6:.0f} km/h', 'passed': all(q['held'] for q in rows), 'says': f'most: {worst["name"]}, {worst["moves"][2] * 1e3:.1f} mm'},
           {'name': f'At least {LEFT * 1e3:.0f} mm of air stay under the bent floor at top speed', 'passed': bool(min(left.values()) >= LEFT), 'says': ', '.join(f'{k} {q * 1e3:.0f} mm' for k, q in left.items())}]
    if found['wing']:
        out.append({'name': f'The wing bends by no more than {WING * 1e3:.0f} mm', 'passed': bool(found['wing']['moves'] <= WING), 'says': f'{found["wing"]["moves"] * 1e3:.1f} mm under {found["wing"]["down"] / 9.81:.0f} kg'})
    return out


def table(found: dict) -> list[dict]:
    """What every panel needs and does; the plain skin beside it, as it was before."""
    return [{'panel': q['name'], 'how_many': q['count'], 'width_mm': round(q['wide'] * 1e3), 'length_mm': round(q['long'] * 1e3), 'suction_kpa': round(float(q['press']) / 1e3, 1), 'core_mm': q['core'] * 1e3, 'lines_of_stays': q['lines'], 'moves_mm_low': round(q['moves'][0] * 1e3, 2), 'moves_mm_likely': round(q['moves'][1] * 1e3, 2),
             'moves_mm_high': round(q['moves'][2] * 1e3, 2), 'plain_skin_moves_mm': round(bulges(q['press'], q['wide'], q['long']) * 1e3, 1), 'extra_kg': round(q['kg'], 2)} for q in found['rows']]
