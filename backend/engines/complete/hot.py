"""Pipes from the exhaust logs to the turbochargers, and the valves that let gas past the turbines.

The log of the middle bank parts in two, so that each turbocharger gets the gas of half the cylinders. The places are those behind an engine that stands ahead of its gearbox."""
from __future__ import annotations

import numpy as np

from .exhaust import SHEET, bellows, clamp, lip
from .mir import Part, at, frame, turn

BRANCH = 25.0  # inside radius of each half of the middle bank's gas
WASTE = 19.0
STUB = 30.0


class Pipes:
    def __init__(self, S, X, T):
        self.S, self.X, self.T = S, X, T
        self.inlet = 38.0  # inside radius of a turbine's inlet
        end = {m: X.end(m) for m in range(S.spokes)}
        z0 = X.end_z + 150.0
        zi = z0 + 82.5 * 1.0
        self.turbo = {'left': at(-300.0, 75.0, z0), 'right': at(300.0, 118.0, z0) @ turn('Z', 180)}
        self.last = S.spokes - 1
        a, b, c = end[0], end[1], end[self.last]
        x = -300.0 + 99.0 * T.k
        self.left = [a, a + (0, 0, 45.0), np.array([x - 14.0, 214.0, a[2] + 110.0]), np.array([x, 214.0, zi]), np.array([x, 75.0 + 92.0, zi])]
        x = 300.0 - 99.0 * T.k
        self.right = [c, c + (0, 0, 42.0), np.array([x + 12.0, -24.0, c[2] + 100.0]), np.array([x, -24.0, zi]), np.array([x, 118.0 - 92.0, zi])]
        self.fork = b
        # where a branch comes into a main pipe: a point of its middle line, and the frame of the stub's end
        p = self.left[1] + (self.left[2] - self.left[1]) * 0.72
        self.heart = b + (0, 0, 44.0)  # the middle of the fork
        way = self.heart - p
        self.join_left = p, way / np.linalg.norm(way), float(np.linalg.norm(way)) - self.X.log - 14.0
        p = self.right[1] + (self.right[2] - self.right[1]) * 0.80
        way = np.array([-0.52, 0.83, -0.20])
        self.join_right = p, way / np.linalg.norm(way), 74.0
        self.gate_left = self.left[2] + (0, 0, 55.0), np.array([-0.55, 0.835, 0.0]), 78.0
        self.gate_right = self.right[2] + (0, 0, 60.0), np.array([0.62, -0.78, 0.0]), 78.0

    def stub(self, which) -> np.ndarray:
        p, way, long = getattr(self, which)
        return frame(p + way * long, way)


def main(H: Pipes, which) -> Part:
    p = Part(f'exhaust_pipe_{which}', 'inconel 625', 'loads', 'takes the gas of one bank and of half the middle one to its turbine', title=f'exhaust pipe, {which}')
    way = getattr(H, which)
    r0, r = H.X.log, H.inlet
    start = way[0]
    end_way = (way[-1] - way[-2]) / np.linalg.norm(way[-1] - way[-2])
    first = start + (0, 0, 20.0)
    pts = [first, *way[1:]]
    solids = [p.pipe(pts, 44.0, r + SHEET), p.cone(r0 + SHEET, r + SHEET, 4.0, 20.5, at(*start)), lip(p, r0, at(*start) @ turn('X', 180)), lip(p, r, frame(way[-1], end_way))]
    hollow = [p.pipe([*pts[:-1], pts[-1] + end_way], 44.0, r), p.cone(r0, r, 4.0, 20.6, at(*start)), p.cyl(r0, -1, 5.0, at(*start))]
    for key, q in ((f'join_{which}', BRANCH), (f'gate_{which}', WASTE)):
        o, d, long = getattr(H, key)
        f = frame(o, d)
        solids += [p.cyl(q + SHEET, 0, long - 1.0, f), lip(p, q, f @ at(0, 0, long))]
        hollow.append(p.cyl(q, 0, long + 1, f))
    body = p.join(solids[0], *solids[1:])
    p.cut(body, *hollow)
    return p


