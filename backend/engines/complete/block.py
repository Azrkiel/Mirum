"""The block with its liners, main bearing caps, studs and the sump; and the joints that hold covers to it."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .fasten import Joint, Port
from .mir import Part, at, frame, hull, ring_points, rounded, turn

CASE_R = 77.0  # mm outside of the crankcase
BAY_R = 73.2  # inside: 1 mm past the heads of the rods' screws
SKIRT = 58.0  # from the shaft down to the sump's face
CAP_X, CAP_Y = 66.0, 56.0
STUD_X, SIDE_Y = 47.0, -46.5
SIDE_GRIP = 12.0  # of the screws through the block's legs into the caps
JACKET_LOW, DECK_PLATE = 98.0, 10.0  # the jacket stands from here to 10 mm under the deck
GALLERY_R = 80.0
WATER_V = 118.0  # of the holes by which water comes into the banks


def outward(m, x, y, z, way) -> np.ndarray:
    """A frame at a point of ``m`` with its Z along the direction ``way`` of ``m``."""
    return m @ frame((x, y, z), way, (0, 0, 1) if abs(way[2]) < 0.9 else (1, 0, 0))


class Plan:
    """Where the joints of the still parts are. ``S``: Sizes."""

    def __init__(self, S):
        self.S = S
        F, d = S.face, S.deck
        self.front, self.rear = -F, S.main_z[-1] + S.main_width / 2 - 0.4  # of the crankcase
        self.valleys = [(a + b) / 2 for a, b in zip(S.dirs, S.dirs[1:])] or [40.0]
        self.water_z = [S.bores(m)[-1 if S.spokes > 1 and m == 0 and S.inlet[m] < 0 else 0] for m in range(S.spokes)]  # under an outer bank the pumps fill the front
        self.water = {m: Joint('water flange screw', 6, 6.0, [outward(S.bank(m), water_side(S, m) * S.half, WATER_V, z + q, (water_side(S, m), 0, 0)) for z in (self.water_z[m],) for q in (-30, 30)], engage=9.0, lower='block', upper='water elbow') for m in range(S.spokes)}
        sides = [z for z in S.main_z]
        self.side_bolts = Joint('main cap side screw', 8, SIDE_GRIP, [outward(np.eye(4), s * CAP_X, SIDE_Y, z, (s, 0, 0)) for z in sides for s in (-1, 1)], insert=False, engage=10.0, lower='main_cap', upper='block')
        way = np.array([math.sin(math.radians(self.valleys[-1])), math.cos(math.radians(self.valleys[-1])), 0])
        self.filter_way = way
        self.oil_in = Port(frame(way * 100.0 + (0, 0, S.main_z[len(S.main_z) // 2] + 66.0), way, (0, 0, 1)), 7.0, 'oil filter', arms=(15.0, 37.0))  # where the filter gives the oil to the gallery
        self.oil_in.joint = Joint('oil filter screw', 6, 53.0, self.oil_in.joint.places, head='cap', engage=9.0, lower='block', upper='housing of the oil filter')
        self.end = {}
        for m in range(S.spokes):
            b = S.bores(m)
            self.end[m] = (-F, max(b[-1] + S.stud_end + 10.5, self.rear))
        mid = [z for z in S.throw_z]
        self.ports = [Port(outward(np.eye(4), s * 86.0, SUCK_Y, z, (s, 0, 0)), r, name, arms=None if name == 'suction pipe' else (-19.0, 19.0)) for z, s, r, name in sucks(S)]

        def clear(z, s):  # a screw of the sump steps aside for the flange of a pipe
            for f in self.ports:
                near = z - f.at[2, 3]
                room = f.off + 12.0
                if f.at[0, 3] * s > 0 and abs(near) < room:
                    return f.at[2, 3] + math.copysign(room, near)
            return z
        rail = [outward(np.eye(4), s * 74.0, -SKIRT, clear(z + q, s), (0, -1, 0)) for z in mid for s in (-1, 1) for q in (-26, 26)]
        self.sump = Joint('sump screw', 6, 6.0, rail, lower='block', upper='sump')
        self.seal_carrier = Joint('rear seal carrier screw', 6, 6.0, [outward(np.eye(4), 61.5 * math.cos(math.radians(a)), 61.5 * math.sin(math.radians(a)), self.rear, (0, 0, 1)) for a in (35, 62, 90, 118, 145)], lower='block', upper='rear_seal_carrier')
        self.seal_low = Joint('rear seal carrier screw', 5, 6.0, [outward(np.eye(4), s * 71.8, -34.0, self.rear, (0, 0, 1)) for s in (-1, 1)], lower='block', upper='rear_seal_carrier')
        self.bell = Joint('bell housing screw', 10, 12.0, [S.bank(m) @ at(u, v, self.end[m][1]) for m in range(S.spokes) for u in (-40, 40) for v in ((108,) if abs(S.dirs[m]) < 1 else (92, 138))], lower='block', upper='bell housing of the car')


def main_stud(S) -> tuple:
    """(length of thread below, plain part, thread above) of the studs of the main bearing caps."""
    return 24.0, CAP_Y + 4.0 + 2.0, 14.0


def head_stud(S, grip) -> tuple:
    return 28.0, 20.0 + grip, 15.0


def block(S, P: Plan, joints: list) -> Part:
    p = Part('block', 'cast aluminium', 'loads', f'one casting for {S.n} cylinders: walls of {S.outer_wall:g} mm round a water jacket of {S.jacket:g} mm, bulkheads of {S.bulk:g} mm; studs reach deep under the deck')
    F, d, h = S.face, S.deck, S.half
    body = p.prism(hull([(0, 0, CASE_R), (-74, -54, 4.5), (74, -54, 4.5)]), P.front, P.rear)
    banks = [p.prism([(-h, 40.0), (h, 40.0), (h, d), (-h, d)], P.end[m][0], P.end[m][1], S.bank(m)) for m in range(S.spokes)]
    ribs = [p.cyl(11.0, P.front, P.rear, at(GALLERY_R * math.sin(math.radians(a)), GALLERY_R * math.cos(math.radians(a)), 0)) for a in P.valleys]
    body = p.join(body, *banks, *ribs, P.oil_in.shape(p, -16.0, 0.0, grow=2.0))
    body = p.cut(body, p.box((-140, 140), (-140, -SKIRT), (P.front - 1, P.end[S.spokes - 1][1] + 1)))
    cuts = [p.box((-CAP_X, CAP_X), (-SKIRT - 1, 0), (P.front - 1, P.rear + 1)), p.cyl(S.main_house, P.front - 1, P.rear + 1), carrier_shape(p, P.rear, P.rear + 40.0, 1.0)]  # an outer bank is longer than the case: it makes room for the seal carrier
    bay = p.cyl(BAY_R, S.throw_z[0] - (S.pitch - S.bulk) / 2, S.throw_z[0] + (S.pitch - S.bulk) / 2)
    cuts.append(p.row(bay, S.rows, S.pitch))
    body = p.cut(body, *cuts)
    # cylinders: seat of the liner, its two O-rings, the jacket with windows to its neighbours, holes up to the head
    for m in range(S.spokes):
        B, z0 = S.bank(m), S.bores(m)[0]
        n = S.rows
        up = frame((0, 0, z0), (0, 1, 0), (1, 0, 0))  # Z along the bore

        def row(solid):
            return p.move(p.row(solid, n, S.pitch), B)
        hollow = p.revolve([(0, 60.0), (S.liner_r, 60.0), (S.liner_r, JACKET_LOW), (S.jacket_r, JACKET_LOW), (S.jacket_r, d - DECK_PLATE), (S.liner_r, d - DECK_PLATE), (S.liner_r, d - 5.0), (S.liner_r + 2.0, d - 5.0), (S.liner_r + 2.0, d + 1), (0, d + 1)], up)
        cuts = [row(hollow)]
        for v in (86.0, 92.0):
            cuts.append(row(p.tube(S.liner_r + 1.9, S.liner_r - 1, v, v + 3.0, up)))
        x = p.box((-17, 17), (JACKET_LOW + 3, d - DECK_PLATE - 4), (z0 + 40, z0 + S.pitch - 40))
        if n > 1:
            cuts.append(p.move(p.row(x, n - 1, S.pitch), B))
        holes = [p.cyl(3.0, d - DECK_PLATE - 6, d + 1, frame((u, 0, z0 + w), (0, 1, 0), (1, 0, 0))) for u, w in transfers(S)]
        cuts += [row(q) for q in holes]
        # studs of the head
        for z in S.studs(m):
            for u in (-S.stud_u, S.stud_u):
                f = B @ frame((u, d, z), (0, 1, 0), (1, 0, 0))
                cuts += [p.cyl(stock.insert_hole(12), -20.0 - 28.5, -19.75, f), p.cyl(6.5, -20.5, 1.0, f), p.cyl(5.0, -54.0, -48.0, f)]
        cuts.append(p.cyl(13.0, S.liner_r + 1.5, h + 1, outward(B, 0, WATER_V, P.water_z[m], (water_side(S, m), 0, 0))))
        body = p.cut(body, *cuts)
    cuts = []
    for s in (-1, 1):  # studs of the main bearing caps
        for z in S.main_z:
            f = frame((s * STUD_X, 0, z), (0, -1, 0), (1, 0, 0))
            cuts += [p.cyl(stock.insert_hole(12), -28.5, -3.75, f), p.cyl(6.5, -4.5, 1, f), p.cyl(5.0, -32.0, -28.0, f)]
    for a in P.valleys:  # galleries along the valleys, holes to every main bearing, jets under the pistons
        q = math.radians(a)
        w = np.array([math.sin(q), math.cos(q), 0])
        cuts.append(p.cyl(5.0, P.front - 1, P.rear - 8, at(*(GALLERY_R * w))))
        cuts += [p.cyl(3.0, S.main_house - 1, GALLERY_R, frame((0, 0, z), w, (0, 0, 1))) for z in S.main_z]
    for f, _ in jets(S, P):
        cuts.append(p.cyl(2.5, 0, 40.0, f))
    for f in P.side_bolts.places:
        cuts += [p.cyl(4.5, -1, 20, f), p.cyl(10.0, SIDE_GRIP, SIDE_GRIP + 18.0, f)]
    cuts += [p.cyl(8.0, 6.0, 40.0, f) for f in (*P.seal_low.places, *P.seal_carrier.places)]  # room for the heads of the carrier's screws under a longer bank
    end = S.main_z[0] - S.bulk / 2
    cuts.append(p.cyl(S.main_house + 3.0, P.front - 1, end))
    cuts += [p.cyl(7.0, -14.0, 1.0, P.oil_in.at), *P.oil_in.joint.thread(p)]
    for j in (P.sump, P.seal_carrier, P.seal_low, P.bell, *P.water.values(), *joints):
        cuts += j.thread(p)
    p.cut(body, *cuts)
    return p


def water_side(S, m) -> int:
    """The side of a bank on which its water comes in: that of the inlet pipes, away from the exhaust."""
    return S.inlet[m]


def transfers(S) -> list:
    """(u, z) of the water holes round one bore."""
    r = S.liner_r + 5.35
    c = r * math.sqrt(0.5)
    return [(-c, -c), (-c, c), (c, -c), (c, c)]


def jets(S, P) -> list:
    """Frames of the oil jets: from a gallery along Z towards the underside of a piston, and their bank."""
    out = []
    for m in range(S.spokes):
        near = min(P.valleys, key=lambda a: abs(a - S.dirs[m]))
        side = 1 if near > S.dirs[m] else -1
        rel = math.radians(near - S.dirs[m])
        g = np.array([GALLERY_R * math.sin(rel), GALLERY_R * math.cos(rel), 0])
        to = np.array([side * 38.0, S.foot - 3.5, 0])  # under the foot of the liner
        for z in S.bores(m):
            o = np.array([0, 0, z])
            out.append((S.bank(m) @ frame(g + o, to - g, (0, 0, 1)), m))
    return out


def jet(S) -> Part:
    p = Part('oil_jet', 'steel', 'loads', 'pressed into a hole from the gallery, throws oil under the crown', title='piston oil jet')
    p.revolve([(0.8, 5.6), (2.5, 5.6), (2.5, 12.2), (0.8, 12.2)])  # short enough for the big ends to pass when the rods go in
    return p


def liner(S) -> Part:
    p = Part('liner', 'wrought aluminium', 'loads', f'wet liner with a wall of {S.liner_wall:g} mm, bore coated with nickel and silicon carbide', title='cylinder liner')
    d, q = S.deck, S.liner_r
    foot = S.foot + 0.3
    p.revolve([(S.R, foot), (q - 0.8, foot), (q, foot + 0.8), (q, d - 5.0), (q + 2.0, d - 5.0), (q + 2.0, d - 0.5), (q + 1.5, d), (S.R, d)])
    return p


def main_cap(S, P: Plan) -> Part:
    p = Part('main_cap', 'steel', 'loads', 'holds the shaft from below with two studs and two screws from the sides', title='main bearing cap')
    b = S.bulk / 2
    x, y = CAP_X - 0.02, CAP_Y
    body = p.prism([(-x, 0), (-x, -y + 6), (-x + 6, -y), (-20, -y), (-14, -y + 5), (14, -y + 5), (20, -y), (x - 6, -y), (x, -y + 6), (x, 0)], -b, b)
    cuts = [p.cyl(S.main_house, -b - 1, b + 1)]
    for s in (-1, 1):
        cuts.append(p.cyl(6.3, -1, y + 1, frame((s * STUD_X, 0, 0), (0, -1, 0), (1, 0, 0))))
        one = Joint('x', 8, P.side_bolts.grip, [outward(np.eye(4), s * CAP_X, SIDE_Y, 0, (s, 0, 0))], insert=False, engage=P.side_bolts.engage)
        cuts += one.thread(p)
        P.side_bolts.extra['ridge'] = one.extra['ridge']
    p.cut(body, *cuts)
    return p


def sump(S, P: Plan) -> Part:
    p = Part('sump', 'magnesium', 'loads', 'dry sump: a flat pan close under the rods, from which the pump draws oil and air', title='sump')
    top, low = -SKIRT - 0.3, -82.0
    F0, F1 = P.front, P.rear + 6.0  # its rear wall stands under the seal carrier
    body = p.prism(rounded([(-80.5, top), (-80.5, top - 6), (-70, top - 9), (-62, low), (62, low), (70, top - 9), (80.5, top - 6), (80.5, top)], [0, 1, 3, 4, 4, 3, 1, 0]), F0, F1)
    inner = p.prism([(-64, top + 1), (-64, top - 10), (-58, low + 3.5), (58, low + 3.5), (64, top - 10), (64, top + 1)], F0 + 6, F1 - 4.5)
    keep = [p.box((-66, 66), (low, low + 9.0), (z - 1.6, z + 1.6)) for z in S.main_z[1:-1]]  # low walls keep the oil of each pair of throws apart
    pads = [p.box((q.at[0, 3] - 24.0, q.at[0, 3]) if q.at[0, 3] > 0 else (q.at[0, 3], q.at[0, 3] + 24.0), (low, top), (q.at[2, 3] - 22.0, q.at[2, 3] + 22.0)) for q in P.ports]
    body = p.cut(p.join(body, *pads), inner)
    body = p.join(body, *keep)
    cuts = []
    for f in P.sump.places:
        cuts += [p.cyl(3.3, -1, 20, f), p.cyl(8.4, 6.0, 30, f)]
    for q in P.ports:
        cuts.append(p.cyl(q.r, -26.0, 1.0, q.at))
        cuts += q.joint.thread(p)
    p.cut(body, *cuts)
    return p


SUCK_Y = -SKIRT - 12.5


def sucks(S) -> list:
    """(z, side, radius, name) of the holes in the sump: one for every two throws, through which the pump draws, and at the rear those by which the oil of the turbochargers comes back."""
    t = S.throw_z
    front = -S.face + 200.0  # the oil pump stands on the right side up to here
    out = [((a + b) / 2, 1 if (a + b) / 2 > front else -1, 9.0, 'suction pipe') for a, b in zip(t[::2], t[1::2])] or [(t[0], -1, 9.0, 'suction pipe')]
    return out + [(t[-1] + 4.2, s, 8.0, 'drain of a turbocharger') for s in (-1, 1)]


def carrier_shape(p, z0, z1, grow=0.0):
    """The outline of the rear seal carrier: its foot is flush with the face of the sump."""
    return p.cut(p.prism(hull([(0, 0, 68.5 + grow), (-68.5, -SKIRT + 8.0, 8.0 + grow), (68.5, -SKIRT + 8.0, 8.0 + grow)]), z0, z1), p.box((-90, 90), (-120, -SKIRT - 0.01 - grow), (z0 - 1, z1 + 1)))


def seal_carrier(S, P: Plan) -> Part:
    p = Part('rear_seal_carrier', 'wrought aluminium', 'loads', 'closes the case round the flange of the shaft', title='carrier of the rear seal')
    body = p.join(carrier_shape(p, P.rear + 0.3, P.rear + 6.0), p.cyl(S.flange_r + 12.0, P.rear + 0.3, P.rear + 10.0))
    cuts = [p.cyl(S.flange_r + 8.0, P.rear + 2.3, P.rear + 11), p.cyl(S.flange_r + 2.0, P.rear - 1, P.rear + 11)]
    cuts += P.seal_carrier.through(p) + P.seal_low.through(p)
    p.cut(body, *cuts)
    return p
