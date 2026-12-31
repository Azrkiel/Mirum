"""The way of the air into the engine: a runner of two pipes for every cylinder, the boxes that they draw from, and the throttles.

Two banks whose inlets face each other share the box in the valley between them; the inlet of a bank at the edge has a flat box of its own beside the head. In both the frame is that of a cylinder:
X out from the head's inlet face, Y along the bore from the deck, Z along the shaft from the bore's axis (``place`` puts it into the engine)."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .block import outward
from .fasten import Boss, Joint, once
from .head import IN_SCREWS, SIDE, injector_place
from .mir import Part, at, frame, hull, rounded, turn

WALL = 2.2
COLLAR = 23.0  # radius of a runner's end in the box
INTO = 26.0  # how far its mouth stands into the box
FLOOR = 5.0  # thickness of a box's floor
FLANGE = 7.0


GASKET = 0.3


def place(S, m, z, side, gasket=0.0) -> np.ndarray:
    """The frame of a cylinder's inlet or exhaust side in the engine; what is screwed on stands off by the thickness of its gasket."""
    f = S.bank(m) @ at(0, S.deck, z)
    return (f if side > 0 else f @ turn('Y', 180)) @ at(gasket, 0, 0)


class Box:
    """One box of air: ``banks`` are the one or two banks it feeds."""

    def __init__(self, S, heads, banks):
        self.S, self.heads, self.banks = S, heads, banks
        self.valley = len(banks) == 2
        H = heads[banks[0]]
        y, self.spread, self.r = H.port_out('in')
        self.port = np.array([SIDE, y])
        lean = math.radians(15.0)
        out = np.array([math.cos(lean), math.sin(lean)])
        if self.valley:
            half = math.radians(abs(S.dirs[banks[1]] - S.dirs[banks[0]]) / 2)
            self.d = np.array([math.sin(half), math.cos(half)])  # outward along the middle of the valley
            self.floor = 1.635 * S.deck  # from the shaft
            p1 = self.port + out * 22.0
            self.points = [self.port, p1]
            self.end = p1 + self.d * (self.floor - (p1 + np.array([0, S.deck])) @ self.d)
            self.middle = S.dirs[banks[0]] + math.degrees(half)
            self.off = abs(float((p1 + np.array([0, S.deck])) @ np.array([self.d[1], -self.d[0]])))  # the pipes' distance from the valley's middle
            self.wide, self.high = self.off + COLLAR + 9.0, 92.0
            self.bore = 88.0
        else:
            self.d = np.array([1.0, 0.0])
            p1 = self.port + out * 27.0  # clear of the cover's edge
            self.low, self.high_y, self.high = 57.0, 127.0, 38.0  # beside the rail and its screws
            self.y = 84.0
            self.end = np.array([122.5, self.y])
            self.points = [self.port, p1, np.array([p1[0] + (self.y - p1[1]) / math.tan(math.radians(66)), self.y])]
            self.bore = 58.0
        zs = [z for m in banks for z in S.bores(m)]
        self.z = min(zs) - self.spread - COLLAR - 9.0, max(zs) + self.spread + COLLAR + 9.0
        self._joints()

    def frame(self) -> np.ndarray:
        """The box's frame in the engine: Y outward from its floor, Z along the shaft, X across; its origin on the floor's upper face."""
        S = self.S
        if self.valley:
            a = math.radians(self.middle)
            m = np.eye(4)
            m[:3, 0], m[:3, 1] = (math.cos(a), -math.sin(a), 0), (math.sin(a), math.cos(a), 0)
            m[:3, 3] = m[:3, 1] * (self.floor + FLOOR + GASKET * self.d[0])
            return m
        b = self.banks[0]
        side = S.inlet[b]
        base = S.bank(b)
        m = np.eye(4)
        m[:3, 1] = side * base[:3, 0]  # outward from the head's face
        m[:3, 0] = np.cross(m[:3, 1], (0, 0, 1))
        m[:3, 3] = base[:3, 1] * (S.deck + (self.low + self.high_y) / 2) + m[:3, 1] * (self.end[0] + FLOOR + GASKET)
        return m

    def mouths(self) -> list:
        """(x, z, sign) of every cylinder in the box's frame: the middle between its two pipes."""
        S, inv, out = self.S, np.linalg.inv(self.frame()), []
        for m in self.banks:
            for z in S.bores(m):
                q = inv @ place(S, m, z, S.inlet[m], GASKET) @ np.array([*self.end, 0, 1])
                out.append((float(q[0]), float(q[2]), m))
        return out

    def section(self, grow=0.0, low=0.0) -> list:
        """The box's outline over its floor, in its frame."""
        if self.valley:
            w, h = self.wide + grow, self.high + grow
            return [(-w, low), (w, low), (w, 0.30 * h), ('curve', [(0.80 * w, 0.72 * h), (0.40 * w, 0.955 * h), (0, h), (-0.40 * w, 0.955 * h), (-0.80 * w, 0.72 * h), (-w, 0.30 * h)])]
        w, h = (self.high_y - self.low) / 2 - 4.0 + grow, self.high + grow
        return rounded([(-w, low), (w, low), (w, h), (-w, h)], [0, 0, 14.0, 14.0])

    def _joints(self):
        F = self.frame()
        z0, z1 = self.z
        w = self.wide if self.valley else (self.high_y - self.low) / 2 - 4.0
        self.half = w
        n = max(round((z1 - z0) / 75), 2)
        zs = [z0 + 6 + (z1 - z0 - 12) * k / n for k in range(n + 1)]
        self.lid_z = zs
        self.lid_local = [(s * (w + 8.5), z) for z in zs for s in (-1, 1)]
        self.lid = Joint('air box screw', 5, 4.0, [F @ frame((x, 0, z), (0, 1, 0), (1, 0, 0)) for x, z in self.lid_local], head='cap', engage=FLOOR + 3.0, lower='floor of the air box', upper='air box')
        spots = [(x + q, z) for x, z, _ in self.mouths() for q in (-16.5, 16.5)] if self.valley else [(x + q, z) for x, z, _ in self.mouths() for q in (-16.5, 16.5)]
        self.hold_local = spots
        self.hold = Joint('runner screw', 5, FLOOR, [F @ frame((x, -FLOOR, z), (0, 1, 0), (1, 0, 0)) for x, z in spots], head='cap', engage=8.0, lower='inlet runner', upper='floor of the air box')
        t = self.bore / 2
        cy = (self.high * 0.51 if self.valley else self.high / 2)
        self.throat_y = cy
        r = t + 9.0
        self.angles = angles = (45, 135, 225, 315) if self.valley else (20, 160, 200, 340)  # in a flat box beside its floor
        self.sensor = Boss(F @ at(-w * 0.35, cy * 0.9, z0 - 3.4 - 5.6) @ turn('X', 180), 'pressure and temperature of the air', 12.0, name='air_sensor')
        self.throttle = Joint('throttle screw', 6, 10.0, [F @ at(r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)), z1 + 8.0) for a in angles], head='cap', engage=9.0, lower='air box', upper='throttle body')


