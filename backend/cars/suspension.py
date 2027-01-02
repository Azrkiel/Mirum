"""Double wishbones in 3D: where their points are, how the wheel moves on them, and how thick every rod has to be.

Frame of one corner, metres: x backwards, y outwards from the middle of the car, z up, for the left wheel. A wheel hangs on five rods (two wishbones and a track rod) and is held up by a pushrod to a rocker with
spring and damper. ``solve`` finds the wheel for any travel; ``forces`` what each rod carries when the tyre pushes, brakes and climbs a kerb."""
from __future__ import annotations

import numpy as np
from scipy.optimize import fsolve

from .tyres import TRACK, G

STEEL, STANDS, YOUNG = 7850.0, 900e6, 205e9  # tubes of 25CrMo4, heat treated
SAFE = 1.6


def disc_middle(car, end: str) -> float:
    """m from the wheel's middle outwards to the brake disc's: as far out as the spokes and the hub let it."""
    t = car.tyres[0 if end == 'front' else 1]
    disc, thick, w, r = car.v[f'{end}_disc'], car.v[f'{end}_thick'], t.width / 2 * 0.90, t.rim / 2
    behind = float(np.interp(disc * 0.29, [0.074, 0.62 * r, r - 0.008], [w * 0.48 - 0.044, w * 0.656 - 0.032, w - 0.044]))  # the back of the spokes there
    return min(w * 0.44 - 0.052 - thick / 2, w * 0.35, behind - thick / 2 - 0.004)


def points(car, end: str) -> dict:
    """Every point of the left wheel at ``end`` ('front' or 'rear')."""
    front = end == 'front'
    t = car.tyres[0 if front else 1]
    x, y = car.at[end], car.tracks[0 if front else 1] / 2
    R, rim = t.rolling, t.rim / 2
    low, high = R - 0.62 * rim, R + 0.56 * rim
    if front:
        inner = max(car.tub['legs'] + 0.035, 0.24)
    else:
        inner = 0.235  # beside the gearbox
        if 'rear_engine' in car.at and car.at['rear_engine'][1] > car.at['rear'] - 0.30 and car.plan.place != 'rear':
            inner = max(inner, min(car.at['engine_wide'] / 2 * 0.6, 0.34))
    hub = y - max(0.055, car.v[f'{end}_thick'] / 2 - disc_middle(car, end) + 0.014)  # the balls sit inside the rim, near the wheel's middle; in a narrow wheel the brake disc keeps them further in
    trail = 0.020 if front else 0.0
    back = 0.17 if front else 0.20
    ahead = back
    drawn = not front and car.card.get('drawn')
    if drawn and car.plan.place == 'middle':  # the front legs stay behind its turbochargers, and the rear ones stand as much further back
        ahead = float(np.clip(x - car.at['rear_engine'][1] - drawn['behind'] - 0.030, 0.050, back))
        back = 2 * back - ahead
    rack = car.at['rack'] if front else 0.125
    aside = (0.062 if ahead < 0.15 else -0.062) if not front else -np.sign(rack) * 0.062 if car.plan.drive == 'all' or car.plan.hybrid else 0.0  # the pushrod passes beside a half shaft
    p = {
        'lower ball': (x - trail, hub, low), 'upper ball': (x + trail, hub - 0.030, high),
        'lower front': (x - ahead, inner, low + 0.012), 'lower rear': (x + back, inner, low + 0.004),
        'upper front': (x - ahead * 0.8, inner + 0.05, high - 0.045), 'upper rear': (x + back * 0.8, inner + 0.05, high - 0.055),
        'rod ball': (x + rack, hub - 0.012, low + 0.055 + car.at['rack_up'] if front else low + 0.03), 'rod inner': (x + rack, inner + 0.012 if front else inner, low + 0.062 + car.at['rack_up'] if front else low + 0.034),
        'push low': (x + aside, y - 0.110, low + 0.030), 'push high': (x + aside + (0.03 if front else -0.03), inner + 0.045, high + 0.075), 'wheel': (x, y, R), 'patch': (x, y, 0.0)}
    p = {k: np.array(v, float) for k, v in p.items()}
    if not front:
        for k in ('lower front', 'lower rear', 'rod inner'):  # above the floor, that rises behind the wheels
            p[k][2] = max(p[k][2], float(car.floor_at(np.array([p[k][0]]))[0]) + 0.024)
    return _no_bump_steer(p)


