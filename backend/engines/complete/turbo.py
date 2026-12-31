"""A turbocharger inside and out: its wheels sized from the air and the gas of the engine, ball bearings with ceramic balls, housings with growing scrolls.

Own frame: Z along the shaft from the compressor to the turbine, origin in the middle between the bearings, Y towards the scroll's outlet pipe."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .exhaust import SHEET, clamp, lip
from .fasten import Joint, Port
from .mir import Part, at, frame, turn

CP, CP_GAS = 1005.0, 1185.0


class Turbo:
    """Sizes of one of ``n`` equal turbochargers."""

    def __init__(self, S, n=2):
        self.S, self.n = S, n
        air = S.air / n
        gas = (S.air + S.fuel) / n
        ratio = S.p_plenum * 1.04 / 0.98e5
        work = CP * 298 * (ratio ** (0.4 / 1.4) - 1) / 0.77  # J/kg
        self.tip = math.sqrt(work / 0.70)  # m/s: blades that lean back 35 degrees turn 0.70 of the tip's speed squared into work
        k = math.sqrt(air / 1.007)  # wheels grow with the root of the flow
        self.k = k
        self.r2 = round(56.0 * k, 1)  # outside radius of the compressor wheel
        self.r1 = round(43.0 * k, 1)  # its eye: 180 m/s of air at full power
        self.rpm = self.tip / (self.r2 / 1e3) * 30 / math.pi
        eye = air / (1.05 * math.pi * (self.r1**2 - (14 * k) ** 2) * 1e-6)
        self.eye_mach = math.hypot(eye, self.tip * self.r1 / self.r2) / 335
        spout = math.sqrt(2 * CP_GAS * S.T_exhaust * (1 - (1.20 / S.p_exhaust) ** (0.32 / 1.32)))
        self.t2 = self.r2  # of the turbine wheel: about the same size gives it the best speed
        self.u_c0 = self.tip / spout
        self.t1 = round(46.0 * k, 1)
        self.facts = {'air_kg_s': air, 'gas_kg_s': gas, 'pressure_ratio': ratio, 'compressor_work_J_kg': work, 'tip_speed_m_s': self.tip, 'rpm': self.rpm, 'eye_mach_relative': self.eye_mach, 'turbine_speed_ratio': self.u_c0,
                      'wheel_mm': 2 * self.r2, 'power_kW': work * air / 1e3}
        self.ports = {'feed': Port(frame((0, 46.0, -6.0), (0, 1, 0), (1, 0, 0)), 3.0, 'oil line of a turbocharger'), 'drain': Port(frame((0, -48.0, -6.0), (0, -1, 0), (1, 0, 0)), 8.5, 'drain pipe of a turbocharger', arms=(-19.5, 19.5))}
        self.screws = Joint('compressor housing screw', 6, 7.0, [at(0, 0, -47.0 * 1.0) @ turn('Z', 22.5 + 45 * i) @ at(self.plate - 7.5, 0, 0) for i in range(8)], lower='compressor housing', upper='back plate of the compressor', engage=9.0)

    @property
    def plate(self):
        return self.r2 + 48.0

    # ---------------------------------------------------------------- scrolls
    def scroll(self, p, r_in, h0, h1, z, w, grow, mode='ruled'):
        """The solid of a scroll: rings that grow from ``h0`` to ``h1`` (half heights) round Z; its largest section stands on +X and looks to +Y."""
        ts = (-78, -48, -16, 16, 48, 78)
        n = 24

        def spiral(f, inner):
            pts = []
            for i in range(n + 1):
                q = i / n
                a = math.radians(360 * q)
                h = h0 + (h1 - h0) * q
                r = r_in + h - (h + grow) * f if inner else r_in + h + (h + grow) * f
                pts.append((r * math.cos(a), -r * math.sin(a)))  # round the other way, so that the outlet points to +Y
            pts = pts[::-1]
            return [pts[0], ('curve', pts[1:])]
        z_of = [z + (w + grow) * math.sin(math.radians(t)) for t in ts]
        fs = [math.cos(math.radians(t)) for t in ts]
        outer = p.loft([(q, spiral(f, False)) for q, f in zip(z_of, fs)], mode)
        inner = p.loft([(q, spiral(f, True)) for q, f in zip([z_of[0] - 0.01, *z_of[1:-1], z_of[-1] + 0.01], fs)], mode)
        return p.cut(outer, inner)


def _blade(p, theta, sweep, r0, r1, thick, zs):
    """A blade as a loft of thin strips in planes across the axis: ``theta(z)`` and ``sweep(r)`` in rad."""
    rs = np.linspace(r0, r1, 6)
    sections = []
    for z in zs:
        up, down = [], []
        for r in rs:
            t = (thick[0] + (thick[1] - thick[0]) * (r - r0) / (r1 - r0)) / 2
            a = theta(z) + sweep(r)
            up.append((r * math.cos(a + t / r), r * math.sin(a + t / r)))
            down.append((r * math.cos(a - t / r), r * math.sin(a - t / r)))
        sections.append((z, [down[0], ('curve', down[1:]), up[-1], ('curve', up[-2::-1])]))
    return p.loft(sections, 'smooth')


def compressor_wheel(T: Turbo) -> Part:
    p = Part('compressor_wheel', 'titanium', 'loads', f'{2 * T.r2:.0f} mm, {T.rpm:.0f} rpm, {T.tip:.0f} m/s at its rim; six blades and six short ones between them', title='compressor wheel')
    k, r2, r1 = T.k, T.r2, T.r1
    a, b = -46.8, -84.0
    hub = p.revolve([(4.0, a + 2.5), (4.0, b), (13.0 * k, b), ('curve', [(14.5 * k, b + 13), (20.0 * k, b + 25.5), (33.0 * k, b + 33.5), (r2, a)]), (r2, a + 2.2), (24.0, a + 2.4), (12.0, a + 4.8 - 2.3)])
    twist = 1.732 / r1 * 34.0

    def theta(z):
        s = min(max((z - b - 1.0) / 34.0, 0), 1)
        return -twist * (s - s * s / 2)

    def sweep(r):
        return -0.42 * (max(r - 26.0 * k, 0) / (r2 - 26.0 * k)) ** 2
    shroud = [(0, b - 0.0), (r1 - 0.3, b), ('curve', [(r1 + 0.5, b + 8), (r1 + 3.0 * k, b + 18.0), (r1 + 7.5 * k, b + 26.0), (r2, a - 7.0)]), (r2, a + 0.5), (0, a + 0.5)]
    zs = np.linspace(b + 1.0, a + 0.4, 7)
    long = p.keep(_blade(p, theta, sweep, 10.0, r2 + 1.0, (2.6, 1.0), zs), p.revolve(shroud))
    short = p.keep(_blade(p, theta, sweep, 10.0, r2 + 1.0, (2.6, 1.0), zs[2:]), p.revolve(shroud))
    p.join(hub, p.round(long, 6), p.round(p.move(short, turn('Z', 30.0)), 6))
    p.meta['back'] = a + 2.5
    return p


def turbine(T: Turbo) -> Part:
    p = Part('turbine_shaft', 'inconel 713', 'loads', f'wheel of {2 * T.t2:.0f} mm with ten blades, welded to its steel shaft; drawn and weighed as one piece', title='turbine wheel with shaft')
    k, r2, r1 = T.k, T.t2, T.t1
    a, b = 47.0, 86.0
    hub = p.revolve([(0, a - 5.0), (14.3, a - 5.0), (14.3, a - 4.4), (11.2, a - 4.4), (11.2, a - 2.8), (14.3, a - 2.8), (14.3, a - 2.0), (26.0, a - 2.0), (r2 - 5.0, a), (r2 - 5.0, a + 1.5), ('curve', [(33.0 * k, a + 6.0), (21.0 * k, a + 15.0), (15.5 * k, a + 27.0), (14.0 * k, b + 2.0)]), (10.0, b + 6.0), (0, b + 6.0)])
    twist = 1.6 / r1 * 33.0

    def theta(z):
        s = min(max((z - a - 5.0) / 34.0, 0), 1)
        return twist * s * s / 2 * 2.0 * 0.5

    shroud = [(0, a + 0.2), (r2, a + 0.2), (r2, a + 11.0), ('curve', [(r2 - 3.0 * k, a + 16.0), (r1 + 1.8 * k, a + 22.0), (r1 + 0.2, a + 29.0), (r1 - 0.4, b)]), (0, b)]
    blade = p.keep(_blade(p, theta, lambda r: 0.0, 10.0, r2 + 1.0, (3.6, 1.6), np.linspace(a, b + 0.5, 7)), p.revolve(shroud))
    shaft = p.revolve([(0, a - 4.5), (11.0, a - 4.5), (11.0, 34.0), (10.0, 34.0), (10.0, 28.5), (7.5, 28.5), (7.5, -28.0), (4.0, -28.0 - 3.5), (4.0, -83.8), (3.17, -83.8), (3.17, -96.5), (2.8, -97.0), (0, -97.0)])
    tooth, _, ridge = stock._outer(p, 8, 1.25, -96.6, 12.4)
    p.meta['ridge'] = ridge
    p.join(hub, p.round(blade, 10), shaft, tooth)
    return p


def rotor_parts(T: Turbo) -> dict:
    out = {}
    s = Part('turbo_oil_slinger', 'steel', 'loads', 'throws the oil off before the seal of the compressor and carries its ring', title='slinger on the compressor side')
    body = s.tube(10.0, 4.02, -44.2, -28.05 - 3.6)
    fan = s.tube(11.5, 5.0, -35.5, -33.0)  # small enough to go in through the seat of its ring
    s.cut(s.join(body, fan), s.tube(11, 8.2, -41.4, -39.6))
    out['slinger'] = s, at()
    q = Part('turbo_inner_spacer', 'steel', 'loads', 'between the inner rings of the bearings', title='inner spacer')
    q.tube(10.2, 7.52, -17.0, 17.0)
    out['spacer'] = q, at()
    r = Part('turbo_seal_ring', 'steel', 'standard', 'a piston ring that stands still in the housing', title='seal ring of the turbo shaft')
    ring = r.tube(11.68, 8.5, -0.7, 0.7)
    r.cut(ring, r.box((0, 13), (-0.15, 0.15), (-2, 2)))
    out['ring'] = r, at(0, 0, -40.5)
    c = Part('turbo_carrier_ring', 'spring steel', 'standard', 'ring in a bore after DIN 472, drawn without its eyes', title='ring that keeps the bearing carrier')
    ring = c.tube(14.95, 12.4, 26.15, 27.45)
    c.cut(ring, c.box((0, 16), (-3.0, 3.0), (25, 29)))
    out['keeper'] = c, turn('Z', 90)
    w = Part('turbo_seal_ring_hot', 'inconel 718', 'standard', 'a piston ring that stands still in the housing', title='seal ring on the turbine side')
    ring = w.tube(14.68, 11.3, -0.7, 0.7)
    w.cut(ring, w.box((0, 16), (-0.15, 0.15), (-2, 2)))
    out['hot ring'] = w, at(0, 0, 43.4)
    return out


def U_ports(T, p) -> list:
    return [t for q in T.ports.values() for t in q.joint.thread(p)]


def bearing_housing(T: Turbo) -> Part:
    p = Part('turbo_bearing_housing', 'cast steel', 'loads', 'with oil from above and its drain below', title='bearing housing of the turbocharger')
    pl = T.plate
    body = p.revolve([(12.0, -39.0), (22.0, -39.0), (22.0, -46.8), (pl, -46.8), (pl, -40.0), (52.0, -40.0), (38.0, -32.0), (34.0, -20.0), (34.0, 20.0), (38.0, 30.0), (56.0, 36.0), (72.0, 37.7), (77.4, 40.7), (77.4, 43.0), (60.0, 43.0), (60.0, 42.0), (15.5, 42.0), (15.5, 40.0), (12.0, 40.0)])
    boss = [*[q.shape(p, -16.0, 0.0) for q in T.ports.values()]]
    body = p.join(body, *boss)
    cuts = [p.cyl(14.0, -26.0, 26.0), p.revolve([(0, -47.5), (22.1, -47.5), (22.1, -43.6), (11.7, -43.6), (11.7, -38.0), (15.5, -38.0), (15.5, -31.5), (12.0, -31.5), (12.0, -26.0), (0, -26.0)]), p.revolve([(0, 25), (14.05, 25), (14.05, 31.0), (17.0, 31.0), (17.0, 38.0), (14.7, 38.0), (14.7, 50.0), (0, 50.0)]),
            ]
    cuts.append(p.tube(15.0, 13.5, 26.05, 27.55))  # groove of the ring that keeps the carrier in: it goes in from the hot side
    cuts += [p.cyl(1.6, 10.0, 47.0, frame((0, 0, -6), (0, 1, 0)))]
    cuts += [p.cyl(8.5, 10.0, 49.0, frame((0, 0, -6), (0, -1, 0))), p.box((-7, 7), (-16.4, -12), (-36, 36))]
    cuts += U_ports(T, p)
    cuts += [p.cyl(3.3, 0, 8.0, q @ at(0, 0, -0.5)) for q in T.screws.places]
    cuts += [p.tube(T.r2 + 34.7, T.r2 + 32.05, -47.5, -45.4), p.cyl(T.r2 + 0.8, -47.5, -44.1)]
    p.cut(body, *cuts)
    return p


def carrier(T: Turbo) -> Part:
    p = Part('turbo_bearing_carrier', 'steel', 'loads', 'holds both bearings, floats on a film of oil in the housing', title='bearing carrier')
    body = p.tube(13.96, 12.2, -25.8, 25.8)
    p.cut(body, p.round(p.cyl(1.0, 8, 16, frame((0, 0, -6), (1, 0, 0))), 6), p.box((-6, 6), (-15, 0), (-10, 10)))
    return p


def heat_shield(T: Turbo) -> Part:
    p = Part('turbo_heat_shield', 'inconel 625', 'loads', '1 mm of sheet between the turbine and the bearings', title='heat shield')
    p.revolve([(15.3, 43.2), (24.0, 43.2), (56.0, 42.02), (59.6, 42.02), (59.6, 43.02), (56.0, 43.02), (24.0, 44.2), (15.3, 44.2)])
    return p


def compressor_housing(T: Turbo) -> Part:
    p = Part('compressor_housing', 'cast aluminium', 'loads', 'scroll whose section grows as the air is collected; diffuser without vanes', title='compressor housing')
    k, r2, r1 = T.k, T.r2, T.r1
    zc, w, rin = -78.0, 25.0, r2 + 5.0
    h0, h1 = 6.0, 26.0 * k
    wall = 3.6
    outer = T.scroll(p, rin, h0, h1, zc, w, wall)
    pl = T.plate
    disc = p.revolve([(r1 + 4.0, -58.0), (r2 + 24.0, -58.0), (pl - 14.0, -56.0), (pl, -56.0), (pl, -47.0), (r1 + 4.0, -47.0)])
    intake = p.revolve([(r1 - 3.0, -122.0), (r1 + 5.0, -122.0), (r1 + 7.0, -119.5), (r1 + 5.0, -117.0), (r1 + 5.0, -58.0), (r1 + 14.0, -50.0), (r1 - 3.0, -50.0)])
    web = p.revolve([(r1 + 3.0, -62.0 - 14.0), (rin + h0, -76.0), (rin + h0, -56.0), (r1 + 3.0, -56.0)])
    out = frame((rin + h1, 0, zc), (0, 1, -0.14), (1, 0, 0))  # leans to the front, clear of the flange
    r_out = 32.0 * k
    long = 96.0
    spout = p.revolve([(0, -2.0), (h1 + wall, -2.0), (h1 + wall, 6.0), (r_out + 3.4, long - 34.0), (r_out + 3.4, long - 9.0), (r_out + 5.4, long - 6.5), (r_out + 3.4, long - 4.0), (r_out + 3.4, long), (0, long)], out)
    pads = [p.cyl(8.0, -15.0, 0.0, f) for f in T.screws.places]
    body = p.join(outer, disc, intake, web, spout, *pads)
    air = T.scroll(p, rin, h0, h1, zc, w, 0.0)
    island = p.revolve([(r1 - 5, -61.0), (r2 + 27.0, -61.0), (r2 + 30.0, -58.0), (r2 + 30.0, -40.0), (r1 - 5, -40.0)])
    air = p.cut(air, island)
    b, a = -84.0, -46.8
    contour = p.revolve([(0, -123.0), (r1 + 2.0, -123.0), (r1 + 0.2, -112.0), (r1 + 0.2, b), ('curve', [(r1 + 0.8, b + 8 - 0.2), (r1 + 3.3 * k, b + 18.0 - 0.3), (r1 + 7.6 * k, b + 26.0 - 0.35), (r2, a - 7.35)]), (r2 + 31.0, a - 7.35), (r2 + 31.0, -45.0), (0, -45.0)])
    through = p.revolve([(0, -3.0), (h1 * 0.985, -3.0), (h1 * 0.985, 6.0), (r_out, long - 34.0), (r_out, long + 1), (0, long + 1)], out)
    p.cut(body, air, contour, through, *T.screws.thread(p))
    p.meta.update(out=out @ at(0, 0, long), out_r=r_out, intake=at(0, 0, -122.0), intake_r=r1)
    return p


SCROLL, END = 60.0, 138.0  # where the inside of the turbine's scroll begins, and where its housing ends


def _turbine_mouth(T: Turbo) -> np.ndarray:
    """Where the straight inlet of the scroll begins; it leans outward, so that a clamp finds room beside the scroll."""
    a = math.radians(25.0)
    return frame((T.t2 + 8.0 + 35.0 * T.k, 0, SCROLL + 34.0 * T.k), (math.sin(a), math.cos(a), 0), (0, 0, -1))


def inlet_place(T: Turbo) -> np.ndarray:
    """The end of the turbine's inlet, Z out of it."""
    return _turbine_mouth(T) @ at(0, 0, 92.0)