def fork(H: Pipes) -> list:
    """The middle bank: a fork, a long pipe across with a bellows in it."""
    b = H.fork
    r0 = H.X.log
    p = Part('exhaust_fork', 'inconel 625', 'loads', 'parts the gas of the middle bank in two', title='fork of the middle exhaust log')
    o = H.heart
    L = H.stub('join_left')
    to_left = frame(o, L[:3, 3] - o)
    long = float(np.linalg.norm(L[:3, 3] - o))
    R = H.stub('join_right')
    corner = np.array([150.0, b[1] - 18.0, b[2] + 52.0])
    cut_at = np.array([-60.0, b[1] - 18.0, b[2] + 52.0])
    to_right = [o, np.array([o[0] + 34.0, b[1] - 18.0, b[2] + 52.0]), cut_at]
    solids = [p.cyl(r0 + SHEET, 1.0, 44.0, at(*b)), p.ball(r0 + SHEET, at(*o)), lip(p, r0, at(*b) @ turn('X', 180))]
    hollow = [p.cyl(r0, -1.0, 44.0, at(*b)), p.ball(r0, at(*o))]
    # to the left: along the stub's own line, then to the middle of the ball
    solids.append(p.cyl(BRANCH + SHEET, 0, long - 0.5, to_left))
    hollow.append(p.cyl(BRANCH, 0, long + 1.0, to_left))
    solids.append(lip(p, BRANCH, L @ turn('X', 180)))
    solids.append(p.pipe(to_right, 32.0, BRANCH + SHEET))
    hollow.append(p.pipe([*to_right[:-1], cut_at + (1.0, 0, 0)], 32.0, BRANCH))
    body = p.join(solids[0], *solids[1:])
    p.cut(body, *hollow)
    q = Part('exhaust_cross_pipe', 'inconel 625', 'loads', 'over the motor at the gearbox to the right turbocharger', title='cross pipe of the exhaust')
    start = cut_at + (60.0 - 16.0, 0, 0)
    near = R[:3, 3] + R[:3, 2] * 44.0
    points = [start, corner, near, R[:3, 3]]
    pipe = q.pipe(points, 32.0, BRANCH + SHEET)
    whole = q.join(pipe, lip(q, BRANCH, R @ turn('X', 180)))
    q.cut(whole, q.pipe([start - (1.0, 0, 0), *points[1:-1], R[:3, 3] - R[:3, 2]], 32.0, BRANCH))
    B = bellows(BRANCH + SHEET - 1.0 + 0.02, 60.0)
    return [(p, at()), (q, at()), (B, frame(cut_at - (8.0, 0, 0), (1, 0, 0)))]


def clamps(H: Pipes) -> list:
    """(clamp, frame) of every joint of the pipes: at the logs, the branches, the turbines and the waste gates."""
    big, small, inlet, gate = clamp(H.X.log), clamp(BRANCH), clamp(H.inlet), clamp(WASTE)
    out = [(big, at(*H.X.end(m)) @ turn('Z', a)) for m, a in zip(range(H.S.spokes), (150.0, 60.0, -30.0))]
    out += [(small, H.stub('join_left')), (small, H.stub('join_right')), (gate, H.stub('gate_left')), (gate, H.stub('gate_right'))]
    for k in ('left', 'right'):
        w = getattr(H, k)
        out.append((inlet, frame(w[-1], w[-1] - w[-2], (0, 0, 1))))
    return out


def gate(r=WASTE) -> list:
    """An outside waste gate: Z away from the pipe; gas comes in at 0 and leaves to the side when boost under the piston lifts the valve against its spring."""
    b = Part('waste_gate_body', 'cast steel', 'loads', 'lets about a tenth of the gas past the turbine', title='body of a waste gate')
    outer = b.revolve([(0, 0), (r + SHEET + 5.4, 0), (r + SHEET + 5.4, 2.6), (r + SHEET, 5.5), (r + SHEET, 9.0), (r + 5.0, 12.0), (r + 5.0, 46.0), (r + 11.0, 48.0), (r + 11.0, 56.0), (0, 56.0)])
    side = frame((0, 0, 30.0), (0, 1, 0), (1, 0, 0))
    outer = b.join(outer, b.cyl(r - 2.0, 0, r + 32.0, side), b.revolve([(r - 4.0, r + 23.0), (r - 2.0, r + 23.0), (r + 3.4, r + 29.0), (r + 3.4, r + 32.0), (r - 4.0, r + 32.0)], side))
    b.cut(outer, b.cyl(r, -1, 6.0), b.revolve([(0, 5.0), (r, 5.0), (r + 1.0, 8.0), (r + 1.0, 44.0), (0, 44.0)]), b.cyl(r - 3.6, 0, r + 33.0, side), b.cyl(4.02, 40.0, 57.0), b.cyl(r + 7.0, 51.0, 57.0))
    v = Part('waste_gate_valve', 'inconel 718', 'loads', 'valve and piston rod in one', title='valve of a waste gate')
    v.revolve([(0, 5.2), (r - 0.6, 5.2), (r + 0.6, 8.2), (r + 0.6, 10.0), (8.0, 13.0), (4.0, 17.0), (4.0, 60.0), (0, 60.0)])
    d = Part('waste_gate_piston', 'wrought aluminium', 'loads', 'boost lifts it', title='piston of a waste gate')
    d.revolve([(4.02, 60.05), (4.02, 57.0), (8.0, 57.0), (8.0, 54.0), (r + 6.9, 54.0), (r + 6.9, 60.0), (r + 4.0, 60.0), (r + 4.0, 57.0), (10.0, 57.0), (10.0, 60.05)])
    s = Part('waste_gate_spring', 'spring steel', 'loads', 'opens at the boost that the engine needs', title='spring of a waste gate')
    s.move(s.coil([('circle', 17.0, 0, 1.6)], 6.2, 4.5), at(0, 0, 58.7))
    c = Part('waste_gate_cap', 'wrought aluminium', 'loads', 'screwed on like a lid', title='cap of a waste gate')
    c.revolve([(0, 88.6), (0, 92.0), (r + 9.0, 92.0), (r + 14.0, 88.0), (r + 14.0, 49.0), (r + 11.1, 49.0), (r + 11.1, 56.1), (r + 7.0, 56.1), (r + 7.0, 88.6)])
    return [(x, at()) for x in (b, v, d, s, c)]

