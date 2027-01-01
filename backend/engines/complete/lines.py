"""Pipes of oil, water and fuel between the things that this package draws. Their ways are for an engine with banks at -80, 0 and 80 degrees and are checked against everything else."""
from __future__ import annotations

import numpy as np

from .drive import DEPTH
from .fasten import Boss, Port, tube
from .mir import Part, at, frame
from .oil import Filter
from .water import PIPE, Inlet, outlet


def _p(port, off=0.0):
    """A point on the axis of a port, ``off`` mm away from its face."""
    return port.at[:3, 3] + port.at[:3, 2] * off


def _world(port, m):
    return Port(m @ port.at, port.r, port.name, arms=port.arms)


def oil_pipes(S, P, U, F: Filter, turbos: dict, T) -> list:
    """(pipe, its ports) for the pump ``U``, the filter and the turbochargers."""
    out = []
    way = P.filter_way
    a, b = U.outlet(), F.inlet
    front = U.T.z - DEPTH - 14.0  # before the case of the timing gears
    s = _p(a, 24.0)
    r = 122.0
    pts = [_p(a), s, [s[0] + 2.0, s[1] - 2.0, front], [*(way[:2] * r), front], [*(way[:2] * r), F.z0 - 84.0], _p(b, 20.0), _p(b)]
    out.append((tube('oil_pressure_pipe', 'stainless steel', (a, b), pts, 9.0, 8.0, 18.0, 'pressure pipe of the oil pump'), (a, b)))
    order = sorted((q for q in P.ports if q.name == 'suction pipe'), key=lambda q: q.at[2, 3])
    deep = -112.0
    for k, q in enumerate(order):
        stage = U.inlet([1, 3, 2][k] if len(order) == 3 else k + 1)
        e, z, y = _p(stage, 21.0), stage.at[2, 3], q.at[2, 3]
        if q.at[0, 2] < 0:
            pts = [_p(q), _p(q, 22.0), [_p(q, 22.0)[0], deep, y], [40.0, deep, y], e, _p(stage)]
        elif k == 1:
            pts = [_p(q), _p(q, 20.0), [118.0, deep, y - 30.0], [118.0, deep, z + 34.0], e, _p(stage)]
        else:
            pts = [_p(q), _p(q, 20.0), [_p(q, 20.0)[0] - 4.0, deep, y - 14.0], [70.0, deep, y - 60.0], [70.0, deep, z + 34.0], e, _p(stage)]
        out.append((tube(f'oil_suction_pipe_{k + 1}', 'wrought aluminium', (q, stage), pts, 10.0, 9.0, 12.0, 'suction pipe of the oil pump'), (q, stage)))
    q = U.inlet(0)
    e = _p(q, 22.0)
    out.append((tube('oil_tank_pipe', 'wrought aluminium', (q, None), [_p(q), e, [60.0, -118.0, e[2] - 45.0], [60.0, -118.0, e[2] - 90.0]], 13.0, 12.0, 18.0, 'pipe from the oil tank', 'its front end takes the hose from the tank of the car'), (q,)))
    q = U.back()
    e = _p(q, 24.0)
    out.append((tube('oil_return_pipe', 'wrought aluminium', (q, None), [_p(q), e, [e[0] + 3.0, -122.0, e[2]], [172.0, -122.0, front - 8.0]], 8.0, 7.0, 14.0, 'pipe back to the oil tank', 'its front end takes the hose to the tank of the car'), (q,)))
    # turbochargers: thin lines from the clean side of the filter, wide pipes that fall all the way back into the sump
    drains = {('right' if q.at[0, 2] > 0 else 'left'): q for q in P.ports if q.name != 'suction pipe'}
    feeds = {}
    for side, m in turbos.items():
        level = m @ (np.diag([-1.0, -1.0, 1.0, 1.0]) if m[1, 1] < 0 else np.eye(4))
        feeds[side], d = _world(T.ports['feed'], level), _world(T.ports['drain'], level)
        s, z = drains[side], d.at[2, 3]
        w = _p(s, 26.0)
        if side == 'left':
            pts = [_p(d), _p(d, 26.0), [-275.0, -30.0, z], [-150.0, -42.0, z - 69.0], [w[0], -66.0, 300.0], w, _p(s)]
        else:
            pts = [_p(d), _p(d, 66.0), [300.0, -36.0, z + 16.0], [185.0, -40.5, z + 12.0], [158.0, -45.0, z - 44.0], [w[0] + 5.0, -64.0, 310.0], w, _p(s)]
        out.append((tube(f'turbo_drain_{side}', 'stainless steel', (d, s), pts, 9.0, 8.0, 12.0, f'drain pipe, {side} turbocharger'), (d, s)))
    tap, left, right = F.tap, feeds['left'], feeds['right']
    z, rear = right.at[2, 3], S.face + 18.0
    high = way[:2] * 175.0
    p = Part('turbo_oil_line', 'stainless steel', 'loads', 'tube 8 x 1 mm', title='oil line to the turbochargers')
    trunk = [_p(tap), _p(tap, 22.0), [*high, rear], [150.0, 130.0, rear], [232.0, 160.0, rear], [232.0, 160.0, z], [330.0, 228.0, z], _p(right, 36.0), _p(right)]
    other = [[*high, rear - 14.0], [-150.0, 120.0, rear - 6.0], [-290.0, 130.0, rear - 6.0], [-290.0, 190.0, rear + 6.0], [-290.0, 190.0, z], [-345.0, 172.0, z], _p(left, 34.0), _p(left)]
    solids, cuts = [p.pipe(trunk, 12.0, 4.0), p.pipe(other, 12.0, 4.0)], []
    for e in (tap, right, left):
        a, b = e.flange(p)
        solids += a
        cuts += b
    body = p.join(solids[0], *solids[1:])
    p.cut(body, p.pipe([_p(tap, -0.5), *trunk[1:-1], _p(right, -0.5)], 12.0, 3.0), p.pipe([*other[:-1], _p(left, -0.5)], 12.0, 3.0), *cuts)
    out.append((p, (tap, right, left)))
    return out