def turbine_housing(T: Turbo, inlet) -> Part:
    p = Part('turbine_housing', 'cast steel', 'loads', f'scroll for {T.facts["gas_kg_s"]:.2f} kg/s of gas; its inlet takes a pipe of {2 * inlet:g} mm', title='turbine housing')
    k, r2, r1 = T.k, T.t2, T.t1
    a, b = 47.0, 86.0
    w = 34.0 * k
    zc, rin = SCROLL + w, r2 + 8.0  # beside the clamp of the housing
    h0, h1 = 7.0, 35.0 * k
    wall = 4.0
    outer = T.scroll(p, rin, h0, h1, zc, w, wall)
    core = p.revolve([(r1 - 3.0, 43.6), (77.4, 43.6), (77.4, 45.9), (72.0, 48.9), (72.0, 52.0), (r2 + 32.0, 66.0), (r2 + 30.0, zc), (r1 + 6.0, zc + w), (r1 + 6.0, END - 3.0), (r1 - 3.0, END - 3.0)])
    out = _turbine_mouth(T)
    long = 92.0
    spout = p.revolve([(0, -2.0), (h1 + wall, -2.0), (h1 + wall, 6.0), (inlet + wall, 40.0), (inlet + SHEET + 0.25, long - 11.0), (inlet + SHEET + 0.25, long - 5.5), (inlet + SHEET + 5.4, long - 2.6), (inlet + SHEET + 5.4, long), (0, long)], out)
    rear = lip(p, r1 + 2.0, at(0, 0, END))
    body = p.join(outer, core, spout, rear)
    gas = T.scroll(p, rin, h0, h1, zc, w, 0.0)
    island = p.revolve([(r1 - 5, a + 14.0), (rin + 1.0, a + 14.0), (rin + 1.0, zc + w + 3), (r1 - 5, zc + w + 3)])
    gas = p.cut(gas, island)
    ring = p.revolve([(r2 + 2.0, a + 0.9), (r2 + 8.0, a + 1.4), (r2 + 26.0, 64.0), (r2 + 26.0, zc), (rin + 0.9, zc), (rin + 0.9, a + 17.0), (r2 + 2.0, a + 11.3)])  # from the scroll down to the wheel
    contour = p.revolve([(0, 42.0), (60.2, 42.0), (60.2, 44.4), (r2 + 0.5, 44.4), (r2 + 3.0, a + 0.9), (r2 + 3.0, a + 11.35), (r2 + 0.4, a + 11.35), ('curve', [(r2 - 2.6 * k, a + 16.2), (r1 + 2.2 * k, a + 22.2), (r1 + 0.6, a + 29.2), (r1 + 0.3, b)]), (r1 + 2.0, END - 6.0), (r1 + 2.0, END + 1.0), (0, END + 1.0)])
    through = p.revolve([(0, -3.0), (h1 * 0.985, -3.0), (h1 * 0.985, 6.0), (inlet, 40.0), (inlet, long + 1), (0, long + 1)], out)
    p.cut(body, gas, ring, contour, through)
    p.meta.update(inlet=out @ at(0, 0, long), outlet=at(0, 0, END), outlet_r=r1 + 2.0)
    return p


