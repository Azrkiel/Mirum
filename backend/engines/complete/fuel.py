"""The fuel at high pressure: injectors, a rail for every bank, the pump with its cam behind the timing gears, and the lines."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .drive import FUEL_LEAN, HOLD, PLATE
from .fasten import Joint
from .head import RAIL, injector_place
from .mir import Part, at, frame, hull, turn

RAIL_R, RAIL_HOLE = 9.5, 4.5
CUP = 6.1  # radius of the bore that takes an injector's end
STROKE, PLUNGER = 6.1, 4.75
LOBES = 3
BASE, ROLLER = 11.0, 7.0
PLUG_TURN = 50.0  # degrees by which an injector is turned, so that its plug looks away from the pipes of the air
UNIT = 27.0  # mm between the two plungers


def injector(S) -> Part:
    p = Part('injector', 'stainless steel', 'stand-in', f'bought: {S.fuel_bar:.0f} bar, {S.fuel / S.n * 1e3:.1f} g/s on average; outside only, solid', title='fuel injector')
    body = p.revolve([(0, 0.3), (2.2, 0), (3.0, 0.8), (3.0, 13.6), (5.0, 14.4), (5.0, 27.0), (8.6, 28.5), (8.6, 56.0), (6.0, 60.0), (6.0, 68.0), (4.2, 68.0), (4.2, 71.0), (6.0, 71.0), (6.0, 76.0), (0, 76.0)])
    p.join(body, p.box((5.0, 15.5), (-5.0, 5.0), (40.0, 50.0)))
    p.meta['plug'] = at(15.5, 0, 45.0)
    return p


def tip_seal() -> Part:
    p = Part('injector_tip_seal', 'peek', 'standard', 'PTFE ring on the tip', title='tip seal of an injector')
    p.tube(3.045, 3.0, 5.0, 6.8)
    return p


def rail(S, H) -> Part:
    """In the frame of its bank with y = 0 on the deck."""
    side = 'r' if H.side > 0 else 'l'
    p = Part(f'fuel_rail_{side}', 'stainless steel', 'loads', f'{S.fuel_bar:.0f} bar in a hole of {2 * RAIL_HOLE:g} mm: {S.fuel_bar / 10 * (RAIL_R**2 + RAIL_HOLE**2) / (RAIL_R**2 - RAIL_HOLE**2):.0f} MPa in its wall', title='fuel rail')
    first = H.z[0]
    f = at(0, 0, -first) @ injector_place(S, H, first)
    long = S.pitch * (S.rows - 1)
    o = f[:3, 3] + f[:3, 2] * RAIL
    lo, hi = -34.0, long + 34.0
    tube = p.cyl(RAIL_R, lo, hi, at(o[0], o[1], 0))
    cups = p.row(p.cyl(9.0, RAIL - 18.0, RAIL, f), S.rows, S.pitch)
    n = S.rows - 1
    lug = f.copy()
    lug[2, 3] += S.pitch / 2
    lugs = p.row(p.cyl(7.6, RAIL - 10.0, RAIL + 10.0, lug), n, S.pitch) if n else None
    ends = [p.prism([(9.0 * math.cos(math.radians(60 * k)) + o[0], 9.0 * math.sin(math.radians(60 * k)) + o[1]) for k in range(6)], a, b) for a, b in ((lo - 4.0, lo + 1), (hi - 1, hi + 4.0))]
    body = p.join(tube, cups, *([lugs] if n else []), *ends)
    cuts = [p.cyl(RAIL_HOLE, lo + 12.0, hi - 12.0, at(o[0], o[1], 0)), p.row(p.cyl(CUP, RAIL - 19.0, RAIL - 7.0, f), S.rows, S.pitch), p.row(p.cyl(1.2, RAIL - 8.0, RAIL, f), S.rows, S.pitch)]
    if n:  # the screws pass beside the hole for the fuel: it is bridged by two drilled ways
        cuts.append(p.row(p.cyl(3.3, RAIL - 11, RAIL + 11, lug), n, S.pitch))
    for f in (at(o[0], o[1], lo - 4.6), at(o[0], o[1], hi + 4.6) @ turn('X', 180)):
        tool, ridge = stock._inner(p, 12, 1.5, 0, 13.0)
        cuts.append(p.move(tool, f))
    p.cut(body, *cuts)
    p.meta.update(ridge=ridge - 0.6, axis=(o[0], o[1]), lo=lo - 4.0, hi=hi + 4.0)
    return p


def rail_post(S, H) -> Part:
    p = Part('fuel_rail_post', 'steel', 'loads', 'holds the rail off the head; the screw goes through it', title='post of the fuel rail')
    p.tube(6.0, 3.3, 0.0, RAIL - 10.0 - (H.rail_at + 2.5))
    return p


def union(name='m12') -> Part:
    """An end piece screwed into a rail: a line of 8 mm is brazed in."""
    p = Part(f'line_union_{name}', 'stainless steel', 'standard', 'union M12 x 1.5 with a cone, its line brazed in', title='union M12')
    pt = 1.5
    core = stock._core(12, pt)
    body = p.join(p.cyl(core, -10.0, 0.2), p.cyl(8.5, 0, 3.0), p.prism([(8.0 * math.cos(math.radians(60 * k)), 8.0 * math.sin(math.radians(60 * k))) for k in range(6)], 2.5, 10.0))
    tooth, _, ridge = stock._outer(p, 12, pt, -9.6, 9.0)
    p.cut(p.join(body, tooth), p.cyl(2.0, -11, 11), p.cyl(4.0, 4.0, 11))
    p.meta['ridge'] = ridge
    return p


def plug_m12() -> Part:
    p = Part('rail_plug_m12', 'stainless steel', 'standard', 'closes the end of a rail', title='plug M12 x 1.5')
    pt = 1.5
    core = stock._core(12, pt)
    body = p.join(p.cyl(core, -10.0, 0.2), p.cyl(8.5, 0, 3.0), p.prism([(8.0 * math.cos(math.radians(60 * k)), 8.0 * math.sin(math.radians(60 * k))) for k in range(6)], 2.5, 8.0))
    tooth, _, ridge = stock._outer(p, 12, pt, -9.6, 9.0)
    p.join(body, tooth)
    p.meta['ridge'] = ridge
    return p


def pressure_sensor() -> Part:
    p = Part('pressure_sensor_m12', 'stainless steel', 'stand-in', 'bought; outside only', title='pressure sensor')
    pt = 1.5
    core = stock._core(12, pt)
    body = p.join(p.cyl(core, -10.0, 0.2), p.cyl(8.5, 0, 3.0), p.prism([(8.0 * math.cos(math.radians(60 * k)), 8.0 * math.sin(math.radians(60 * k))) for k in range(6)], 2.5, 9.0), p.cyl(8.0, 9.0, 26.0), p.cyl(6.0, 26.0, 36.0))
    tooth, _, ridge = stock._outer(p, 12, pt, -9.6, 9.0)
    p.join(body, tooth)
    p.meta.update(ridge=ridge, plug=at(0, 0, 36.0))
    return p


def spacer_tube(name, material, outer, inner, long, title) -> Part:
    p = Part(name, material, 'loads', '', title=title)
    p.tube(outer, inner, 0, long)
    return p


# ---------------------------------------------------------------- the pump: Z from the plate to the rear of the engine, X towards the plungers
class Pump:
    def __init__(self, S, T):
        self.S, self.T = S, T
        self.c = T.pumps['fuel'][0]
        self.lean = FUEL_LEAN  # outward and down
        self.frame = at(self.c[0], self.c[1], T.P.front) @ turn('Z', self.lean)
        self.z = [18.0, 18.0 + UNIT]
        self.long = 18.0 + UNIT + 22.0
        self.deck = 60.0  # where the head stands on the housing, from the shaft
        self.head = Joint('fuel pump head screw', 6, 24.0, [self.frame @ frame((self.deck, y, z), (1, 0, 0), (0, 0, 1)) for y in (-19.0, 19.0) for z in (self.z[0] - 9.0, sum(self.z) / 2, self.z[1] + 9.0)], head='cap', lower='housing of the fuel pump', upper='head of the fuel pump')
        speed = abs(T.speed['pump'])
        self.facts = {'pump_rpm': S.rpm * speed, 'needs_cc_rev': S.fuel / 0.745 / (S.rpm * speed / 60) * 1e3 / 0.88, 'gives_cc_rev': math.pi / 4 * (2 * PLUNGER) ** 2 * STROKE * LOBES * 2 / 1e3}

    def rise(self, turned, k=0) -> float:
        """How far a plunger stands up, ``turned`` degrees of the pump's shaft."""
        return STROKE / 2 * (1 - math.cos(math.radians(LOBES * (turned + 60.0 * k))))