RODS = (('lower front', 'lower ball'), ('lower rear', 'lower ball'), ('upper front', 'upper ball'), ('upper rear', 'upper ball'), ('rod inner', 'rod ball'))
WHEEL = ('lower ball', 'upper ball', 'rod ball')


def _no_bump_steer(p: dict) -> dict:
    """The inner end of the track rod as high as it has to be for the wheel to keep its direction over bumps."""
    def turns(up):
        q = {**p, 'rod inner': p['rod inner'] + (0, 0, up)}
        return solve(q, 0.03)['toe'] - solve(q, -0.03)['toe']
    a, b = 0.0, 0.01
    fa, fb = turns(a), turns(b)
    for _ in range(6):
        if abs(fb - fa) < 1e-9 or abs(fb) < 1e-4:
            break
        a, b, fa = b, float(np.clip(b - fb * (b - a) / (fb - fa), -0.07, 0.07)), fb
        fb = turns(b)
    return {**p, 'rod inner': p['rod inner'] + (0, 0, b)}


def _turned(q, middle, move, angles):
    a, b, c = angles
    ca, sa, cb, sb, cc, sc = np.cos(a), np.sin(a), np.cos(b), np.sin(b), np.cos(c), np.sin(c)
    R = np.array([[cb * cc, -cb * sc, sb], [ca * sc + sa * sb * cc, ca * cc - sa * sb * sc, -sa * cb], [sa * sc - ca * sb * cc, sa * cc + ca * sb * sc, ca * cb]])
    return middle + np.asarray(move) + R @ (q - middle), R


def solve(p: dict, travel: float, steer: float = 0.0) -> dict:
    """The upright when the wheel stands ``travel`` m higher, with the rack ``steer`` m to the left: its points, camber and toe in degrees."""
    middle = p['wheel']
    long = [np.linalg.norm(p[a] - p[b]) for a, b in RODS]
    inner = dict(p)
    inner['rod inner'] = p['rod inner'] + (0, steer, 0)

    def off(u):
        out = [u[2] - travel]
        for (a, b), n in zip(RODS, long):
            q, _ = _turned(p[b], middle, u[:3], u[3:])
            out.append((np.linalg.norm(q - inner[a]) - n) * 20)
        return out
    u, _, good, _ = fsolve(off, np.array([0, 0, travel, 0, 0, 0.0]), full_output=True, xtol=1e-12)
    if good != 1 and np.abs(off(u)).max() > 1e-6:
        raise ValueError('The wheel cannot move that far')
    _, R = _turned(middle, middle, u[:3], u[3:])
    axle = R @ np.array([0.0, 1.0, 0.0])
    now = {k: _turned(p[k], middle, u[:3], u[3:])[0] for k in (*WHEEL, 'wheel')}
    now['patch'] = now['wheel'] - np.array([0, 0, p['wheel'][2]])
    # the pushrod's foot rides on the lower wishbone, near its ball
    old = [p['lower front'], p['lower rear'], p['lower ball']]
    new = [p['lower front'], p['lower rear'], now['lower ball']]
    now['push low'] = _frame(new) @ (_frame(old).T @ (p['push low'] - old[0])) + new[0]
    return {**inner, **now, 'camber': float(np.degrees(np.arcsin(np.clip(-axle[2], -1, 1)))), 'toe': float(np.degrees(np.arctan2(axle[0], axle[1]))), 'turn': R}


def _frame(three):
    a = three[1] - three[0]
    a = a / np.linalg.norm(a)
    n = np.cross(a, three[2] - three[0])
    n = n / np.linalg.norm(n)
    return np.stack([a, np.cross(n, a), n], axis=1)


