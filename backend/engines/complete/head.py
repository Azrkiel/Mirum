"""A cylinder head with its seats, guides and gaskets, and the cover over its cams. Everything stands in the frame of its bank with y = 0 on the block's deck."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .block import outward, transfers
from .fasten import Joint, once
from .mir import Part, at, frame, hull, rounded, turn

FLOOR, NUT_Y, TOP = 54.0, 42.0, 78.0  # of the oil tub, under the nuts of the studs, of the wall that carries the cover
COVER = 2.6  # wall of the cover
WELL = 80.0  # where the cover's wells for the plugs meet those of the head
FRONT_HALF = 6.4  # half the width of the first cam bearing
SIDE, WIDE = 56.0, 70.0  # half widths: where the pipes are screwed on, and of the tub
PORT_IN, PORT_EX = 15.0, 10.0  # degrees of the ports over the deck
IN_SCREWS = [(10.5, -38.5), (10.5, 38.5), (48.0, 0.0)]  # of an inlet flange: y, z from the bore
RAIL = 84.0  # from the tip of an injector to the middle of the fuel rail
INJECT = 20.0  # degrees of the injector over the deck
AIR_T, AIR_S, AIR_R = -8.5, 42.4, 1.9  # the gallery that brings air to the springs, in the plane of a valve
SPRING_S = 43.0  # floor of the air spring
SPRING_R = 13.0  # outside of its sleeve: 17 mm from the middle of the bore there has to be room for a pillar of the cam bearing and its screw
PLUG_SEAT = 22.0
EX_SCREWS = [(11.0, -33.0), (11.0, 33.0), (47.0, -30.5), (47.0, 30.5)]  # of an exhaust flange: y, z from the bore
OUT_Y, OUT_R = 23.5, 7.0  # of the spigots of the water rail


class HeadPlan:
    """What a head shares with its neighbours: ``m`` is its bank."""

    def __init__(self, S, P, m):
        self.S, self.m = S, m
        self.side = S.inlet[m]  # +1: air comes in at +u
        self.z = S.bores(m)
        self.ends = P.end[m]
        zs, inn = S.studs(m), self.side
        cam_u, cam_y = self.cam('in', 1)[:2]
        self.cam_u, self.cam_y = abs(cam_u), cam_y
        F0, F1 = self.ends
        self.front, self.rear = F0, F1
        # the first bearing stands beside the nuts of the first studs, so that they can be turned with the caps off
        first = zs[0] - F0
        self.front_half = FRONT_HALF
        self.bearings = [F0 + (first + 10.7 + FRONT_HALF if first < 10.7 + 2 * FRONT_HALF + 0.3 else FRONT_HALF + 0.3), *self.z]  # z of the middles of the cam bearings
        self.post = self.cam_y + 8.0 - COVER  # the cover is pulled down by screws in its middle, between the plugs, on posts of the head
        self.cover = Joint('cam cover screw', 6, COVER + 0.02, [outward(np.eye(4), 0.0, self.post - 0.02, z, (0, 1, 0)) for z in zs], engage=9.0, lower='cylinder head', upper='cam cover')
        self.caps = Joint('cam cap screw', 6, 16.0, [outward(np.eye(4), s * self.cam_u + q, self.cam_y, z, (0, 1, 0)) for z in self.bearings for s in (-1, 1) for q in (-18, 18)], head='cap', engage=12.0, lower='cylinder head', upper='cam cap')
        self.inlet = Joint('inlet flange screw', 6, 7.3, [outward(np.eye(4), inn * SIDE, y, z + q, (inn, 0, 0)) for z in self.z for y, q in IN_SCREWS], head='cap', engage=8.5, lower='cylinder head', upper='inlet flange')
        f = injector_place(S, self, 0.0)
        far = (SIDE - abs(f[0, 3])) / abs(f[0, 2])  # along an injector from its tip to the head's face
        self.rail_at = far
        mids = [(a + b) / 2 for a, b in zip(self.z, self.z[1:])] or [self.z[0] - 48.0, self.z[0] + 48.0]
        self.rail = Joint('fuel rail screw', 6, RAIL + 10.0 - far - 2.5, [injector_place(S, self, z) @ at(0, 0, far + 2.5) for z in mids], head='cap', engage=6.0, lower='cylinder head', upper='fuel rail')
        self.exhaust = Joint('exhaust flange screw', 6, 8.4, [outward(np.eye(4), -inn * SIDE, y, z + q, (-inn, 0, 0)) for z in self.z for y, q in EX_SCREWS], head='cap', material='screw A286', engage=9.0, lower='cylinder head', upper='exhaust flange')
        self.outlets = [outward(np.eye(4), -inn * SIDE, OUT_Y, z, (-inn, 0, 0)) for z in zs]  # water leaves between the exhaust ports: these cut the jacket into rooms, one beside every row of studs
        self.water = Joint('water rail screw', 5, 4.0, [outward(np.eye(4), -inn * SIDE, 9.5, z, (-inn, 0, 0)) for z in ((a + b) / 2 for a, b in zip(self.z, self.z[1:]))], head='cap', engage=7.5, lower='cylinder head', upper='water rail')
        self.finger_plugs = [(s * k['u'], k['y']) for s, k in ((inn, self.pivot('in')), (-inn, self.pivot('ex')))]

    # ---------------------------------------------------------------- places in the plane of a valve
    def in_plane(self, t, s, side) -> tuple:
        S = self.S
        a = math.radians(9.5)
        return side * (S.valve_u + s * math.sin(a) + t * math.cos(a)), S.gasket + S.roof_y + s * math.cos(a) - t * math.sin(a)

    def cam(self, kind, side=None) -> tuple:
        side = side or (self.side if kind == 'in' else -self.side)
        return self.in_plane(self.S.cam_t, self.S.cam_s, side)

    def pivot(self, kind) -> dict:
        t, s = self.S.v[f'pivot_{kind}']
        u, y = self.in_plane(t, s, 1)
        return {'u': u, 'y': y}

    def port_out(self, kind) -> tuple:
        """(y of the middle of a port where it leaves the head, z of its pipe from the bore, radius)."""
        S = self.S
        u, y = self.in_plane(0, 17.0, 1)
        lean = math.tan(math.radians(PORT_IN if kind == 'in' else PORT_EX))
        area = math.pi / 4 * S.g[f'pipe_{kind}'] ** 2
        if kind == 'in':
            return y + (SIDE - u) * lean, 23.5 * S.bore / 81.305, math.sqrt(area / 2 / math.pi)
        r = 18.25 * S.bore / 81.305
        return y + (SIDE - u) * lean, (area - math.pi * r * r) / (2 * r) / 2, r  # an oval: half the distance of its two round ends


def oval(y, half, r, z=0.0) -> list:
    """An outline with two round ends, in a plane with u = y and v = z."""
    return [(y - r, z - half), ('arc', y, z - half - r, y + r, z - half), (y + r, z + half), ('arc', y, z + half + r, y - r, z + half)]


def _at(z):
    return at(0, 0, z)


def head(S, H: HeadPlan, joints: list) -> Part:
    inn = H.side
    p = Part(f'head_{H.m + 1}', 'cast aluminium', 'loads', 'one casting: ports, chamber and a water jacket under them, an oil tub with the bearings of both cams', title=f'cylinder head, bank {H.m + 1}')
    h, g = S.half, S.gasket
    F0, F1 = H.ends
    n, z0 = S.rows, H.z[0]
    outline = [(-h, g), (h, g), (SIDE, 5.0), (SIDE, FLOOR), (WIDE, 66.0), (WIDE, TOP), (-WIDE, TOP), (-WIDE, 66.0), (-SIDE, FLOOR), (-SIDE, 5.0)]
    body = p.prism(outline, F0, F1)
    tub = p.prism([(-66, TOP + 1), (-66, 67.0), (-57, FLOOR + 3), (-50, FLOOR), (50, FLOOR), (57, FLOOR + 3), (66, 67.0), (66, TOP + 1)], F0 + 14.0, F1 - 14.0)
    body = p.cut(body, tub)

    def row(solid):
        return p.row(solid, n, S.pitch)
    add = []
    cu, cy = H.cam_u, H.cam_y
    for s in (-1, 1):
        pillar = [(s * 17.0, FLOOR - 2), (s * 51.0, FLOOR - 2), (s * 57.5, FLOOR + 2), (s * 66.4, 66.8), (s * 66.4, cy), (s * 17.0, cy)]
        add.append(row(p.prism(pillar, z0 - 9, z0 + 9)))
        add.append(p.prism([(s * 17.0, FLOOR), (s * 51.0, FLOOR), (s * 57.5, FLOOR + 2), (s * 66.4, 66.8), (s * 66.4, cy), (s * 17.0, cy)], H.bearings[0] - FRONT_HALF, H.bearings[0] + FRONT_HALF))
        foot = [(s * 50.0, FLOOR - 2), (s * 57.5, FLOOR + 2), (s * 66.5, 66.8), (s * 66.5, 72.5), (s * 50.0, 72.5)]
        for q, w in ((-25.0, 3.0), (25.0, 3.0), (-10.4, 1.5), (10.4, 1.5)):  # the fingers stand between these with a tenth of play
            add.append(row(p.prism(foot, z0 + q - w, z0 + q + w)))
    add.append(row(p.cyl(15.0, FLOOR - 2, WELL, frame((0, 0, z0), (0, 1, 0), (1, 0, 0)))))
    add += [p.cyl(8.0, FLOOR - 2 - f[1, 3], 0, f) for f in H.cover.places]
    add += [p.cyl(6.4, -5.0, 0, f) for f in H.rail.places]
    body = p.join(body, *add)

    cuts = []
    # chambers
    roof = p.prism([(-S.R, g - 1), (S.R, g - 1), (S.R, g), (0, g + S.tan * S.R), (-S.R, g)], z0 - S.R, z0 + S.R)
    chamber = p.keep(roof, p.cyl(S.R, g - 1, 20, frame((0, 0, z0), (0, 1, 0), (1, 0, 0))))
    cuts.append(row(chamber))
    throat = {k: S.g[f'valve_{k}'] / 2 - 1.78 for k in ('in', 'ex')}
    for kind, side in (('in', inn), ('ex', -inn)):
        y_out, spread, r = H.port_out(kind)
        for z in (-S.valve_z, S.valve_z):
            m = _at(z0) @ S.valve(kind, side, z)
            low, turn_at = m[:3, 3] - 2.0 * m[:3, 2], m[:3, 3] + 17.0 * m[:3, 2]
            sign = 1 if z > 0 else -1
            if kind == 'in':
                way = np.array([side * SIDE, y_out, z0 + sign * spread]) - turn_at
                far = turn_at + way / np.linalg.norm(way) * (np.linalg.norm(way) + 4.0)
                pipes = [p.pipe([low, turn_at, far], 15.0, throat[kind])]
                # the pipe grows to its full size where it leaves the head
                long = float(np.linalg.norm(far - turn_at))
                pipes.append(p.cone(throat[kind] - 0.05, r + (r - throat[kind]) * 4 / (long - 14), 0, long - 10, frame(turn_at + way / np.linalg.norm(way) * 10.0, way, (0, 0, 1))))
                solid = [row(q) for q in pipes]
            else:
                to = np.array([side * 38.0, y_out - (SIDE - 38.0) * math.tan(math.radians(PORT_EX)), z0 + sign * 15.5])
                solid = [row(p.pipe([low, turn_at, to], 15.0, throat[kind]))]
            cuts += solid
            cuts.append(row(p.cyl(S.v[f'seat_{kind}'], -2.0, 6.0, m)))
            cuts.append(row(p.cyl(5.0, 10.0, SPRING_S, m)))
            cuts.append(row(p.cyl(SPRING_R, SPRING_S, 90.0, m)))
        if kind == 'ex':
            y1 = y_out - (SIDE - 30.0) * math.tan(math.radians(PORT_EX))
            mirror = _at(z0) if side > 0 else _at(z0) @ turn('Y', 180)
            slope = math.tan(math.radians(PORT_EX))
            loft = p.loft([(29.0, oval(y1 - slope, 15.2, throat[kind] + 0.4)), (SIDE, oval(y_out, spread, r)), (SIDE + 2.0, oval(y_out + 2.0 * slope, spread, r))], 'ruled', 'YZ', mirror)
            cuts.append(row(loft))
        # the gallery that brings air to the springs
        u, y = H.in_plane(AIR_T, AIR_S, side)
        cuts.append(p.cyl(AIR_R, F0 - 1, F1 - 6, at(u, y, 0)))
        # shaft of the fingers
        v = H.pivot(kind)
        cuts.append(p.cyl(4.5, F0 + 4, F1 + 1, at(side * v['u'], v['y'], 0)))
        cuts.append(p.cyl(6.0, F1 - 8, F1 + 1, at(side * v['u'], v['y'], 0)))
        # bearings of the cams and their oil
        cx, cyy = H.cam(kind)
        cuts.append(p.cyl(S.cam_journal + 0.02, F0 - 1, H.bearings[0] + FRONT_HALF + 0.5, at(cx, cyy, 0)))
        cuts.append(row(p.cyl(S.cam_journal + 0.02, z0 - 10, z0 + 10, at(cx, cyy, 0))))
        way = np.array([cx - side * v['u'], cyy - v['y'], 0])
        for z in H.bearings:
            cuts.append(p.cyl(1.3, 0, float(np.linalg.norm(way)) - S.cam_journal + 0.5, frame((side * v['u'], v['y'], z), way, (0, 0, 1))))
    # spark plugs, injectors
    tool, ridge = stock._inner(p, 10, 1.0, g + S.tan * S.R - 1.0, 16.0)
    p.meta['plug_ridge'] = ridge
    cuts.append(row(p.move(tool, frame((0, 0, z0), (0, 1, 0), (1, 0, 0)) @ at(0, 0, 0))))
    cuts.append(row(p.cyl(10.5, PLUG_SEAT, TOP + 3, frame((0, 0, z0), (0, 1, 0), (1, 0, 0)))))
    cuts.append(row(p.tube(12.0 + 2.05, 12.0, WELL - 1.45, WELL + 1, frame((0, 0, z0), (0, 1, 0), (1, 0, 0)))))  # groove of the ring that seals the well
    f = injector_place(S, H, z0)
    cuts += [row(p.cyl(3.05, -14.0, 40.0, f)), row(p.cyl(5.05, 13.5, 45.0, f))]
    # studs
    zs = S.studs(H.m)
    for z in zs:
        for u in (-S.stud_u, S.stud_u):
            q = frame((u, 0, z), (0, 1, 0), (1, 0, 0))
            cuts += [p.cyl(6.75, g - 1, NUT_Y + 1, q), p.cyl(10.6, NUT_Y, TOP + 1, q)]
    # water: a room beside every row of studs, for the ports and the plug fill the head from side to side
    mid = [(a + b) / 2 for a, b in zip(H.z, H.z[1:])]
    if mid:
        cuts.append(p.row(water_room(p, S, H, throat, mid[0], [mid[0] - S.pitch / 2, mid[0] + S.pitch / 2], (mid[0] - S.pitch / 2 + 17, mid[0] + S.pitch / 2 - 17)), n - 1, S.pitch))
    cuts.append(water_room(p, S, H, throat, zs[0], [z0], (z0 - 47.0, z0 - 17)))
    cuts.append(water_room(p, S, H, throat, zs[-1], [H.z[-1]], (H.z[-1] + 17, H.z[-1] + 47.0)))
    for u, w in transfers(S):
        cuts.append(row(p.cyl(3.0, g - 1, 13.0, frame((u, 0, z0 + w), (0, 1, 0), (1, 0, 0)))))
    for f in H.outlets:
        cuts += [p.cyl(5.0, -6, 1, f), p.cyl(OUT_R + 0.02, -5.0, 1, f)]
    for j in (H.cover, H.caps, H.inlet, H.exhaust, H.rail, H.water, *joints):
        cuts += j.thread(p)
    p.cut(body, *cuts)
    return p




def water_room(p, S, H, throat, z, bores, span):
    """The water between two bores (or beside the last one): a slab over the deck, without the walls round ports, seats, plug, injector and studs, and its way out on the exhaust side."""
    ex = -H.side
    lid = p.prism([(-46, 9.0), (0, 14.5), (46, 9.0), (46, 25.0), (-46, 25.0)], *span)
    lid = p.join(lid, p.box((min(ex * 38, ex * 52.8), max(ex * 38, ex * 52.8)), (17.5, 29.5), (max(z - 14, span[0]), min(z + 14, span[1]))))
    walls = [p.cyl(8.7, 0, 40, frame((u, 0, z), (0, 1, 0), (1, 0, 0))) for u in (-S.stud_u, S.stud_u)]
    for b in bores:
        near = 1 if z > b else -1  # only the valves on this side of the bore
        for kind, side in (('in', H.side), ('ex', ex)):
            y_out, spread, r = H.port_out(kind)
            m = _at(b) @ S.valve(kind, side, near * S.valve_z)
            low, turn_at = m[:3, 3] - 2.0 * m[:3, 2], m[:3, 3] + 17.0 * m[:3, 2]
            to = np.array([side * SIDE, y_out, b + near * spread]) if kind == 'in' else np.array([side * 38.0, y_out - (SIDE - 38.0) * math.tan(math.radians(PORT_EX)), b + near * 15.5])
            drill = [p.cyl(2.2, 0, S.pitch / 2, frame((0, 16.5, b), (0, 0, near), (1, 0, 0))) for _ in range(2)]  # between the two ports, to the hot place beside the plug
            walls += [p.cut(p.pipe([low, turn_at, to], 20.0, throat[kind] + 3.6), drill[0]), p.cut(p.cyl(S.v[f'seat_{kind}'] + 3.0, -2.0, 10.0, m), drill[1])]
            if kind == 'in':
                way = to - turn_at
                walls.append(p.cone(throat[kind] + 3.6, r + 3.6, 0, float(np.linalg.norm(way)), frame(turn_at, way, (0, 0, 1))))
            else:
                slope = math.tan(math.radians(PORT_EX))
                walls.append(p.loft([(28.0, oval(y_out - (SIDE - 28.0) * slope, 15.2, throat[kind] + 4.0)), (SIDE, oval(y_out, spread, r + 3.6))], 'ruled', 'YZ', _at(b) if side > 0 else _at(b) @ turn('Y', 180)))
        walls += [p.cyl(9.5, 0, 30, frame((0, 0, b), (0, 1, 0), (1, 0, 0))), p.cyl(8.5, -8, 45, injector_place(S, H, b))]
    return p.cut(lid, *walls)


def injector_place(S, H, z) -> np.ndarray:
    """The frame of an injector: its tip at the origin, drawn back into a pocket over the roof so that it stays clear of the piston, Z outward along it."""
    a = math.radians(INJECT)
    u = 36.0 * S.bore / 81.305
    return frame((H.side * u, S.gasket + 0.3 + 3.0 * math.cos(a), z), (H.side * math.cos(a), math.sin(a), 0), (0, 0, 1))


def gasket(S, H, thick, which) -> Part:
    p = Part(f'head_gasket_{H.m + 1}_{which}', 'gasket steel', 'loads', 'one of three sheets; the outer ones carry the beads round bores and water', title=f'head gasket, bank {H.m + 1}, {which} sheet')
    h = S.half - 0.3
    F0, F1 = H.ends
    body = p.prism(rounded([(-h, F0 + 0.3), (h, F0 + 0.3), (h, F1 - 0.3), (-h, F1 - 0.3)], 3.0), 0, thick)
    n, z0 = S.rows, H.z[0]
    cuts = [p.row(p.cyl(S.R + 0.6, -1, thick + 1, at(0, z0, 0)), n, S.pitch, 'Y')]
    cuts += [p.row(p.cyl(3.0, -1, thick + 1, at(-u, z0 + w, 0)), n, S.pitch, 'Y') for u, w in transfers(S)]
    for z in S.studs(H.m):
        cuts += [p.cyl(6.75, -1, thick + 1, at(u, z, 0)) for u in (-S.stud_u, S.stud_u)]
    p.cut(body, *cuts)
    p.meta['place'] = frame((0, 0, 0), (0, 1, 0), (-1, 0, 0))  # its own Z is the bank's y, its Y the shaft
    return p


def seat(S, kind) -> Part:
    p = Part(f'valve_seat_{kind}', 'copper beryllium', 'loads', 'shrunk into the head; takes the heat out of the valve', title=f'{"inlet" if kind == "in" else "exhaust"} valve seat')
    r, a = S.g[f'valve_{kind}'] / 2, S.g[f'valve_{kind}'] / 2 - 1.78
    out = S.v[f'seat_{kind}']
    face = r + 1.2  # the seat's cone: radius = face - s
    p.revolve([(out, 0), (out, 6.0), (a, 6.0), (a, face - a), (r + 0.35, 0.85), (r + 0.35, 0)])
    return p


def guide(S) -> Part:
    p = Part('valve_guide', 'bronze', 'loads', 'pressed into the head', title='valve guide')
    p.revolve([(S.stem / 2 + 0.02, 20.0), (4.4, 20.0), (5.0, 21.5), (5.0, 40.0), (S.stem / 2 + 0.02, 40.0)])
    return p


def stem_seal(S) -> Part:
    p = Part('stem_seal', 'viton', 'standard', 'sits on the guide and keeps oil and spring air out of the port', title='valve stem seal')
    a = S.stem / 2
    p.revolve([(a + 1.2, 40.0), (4.8, 40.0), (4.8, 42.6), (a + 1.6, 43.9), (a, 43.9), (a, 43.2), (a + 1.2, 42.4)])
    return p


def cam_cap(S, H, half=8.9) -> Part:
    p = Part('cam_cap' if half > 8 else 'cam_cap_front', 'wrought aluminium', 'loads', 'upper half of a cam bearing', title='cam bearing cap' if half > 8 else 'front cam bearing cap')
    r = S.cam_journal + 0.02
    out = 22.9  # its inner end stands beside the well of the plugs
    body = p.prism([(-out, 0), (out, 0), (out, 15.0), (out - 1, 16.0), (12.5, 16.0), (8.0, r + 4.5), (-8.0, r + 4.5), (-12.5, 16.0), (-out + 1, 16.0), (-out, 15.0)], -half, half)
    cuts = [p.cyl(r, -half - 1, half + 1)] + [p.cyl(3.3, -1, 18, frame((q, 0, 0), (0, 1, 0), (1, 0, 0))) for q in (-18, 18)]
    p.cut(body, *cuts)
    return p


def well_ring() -> Part:
    return once(stock.o_ring, 24.0, 1.78)


def cover(S, H) -> Part:
    p = Part(f'cam_cover_{H.m + 1}', 'magnesium', 'loads', 'closes the tub over the cams; the coils stand in the wells along its middle, and the screws between them pull it down', title=f'cam cover, bank {H.m + 1}')
    F0, F1 = H.ends
    cy = H.cam_y
    t = COVER
    r = max(S.cam_reach + 2.0, 16.0 + 6.0 + 1.5)  # over the cams and over the screws of their caps
    low, top, floor = TOP + 0.3, cy + r + t, cy + 8.0
    outer = rounded([(-WIDE, low), (WIDE, low), (WIDE, top - 5), (WIDE - 5, top), (16.6, top), (15.4, floor), (-15.4, floor), (-16.6, top), (-WIDE + 5, top), (-WIDE, top - 5)], [0, 0, 4, 4, 2, 0, 0, 2, 4, 4])
    body = p.prism(outer, F0, F1)
    w = WIDE - t
    inner = rounded([(-w, low - 1), (w, low - 1), (w, top - 5 - t * 0.4), (w - 5 + t * 0.6, top - t), (16.6 + t, top - t), (15.4 + t, floor - t), (-15.4 - t, floor - t), (-16.6 - t, top - t), (-w + 5 - t * 0.6, top - t), (-w, top - 5 - t * 0.4)], [0, 0, 3, 3, 1, 0, 0, 1, 3, 3])
    body = p.cut(body, p.prism(inner, F0 - 1, F1 - 4.0))
    z0, n = H.z[0], S.rows
    up = frame((0, 0, z0), (0, 1, 0), (1, 0, 0))
    body = p.join(body, p.row(p.cyl(14.8, WELL, floor - 0.1, up), n, S.pitch))
    p.cut(body, p.row(p.cyl(11.0, low - 2, cy + 20, up), n, S.pitch), *H.cover.through(p), p.cyl(8.3, -20.0, 0.0, H.cover.places[-1]))
    return p
