"""Pipes from the exhaust logs to the turbochargers, and the valves that let gas past the turbines.

The log of the middle bank parts in two, so that each turbocharger gets the gas of half the cylinders. The places are those behind an engine that stands ahead of its gearbox."""
from __future__ import annotations

import math
import numpy as np

from .exhaust import SHEET, bellows, clamp, lip
from .fasten import Boss
from .mir import Part, at, frame, turn
from .turbo import inlet_place

BRANCH = 25.0  # inside radius of each half of the middle bank's gas
WASTE = 25.0


class Pipes:
    def __init__(self, S, X, T):
        self.S, self.X, self.T = S, X, T
        self.inlet = 38.0  # inside radius of a turbine's inlet
        end = {m: X.end(m) for m in range(S.spokes)}
        z0 = X.end_z + 130.0
        self.turbo = {'left': at(-367.0, 80.0, z0), 'right': at(367.0, 145.0, z0) @ turn('Z', 180)}
        self.last = S.spokes - 1
        a, b, c = end[0], end[1], end[self.last]
        for side, o in (('left', a), ('right', c)):
            f = self.turbo[side] @ inlet_place(T)
            before = f[:3, 3] + f[:3, 2] * 50.0
            setattr(self, side, [o, o + (0, 0, 45.0), np.array([before[0], before[1], o[2] + 108.0]), before, f[:3, 3]])
        self.fork = b
        # where a branch comes into a main pipe: a point of its middle line, and the frame of the stub's end
        p = self.left[1] + (self.left[2] - self.left[1]) * 0.72
        self.heart = b + (0, 0, 44.0)  # the middle of the fork
        way = self.heart - p
        self.join_left = p, way / np.linalg.norm(way), float(np.linalg.norm(way))
        p = self.right[1] + (self.right[2] - self.right[1]) * 0.80
        way = np.array([-0.52, 0.83, -0.20])
        self.join_right = p, way / np.linalg.norm(way), 74.0
        self.corner = np.array([100.0, b[1] - 18.0, b[2] + 52.0])
        way = np.array([0.25, 0.93, 0.27])
        self.gate = self.corner, way / np.linalg.norm(way), 56.0  # one valve for both turbochargers: their pipes are one room

    def stub(self, which) -> np.ndarray:
        p, way, long = getattr(self, which)
        return frame(p + way * long, way, (0, 0, 1))


def gas_sensors(H: Pipes, which) -> list:
    """Two on the straight end of a log's pipe: one for the oxygen that is left, one for the heat."""
    o = getattr(H, which)[0] + (0, 0, 30.0)
    s = -1 if which == 'left' else 1
    out = []
    leans = (75.0, 105.0) if which == 'left' else (35.0, -10.0)
    for name, title, d, lean in (('oxygen_sensor', 'oxygen sensor', 18, leans[0]), ('gas_sensor', 'temperature of the exhaust gas', 10, leans[1])):
        way = np.array([s * math.cos(math.radians(lean)), math.sin(math.radians(lean)), 0.0])
        out.append(Boss(frame(o + way * (H.inlet + SHEET + 7.0), way, (0, 0, 1)), title, 14.0 if d == 10 else 16.0, d=d, name=name))
    return out


def main(H: Pipes, which) -> Part:
    """The left one takes the middle bank's gas too and parts it: half goes on to the other side."""
    p = Part(f'exhaust_pipe_{which}', 'inconel 625', 'loads', 'takes the gas of one bank and of half the middle one to its turbine', title=f'exhaust pipe, {which}')
    way = getattr(H, which)
    r0, r = H.X.log, H.inlet
    start = way[0]
    end_way = (way[-1] - way[-2]) / np.linalg.norm(way[-1] - way[-2])
    pts = [start + (0, 0, 20.0), *way[1:]]
    solids = [p.pipe(pts, 44.0, r + SHEET), p.cone(r0 + SHEET, r + SHEET, 4.0, 20.5, at(*start)), lip(p, r0, at(*start) @ turn('X', 180)), lip(p, r, frame(way[-1], end_way))]
    hollow = [p.pipe([*pts[:-1], pts[-1] + end_way], 44.0, r), p.cone(r0, r, 4.0, 20.6, at(*start)), p.cyl(r0, -1, 5.0, at(*start))]
    o, d, long = getattr(H, f'join_{which}')
    f = frame(o, d)
    if which == 'right':
        solids += [p.cyl(BRANCH + SHEET, 0, long - 1.0, f), lip(p, BRANCH, f @ at(0, 0, long))]
        hollow.append(p.cyl(BRANCH, 0, long + 1, f))
    else:
        b, heart = H.fork, H.heart
        solids += [p.cyl(BRANCH + SHEET, 0, long, f), p.cyl(r0 + SHEET, 1.0, 44.0, at(*b)), p.ball(r0 + SHEET, at(*heart)), lip(p, r0, at(*b) @ turn('X', 180))]
        hollow += [p.cyl(BRANCH, 0, long, f), p.cyl(r0, -1.0, 44.0, at(*b)), p.ball(r0, at(*heart))]
        cut_at = _cross(H)
        over = [heart, np.array([heart[0] + 34.0, H.corner[1], H.corner[2]]), cut_at]
        solids.append(p.pipe(over, 32.0, BRANCH + SHEET))
        hollow.append(p.pipe([*over[:-1], cut_at + (1.0, 0, 0)], 32.0, BRANCH))
    bosses = gas_sensors(H, which)
    body = p.join(solids[0], *solids[1:], *[q.shape(p, -9.5) for q in bosses])
    p.cut(body, *hollow, *[q.hole(p) for q in bosses])
    return p