def valley_sensor(o, way) -> Boss:
    return Boss(frame(np.asarray(o) + np.array([0, 0, -22.0]) + way * 21.5, way, (0, 0, 1)), 'temperature of the water', 10.0, name='water_sensor')


def water_pipes(S, P, U, heads) -> list:
    """(pipe, its ports, its ends at banks)."""
    out = []
    high, low = (_world(U.outs[k], U.at) for k in ('high', 'low'))
    ends = [Inlet(S, P, m) for m in range(S.spokes)]
    way = P.filter_way
    e1, e2 = ends[1], ends[2]
    z = high.at[2, 3]
    meet = np.array([*(way[:2] * 156.0), min(e1.at[2, 3], e2.at[2, 3]) - 34.0])
    p = Part('water_pipe_valley', 'wrought aluminium', 'loads', f'{S.power * 0.28 / 4180 / 10 * 2 / 3:.1f} l/s for two banks', title='water pipe to the banks beside the valley')
    a = _p(high, 24.0)
    big = [_p(high), a, [a[0] + 20.0, a[1] + 34.0, z], [*(meet[:2]), z + 8.0], meet]
    r1, r2 = 14.0, PIPE
    solids, hollow, cuts = [p.pipe(big, 26.0, r1 + 1.5), p.ball(r1 + 1.5, at(*meet))], [p.pipe([_p(high, -0.5), *big[1:]], 26.0, r1), p.ball(r1, at(*meet))], []
    f, c = high.flange(p)
    solids += f
    cuts += c
    for e in (e1, e2):
        o = e.at[:3, 3] + e.at[:3, 2] * 24.0
        way_ = [meet, o, e.at[:3, 3] + e.at[:3, 2] * 4.0]
        solids.append(p.pipe(way_, 16.0, r2 + 1.5))
        hollow.append(p.pipe(way_, 16.0, r2))
        f, c = e.flange(p)
        solids += f
        cuts += c
    sense = valley_sensor(meet, way)
    p.cut(p.join(solids[0], *solids[1:], sense.shape(p, -9.0)), *hollow, *cuts, sense.hole(p))
    p.meta['sensor'] = sense
    out.append((p, (high,), (e1, e2)))
    e = ends[0]
    s = _p(low, 24.0)
    o = e.at[:3, 3] + e.at[:3, 2] * 30.0
    x, y, F0 = -136.0, -98.0, P.front
    pts = [_p(low), s, [8.0, y, F0 - 4.0], [8.0, y, F0 + 71.0], [x, y - 1.0, F0 + 97.0], [x, -78.0, F0 + 143.0], [x, o[1] - 8.0, e.at[2, 3] - 40.0], o, e.at[:3, 3] + e.at[:3, 2] * 4.0]
    out.append((tube('water_pipe_low', 'wrought aluminium', (low, e), pts, 13.5, 12.0, 17.0, 'water pipe to the outer bank'), (low,), (e,)))
    for m, H in enumerate(heads):
        q = _world(outlet(S, H), S.bank(m) @ at(0, S.deck, 0))
        a, z = _p(q, 20.0), q.at[2, 3]
        if z > 0:
            pts = [_p(q), a, [a[0], a[1] - 2.0, z + 24.0], [a[0], a[1] - 2.0, S.face + 46.0]]
        else:  # side by side through the valley, over the case of the timing gears
            x, y = (-122.0, 118.0) if m == 0 else (-98.0, 150.0)
            pts = [_p(q), a, [x, y, z - 24.0], [x, y, U.T.z - DEPTH - 22.0]]
        out.append((tube(f'water_outlet_{m + 1}', 'wrought aluminium', (q, None), pts, 10.0, 8.5, 14.0, 'water outlet pipe', 'its end takes the hose to the radiator of the car'), (q,), ()))
    return out


def fuel_lines(S, P, U, rails: list) -> list:
    """Lines of high pressure: from the rear of the pump to the rail under the first bank, from its front over the timing case to the rail of the middle bank, and from there behind to the last one.
    ``rails``: (frame of the front end, frame of the rear end) with Z out of the rail. Each line ends 4 mm inside its unions."""
    from .fuel import line, pump_head
    meta = pump_head(U).meta
    a, b = U.frame @ meta['out'], U.frame @ meta['out2']

    def e(f, q):
        return f[:3, 3] + f[:3, 2] * q
    (f1, _), (f2, r2), (_, r3) = rails
    out = []
    p0, p1 = e(a, 36.0), e(f1, 32.0)
    out.append((line('fuel_line_1', [e(a, 4.2), p0, [p1[0] - 5.0, p1[1] - 31.0, p0[2] - 8.0], [p1[0] - 5.0, p1[1] - 31.0, p1[2] + 2.0], p1, e(f1, 4.2)], bend=12.0), (a, f1)))
    z = U.T.z - DEPTH - 10.5
    o, q = b[:3, 3], f2[:3, 3]
    out.append((line('fuel_line_2', [e(b, 4.2), [o[0], o[1], z], [-120.0, 60.0, z], [-75.0, 165.0, z], [30.0, 190.0, z], [q[0], q[1], z], e(f2, 4.2)]), (b, f2)))
    z = max(r2[2, 3], r3[2, 3]) + 26.0
    out.append((line('fuel_line_3', [e(r2, 4.2), [r2[0, 3], r2[1, 3], z], [r3[0, 3], r3[1, 3], z], e(r3, 4.2)]), (r2, r3)))
    return out