def face_frame() -> np.ndarray:
    """On the head's side face, in a cylinder's frame: Z out of the head, Y along the bore."""
    return frame((SIDE, 0, 0), (1, 0, 0), (0, 0, -1))


def runner(S, B: Box) -> Part:
    kind = 'valley' if B.valley else 'side'
    p = Part(f'inlet_runner_{kind}', 'peek', 'loads', f'two pipes of {2 * B.r:.1f} mm from one flange, their mouths rounded', title=f'inlet runner, {"of the valley" if B.valley else "of the outer bank"}')
    d3 = np.array([*B.d, 0.0])
    end = np.array([*B.end, 0.0])
    top = frame(end, d3, (0, 0, 1))  # its Z into the box, its X along the shaft
    face = face_frame()
    y = B.port[1]
    corners = [*[(q, v, 6.5 if v < 20 else 5.8) for v, q in IN_SCREWS], (-B.spread, y, B.r + 3.2), (B.spread, y, B.r + 3.2)]
    flange = p.prism(hull(corners), 0, FLANGE, face)
    solid, hollow = [], []
    bend = 30.0
    for s in (-1, 1):
        way = [np.array([*q, s * B.spread]) for q in B.points] + [end + (0, 0, s * B.spread)]
        solid.append(p.pipe(way, bend, B.r + WALL))
        before = way[0] - (way[1] - way[0]) / np.linalg.norm(way[1] - way[0]) * 6.0
        hollow.append(p.pipe([before, *way[1:-1], way[-1] + d3 * (INTO - 9.0)], bend, B.r))
        m = top @ at(s * B.spread, 0, 0)
        solid.append(p.revolve([(B.r - 1, -3.0), (COLLAR, -3.0), (COLLAR, FLOOR), (B.r + WALL, FLOOR + 2.0), (B.r + WALL, INTO - 8.0), (COLLAR - 0.3, INTO), (B.r - 1, INTO)], m))
        hollow.append(p.revolve([(0, INTO - 10.0), (B.r, INTO - 10.0), ('curve', [(B.r + 0.5, INTO - 6.0), (B.r + 1.8, INTO - 2.4), (COLLAR - 1.0, INTO + 0.4)]), (COLLAR - 1.0, INTO + 1), (0, INTO + 1)], m))
        hollow.append(p.tube(COLLAR + 1, COLLAR - 2.1, 1.2, 4.2, m))
    lug = p.prism(hull([(-B.spread, 0, COLLAR - 0.6), (B.spread, 0, COLLAR - 0.6), (0, 16.5, 6.2), (0, -16.5, 6.2)]), -12.0, -0.02, top)
    body = p.join(flange, *solid, lug)
    cuts = [*hollow, p.box((20.0, SIDE), (-20, 80), (-70, 70))]
    cuts += [p.cyl(3.3, -1, FLANGE + 1, face @ at(z, yy, 0)) for yy, z in IN_SCREWS]
    cuts += [p.cyl(stock.insert_hole(5), -8.5, 1.0, top @ at(0, q, 0)) for q in (-16.5, 16.5)] + [p.cyl(2.6, -13, -8, top @ at(0, q, 0)) for q in (-16.5, 16.5)]
    cuts.append(p.cyl(9.5, 0, 40, injector_place(S, B.heads[B.banks[0]], 0.0) if B.heads[B.banks[0]].side > 0 else turn('Y', 180) @ injector_place(S, B.heads[B.banks[0]], 0.0)))  # room for the injector
    p.cut(body, *cuts)
    return p