def cam(U: Pump) -> Part:
    p = Part('fuel_pump_cam', 'gear steel', 'loads', f'{LOBES} lobes for each of two plungers of {2 * PLUNGER:g} mm and {STROKE:g} mm stroke: {U.facts["gives_cc_rev"]:.2f} cm3 a turn, the engine needs {U.facts["needs_cc_rev"]:.2f}', title='cam of the fuel pump')
    n = 180
    pts = []
    for i in range(n):
        a = math.tau * i / n
        s = BASE + ROLLER + STROKE / 2 * (1 - math.cos(LOBES * a))
        d = STROKE / 2 * LOBES * math.sin(LOBES * a)
        x, y = s * math.cos(a), s * math.sin(a)
        dx, dy = d * math.cos(a) - s * math.sin(a), d * math.sin(a) + s * math.cos(a)
        k = ROLLER / math.hypot(dx, dy)
        pts.append((x - dy * k, y + dx * k))
    front = -PLATE - HOLD + 0.2  # through the plate and the gear
    body = p.join(p.cyl(7.5, -PLATE - 4.8, U.long - 2.0), p.cyl(9.4, 8.0, U.long - 11.0), p.cut(p.cyl(6.98, front, -PLATE - 4.0), p.box((5.48, 9), (-9, 9), (front - 1, -PLATE - 4.0))))
    # the outline looks to +X with its low side at 0 degrees: the second plunger comes half a lobe later
    for k, z in enumerate(U.z):
        body = p.join(body, p.extrude(p.outline([('loop', pts)] if k == 0 else [('loop', [(x * math.cos(math.pi / LOBES) - y * math.sin(math.pi / LOBES), x * math.sin(math.pi / LOBES) + y * math.cos(math.pi / LOBES)) for x, y in pts])], 'XY', z - 7.5), 15.0))
    tool, ridge = stock._inner(p, 6, 1.0, front, 14.0)
    p.cut(body, tool)
    p.meta['ridge'] = ridge - front
    p.meta['front'] = front
    return p


