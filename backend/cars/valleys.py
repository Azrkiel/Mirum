"""Where the banks of an engine stand, which valley between them takes air in and which lets gas out, and how low all of it hangs. Plain sums, for the search and for the solids alike."""
from __future__ import annotations

import numpy as np

MM = 1e3
LOGS, STUB = {'in': 34.0, 'ex': 23.0}, 14.0  # mm: inlet boxes and exhaust manifolds, and how far they stand off a head


def banks(there: dict, turned: float = 0.0) -> list[dict]:
    """The rows of cylinders that share a head: which way they point, where their decks are, and which of their sides takes air in. ``turned``: degrees that the engine will be laid over."""
    from engines.scene import pose
    s = there['size']
    rows: dict = {}
    for c, p in zip(there['cylinders'], pose(there, 0.0)):
        along = np.array(p['along'])
        deck = (np.array(p['small']) + along * (s['height'] + p['way'] + s['clear'])) * MM
        rows.setdefault((c['shaft'], round(c['dir'], 3)), []).append((deck, along))
    out = []
    for (shaft, d), q in rows.items():
        along = q[0][1]
        out.append({'shaft': shaft, 'dir': d, 'out': along, 'side': np.array([along[1], -along[0], 0.0]), 'decks': sorted((x[0] for x in q), key=lambda x: x[2])})  # side: clockwise from out
    # valleys between banks take turns: air comes in where the valley looks up most, gas leaves next to it
    turn = sorted(out, key=lambda b: np.degrees(np.arctan2(b['out'][0], b['out'][1])) % 360)
    n = len(turn)
    if n > 1:
        way = [(np.degrees(np.arctan2(b['out'][0], b['out'][1]))) % 360 for b in turn]
        gaps = [(way[(k + 1) % n] - way[k]) % 360 or 360.0 for k in range(n)]
        up = [min(m, 360 - m) for m in ((way[k] + gaps[k] / 2 + turned) % 360 for k in range(n))]
        shared = [k for k in range(n) if gaps[k] < 150 or n == 2 and k == int(np.argmin(up))]  # across a wider gap every bank keeps its pipes to itself
        first = min(shared, key=lambda k: up[k])
        for k in sorted(shared, key=lambda k: min((k - first) % n, (first - k) % n)):
            kind = 'in' if min((k - first) % n, (first - k) % n) % 2 == 0 else 'ex'
            for b, side in ((turn[k], turn[k]['side']), (turn[(k + 1) % n], -turn[(k + 1) % n]['side'])):
                if not any(q in b and np.allclose(b[q], side) for q in ('in', 'ex')) and kind not in b:
                    b[kind] = side
        for b in out:
            if 'in' not in b:
                b['in'] = -b.get('ex', -b['side'])
            b.setdefault('ex', -b['in'])
    else:
        out[0].update({'in': out[0]['side'], 'ex': -out[0]['side']})
    return out


def core(s) -> float:
    """mm from the middle of the shaft to the inside of its case: free of the counterweights and of the rods' big ends."""
    return max(s['swing'], s['stroke'] / 2 + (s['knuckle'] + s['ear'] if 'knuckle' in s else 0.80 * s['pin'])) + 5


def lowest(card) -> float:
    """m from the shaft down to the lowest thing on the engine: its case, a head, or a pipe under a bank."""
    there = card['scene']
    s = {k: v * MM for k, v in there['size'].items()}
    if there['kind'] == 'ring':
        return (s['ring'] + s['barrel'] / 2 + 8) / MM
    a = np.radians(card.get('turned', 0.0))
    deep = [core(s) + 8]
    high = s['tip'] - s['deck']
    for b in banks(there, card.get('turned', 0.0)):
        up = lambda q: float(q[1] * np.cos(a) - q[0] * np.sin(a))  # noqa: E731
        deck = float(b['decks'][0] @ b['out'])
        deep += [-(up(b['out']) * d + abs(up(b['side'])) * 56) for d in (deck, s['tip'])]
        if not card.get('turned'):
            deep += [-(up(b['out']) * (deck + 0.30 * high) + up(b[k]) * (56 + STUB + r)) + r for k, r in LOGS.items() if up(b[k]) < 0]
    return max(deep) / MM