def parts(T: Turbo, inlet, level=0.0, clock=0.0) -> list:
    """(part, frame) of everything in one turbocharger. ``level``: degrees by which the housing of the bearings is turned against the scrolls, so that its drain looks down; ``clock``: those by which that of the compressor is turned (its eight screws allow every 45)."""
    b = turn('Z', level)
    rotor = rotor_parts(T)
    out = [(bearing_housing(T), b), (carrier(T), b), rotor['keeper'], rotor['spacer']]
    ball = stock.bearing('61802')
    for z in (-21.5, 21.5):
        out += [(ball['inner'], at(0, 0, z)), (ball['outer'], at(0, 0, z)), (ball['cage'], at(0, 0, z)), *[(ball['ball'], at(0, 0, z) @ turn('Z', 360 * i / ball['n']) @ at(ball['middle'], 0, 0)) for i in range(ball['n'])]]
    out += [(heat_shield(T), at()), rotor['hot ring'], (turbine(T), at()), rotor['slinger'], rotor['ring'], (compressor_wheel(T), at())]  # the shaft goes in from the hot side
    return [*out, (compressor_housing(T), turn('Z', clock)), (turbine_housing(T, inlet), at())]


def band(T: Turbo) -> dict:
    """The clamp between bearing and turbine housing."""
    return clamp(72.0 - SHEET)
