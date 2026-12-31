"""Pipes of oil, water and fuel between the things that this package draws. Their ways are for an engine with banks at -80, 0 and 80 degrees and are checked against everything else."""
from __future__ import annotations

import numpy as np

from .fasten import tube
from .mir import Part, at
from .oil import Filter
from .water import PIPE, Inlet, outlet


def _p(port, off=0.0):
    """A point on the axis of a port, ``off`` mm away from its face."""
    return port.at[:3, 3] + port.at[:3, 2] * off


def oil_pipes(S, P, U, F: Filter, turbos: dict, T) -> list:
    """(pipe, its ports) for the pump ``U``, the filter and the turbochargers."""
    out = []
    way = P.filter_way
    a, b = U.outlet(), F.inlet
    front = P.front - 54.0
    low = 111.0  # over the corner of the timing case and under the water pipes
    start = _p(a, 24.0)
    pts = [_p(a), start, [start[0] + 2.0, start[1] - 2.0, front], [*(way[:2] * low + np.array([18.0, -30.0])), front], [*(way[:2] * low), front + 26.0], [*(way[:2] * low), F.z0 - 62.0], _p(b, 20.0), _p(b)]
    out.append((tube('oil_pressure_pipe', 'stainless steel', (a, b), pts, 9.0, 8.0, 18.0, 'pressure pipe of the oil pump'), (a, b)))
    sump = [q for q in P.ports if q.name == 'suction pipe']
    order = sorted(sump, key=lambda q: q.at[2, 3])
    deep = -112.0
    for k, q in enumerate(order):
        stage = U.inlet([1, 3, 2][k] if len(order) == 3 else k + 1)
        e = _p(stage, 21.0)
        if q.at[0, 2] < 0:
            pts = [_p(q), _p(q, 22.0), [_p(q, 22.0)[0], deep, q.at[2, 3]], [40.0, deep, q.at[2, 3]], e, _p(stage)]
        else:
            side = 118.0 if k == 1 else 146.0
            z = stage.at[2, 3]
            pts = [_p(q), _p(q, 20.0), [side, deep, q.at[2, 3] - 30.0], [side, deep, z + 34.0], e, _p(stage)]
        out.append((tube(f'oil_suction_pipe_{k + 1}', 'wrought aluminium', (q, stage), pts, 10.0, 9.0, 14.0, 'suction pipe of the oil pump'), (q, stage)))
    q = U.inlet(0)
    e = _p(q, 22.0)
    out.append((tube('oil_tank_pipe', 'wrought aluminium', (q, None), [_p(q), e, [e[0] - 40.0, e[1] - 6.0, e[2] - 50.0], [e[0] - 40.0, e[1] - 4.0, e[2] - 90.0]], 13.0, 12.0, 18.0, 'pipe from the oil tank', 'its front end takes the hose from the tank of the car'), (q,)))
    q = U.back()
    e = _p(q, 24.0)
    out.append((tube('oil_return_pipe', 'wrought aluminium', (q, None), [_p(q), e, [e[0] + 8.0, -112.0, e[2] + 26.0], [300.0, -114.0, e[2] + 26.0]], 8.0, 7.0, 14.0, 'pipe back to the oil tank', 'its end takes the hose to the tank of the car'), (q,)))
    # turbochargers: thin lines from the clean side of the filter, wide pipes back into the sump
    drains = {('right' if q.at[0, 2] > 0 else 'left'): q for q in P.ports if q.name != 'suction pipe'}
    tap = F.tap
    for side, m in turbos.items():
        feed, drain = T.ports['feed'], T.ports['drain']
        level = m @ (np.diag([-1.0, -1.0, 1.0, 1.0]) if m[1, 1] < 0 else np.eye(4))
        g, d = _world(feed, level), _world(drain, level)
        s = drains[side]
        w = _p(s, 26.0)
        o = _p(d, 26.0)
        out.append((tube(f'turbo_drain_{side}', 'stainless steel', (d, s), [_p(d), o, [w[0] * 1.25, w[1] - 6.0, s.at[2, 3] + 60.0], w, _p(s)], 9.0, 8.0, 14.0, f'drain pipe, {side} turbocharger'), (d, s)))
        out.append((g, side))
    left, right = (next(g for g, k in out if k == side) for side in ('left', 'right'))
    out = [r for r in out if r[1] not in ('left', 'right')]
    z = tap.at[2, 3]
    base = _p(tap)
    up = np.array([*(way[:2] * 150.0), z + 60.0])
    fork = np.array([*(way[:2] * 150.0), S.face + 24.0])
    p = Part('turbo_oil_line', 'stainless steel', 'loads', 'tube 8 x 1 mm', title='oil line to the turbochargers')
    trunk = [base, _p(tap, 20.0), up, fork, _p(right, 40.0), _p(right)]
    other = [fork - (0, 0, 14.0), np.array([-60.0, 160.0, fork[2] + 12.0]), _p(left, 34.0), _p(left)]
    solids, cuts = [p.pipe(trunk, 12.0, 4.0), p.pipe(other, 12.0, 4.0)], []
    for e in (tap, right, left):
        a, b = e.flange(p)
        solids += a
        cuts += b
    body = p.join(solids[0], *solids[1:])
    p.cut(body, p.pipe([_p(tap, -0.5), *trunk[1:-1], _p(right, -0.5)], 12.0, 3.0), p.pipe([*other[:-1], _p(left, -0.5)], 12.0, 3.0), *cuts)
    out.append((p, (tap, right, left)))
    return out


