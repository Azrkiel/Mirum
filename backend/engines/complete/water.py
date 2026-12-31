"""The water: elbows into the banks, a rail that collects it from every head, and an electric pump at the front end."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .block import WATER_V, water_side
from .drive import DEPTH
from .fasten import Joint, Port, once
from .head import OUT_R, OUT_Y, SIDE
from .mir import Part, at, frame, hull, turn

FOOT = 0.05  # mm from the motor's end to the timing cover
ELBOW_R = 13.0  # of the hole into a bank
PIPE = 12.0  # inside radius of the pipes to and from the banks
RAIL_X, RAIL_Y, RAIL_R = SIDE + 9.0, -18.5, 8.5  # of a rail beside the block, from the bank's middle and its deck; its inside radius


class Inlet:
    """The end of a pipe at a bank: a flange for two screws with an O-ring in its face, so that a pipe between two banks slides in from between them."""

    def __init__(self, S, P, m):
        self.at, self.joint, self.r = flange_frame(S, P, m), P.water[m], ELBOW_R

    def flange(self, p, m=None) -> tuple:
        f = self.at
        solids = [p.prism(hull([(0, 0, 18.5), (30.0, 0, 7.5), (-30.0, 0, 7.5)]), 0, 6.0, f)]
        return solids, [p.cyl(PIPE - 0.8, -8.0, 8.0, f), p.tube(ELBOW_R + 3.6, ELBOW_R + 1.15, -1.0, 1.45, f), *[p.cyl(3.3, -1, 7, f @ at(q, 0, 0)) for q in (-30, 30)]]


def elbow_ring() -> Part:
    return once(stock.o_ring, 2 * (ELBOW_R + 1.2), 1.78)


def flange_frame(S, P, m) -> np.ndarray:
    s = water_side(S, m)
    return S.bank(m) @ frame((s * S.half, WATER_V, P.water_z[m]), (s, 0, 0), (0, 0, 1))


def rail(S, H) -> Part:
    """In the frame of the bank with y = 0 on the deck and z of the engine."""
    ex = -H.side
    p = Part(f'water_rail_{H.m + 1}', 'wrought aluminium', 'loads', 'takes the water out of the head between the exhaust ports', title=f'water rail, bank {H.m + 1}')
    zs = [float(f[2, 3]) for f in H.outlets]
    x = ex * RAIL_X
    lo, hi = zs[0] - 8.0, zs[-1] + 9.0
    tube = p.cyl(RAIL_R + 1.8, lo, hi, at(x, RAIL_Y, 0))
    ways = []
    for z in zs:
        ways.append([(ex * (SIDE - 0.5), OUT_Y, z), (x, OUT_Y, z), (x, RAIL_Y, z)])
    solids = [p.pipe(w, 7.0, 5.4) for w in ways] + [p.cyl(OUT_R - 0.05, -4.6, 0.6, f) for f in H.outlets]
    solids += [p.box((min(ex * SIDE, x), max(ex * SIDE, x)), (5.2, 13.8), (z - 5.2, z + 5.2)) for z in [f[2, 3] for f in H.water.places]]
    body = p.join(tube, *solids)
    end = outlet(S, H)
    body = p.join(body, end.shape(p, -11.0, 0.0))
    cuts = [p.cyl(RAIL_R, lo + 2.0, hi - 2.0, at(x, RAIL_Y, 0)), p.cyl(end.r, -6.0 - RAIL_R, 1.0, end.at)]
    cuts += [p.pipe([(ex * (SIDE - 6.0), w[0][1], w[0][2]), *w[1:]], 7.0, 4.0) for w in ways]
    cuts += [p.tube(OUT_R + 0.5, OUT_R - 1.4, -3.6, -1.6, f) for f in H.outlets]
    cuts += [p.cyl(2.75, -1, 15.0, f) for f in H.water.places] + [p.cyl(4.6, 4.0, 15.0, f) for f in H.water.places]
    p.cut(body, *cuts, *end.joint.thread(p))
    return p


def outlet(S, H) -> Port:
    """Where the rail gives its water on, away from the head: at the front, or at the rear where the oil pump stands in front."""
    zs, ex = [float(f[2, 3]) for f in H.outlets], -H.side
    z = zs[-1] - 16.0 if H.m == S.spokes - 1 and S.spokes > 1 else zs[0] + 16.0
    return Port(frame((ex * (RAIL_X + RAIL_R + 7.0), RAIL_Y, z), (ex, 0, 0), (0, 0, 1)), RAIL_R, 'water outlet pipe', 90.0)


def spigot_ring() -> Part:
    return once(stock.o_ring, 2 * (OUT_R - 1.4), 1.6, gap=1.42)


class Pump:
    """An electric water pump: Z along its shaft from the motor to the inlet, at the front end of the engine."""

    R2 = 32.0

    def __init__(self, S, T):
        self.S, self.T = S, T
        self.flow = S.power * 0.28 / 4180 / 10  # l/s with 10 K
        self.at = at(0.0, -4.0, T.z - DEPTH - FOOT - 62.0) @ turn('X', 180)
        self.rpm = 60 / math.tau / (self.R2 / 1e3) * math.sqrt(2.0e5 / 1000 / 0.45)
        self.case = Joint('water pump screw', 5, 5.0, [turn('Z', 45 + 90 * i) @ at(44.0, 0, 18.0) for i in range(4)], head='cap', engage=8.0, lower='water pump housing', upper='water pump cover')
        self.outs = {'low': Port(frame((36.0, 54.0, 4.0), (0, 1, 0), (1, 0, 0)), 12.0, 'water pipe'), 'high': Port(frame((-36.0, -54.0, 4.0), (0, -1, 0), (1, 0, 0)), 14.0, 'water pipe', arms=(-26.0, 26.0))}  # half a turn apart, so that the wheel is pushed from both sides alike


def pump_parts(U: Pump) -> list:
    r2 = U.R2
    w = Part('water_pump_wheel', 'peek', 'loads', f'{2 * r2:.0f} mm, {U.rpm:.0f} rpm for {U.flow:.1f} l/s and 2 bar; six vanes', title='wheel of the water pump')
    disc = w.revolve([(3.02, -4.0), (10.0, -4.0), (10.0, 0.0), (r2, 0.0), (r2, 2.2), (9.0, 6.0), (3.02, 6.0)])
    pts = []
    for i in range(9):
        r = 8.0 + (r2 - 8.0) * i / 8
        pts.append((r, -1.05 * math.log(r / 8.0)))
    side = lambda s: [(r * math.cos(a + s * 1.1 / r), r * math.sin(a + s * 1.1 / r)) for r, a in pts]  # noqa: E731
    a, b = side(-1), side(1)[::-1]
    vane = w.prism([a[0], ('curve', a[1:]), b[0], ('curve', b[1:])], 1.0, 14.0)
    vane = w.keep(vane, w.revolve([(0, 0.5), (r2, 0.5), (r2, 9.0), (17.0, 13.5), (0, 13.5)]))
    w.join(disc, w.round(vane, 6))
    body = Part('water_pump_housing', 'wrought aluminium', 'loads', 'with the scroll', title='housing of the water pump')
    cup = body.cyl(50.0, -10.0, 18.0)
    spouts = [body.box((14.0, 54.0), (0.0, 52.0), (-10.0, 18.0)), body.box((-56.0, -14.0), (-52.0, 0.0), (-10.0, 18.0))]
    motor = body.cyl(33.0, -62.0, -8.0)
    pads = [q.shape(body, -12.0, 0.0) for q in U.outs.values()]
    feet = [body.prism(hull([(0, 0, 33.0), (57.0 * math.cos(math.radians(a)), 57.0 * math.sin(math.radians(a)), 6.0)]), -62.0 - FOOT, -56.0) for a in (120, 150, 300, 330)]
    whole = body.join(cup, *spouts, motor, *pads, *feet)
    n = 20
    half = [((34.0 + 6.0 * i / n) * math.cos(math.pi * i / n), (34.0 + 6.0 * i / n) * math.sin(math.pi * i / n)) for i in range(n + 1)]
    cuts = [body.prism([half[0], ('curve', half[1:]), (-34.0, 0.0), ('curve', [(-x, -y) for x, y in half[1:]])], -0.6, 19.0), body.cyl(30.0, -75.0, -14.0), *U.T.mount.through(body, np.linalg.inv(U.at)), *[body.cyl(6.0, 6.0, 14.0, np.linalg.inv(U.at) @ q) for q in U.T.mount.places], body.cyl(6.0, -15.0, 0), body.cyl(11.0, -8.0, 1.0)]
    cuts.append(body.box((-90, 90), (-90, 90), (18.0, 40.0)))
    cuts += [body.cyl(q.r, -46.0, 1.0, q.at) for q in U.outs.values()]
    cuts += U.case.thread(body) + [t for q in U.outs.values() for t in q.joint.thread(body)]
    body.cut(whole, *cuts)
    lid = Part('water_pump_cover', 'wrought aluminium', 'loads', 'with the inlet', title='cover of the water pump')
    plate = lid.cyl(50.0, 18.0, 23.0)
    neck = lid.revolve([(18.0, 20.0), (24.0, 20.0), (20.5, 32.0), (20.5, 52.0), (22.5, 54.0), (20.5, 56.0), (20.5, 60.0), (18.0, 60.0)])
    lid.cut(lid.join(plate, neck), lid.cyl(18.0, 10.0, 61.0), *U.case.through(lid))
    motor = Part('water_pump_motor', 'motor', 'stand-in', 'bought: electric motor, its inside not drawn', title='motor of the water pump')
    motor.join(motor.cyl(29.9, -60.9, -14.1), motor.cyl(3.0, -14.5, 5.9))
    seal = Part('water_pump_seal', 'ceramic', 'stand-in', 'bought face seal, drawn as one ring', title='seal of the water pump')
    seal.tube(10.98, 3.04, -7.9, -4.2)
    return [(body, U.at), (motor, U.at), (seal, U.at), (w, U.at), (lid, U.at)]

