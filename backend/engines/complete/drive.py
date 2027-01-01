"""The gears that turn the cams and the pumps, in a case at the front end: two layers of spur gears of 8 mm.

The gear on the shaft drives a pair of gears for every bank (the first step), whose small one drives an idler between both cams. Numbers of teeth and places are searched for: cams at half
speed, no two gears touch that should not, no bearing stands on the joint between block and head."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .block import outward
from .fasten import Boss, Joint, once
from .mir import Part, at, frame, hull, ring_points, turn

M = 2.0  # mm, module
HOLD = 15.4  # where the washer of a pump's gear lies
PLATE = 2.0  # thickness of the plate behind the gears
A, B = (1.0, 9.0), (10.0, 18.0)  # the two layers, from the plate's front face
DEPTH = 28.6  # from the plate's front face to the outside of the cover
CASE_WALL = 3.4
HUB_R = 16.0  # outer ring of the gears' bearings (61804)
STUB_R = 10.0
WATER_FEET = [(57.0 * math.cos(math.radians(a)), -4.0 - 57.0 * math.sin(math.radians(a))) for a in (120, 150, 300, 330)]  # of the water pump on the cover
FUEL_LEAN = 214.0  # degrees of the plungers of the fuel pump
PUMP_BOLTS = {'oil': ((-19.1, 5.8), (20.0, 0.0), (0.0, -20.0)), 'fuel': ((-17.3, 10.0), (-2.8, -19.8), (14.1, -14.1))}  # of the pumps behind the plate, from their shafts


def tooth(z, m=M, thin=0.04, tip=None) -> list:
    """Half of a tooth's flank as (radius, half angle in rad), from the root to the tip: an involute of 20 degrees; ``thin``: mm taken off each flank, the play of a pair."""
    r, base = z * m / 2, z * m / 2 * math.cos(math.radians(20))
    tip, root = tip or r + m, r - 1.25 * m
    inv = lambda q: math.tan(q) - q  # noqa: E731
    at_pitch = math.pi / (2 * z) - thin / r

    def half(q):
        if q <= base:
            return at_pitch + inv(math.radians(20))
        return at_pitch + inv(math.radians(20)) - inv(math.acos(base / q))
    start = max(base, root + 0.15 * m)
    return [(q, half(q)) for q in (start, start + (tip - start) * 0.33, start + (tip - start) * 0.67, tip)], root


def gear_outline(z, m=M) -> list:
    """The whole outline with tooth 0 on X."""
    flank, root = tooth(z, m)
    foot = flank[0][1] + 0.25 * m / root * 0.6
    out = []
    for k in range(z):
        c = 2 * math.pi * k / z

        def point(q, a):
            return q * math.cos(c + a), q * math.sin(c + a)
        up, down = [point(q, -a) for q, a in flank], [point(q, a) for q, a in reversed(flank)]
        out += [point(root, -foot), up[0], ('curve', up[1:]), down[0], ('curve', down[1:]), point(root, foot)]
    return out


def mesh(z1, turned1, z2, way) -> float:
    """Degrees by which gear 2 is turned so that a gap of it takes the tooth of gear 1; ``way``: degrees of the line from the middle of 1 to that of 2."""
    p1 = (way - turned1) * z1 / 360
    return way + 180 - (0.5 - p1) * 360 / z2