def housing(U: Pump) -> Part:
    p = Part('fuel_pump_housing', 'wrought aluminium', 'loads', 'carries the cam in two ball bearings and guides the tappets', title='housing of the fuel pump')
    L = U.long
    base = p.cyl(22.5, 0, L)
    way = frame((0, 0, 0), (1, 0, 0), (0, 0, 1))  # X = the shaft, Z = the plungers, Y = -Y
    tower = p.prism(hull([(U.z[0] - 9.0, s * 19.0, 6.6) for s in (-1, 1)] + [(U.z[1] + 9.0, s * 19.0, 6.6) for s in (-1, 1)]), 0, U.deck, way)
    ears = p.prism(hull([(x, y, 6.5) for x, y in _bolts(U)] + [(0, 0, 20.0)]), 0, 9.0)
    body = p.join(base, tower, ears)
    cuts = [p.cyl(18.2, 8.0, L - 9.0), p.cyl(12.02, 1.9, 8.5), p.cyl(9.5, -1, 8.5), p.cyl(17.6, L - 9.5, L + 1)]  # the cam goes in from behind, past its noses
    for z in U.z:
        cuts += [p.cyl(10.02, 0, U.deck + 1, way @ at(z, 0, 0))]
    for j, m in ((U.head, None), (U.T.pump_screws['fuel'], None)):
        cuts += j.thread(p, np.linalg.inv(U.frame))
    p.cut(body, *cuts)
    return p


def _bolts(U) -> list:
    m = np.linalg.inv(U.frame)
    return [tuple((m @ f)[:2, 3]) for f in U.T.pump_screws['fuel'].places]


