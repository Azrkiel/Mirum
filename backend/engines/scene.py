"""Where every part of an engine is, for the page that shows it running and for the solids: the sizes from ``parts.py`` put in their places.

x is across, y up, z along the shaft; m and degrees. One shaft turns with the clock, a second one against it, as a mirror image."""
from __future__ import annotations

import numpy as np

from .layout import Layout, turning


def scene(q: Layout, found: dict, k: int = 0) -> dict:
    """Plain numbers: ``shafts`` with their throws, ``cylinders`` with their place, direction and moment of firing."""
    s, e = found['sized'], found['chamber']

    def one(x):
        x = np.ravel(x)
        return float(x[k if len(x) > 1 else 0])
    size = {name: one(s[name]) for name in ('pin', 'main', 'web', 'main_width', 'pin_width', 'rod_width', 'wrist', 'shank', 'pitch', 'deck', 'height', 'skirt', 'barrel', 'swing', 'tip', 'length')}
    size.update(bore=one(e['bore']), stroke=one(e['stroke']), rod=one(e['rod']), clear=one(e['stroke']) * (2 if q.kind == 'opposed' else 1) / (one(e['ratio']) - 1),
                valve_in=one(e['valve_in']), valve_ex=one(e['valve_ex']), lead=one(e['lead']) if q.kind == 'opposed' else 0.0)
    star = 'knuckle' in s
    if star:
        size.update({name: one(s[name]) for name in ('knuckle', 'ear', 'link_pin')})
    t = turning(q)
    period = 360.0 if q.two_stroke else 720.0
    middle = (q.rows - 1) / 2
    shafts, cylinders = [], []
    if q.kind == 'ring':
        ring = one(s['ring'])
        size.update(ring=ring, lean=float(np.degrees(one(s['lean']))))
        shafts.append({'x': 0.0, 'y': 0.0, 'turns': 1, 'up': 1, 'throws': []})
        for n in range(q.cylinders):
            cylinders.append({'shaft': 0, 'round': t.fires[n] % 360, 'z': 0.0, 'dir': 0.0, 'throw': 0.0, 'fires': t.fires[n], 'part': 0.0})
    elif q.kind == 'opposed':
        apart = 2 * size['deck'] + size['clear']
        shafts = [{'x': 0.0, 'y': side * apart / 2, 'turns': 1, 'up': -side, 'throws': [{'z': (r - middle) * size['pitch'], 'at': t.throws[r]} for r in range(q.rows)]} for side in (-1, 1)]
        for r in range(q.rows):
            cylinders.append({'shaft': 0, 'z': (r - middle) * size['pitch'], 'dir': 0.0, 'throw': t.throws[r], 'fires': t.fires[r], 'part': 0.0})
    else:
        phase = period / q.cylinders if q.shafts > 1 else 0.0
        wide = max(2 * (size['swing'] + 0.017), 1.62 * size['bore'])
        flat = q.spokes == 2 and abs(q.angle - 180) < 1
        lean = max(abs(d) for d in q.directions())
        if q.spokes > 1 and not flat:
            wide = max(wide, 2 * size['tip'] * np.sin(np.radians(min(lean, 90))) + size['barrel'])
        first = float(q.directions()[q.spokes // 2])  # the spoke with the master rod
        links = {d: link(size, d, first) if star and d != first else size['rod'] for d in map(float, q.directions())}
        for n in range(q.shafts):
            off = (n - (q.shafts - 1) / 2) * wide
            way = 1 if n % 2 == 0 else -1
            shafts.append({'x': 0.0 if flat else off, 'y': off if flat else 0.0, 'turns': way, 'up': 1, 'throws': [{'z': (r - middle) * size['pitch'], 'at': t.throws[r] - n * phase} for r in range(q.rows)]})
            for r in range(q.rows):
                for m, d in enumerate(q.directions()):
                    part = (m - (q.spokes - 1) / 2) * size['rod_width'] * 1.06 if q.spokes <= 3 else 0.0
                    cylinders.append({'shaft': n, 'z': (r - middle) * size['pitch'], 'dir': float(d), 'throw': t.throws[r] - n * phase, 'fires': (t.fires[r * q.spokes + m] + n * phase) % period, 'part': part, **({'master': first, 'link': links[float(d)]} if star else {})})
    return {'kind': q.kind, 'period': period, 'size': size, 'shafts': shafts, 'cylinders': cylinders}


def _star(r, L, K, a, d, first, long):
    """In a star one master rod turns on the crank pin, and the others hang on its flanges: (where the rod ``long`` begins, across and up; how far out its piston pin is). ``a``: angle of the crank pin, ``d``: of
    the cylinder, ``first``: of the master's cylinder, radians from straight up."""
    pin = np.array([r * np.sin(a), r * np.cos(a)])
    out = r * np.cos(a - first) + np.sqrt(L * L - (r * np.sin(a - first)) ** 2)
    if d == first:
        return pin, out
    leans = np.arctan2(out * np.sin(first) - pin[0], out * np.cos(first) - pin[1]) + d - first
    at = pin + K * np.array([np.sin(leans), np.cos(leans)])
    return at, at[0] * np.sin(d) + at[1] * np.cos(d) + np.sqrt(long**2 - (at[0] * np.cos(d) - at[1] * np.sin(d)) ** 2)


def link(size: dict, d: float, first: float) -> float:
    """Length of the rod of the cylinder at ``d`` degrees, so that its piston comes as near to the head as the master's does."""
    r, L, K = size['stroke'] / 2, size['rod'], size['knuckle']
    long = L - K
    for _ in range(4):
        top = max(_star(r, L, K, np.radians(d + x), np.radians(d), np.radians(first), long)[1] for x in np.arange(-25, 25, 0.25))
        long += r + L - top
    return float(long)


def strokes(there: dict) -> list[float]:
    """m, of every piston: in a star the ones on the master's flanges go a little further than the others."""
    ways = np.array([[p['way'] for p in pose(there, x)] for x in range(0, 360, 2)])
    return list(ways.max(axis=0) - ways.min(axis=0))


def pose(there: dict, turned: float) -> list[dict]:
    """Where each piston and rod is when the first shaft has turned ``turned`` degrees: the two ends of every rod, and how far the piston is from its top (``way``)."""
    s, out = there['size'], []
    r, L = s['stroke'] / 2, s['rod']
    for c in there['cylinders']:
        if there['kind'] == 'ring':
            a = np.radians(turned - c['round'])
            way = r * (1 - np.cos(a))
            x, y = s['ring'] * np.sin(np.radians(c['round'])), s['ring'] * np.cos(np.radians(c['round']))
            out.append({'way': way, 'big': (x, y, r - way), 'small': (x, y, r - way + L), 'along': (0.0, 0.0, 1.0)})
            continue
        shaft = there['shafts'][c['shaft']]
        ends = ((there['shafts'][0], s['lead'] / 2), (there['shafts'][1], -s['lead'] / 2)) if there['kind'] == 'opposed' else ((shaft, 0.0),)
        for one, ahead in ends:
            a = np.radians(turned + ahead + c['throw'])  # of the crank pin, from straight up
            d = np.radians(c['dir'])
            side, up = one['turns'], one['up']
            pin = (r * np.sin(a) * side, r * np.cos(a) * up)
            if 'master' in c:
                at, reach = _star(r, L, s['knuckle'], a, d, np.radians(c['master']), c['link'])
                x, y = one['x'] + np.sin(d) * side * reach, one['y'] + np.cos(d) * up * reach
                out.append({'way': r + L - reach, 'big': (one['x'] + at[0] * side, one['y'] + at[1] * up, c['z']), 'small': (x, y, c['z']), 'along': (np.sin(d) * side, np.cos(d) * up, 0.0)})
                continue
            along = (np.sin(d) * side, np.cos(d) * up)
            rel = a - d
            reach = r * np.cos(rel) + np.sqrt(L * L - (r * np.sin(rel)) ** 2)
            z = c['z'] + c['part']
            out.append({'way': r + L - reach, 'big': (one['x'] + pin[0], one['y'] + pin[1], z), 'small': (one['x'] + along[0] * reach, one['y'] + along[1] * reach, z), 'along': (*along, 0.0)})
    return out