def runner_gasket(S, B: Box) -> Part:
    p = Part('inlet_gasket', 'gasket steel', 'loads', '0.3 mm of coated sheet', title='gasket of an inlet flange')
    y = B.port[1]
    corners = [*[(q, v, 6.5 if v < 20 else 5.8) for v, q in IN_SCREWS], (-B.spread, y, B.r + 3.2), (B.spread, y, B.r + 3.2)]
    body = p.prism(hull(corners), 0, 0.3)
    side = B.heads[B.banks[0]].side
    injector = np.linalg.inv(face_frame()) @ (np.eye(4) if side > 0 else turn('Y', 180)) @ injector_place(S, B.heads[B.banks[0]], 0.0)
    cuts = [p.cyl(9.5, 0, 40, injector)] + [p.cyl(B.r + 0.3, -1, 1, at(s * B.spread, y, 0)) for s in (-1, 1)] + [p.cyl(3.4, -1, 1, at(z, q, 0)) for q, z in IN_SCREWS]
    p.cut(body, *cuts)
    return p


def ring_place(B: Box, s) -> np.ndarray:
    """An O-ring of a runner in the cylinder's frame."""
    return frame((*B.end, 0), (*B.d, 0.0), (0, 0, 1)) @ at(s * B.spread, 0, 1.4)