class Train:
    def __init__(self, S, P, heads):
        self.S, self.P, self.heads = S, P, heads
        H = heads[0]
        self.v_cam, self.u_cam = S.deck + H.cam_y, H.cam_u
        self.z = P.front - PLATE  # front face of the plate
        gap = min((b - a for a, b in zip(S.dirs, S.dirs[1:])), default=180.0)
        best = None
        for most in (76, 90, 110, 140):  # gears no larger than the way to the cams asks for
            if best is not None:
                break
            for z1 in range(34, 40):
                for za in range(36, most, 2):
                    r1 = M / 2 * (z1 + za)
                    if S.spokes > 1 and 2 * r1 * math.sin(math.radians(gap) / 2) < M * (za + 2) + 0.7:
                        continue
                    for zi in range(28, most - 6):
                        zb, zc = za // 2, z1
                        if M / 2 * zc + M > self.u_cam - 1.5 or M / 2 * (zi + zc) <= self.u_cam + 1:
                            continue
                        v3 = self.v_cam - math.sqrt((M / 2 * (zi + zc)) ** 2 - self.u_cam**2)
                        d = M / 2 * (zb + zi)
                        if not abs(r1 - d) < v3 < r1 + d + 1e-9 or abs(v3 - S.deck - 0.5) < 14.5:
                            continue
                        bend = math.degrees(math.acos((r1 * r1 + v3 * v3 - d * d) / (2 * r1 * v3)))  # how far the first pair stands beside the bank's middle
                        if best is None or bend + 0.05 * zi < best[0]:
                            best = (bend + 0.05 * zi, z1, za, zb, zi, zc, r1, v3, bend)
        if best is None:
            raise ValueError('No train of gears fits between the shaft and the cams of this engine')
        _, self.z1, self.za, self.zb, self.zi, self.zc, self.r1, self.v3, self.bend = best
        self.gears = []  # name, frame of its middle on the plate, turned at 0, speed against the shaft
        self.pairs, self.idlers, self.cams = [], [], []
        for m in range(S.spokes):
            a = S.dirs[m] + self.bend
            c1 = self.r1 * np.array([math.sin(math.radians(a)), math.cos(math.radians(a))])
            K = S.bank(m)
            c2 = K[:2, 1] * self.v3
            t1 = mesh(self.z1, 0.0, self.za, _way((0, 0), c1))
            t2 = mesh(self.zb, t1, self.zi, _way(c1, c2))
            self.pairs.append((c1, t1))
            self.idlers.append((c2, t2))
            for kind in ('in', 'ex'):
                u, y = heads[m].cam(kind)
                c3 = K[:2, 0] * u + K[:2, 1] * (S.deck + y)
                self.cams.append((m, kind, c3, mesh(self.zi, t2, self.zc, _way(c2, c3))))
        self.speed = {'pump': self.z1 / self.za * self.zb / 50, 'pair': -self.z1 / self.za, 'idler': self.z1 / self.za * self.zb / self.zi, 'cam': -0.5}  # against the shaft: minus turns the other way; the shaft itself turns against the engine's Z
        self._pumps()
        self._screws()
        self.mount = Joint('water pump screw', 5, 6.0, [at(x, y, self.z - DEPTH) @ turn('X', 180) for x, y in WATER_FEET], head='cap', engage=8.0, lower='timing cover', upper='water pump housing')
        self.sensors = speed_sensors(self)

    def _pumps(self):
        """The oil pump under the last bank and the cam of the fuel pump under the first, both from the small gear of their pair."""
        S = self.S
        self.zo = self.zf = 50
        self.pumps = {}
        for key, m, z, body in (('oil', S.spokes - 1, self.zo, 23.0), ('fuel', 0, self.zf, 22.5)):
            c, t = self.pairs[m]
            d = M / 2 * (self.zb + z)
            side = 1 if key == 'oil' else -1
            for y in np.arange(-60.0, -30.0, 0.1):  # as low as it can stand, but beside the foot of the crankcase
                x = c[0] + side * math.sqrt(max(d * d - (c[1] - y) ** 2, 0.0))
                if abs(x) > 85.0 + body:  # clear of the sump and of the heads of the screws in the case's side
                    break
            self.pumps[key] = (np.array([x, y]), mesh(self.zb, t, z, _way(c, (x, y))))

    def outline(self, grow) -> list:
        """What the case has to hold, as outlines round circles: one for every bank, one for every pump."""
        S = self.S
        out = []
        for m in range(S.spokes):
            K = S.bank(m)
            low = self.z1 * M / 2 + M
            out.append([(0, 0, low + 6 + grow), (*self.pairs[m][0], self.za * M / 2 + M + 1.5 + grow), (*self.idlers[m][0], self.zi * M / 2 + M + 1.5 + grow),
                        *[(*c, self.zc * M / 2 + M + 1.5 + grow) for q, _, c, _ in self.cams if q == m]])
            del K
        for key, z, m in (('oil', self.zo, S.spokes - 1), ('fuel', self.zf, 0)):
            out.append([(*self.pumps[key][0], z * M / 2 + M + 1.5 + grow), (*self.pairs[m][0], self.zb * M / 2 + grow), (0, 0, 30.0 + grow)])
        out.append([(0, 0, self.z1 * M / 2 + 8 + grow), (-60, -52, 4 + grow), (60, -52, 4 + grow)])
        return out

    def _screws(self):
        """Screws of the cover: in ears round its outside, put in from behind the plate. The plate itself is held by the screws of the gears' stubs."""
        S = self.S
        hulls = self.outline(CASE_WALL)
        spots = []
        for k, h in enumerate(hulls):
            for p in _round(h, 4.6):
                if all(_beyond(q, p) > 4.3 for q in hulls) and all(np.hypot(*(p - q)) > 58 for q in spots) and self._free(p):
                    spots.append(p)
        self.spots = spots
        F = self.P.front
        self.rim = Joint('timing cover screw', 5, PLATE, [outward(np.eye(4), *p, self.z, (0, 0, 1)) for p in spots], engage=8.0, lower='timing cover', upper='timing plate')
        self.pump_screws = {k: Joint('pump screw', 6, PLATE, [outward(np.eye(4), c[0] + x, c[1] + y, F, (0, 0, -1)) for x, y in PUMP_BOLTS[k]], engage=8.0, lower=f'{k} pump', upper='timing plate') for k, (c, _) in self.pumps.items()}
        self.stub_block = Joint('gear stub screw', 8, PLATE + 10.0, [outward(np.eye(4), *c, F, (0, 0, -1)) for c, _ in self.pairs] + [outward(np.eye(4), *c, F, (0, 0, -1)) for c, _ in self.idlers if self.v3 < S.deck], head='cap', engage=9.5, lower='block', upper='gear stub')
        self.stub_head = {m: Joint('gear stub screw', 8, PLATE + 10.0, [outward(np.eye(4), *self.idlers[m][0], F, (0, 0, -1))] if self.v3 > S.deck else [], head='cap', engage=12.0, lower='cylinder head', upper='gear stub') for m in range(S.spokes)}


    def _free(self, p) -> bool:
        """Room for a screw's head and a tool behind the plate: no block, head or sump there."""
        S, r = self.S, 8.0
        for key, lean, long, wide in (('oil', -30.0, 54.0, 24.0), ('fuel', FUEL_LEAN, 104.0, 26.0)):
            c, a = self.pumps[key][0], math.radians(lean)
            way = np.array([math.cos(a), math.sin(a)])
            if np.linalg.norm(p - c - way * np.clip((p - c) @ way, 0, long)) < wide + r - 1.0:
                return False
        if abs(p[0]) < 82 + r and -84 - r < p[1] < 30:
            return False
        if math.hypot(*p) < 92 + r:
            return False
        for m in range(S.spokes):
            K = S.bank(m)
            u, v = p @ K[:2, 0], p @ K[:2, 1]
            if 0 < v < S.deck + 52 and abs(u) < 57 + r or S.deck + 50 < v < S.deck + 121 + r and abs(u) < 78.5 + r:
                return False
        return True