def forces(p: dict, patch, at_wheel=(0, 0, 0)) -> dict:
    """N in every rod (+ pulls) for a force on the tyre's patch (as in braking with the brake in the wheel) and one at the wheel's middle (as in driving)."""
    rows, names = [], []
    lower = p['lower ball']
    # The pushrod stands on the lower wishbone. Near enough to its ball that it is taken there, with its share of the lever.
    push = p['push high'] - p['push low']
    push = push / np.linalg.norm(push)
    for a, b in RODS:
        d = p[a] - p[b]
        d = d / np.linalg.norm(d)
        rows.append(np.concatenate([d, np.cross(p[b], d)]))
        names.append((a, b))
    arm = np.linalg.norm(p['push low'] - (p['lower front'] + p['lower rear']) / 2) / np.linalg.norm(lower - (p['lower front'] + p['lower rear']) / 2)
    rows.append(np.concatenate([push, np.cross(lower, push)]))
    load = np.concatenate([np.asarray(patch, float), np.cross(p['patch'], patch)]) + np.concatenate([np.asarray(at_wheel, float), np.cross(p['wheel'], at_wheel)])
    found = np.linalg.solve(np.array(rows).T, -load)
    out = {f'{a} to {b}': float(v) for (a, b), v in zip(names, found[:5])}
    out['pushrod'] = float(found[5] / arm)
    return out


def rate(p: dict, reach=0.02) -> float:
    """How far the pushrod moves for a metre of the wheel."""
    long = lambda q: np.linalg.norm(q['push high'] - q['push low'])  # noqa: E731
    return float(-(long(solve(p, reach)) - long(solve(p, -reach))) / 2 / reach)


def tube(force_pull, force_push, long) -> dict:
    """The lightest steel tube that neither yields nor buckles, and no thinner than stones and mechanics ask."""
    best = None
    for outer in np.arange(0.018, 0.046, 0.001):
        for wall in (0.0015, 0.0020, 0.0025, 0.0030, 0.0040):
            inner = outer - 2 * wall
            if inner <= 0:
                continue
            area, second = np.pi / 4 * (outer**2 - inner**2), np.pi / 64 * (outer**4 - inner**4)
            if max(force_pull, force_push) * SAFE > STANDS * area or force_push * SAFE > np.pi**2 * YOUNG * second / long**2:
                continue
            kg = area * long * STEEL
            if best is None or kg < best['kg']:
                best = {'outer': float(outer), 'wall': wall, 'kg': float(kg), 'long': float(long)}
    if best is None:
        raise ValueError(f'No tube carries {max(force_pull, force_push) / 1e3:.0f} kN over {long * 1e3:.0f} mm')
    return best