def tappet(U) -> Part:
    """X up from the shaft: drawn at the lowest point of its way, its roller's middle at x = 18."""
    p = Part('fuel_pump_tappet', 'gear steel', 'loads', 'keeps the push of the cam off the plunger', title='tappet of the fuel pump')
    f = frame((0, 0, 0), (1, 0, 0), (0, 0, 1))
    s = BASE + ROLLER
    body = p.cyl(10.0, s - 5.0, s + 15.0, f)
    p.cut(body, p.box((s - 8, s + 8.0), (-7.6, 7.6), (-5.2, 5.2)), p.cyl(2.5, -11, 11, at(s, 0, 0)), p.cyl(8.2, s + 11.0, s + 16.0, f))
    return p


def roller(U) -> list:
    r = Part('fuel_pump_roller', 'bearing steel', 'loads', '', title='roller of the fuel pump')
    r.tube(ROLLER, 2.52, -5.0, 5.0)
    q = Part('fuel_pump_roller_pin', 'bearing steel', 'loads', '', title='pin of the roller')
    q.cyl(2.49, -9.0, 9.0)
    return [(r, at(BASE + ROLLER, 0, 0)), (q, at(BASE + ROLLER, 0, 0))]


def plunger(U, up=0.0, key='') -> list:
    s = BASE + ROLLER + 11.0
    f = frame((0, 0, 0), (1, 0, 0), (0, 0, 1))
    p = Part('fuel_pump_plunger', 'bearing steel', 'loads', f'{2 * PLUNGER:g} mm; {S_force(U):.0f} N at full pressure', title='plunger of the fuel pump')
    p.revolve([(0, s + 0.02), (3.4, s + 0.02), (3.4, s + 1.2), (2.6, s + 1.2), (2.6, s + 3.2), (PLUNGER - 0.004, s + 4.4), (PLUNGER - 0.004, 61.0), (0, 61.0)], f)
    q = Part('fuel_pump_spring_plate', 'steel', 'loads', 'slotted, hooks into the neck of the plunger', title='spring plate')
    disc = q.revolve([(2.65, s + 1.3), (8.0, s + 1.3), (8.0, s + 2.9), (2.65, s + 2.9)], f)
    q.cut(disc, q.box((s, s + 4), (0, 10), (-2.65, 2.65)))
    w = Part('fuel_pump_spring' + key, 'spring steel', 'loads', f'keeps the roller on the cam; drawn as it stands with the plunger {up:.1f} mm up', title='spring of the fuel pump')
    d, r, long = 1.7, 6.9, 14.0 - up
    rounds = 3.4
    coil = w.coil([('circle', r, 0, d / 2)], (long - d) / rounds, rounds)
    coil = w.move(coil, f @ at(0, 0, s + 2.95 + d / 2))
    return [(p, at()), (q, at()), (w, at())]


def S_force(U):
    return math.pi * PLUNGER**2 * U.S.fuel_bar / 10


def barrel(U) -> Part:
    s = BASE + ROLLER + 11.0 + 2.95 + 14.0 + 0.05
    f = frame((0, 0, 0), (1, 0, 0), (0, 0, 1))
    p = Part('fuel_pump_barrel', 'bearing steel', 'loads', 'the plunger runs in it with 4 thousandths of play', title='barrel of the fuel pump')
    p.revolve([(PLUNGER, s), (9.8, s), (9.8, U.deck - 0.05), (11.5, U.deck - 0.05), (11.5, U.deck + 3.4), (PLUNGER, U.deck + 3.4)], f)
    return p