def _world(port, m):
    from .fasten import Port
    return Port(m @ port.at, port.r, port.name)


def water_pipes(S, P, U, heads) -> list:
    """(pipe, its ports, its ends at banks)."""
    out = []
    high, low = (_world(U.outs[k], U.at) for k in ('high', 'low'))
    ends = [Inlet(S, P, m) for m in range(S.spokes)]
    way = P.filter_way
    e1, e2 = ends[1], ends[2]
    front = P.front - 62.0
    meet = np.array([*(way[:2] * 156.0), min(e1.at[2, 3], e2.at[2, 3]) - 34.0])
    p = Part('water_pipe_valley', 'wrought aluminium', 'loads', f'{S.power * 0.28 / 4180 / 10 * 2 / 3:.1f} l/s for two banks', title='water pipe to the banks beside the valley')
    a = _p(high, 24.0)
    big = [_p(high), a, [a[0] + 20.0, a[1] + 34.0, front - 4.0], [*(meet[:2]), front + 8.0], meet]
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
    p.cut(p.join(solids[0], *solids[1:]), *hollow, *cuts)
    out.append((p, (high,), (e1, e2)))
    e = ends[0]
    s = _p(low, 24.0)
    o = e.at[:3, 3] + e.at[:3, 2] * 30.0
    x = -136.0
    pts = [_p(low), s, [-46.0, -99.0, front + 4.0], [-46.0, -99.0, P.front + 60.0], [x, -78.0, P.front + 112.0], [x, o[1], e.at[2, 3] - 34.0], o, e.at[:3, 3] + e.at[:3, 2] * 4.0]
    out.append((tube('water_pipe_low', 'wrought aluminium', (low, e), pts, 13.5, 12.0, 17.0, 'water pipe to the outer bank'), (low,), (e,)))
    for m, H in enumerate(heads):
        q = _world(outlet(S, H), S.bank(m) @ at(0, S.deck, 0))
        z = q.at[2, 2]
        a = _p(q, 22.0)
        if z < 0:
            pts = [_p(q), a + (0, 0, -62.0)]
        else:
            pts = [_p(q), a, a + np.array([-26.0, -52.0, 20.0]), a + np.array([-26.0, -62.0, 60.0])]
        out.append((tube(f'water_outlet_{m + 1}', 'wrought aluminium', (q, None), pts, 10.0, 8.5, 16.0, 'water outlet pipe', 'its end takes the hose to the radiator of the car'), (q,), ()))
    return out


def fuel_lines(S, P, U, rails: list) -> list:
    """Lines of high pressure: from the pump to the rail under the first bank, from its rear end behind the block to the last rail, from there at the front to the middle one.
    ``rails``: (frame of the front end, frame of the rear end) with Z out of the rail. Each line ends 4 mm inside its unions."""
    from .fuel import line, pump_head
    a = U.frame @ pump_head(U).meta['out']

    def e(f, q):
        return f[:3, 3] + f[:3, 2] * q
    (f1, r1), (f2, _), (f3, r3) = rails
    out = []
    p0, p1 = e(a, 22.0), e(f1, 23.0)
    out.append((line('fuel_line_1', [e(a, 4.2), p0, [p0[0] - 12.0, -122.0, p0[2] - 12.0], [p1[0] + 6.0, -122.0, p1[2] + 3.0], p1, e(f1, 4.2)]), (a, f1)))
    behind = S.face + 11.0
    q0, q3 = e(r1, 4.2), e(r3, 26.0)
    out.append((line('fuel_line_2', [q0, [q0[0], q0[1], behind], [-150.0, -114.0, behind], [152.0, -114.0, behind], [152.0, 118.0, behind], [q3[0], q3[1], q3[2]], e(r3, 4.2)]), (r1, r3)))
    z = min(f2[2, 3], f3[2, 3]) - 24.0
    out.append((line('fuel_line_3', [e(f3, 4.2), [f3[0, 3], f3[1, 3], z], [f2[0, 3], f2[1, 3], z], e(f2, 4.2)]), (f3, f2)))
    return out