def design(car, found: dict) -> dict:
    """Both ends: points, how the wheel moves, every rod with its worst load, springs. ``found``: ``judge(detail=True)``."""
    if car.plan.passenger and 'laden' in found:  # its rods carry both people, on the same springs
        car, found = car.laden, {**found, **found['laden']}
    out, run = {}, found['runner']
    mass = car.mass
    fast = 0.6 * found['lap_run']['fastest'] ** 2
    for end, share, down, hz, tyre in (('front', car.on_front, found['slow']['front'], car.v['stiff_front'], car.tyres[0]), ('rear', 1 - car.on_front, found['slow']['rear'], car.v['stiff_rear'], car.tyres[1])):
        p = points(car, end)
        still = mass * G * share / 2 + run.fan * (run.fan_front if end == 'front' else 1 - run.fan_front) / 2
        heavy = still + max(down, 0) * fast / 2
        most = found['tyre_bend'] * tyre.carries * 0.95
        grips = 1.45 * max(run.compound.grip / TRACK.grip, 1.0)
        cases = {'pothole at 3 g': ((mass * G * share / 2 * 1.0, 0, 3 * mass * G * share / 2 + run.fan / 4), (0, 0, 0)), 'hardest bend': ((0, -grips * most * 0.92, most), (0, 0, 0)), 'kerb in a bend': ((0.25 * most, -grips * heavy, 1.35 * most), (0, 0, 0)),
                 'hardest braking': ((grips * min(heavy * (1.35 if end == 'front' else 0.8), most), 0, min(heavy * (1.35 if end == 'front' else 0.8), most)), (0, 0, 0)), 'hardest push': ((0, 0, heavy), (-grips * heavy, 0, 0)), 'droop': ((0, 0, -400.0), (0, 0, 0))}
        worst = {}
        for name, (patch, wheel) in cases.items():
            for rod, n in forces(p, patch, wheel).items():
                w = worst.setdefault(rod, {'pull': 0.0, 'push': 0.0, 'by': ''})
                if n > w['pull']:
                    w['pull'] = n
                if -n > w['push']:
                    w['push'] = -n
                if abs(n) >= max(w['pull'], w['push']) - 1e-6:
                    w['by'] = name
        rods = {}
        for rod, w in worst.items():
            a, b = ('push high', 'push low') if rod == 'pushrod' else rod.split(' to ')
            rods[rod] = {**w, **tube(w['pull'], w['push'], float(np.linalg.norm(p[a] - p[b])))}
        moves = [{'travel': float(z), **{k: solve(p, float(z))[k] for k in ('camber', 'toe')}} for z in np.linspace(-0.05, 0.05, 11)]
        near, far = solve(p, 0.01), solve(p, -0.01)
        roll = _roll_centre(p, near, far)
        ratio = rate(p)
        own = 44.0  # kg of wheel, tyre, brake and upright
        sprung = max(mass * share / 2 - own, 50)
        wheel_rate = (2 * np.pi * hz) ** 2 * sprung
        # the rocker turns the pushrod's way into the spring's, 1 to 1
        spring = wheel_rate / max(ratio, 0.2) ** 2
        out[end] = {'points': p, 'rods': rods, 'kg': float(2 * sum(r['kg'] + 0.16 for r in rods.values())), 'moves': moves, 'camber_gain': (moves[-1]['camber'] - moves[0]['camber']) / 100.0, 'bump_steer': (moves[-1]['toe'] - moves[0]['toe']) / 100.0,
                    'roll_centre': roll, 'ratio': ratio, 'spring': spring, 'wheel_rate': wheel_rate, 'coil': coil(spring, (still + 0.6 * (heavy - still)) / max(ratio, 0.2), 0.055 * ratio), 'damping': 2 * 0.7 * np.sqrt(wheel_rate * sprung), 'heavy': heavy, 'most': most}
    return out


def _roll_centre(p, up, down) -> float:
    """Height at which the body leans about: where the line from the patch along its path meets the middle of the car."""
    way = up['patch'] - down['patch']
    return float(p['patch'][1] * -way[1] / way[2]) if abs(way[2]) > 1e-9 else 0.0


def coil(rate_, load, travel) -> dict:
    """A steel coil spring: wire, turns and width for its stiffness, with 1000 MPa of shear at most."""
    best = None
    for across in (0.050, 0.055, 0.060, 0.066, 0.072):
        for wire in np.arange(0.006, 0.0165, 0.0005):
            n = 79e9 * wire**4 / (8 * across**3 * rate_)
            if n < 2.5:
                continue
            c = across / wire
            stress = 8 * (load + rate_ * travel) * across / (np.pi * wire**3) * ((4 * c - 1) / (4 * c - 4) + 0.615 / c)
            if stress > 1000e6 or c < 3.6:
                continue
            kg = np.pi / 4 * wire**2 * np.pi * across * (n + 1.5) * STEEL
            free = (n + 1.5) * wire + (load + rate_ * travel) / rate_ + 0.01
            if free < 0.30 and (best is None or kg < best['kg']):
                best = {'wire': float(wire), 'across': across, 'turns': float(n), 'kg': float(kg), 'free': float(free), 'long': float(free - load / rate_)}
    return best or {'wire': 0.016, 'across': 0.072, 'turns': 4.0, 'kg': 2.4, 'free': 0.20, 'long': 0.17, 'short': True}