def pump_head(U) -> Part:
    p = Part('fuel_pump_head', 'stainless steel', 'loads', f'closes both barrels; its ways carry {U.S.fuel_bar:.0f} bar', title='head of the fuel pump')
    way = frame((0, 0, 0), (1, 0, 0), (0, 0, 1))
    body = p.prism(hull([(U.z[0] - 9.0, s * 19.0, 6.6) for s in (-1, 1)] + [(U.z[1] + 9.0, s * 19.0, 6.6) for s in (-1, 1)]), U.deck, U.deck + 24.0, way)
    cuts = [p.cyl(11.55, U.deck - 1, U.deck + 3.5, way @ at(z, 0, 0)) for z in U.z]
    cuts += [p.cyl(4.8, U.deck + 3, U.deck + 8.0, way @ at(z, 0, 0)) for z in U.z]
    cuts += [p.cyl(2.0, U.deck + 6, U.deck + 15.0, way @ at(z, 0, 0)) for z in U.z]  # up to the way that joins both
    x = U.deck + 13.0
    cuts.append(p.cyl(2.0, 0.0, U.z[1] + 17.0, at(x, 0, 0)))
    cuts += [p.cyl(4.6, U.deck + 15.0, U.deck + 25.0, way @ at(z, 0, 0)) for z in U.z]  # inlet valves from above
    for f in U.head.places:
        cuts.append(p.cyl(3.3, -1, 25, np.linalg.inv(U.frame) @ f))
    tool, ridge = stock._inner(p, 12, 1.5, 0, 11.0)
    out = at(x, 0, U.z[1] + 15.6) @ turn('X', 180)
    tool2, _ = stock._inner(p, 12, 1.5, 0, 11.0)
    front = U.z[0] - 15.6
    cuts += [p.move(tool, out @ at(0, 0, -0.6)), p.move(tool2, at(x, 0, front - 0.6))]
    p.cut(body, *cuts)
    p.meta.update(ridge=ridge - 0.6, out=at(x, 0, U.z[1] + 15.6), out2=at(x, 0, front) @ turn('X', 180))
    return p


def inlet_valve(U) -> Part:
    p = Part('fuel_inlet_valve', 'stainless steel', 'stand-in', 'bought: electric valve that lets in as much fuel as is needed; outside only', title='inlet valve of the fuel pump')
    f = frame((0, 0, 0), (1, 0, 0), (0, 0, 1))
    p.join(p.revolve([(0, U.deck + 15.2), (4.55, U.deck + 15.2), (4.55, U.deck + 24.05), (11.0, U.deck + 24.05), (11.0, U.deck + 36.0), (0, U.deck + 36.0)], f))
    return p


def pump_end(U) -> Part:
    p = Part('fuel_pump_cap', 'wrought aluminium', 'loads', 'pressed in; the rear bearing sits in it', title='cap of the fuel pump')
    p.cut(p.cyl(17.58, U.long - 8.4, U.long), p.cyl(12.02, U.long - 9.0, U.long - 2.9), p.cyl(9.0, U.long - 3.0, U.long - 1.5))
    return p


def pump_parts(U, turned=0.0) -> list:
    """(part, frame in the engine) of the whole pump with the engine's shaft ``turned`` degrees."""
    F = U.frame
    out, late = [(housing(U), F)], []
    spin = F @ turn('Z', -U.lean)
    c = cam(U)
    now = turn_of(U) - turned * abs(U.T.speed['pump'])
    ball = stock.bearing('61802')
    for z in (4.5, U.long - 5.5):
        if z > 10:
            out.append((c, spin @ turn('Z', now)))
        f = F @ at(0, 0, z)
        out += [(ball['inner'], f), (ball['outer'], f), (ball['cage'], f), *[(ball['ball'], f @ turn('Z', 360 * i / ball['n']) @ at(ball['middle'], 0, 0)) for i in range(ball['n'])]]
    out.append((pump_end(U), F))
    a = now - U.lean
    for k, z in enumerate(U.z):
        up = U.rise(-a, k)
        m = F @ at(0, 0, z)
        out += [(p, m @ at(up, 0, 0) @ q) for p, q in roller(U)]
        out.append((tappet(U), m @ at(up, 0, 0)))
        got = plunger(U, U.rise(U.lean - turn_of(U), k), f'_{k + 1}')  # a spring is drawn as with the shaft at 0
        out += [(p, m @ at(up, 0, 0)) for p, _ in got[:2]] + [(got[2][0], m @ at(up, 0, 0))]
        out.append((barrel(U), m))
        late.append((inlet_valve(U), m))
    return [*out, (pump_head(U), F), *late]


def turn_of(U) -> float:
    """Degrees that the pump's shaft stands turned about the engine's Z with the engine's shaft at 0: that of its gear."""
    return U.T.pumps['fuel'][1]


def line(name, points, radius=4.0, hole=2.0, bend=14.0, material='stainless steel', title='fuel line', why='') -> Part:
    p = Part(name, material, 'loads', why or f'tube {2 * radius:g} x {radius - hole:g} mm', title=title)
    p.pipe(points, bend, radius, hole)
    return p