def o_ring() -> Part:
    return once(stock.o_ring, 2 * (COLLAR - 2.1), 2.62, gap=2.18)


def floor(S, B: Box, key) -> Part:
    """The lower half of a box, in the box's frame: its upper face is y = 0."""
    p = Part(f'air_box_floor_{key}', 'carbon', 'loads', 'takes the ends of the runners', title='floor of an air box')
    z0, z1 = B.z
    w = B.half
    up = frame((0, 0, 0), (0, 1, 0), (1, 0, 0))  # its Y = -Z of the box
    body = p.box((-w - 3.4, w + 3.4), (-FLOOR, 0), (z0 - 3.4, z1 + 3.4))
    ears = [p.cyl(7.4, -FLOOR - 3.0, 0, up @ at(x, -z, 0)) for x, z in B.lid_local]
    body = p.join(body, p.box((-w - 13.0, w + 13.0), (-FLOOR, 0), (z0 - 3.4, z1 + 3.4)), *ears)
    cuts = []
    for x, z, _ in B.mouths():
        cuts += [p.cyl(COLLAR + 0.08, -FLOOR - 1, 1, up @ at(x, -z + s * B.spread, 0)) for s in (-1, 1)]
    cuts += [p.cyl(2.75, -FLOOR - 1, 1, up @ at(x, -z, 0)) for x, z in B.hold_local]
    cuts += [p.cyl(stock.insert_hole(5), -FLOOR - 4, 1, up @ at(x, -z, 0)) for x, z in B.lid_local]
    p.cut(body, *cuts)
    return p


def lid(S, B: Box, key) -> Part:
    p = Part(f'air_box_{key}', 'carbon', 'loads', f'holds {S.p_plenum / 1e5 - 1:.1f} bar over the air outside; its wall of 3.4 mm stands about 60 MPa', title='air box')
    z0, z1 = B.z
    w = B.half
    body = p.prism(B.section(3.4, 0.0), z0 - 3.4, z1 + 3.4)
    body = p.cut(body, p.prism(B.section(0.0, -1.0), z0, z1))
    rim = p.cut(p.box((-w - 13.0, w + 13.0), (0, 4.0), (z0 - 3.4, z1 + 3.4)), p.box((-w - 1.0, w + 1.0), (-1, 5), (z0 - 1.0, z1 + 1.0)))
    t = B.bore / 2
    cy = B.throat_y
    pad = p.prism(hull([(0, cy, t + 5.0), *[((t + 9.0) * math.cos(math.radians(a)), cy + (t + 9.0) * math.sin(math.radians(a)), 8.0) for a in B.angles]]), z1 + 0.5, z1 + 8.0)
    pad = p.cut(pad, p.box((-200, 200), (-60, 0.0), (z1, z1 + 9)))
    inv = np.linalg.inv(B.frame())
    body = p.join(body, rim, pad, B.sensor.shape(p, -6.0, inv))
    cuts = [p.cyl(t, z1 - 1, z1 + 9, at(0, cy, 0)), p.tube(t + 4.3, t + 1.55, z1 + 6.6, z1 + 9, at(0, cy, 0))]
    cuts += [p.cyl(2.75, -1, 5, frame((x, 0, z), (0, 1, 0), (1, 0, 0))) for x, z in B.lid_local]
    cuts += [p.cyl(5.4, 4.0, 30, frame((x, 0, z), (0, 1, 0), (1, 0, 0))) for x, z in B.lid_local]
    cuts += [*B.throttle.thread(p, inv), B.sensor.hole(p, inv)]
    p.cut(body, *cuts)
    return p