def _cross(H) -> np.ndarray:
    """Where the pipe to the other side begins."""
    return np.array([-60.0, H.corner[1], H.corner[2]])


def cross(H: Pipes) -> list:
    """The long pipe across, with a bellows in it and the stub of the waste gate."""
    q = Part('exhaust_cross_pipe', 'inconel 625', 'loads', 'over the motor at the gearbox to the right turbocharger', title='cross pipe of the exhaust')
    R, cut_at = H.stub('join_right'), _cross(H)
    start = cut_at + (60.0 - 16.0, 0, 0)
    points = [start, H.corner, R[:3, 3] + R[:3, 2] * 44.0, R[:3, 3]]
    o, d, long = H.gate
    stub = frame(o - (12.0, 0, 0), d, (0, 0, 1))
    whole = q.join(q.pipe(points, 32.0, BRANCH + SHEET), lip(q, BRANCH, R @ turn('X', 180)), q.cyl(WASTE + SHEET, 0, long - 1.0, stub), lip(q, WASTE, stub @ at(0, 0, long)))
    q.cut(whole, q.pipe([start - (1.0, 0, 0), *points[1:-1], R[:3, 3] - R[:3, 2]], 32.0, BRANCH), q.cyl(WASTE, 0, long + 1.0, stub))
    return [(q, at()), (bellows(BRANCH + SHEET - 1.0 + 0.02, 60.0), frame(cut_at - (8.0, 0, 0), (1, 0, 0)))]


def gate_place(H: Pipes) -> np.ndarray:
    o, d, long = H.gate
    return frame(o - (12.0, 0, 0), d, (0, 0, 1)) @ at(0, 0, long)


def clamps(H: Pipes) -> list:
    """(clamp, frame) of every joint of the pipes: at the logs, the branches, the turbines and the waste gates."""
    big, small, inlet, gate = clamp(H.X.log), clamp(BRANCH), clamp(H.inlet), clamp(WASTE)
    out = [(big, at(*H.X.end(m)) @ turn('Z', a)) for m, a in zip(range(H.S.spokes), (150.0, 60.0, -30.0))]
    out += [(small, H.stub('join_right')), (gate, gate_place(H) @ turn('Z', 270))]
    for k in ('left', 'right'):
        w = getattr(H, k)
        out.append((inlet, frame(w[-1], w[-1] - w[-2], (0, 0, 1))))
    return out


def gate(r=WASTE) -> list:
    """An outside waste gate: Z away from the pipe; gas comes in at 0 and leaves to the side when boost under the piston lifts the valve against its spring."""
    b = Part('waste_gate_body', 'cast steel', 'loads', 'lets about a tenth of the gas past the turbine', title='body of a waste gate')
    q = min(r - 2.0, 17.0)  # outside radius of the way out
    outer = b.revolve([(0, 0), (r + SHEET + 5.4, 0), (r + SHEET + 5.4, 2.6), (r + SHEET, 5.5), (r + SHEET, 9.0), (r + 5.0, 12.0), (r + 5.0, 46.0), (r + 11.0, 48.0), (r + 11.0, 56.0), (0, 56.0)])
    side = frame((0, 0, 30.0), (0, 1, 0), (1, 0, 0))
    outer = b.join(outer, b.cyl(q, 0, r + 32.0, side), b.revolve([(q - 2.0, r + 23.0), (q, r + 23.0), (q + 5.4, r + 29.0), (q + 5.4, r + 32.0), (q - 2.0, r + 32.0)], side))
    b.cut(outer, b.cyl(r, -1, 6.0), b.revolve([(0, 5.0), (r, 5.0), (r + 1.0, 8.0), (r + 1.0, 44.0), (0, 44.0)]), b.cyl(q - 1.6, 0, r + 33.0, side), b.cyl(4.02, 40.0, 57.0), b.cyl(r + 7.0, 51.0, 57.0))
    v = Part('waste_gate_valve', 'inconel 718', 'loads', 'valve and piston rod in one', title='valve of a waste gate')
    v.revolve([(0, 5.2), (r - 0.6, 5.2), (r + 0.6, 8.2), (r + 0.6, 10.0), (8.0, 13.0), (4.0, 17.0), (4.0, 60.0), (0, 60.0)])
    d = Part('waste_gate_piston', 'wrought aluminium', 'loads', 'boost lifts it', title='piston of a waste gate')
    d.revolve([(4.02, 60.05), (4.02, 57.0), (8.0, 57.0), (8.0, 54.0), (r + 6.9, 54.0), (r + 6.9, 60.0), (r + 4.0, 60.0), (r + 4.0, 57.0), (10.0, 57.0), (10.0, 60.05)])
    s = Part('waste_gate_spring', 'spring steel', 'loads', 'opens at the boost that the engine needs', title='spring of a waste gate')
    s.move(s.coil([('circle', 17.0, 0, 1.6)], 6.2, 4.5), at(0, 0, 58.62))
    c = Part('waste_gate_cap', 'wrought aluminium', 'loads', 'screwed on like a lid', title='cap of a waste gate')
    c.revolve([(0, 88.6), (0, 92.0), (r + 9.0, 92.0), (r + 14.0, 88.0), (r + 14.0, 49.0), (r + 11.02, 49.0), (r + 11.02, 56.02), (r + 7.0, 56.02), (r + 7.0, 88.6)])
    return [(x, at()) for x in (b, v, d, s, c)]