def _beyond(circles, p) -> float:
    """mm by which a point stands outside the outline round circles."""
    n = np.radians(np.arange(0, 360, 1.0))
    n = np.stack([np.cos(n), np.sin(n)], -1)
    c = np.array([q[:2] for q in circles])
    return float((n @ np.asarray(p, float) - (n @ c.T + np.array([q[2] for q in circles])).max(axis=1)).max())


def _round(circles, off) -> list:
    """Points round an outline, ``off`` outside it, a few mm apart."""
    n = np.radians(np.arange(0, 360, 2.0))
    n = np.stack([np.cos(n), np.sin(n)], -1)
    c, r = np.array([q[:2] for q in circles]), np.array([q[2] for q in circles])
    k = (n @ c.T + r).argmax(axis=1)
    corners = c[k] + n * (r[k][:, None] + off)
    out = []
    for a, b in zip(corners, np.roll(corners, -1, axis=0)):
        steps = max(int(np.hypot(*(b - a)) / 4), 1)
        out += [a + (b - a) * q / steps for q in range(steps)]
    return out


def _way(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def on_plate(T, c, turned=0.0) -> np.ndarray:
    """The frame of a gear: its Z from the plate to the front, its X along the engine's X at 0; ``turned`` about the engine's Z."""
    m = np.diag([1.0, -1.0, -1.0, 1.0])  # X stays, Z looks to the front
    return at(c[0], c[1], T.z) @ turn('Z', turned) @ m


# ---------------------------------------------------------------- gears, each with Z = 0 on the plate's front face
def _light(p, body, z, hub, low, high, n=6):
    """Round holes in the web of a large gear."""
    root = z * M / 2 - 1.25 * M - 3.0
    free = root - hub
    if free < 9:
        return body
    r = min(free / 2 - 1.0, math.pi * (hub + free / 2) / n - 2.5)
    return p.cut(body, p.round(p.cyl(r, low - 1, high + 1, turn('Z', 180 / n) @ at(hub + free / 2, 0, 0)), n))


def _hub(p):
    """The bore for two bearings with a rib between them."""
    return [p.cyl(HUB_R, A[0] - 1, 8.0), p.cyl(HUB_R, 11.0, B[1] + 1), p.cyl(HUB_R - 1.6, 0, 20)]


def pair_gear(T) -> Part:
    p = Part('cam_drive_pair', 'gear steel', 'loads', f'{T.za} and {T.zb} teeth, module 2, 8 mm wide: the first step from the shaft to the cams', title='gear pair of the cam drive')
    big = p.extrude(p.outline(gear_outline(T.za), 'XY', A[0]), A[1] - A[0])
    big = _light(p, big, T.za, T.zb * M / 2 + 4.0, *A, n=8)
    small = p.extrude(p.outline(gear_outline(T.zb), 'XY', B[0] - 1.0), B[1] - B[0] + 1.0)
    p.cut(p.join(big, small, p.cyl(T.zb * M / 2 - 1.25 * M, A[1] - 0.5, B[0] + 0.5)), *_hub(p))
    return p


def idler_gear(T) -> Part:
    p = Part('cam_drive_idler', 'gear steel', 'loads', f'{T.zi} teeth, turns both cams of a bank', title='idler of the cam drive')
    big = p.extrude(p.outline(gear_outline(T.zi), 'XY', B[0]), B[1] - B[0])
    big = _light(p, big, T.zi, HUB_R + 4.0, *B, n=7)
    p.cut(p.join(big, p.cyl(HUB_R + 2.6, A[0], B[1])), *_hub(p))
    return p


def cam_gear(T) -> Part:
    S = T.S
    p = Part('cam_gear', 'gear steel', 'loads', f'{T.zc} teeth; its slots let the cam be set to its time', title='cam gear')
    big = p.extrude(p.outline(gear_outline(T.zc), 'XY', B[0]), B[1] - B[0])
    big = p.join(big, p.cyl(9.0, B[0] - 3.8, B[0] + 1))
    r, w = S.cam_bolts_r, math.radians(180 / T.zc + 0.4)
    slot = p.prism(_slot(r, w, 3.3), B[0] - 1, B[1] + 1)
    cuts = [p.round(slot, 6), p.cyl(5.0, 0, 30), p.round(p.cyl(5.6, B[0] - 1, B[1] + 1, turn('Z', 30) @ at(25.0, 0, 0)), 6)]
    p.cut(big, *cuts)
    return p


def _slot(r, w, half) -> list:
    """A slot along a circle: outline from -w to w."""
    c, s = math.cos(w), math.sin(w)
    a, b = r + half, r - half
    return [(a * c, -a * s), ('arc', a, 0, a * c, a * s), ('arc', r * c - half * s, r * s + half * c, b * c, b * s), ('arc', b, 0, b * c, -b * s), ('arc', r * c - half * s, -r * s - half * c, a * c, -a * s)]


def crank_gear(T) -> Part:
    S = T.S
    p = Part('crank_gear', 'gear steel', 'loads', f'{T.z1} teeth; screwed to the front face of the shaft', title='gear of the crankshaft')
    low = -(S.main_z[0] - S.main_width / 2) + T.z  # the shaft's face, from the plate (negative: behind it)
    r = S.main_r - 0.5
    teeth = p.extrude(p.outline(gear_outline(T.z1), 'XY', A[0]), A[1] - A[0])
    body = p.join(teeth, p.cyl(min(r, T.z1 * M / 2 - 1.25 * M - 0.2), low, A[1]))
    cuts = [p.cyl(S.nose_r + 0.01, low - 1, low + S.nose_long + 0.5), p.cyl(15.0, low, A[1] + 1), p.round(p.cyl(3.3, low - 1, A[1] + 1, at(S.gear_bolts_r, 0, 0)), 6), p.round(p.cyl(5.4, low + 9.0, A[1] + 1, at(S.gear_bolts_r, 0, 0)), 6),
            p.cyl(2.5, low - 1, low + 7, turn('Z', -30) @ at(S.gear_bolts_r, 0, 0))]
    p.cut(body, *cuts)
    p.meta['low'] = low
    return p


def pump_gear(T, key) -> Part:
    z = T.zo if key == 'oil' else T.zf
    p = Part(f'{key}_pump_gear', 'gear steel', 'loads', f'{z} teeth', title=f'gear of the {"oil pump" if key == "oil" else "fuel pump cam"}')
    big = p.extrude(p.outline(gear_outline(z), 'XY', B[0]), B[1] - B[0])
    big = _light(p, big, z, 13.0, *B)
    flat = p.cut(p.cyl(7.02, A[0], B[1] + 1), p.box((5.5, 9), (-9, 9), (0, 30)))
    p.cut(p.join(big, p.cyl(12.0, B[0] - 5.0, B[1])), flat, p.cyl(10.4, HOLD, B[1] + 1))
    return p


def pump_washer() -> Part:
    p = Part('pump_gear_washer', 'steel', 'loads', 'holds the gear on the shaft of a pump', title='washer of a pump gear')
    p.tube(10.0, 3.3, 0.0, 2.0)
    return p


def stub(T) -> Part:
    p = Part('gear_stub', 'steel', 'loads', 'carries the bearings of a gear; one screw through it holds it to the block or the head', title='stub shaft of a gear')
    p.revolve([(4.3, 0), (STUB_R - 0.3, 0), (STUB_R, 0.3), (STUB_R, B[1]), (12.4, B[1]), (12.4, B[1] + 1.5), (7.0, B[1] + 1.5), (7.0, 10.0), (4.3, 10.0)])
    return p


def spacer(long) -> Part:
    p = Part(f'gear_spacer_{stock._label(long)}', 'steel', 'loads', 'between the inner rings of the bearings', title='spacer ring')
    p.tube(12.3, STUB_R + 0.01, 0, long)
    return p


def plate(T) -> Part:
    p = Part('timing_plate', 'steel', 'loads', 'closes the case to the back where neither block nor head stands behind it', title='plate behind the timing gears')
    S = T.S
    outs = [p.prism(hull(c), T.z, T.z + PLATE) for c in T.outline(CASE_WALL)] + [p.cyl(7.0, 0, PLATE, f) for f in T.rim.places]
    body = p.join(outs[0], *outs[1:])
    cuts = [p.cyl(T.S.main_house + 2.0, T.z - 1, T.z + 5)]
    for j in (T.stub_block, *T.stub_head.values()):
        cuts += j.through(p, high=PLATE + 1)
    cuts += T.rim.through(p, low=-1, high=PLATE + 1)
    for m, kind, c, _ in T.cams:
        cuts.append(p.cyl(S.cam_flange + 1.5, T.z - 1, T.z + 5, at(*c, 0)))
    for key in ('oil', 'fuel'):
        c = T.pumps[key][0]
        cuts.append(p.cyl(15.0, T.z - 1, T.z + 5, at(*c, 0)))
        cuts += T.pump_screws[key].through(p, high=PLATE + 1)
    for q in T.P.valleys:  # oil from the galleries into the case's channel
        cuts.append(p.cyl(4.0, T.z - 1, T.z + 5, at(80.0 * math.sin(math.radians(q)), 80.0 * math.cos(math.radians(q)), 0)))
    p.cut(body, *cuts)
    return p




def speed_sensors(T) -> list:
    """One on the teeth of the first big gear, which gives the angle of the shaft finely, and one on a cam of every bank, which says in which of its two turns the cycle is."""
    out = []
    discs = [(c, T.zi * M / 2 + M) for c, _ in T.idlers] + [(c, T.zc * M / 2 + M) for _, _, c, _ in T.cams] + [(c, 50 * M / 2 + M) for c, _ in T.pumps.values()]
    ears = [f[:2, 3] for f in T.rim.places]

    def best(c, r, layer, name, title):
        def free(a):
            q = c + r * np.array([math.cos(a), math.sin(a)])
            over = [np.linalg.norm(q - o) - k for o, k in discs] if layer is A else []
            return min([*[v - 5.0 for v in over], *[np.linalg.norm(q - e) - 17.0 for e in ears], np.linalg.norm(q) - 75.0 if layer is A else 99.0]), tuple(q)
        room, q = max(free(math.radians(a)) for a in range(0, 360, 3))
        return Boss(at(*q, T.z - DEPTH - 6.0) @ turn('X', 180), title, DEPTH + 6.0 - layer[1] - 1.0, name=name)
    out.append(best(T.pairs[0][0], T.za * M / 2, A, 'crank_sensor', 'speed sensor of the shaft'))
    seen = set()
    for m, kind, c, _ in T.cams:
        if kind == 'ex' and m not in seen:
            seen.add(m)
            out.append(best(c, T.zc * M / 2, B, 'cam_sensor', 'sensor of a cam'))
    return out


def cover(T) -> Part:
    p = Part('timing_cover', 'magnesium', 'loads', 'case of the gears that turn cams and pumps', title='timing cover')
    front = T.z - DEPTH
    outer = [p.prism(hull(c), front, T.z) for c in T.outline(CASE_WALL)]
    inner = [p.prism(hull(c), front + 3.4, T.z + 1) for c in T.outline(0.0)]
    body = p.cut(p.join(outer[0], *outer[1:]), *inner)
    ears = [p.cyl(7.0, -11.0, 0, f) for f in T.rim.places] + [p.cyl(7.0, -9.5, -1.0, f) for f in T.mount.places]
    body = p.join(body, *ears, *[q.shape(p, -7.0) for q in T.sensors])
    p.cut(body, *T.rim.thread(p), *T.mount.thread(p), *[q.hole(p) for q in T.sensors])
    return p


def torques(S) -> dict:
    """N m that one cam takes at the highest speed (valves and springs), its greatest and its mean over a turn, and the stress that it makes in the teeth (Lewis)."""
    from .cams import train_loads
    loads = train_loads(S)
    step = 1.0
    x = np.arange(0, 720, step)
    out = {}
    w = math.radians(6 * S.rpm_top) / math.radians(step)
    for kind in ('in', 'ex'):
        total = np.zeros_like(x)
        for k in range(S.rows):
            y = S.lift(kind, x - S.fires_at(k, 0)) / 1e3
            slope = np.gradient(y) / math.radians(step / 2)
            force = np.gradient(np.gradient(y)) * w * w * loads[kind]['mass_kg'] + loads[kind]['force_N'] * (0.55 + 0.45 * y / y.max()) * (y > 0)
            total += 2 * force * slope
        out[kind] = {'greatest': float(np.abs(total).max()), 'mean': float(total.mean())}
    return out