# ---------------------------------------------------------------- throttle: frame with Z along the air, away from the box, X along the spindle
def throttle(B: Box) -> dict:
    d = B.bore
    t = d / 2
    key = f'{d:.0f}'
    long = 46.0
    body = Part(f'throttle_body_{key}', 'wrought aluminium', 'loads', f'{d:g} mm bore: about 65 m/s at full power', title=f'throttle body {d:g} mm')
    mid = long / 2
    shell = body.prism(hull([(0, 0, t + 5.0), *[((t + 9.0) * math.cos(math.radians(a)), (t + 9.0) * math.sin(math.radians(a)), 8.0) for a in B.angles]]), 0, 10.0)
    barrel = body.cyl(t + 4.0, 0, long)
    bosses = body.cyl(14.0, -t - 13.0, t + 13.0, frame((0, 0, mid), (1, 0, 0), (0, 1, 0)))
    bead = body.revolve([(t, long - 7), (t + 4.0, long - 7), (t + 6.0, long - 4.5), (t + 4.0, long - 2), (t, long - 2)])
    motor = body.join(body.cyl(24.0, 0, 30.0, frame((-t - 34.0, 0, mid + 1.0), (0, 1, 0), (1, 0, 0))), body.box((-t - 58.0, -t - 8.0), (-14.0, 0.5), (mid - 14.0, mid + 15.0)))
    whole = body.join(shell, barrel, bosses, bead, motor)
    axis = frame((0, 0, mid), (1, 0, 0), (0, 1, 0))
    cuts = [body.cyl(t, -1, long + 1), body.cyl(5.1, -t - 14, t + 9.0, axis), body.cyl(11.0, t + 5.0, t + 14.0, axis), body.cyl(11.0, -t - 14.0, -t - 5.0, axis)]
    cuts += [body.cyl(3.3, -1, 12, at((t + 9.0) * math.cos(math.radians(a)), (t + 9.0) * math.sin(math.radians(a)), 0)) for a in B.angles]
    cuts += [body.cyl(5.4, 10.0, 45, at((t + 9.0) * math.cos(math.radians(a)), (t + 9.0) * math.sin(math.radians(a)), 0)) for a in B.angles]
    cuts.append(body.cyl(20.0, 2.5, 31.0, frame((-t - 34.0, 0, mid + 1.0), (0, 1, 0), (1, 0, 0))))
    body.cut(whole, *cuts)
    spindle = Part(f'throttle_spindle_{key}', 'stainless steel', 'loads', 'carries the plate in two ball bearings', title='throttle spindle')
    rod = spindle.cyl(5.0, -t - 11.5, t + 11.5, axis)
    slot = spindle.box((-t - 0.2, t + 0.2), (-t, t), (mid - 1.03, mid + 1.03))
    spindle.cut(rod, slot, *[spindle.cyl(1.25, -8, 8, frame((x, 0, mid), (0, 0, 1))) for x in (-t / 2, t / 2)])
    plate = Part(f'throttle_plate_{key}', 'stainless steel', 'loads', '2 mm, held in the slot of the spindle by two screws; drawn open', title='throttle plate')
    disc = plate.cyl(t - 0.12, mid - 1.0, mid + 1.0)
    plate.cut(disc, *[plate.cyl(1.35, 0, long, at(x, 0, 0)) for x in (-t / 2, t / 2)])
    drive = Part(f'throttle_motor_{key}', 'motor', 'stand-in', 'electric motor of the throttle, its windings not drawn', title='throttle motor')
    drive.cyl(19.8, 2.5, 30.0, frame((-t - 34.0, 0, mid + 1.0), (0, 1, 0), (1, 0, 0)))
    return {'body': body, 'spindle': spindle, 'plate': plate, 'motor': drive, 'mid': mid, 'bearings': [axis @ at(0, 0, s * (t + 8.0)) for s in (-1, 1)], 'screws': [frame((x, 0, mid), (0, 0, 1)) for x in (-t / 2, t / 2)]}


def plate_screw() -> Part:
    p = Part('throttle_plate_screw', 'stainless steel', 'standard', 'M2.5 x 7, its thread drawn as a plain cylinder', title='screw of a throttle plate')
    p.join(p.cyl(1.24, -3.4, 5.0), p.cyl(2.3, 5.0, 6.4))
    return p
