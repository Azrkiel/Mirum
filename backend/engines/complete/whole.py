"""The whole engine: every part in its place, with the shaft at any angle.

``Engine`` works the sizes out once and draws each kind of part once. ``put`` gives the tree of groups with the shaft ``turned`` degrees from where its first throw points up; names stay the same at
every angle, so that two trees can be compared leaf by leaf. The groups stand in the order in which the engine is put together."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from . import air, block, cams, crank, drive, exhaust, fuel, head, hot, lines, misc, oil, stock, turbo, water
from .fasten import once
from .mir import EYE, Group, at, frame, ring_points, turn

UP = frame((0, 0, 0), (0, 1, 0), (1, 0, 0))  # Z of a turned part up along Y
ORDER = (('block', 'Block, liners and oil jets'), ('shafts', 'Crankshaft with its bearings and caps'), ('pistons', 'Pistons and rods, from above, caps from below'), ('lower', 'Sump, rear seal and drive hub'),
         ('heads', 'Heads with valves, springs, fingers and cams'), ('front', 'Timing gears, their case and the pumps behind it'), ('covers', 'Cam covers, spark plugs and coils'), ('fuel', 'Injectors, rails and fuel lines'),
         ('inlet', 'Inlet runners, air boxes and throttles'), ('exhaust', 'Exhaust logs, pipes and waste gates'), ('turbos', 'Turbochargers'), ('water', 'Water pump, rails and pipes'), ('oil', 'Oil filter and pipes'),
         ('wires', 'Sensors and wiring'))


INJECTOR_LOOM = ((-37.0, -26.0), (-32.0, 2.0), (-7.0, 50.0))  # mm across the shaft, from an injector's plug to the bundle of its bank, between the rail and the pipes


class Engine:
    def __init__(self, S):
        self.S = S
        self.P = P = block.Plan(S)
        self.H = [head.HeadPlan(S, P, m) for m in range(S.spokes)]
        self.T = T = drive.Train(S, P, self.H)
        valley = [m for m in range(S.spokes) if any(abs(m - q) == 1 and S.inlet[m] == (1 if q > m else -1) and S.inlet[q] == -S.inlet[m] for q in range(S.spokes))]
        self.boxes = ([air.Box(S, self.H, valley)] if valley else []) + [air.Box(S, self.H, [m]) for m in range(S.spokes) if m not in valley]
        self.hot = exhaust.Hot(S, self.H)
        self.turbo = turbo.Turbo(S)
        self.pipes = hot.Pipes(S, self.hot, self.turbo)
        self.fuel_pump = fuel.Pump(S, T)
        self.oil_pump = oil.Pump(S, T)
        self.filter = oil.Filter(S, P)
        self.water_pump = water.Pump(S, T)
        self._kinds: dict = {}
        self._still: dict = {}

    def kind(self, make, *args, **more):
        """A part drawn once."""
        k = make.__module__, make.__name__, tuple(id(a) if isinstance(a, (exhaust.Hot, turbo.Turbo, head.HeadPlan, air.Box, drive.Train, block.Plan, fuel.Pump, oil.Pump, hot.Pipes)) or a is self.S else repr(a) for a in args), tuple(sorted(more.items()))
        if k not in self._kinds:
            self._kinds[k] = make(*args, **more)
        return self._kinds[k]

    # ---------------------------------------------------------------- the moving parts at an angle
    def rod_frame(self, turned, j, m) -> np.ndarray:
        S = self.S
        a = math.radians(turned + S.throws[j])
        pin = S.r * np.array([math.sin(a), math.cos(a), 0])
        d = S.bank(m)[:3, 1]
        top = d * float(S.piston(turned, j, m))
        y = (top - pin) / np.linalg.norm(top - pin)
        f = np.eye(4)
        f[:3, 0], f[:3, 1], f[:3, 3] = np.cross(y, (0, 0, 1)), y, pin + (0, 0, S.throw_z[j] + S.part[m])
        return f @ turn('Y', 180) if S.part[m] > 1e-9 else f

    def piston_frame(self, turned, j, m) -> np.ndarray:
        S = self.S
        f = S.bank(m) @ at(0, float(S.piston(turned, j, m)), S.throw_z[j] + S.part[m])
        return f if S.inlet[m] > 0 else f @ turn('Y', 180)

    def lift(self, turned, kind, j, m) -> float:
        return float(self.S.lift(kind, turned - self.S.fires_at(j, m)))

    # ---------------------------------------------------------------- groups that are drawn once
    def group(self, name, make):
        if name not in self._still:
            g = Group(name)
            make(g)
            self._still[name] = g
        return self._still[name]

    def _rod(self, g):
        S = self.S
        z = crank.rod_sizes(S)
        rod, cap = self.kind(crank.rod, S), self.kind(crank.rod_cap, S)
        g.put(rod)
        g.put(cap)
        g.put(self.kind(crank.bush, S), at(0, S.rod, 0))
        shell = self.kind(crank.half_shell, 'rod_shell', 'rod bearing shell', S.pin_r + S.pin_gap, S.pin_wall, 12.7, False, f'{S.push / (S.pin * 12.7):.0f} MPa at the highest pressure')
        g.put(shell)
        g.put(shell, turn('Z', 180))
        screw = stock.cap_screw(z['bolt'], round(z['seat'] + z['thread'] - 1.0), fine=1.0, name='rod_screw')
        for x in (-z['u'], z['u']):
            f = frame((x, -z['seat'], 0), (0, -1, 0), (1, 0, 0))
            # the thread of the rod is drawn from its parting face upward: seen from the head that is downward, and its spiral stands where it stood
            g.put(screw, f @ turn('Z', -stock.meshed(screw.meta['ridge'], z['seat'], -rod.meta['ridge'], 1.0)))

    def _piston(self, g):
        S = self.S
        g.put(self.kind(crank.piston, S))
        g.put(self.kind(crank.wrist_pin, S))
        clip = self.kind(crank.pin_clip, S)
        for s in (-1, 1):
            g.put(clip, at(0, 0, s * (crank.pin_long(S) / 2 + 0.6)) @ turn('Z', 60))
        k = S.bore / 81.305
        for i, (_, down, high, _w) in enumerate(crank.RINGS):
            f = at(0, S.height - down * k - high + 0.02, 0) @ UP @ turn('Z', 45 + 120 * i)
            g.put(self.kind(crank.ring, S, i), f)
            if i == 2:
                g.put(self.kind(crank.ring_spring, S), f)

    def _valve(self, kind):
        def make(g):
            S = self.S
            g.put(self.kind(cams.valve, S, kind))
            g.put(self.kind(cams.retainer, S))
            g.put(self.kind(cams.piston_seal, S))
            c = self.kind(cams.collet, S)
            g.put(c)
            g.put(c, turn('Z', 180))
        return make

    def _nest(self, kind):
        """What stands still round a valve."""
        def make(g):
            S = self.S
            for q in (head.seat, ):
                g.put(self.kind(q, S, kind))
            for q in (head.guide, head.stem_seal, cams.sleeve):
                g.put(self.kind(q, S))
        return make

    def _gear_stub(self, g):
        b = stock.bearing('61804')
        g.put(self.kind(drive.stub, self.T))
        g.put(once(drive.spacer, 1.0))
        g.put(once(drive.spacer, 3.0), at(0, 0, 8.0))
        for z in (4.5, 14.5):
            self._ball(g, b, at(0, 0, z))

    @staticmethod
    def _ball(g, b, f):
        g.put(b['inner'], f)
        g.put(b['outer'], f)
        g.put(b['cage'], f)
        for i in range(b['n']):
            g.put(b['ball'], f @ turn('Z', 360 * i / b['n']) @ at(b['middle'], 0, 0))

    @staticmethod
    def _joint(g, joint, m=EYE):
        for part, f in joint.pieces():
            g.put(part, m @ f)

    def _port(self, g, *ports):
        for q in ports:
            g.put(*q.ring())
            self._joint(g, q.joint)

    # ---------------------------------------------------------------- the engine
    def put(self, turned=0.0) -> Group:
        whole = Group('engine')
        for name, title in ORDER:
            g = Group('engine_' + name, title)
            getattr(self, '_put_' + name)(g, turned)
            whole.put(g, name=name)
        return whole

    def _put_block(self, g, turned):
        S, P = self.S, self.P
        g.put(self.kind(block.block, S, P, [self.T.stub_block]) if 'block' not in self._still else self._still['block'])
        self._still.setdefault('block', g.items[-1][1])
        liner, ring = self.kind(block.liner, S), once(stock.o_ring, round(2 * S.liner_r, 3), 2.4, gap=1.9)
        for m in range(S.spokes):
            for z in S.bores(m):
                f = S.bank(m) @ at(0, 0, z) @ UP
                g.put(liner, f)
                for v in (86.0, 92.0):
                    g.put(ring, f @ at(0, 0, v + (3.0 - ring.meta['height']) / 2))
        for f, _ in block.jets(S, P):
            g.put(self.kind(block.jet, S), f)

    def _put_shafts(self, g, turned):
        S, P = self.S, self.P
        R = turn('Z', -turned)
        g.put(self.kind(crank.shaft, S), R)
        plug = self.kind(crank.weight_plug, S)
        w = S.web
        for z, a in zip(S.throw_z, S.throws):
            m = turn('Z', 90 - a)
            for side in (-1, 1):
                face = z + side * S.pin_width / 2
                for radius, q, _, _ in crank.plugs(S):
                    q = math.radians(q)
                    g.put(plug, R @ m @ at(radius * math.cos(q), radius * math.sin(q), face) @ (EYE if side > 0 else turn('X', 180)))
        del w
        wide = min(S.bulk - 0.4, 18.0)
        shell = self.kind(crank.half_shell, 'main_shell', 'main bearing shell', S.main_r + S.main_gap, S.main_wall, wide, True, 'grooved, so that the rods get oil at every angle')
        for z in S.main_z:
            g.put(shell, at(0, 0, z))
            g.put(shell, at(0, 0, z) @ turn('Z', 180))
        mid = S.main_z[len(S.main_z) // 2]
        washer = self.kind(crank.thrust_washer, S)
        for s in (-1, 1):
            for a in (0, 180):
                g.put(washer, at(0, 0, mid + s * S.bulk / 2) @ turn('Z', a) @ (EYE if s > 0 else turn('Y', 180)))
        cap = self.kind(block.main_cap, S, P)
        for z in S.main_z:
            g.put(cap, at(0, 0, z))
        self._joint(g, P.side_bolts)
        low, plain, high = block.main_stud(S)
        stud = stock.stud(12, low, plain, high, fine=1.25, name='main_stud', why='M12: holds a main bearing cap')
        for s in (-1, 1):
            for z in S.main_z:
                self._stud(g, frame((s * block.STUD_X, 0, z), (0, -1, 0), (1, 0, 0)) @ at(0, 0, -4.0), stud, plain - 2.0)

    def _stud(self, g, f, stud, washer):
        """A stud in its insert with a washer and a nut; ``washer``: where the washer lies."""
        low = stud.meta['below']
        pt, pf = stud.meta['pitch'], stud.meta['pitch_nut']
        nest, nut, ring = once(stock.insert, 12, low), once(stock.nut, 12, fine=pf), once(stock.washer, 12)
        g.put(nest, f @ turn('Z', stock.meshed(stud.meta['ridge'], 0.0, nest.meta['ridge'], pt)))
        g.put(stud, f)
        g.put(ring, f @ at(0, 0, washer))
        g.put(nut, f @ at(0, 0, washer + ring.meta['thick']) @ turn('Z', stock.meshed(stud.meta['ridge_nut'], -washer - ring.meta['thick'], nut.meta['ridge'], pf)))

    def _put_pistons(self, g, turned):
        S = self.S
        rod, piston = self.group('rod_group', self._rod), self.group('piston_group', self._piston)
        for j in range(S.rows):
            for m in range(S.spokes):
                g.put(rod, self.rod_frame(turned, j, m))
                g.put(piston, self.piston_frame(turned, j, m))

    def _put_lower(self, g, turned):
        S, P = self.S, self.P
        g.put(self.kind(misc.sump_gasket, S, P))
        g.put(self.kind(block.sump, S, P))
        self._joint(g, P.sump)
        g.put(self.kind(misc.carrier_gasket, S, P))
        g.put(self.kind(block.seal_carrier, S, P))
        self._joint(g, P.seal_carrier)
        self._joint(g, P.seal_low)
        g.put(once(stock.lip_seal, 2 * S.flange_r, 2 * (S.flange_r + 8.0), 7.5), at(0, 0, P.rear + 2.35))
        R = turn('Z', -turned)
        end = S.main_z[-1] + S.main_width / 2 + 0.5 + S.flange_thick
        g.put(self.kind(misc.hub, S, end), R @ at(0, 0, end))
        pin = once(stock.dowel, 8, 14)  # its rear end stays under the heads of the screws
        for x, y in ring_points(S.wheel_bolts_r, 2, 0):
            g.put(pin, R @ at(x, y, end - 4.2))
        screw = once(stock.cap_screw, 10, 25, fine=1.0)
        shaft = self.kind(crank.shaft, S)
        for i in range(8):
            f = R @ at(0, 0, end) @ turn('Z', 22.5 + 45 * i) @ at(S.wheel_bolts_r, 0, 0)
            g.put(screw, f @ at(0, 0, 3.0) @ turn('Z', -stock.meshed(screw.meta['ridge'], 3.0, shaft.meta['wheel_ridge'], 1.0)))

    def _put_heads(self, g, turned):
        for m in range(self.S.spokes):
            h = Group(f'head_group_{m + 1}', f'Cylinder head, bank {m + 1}')
            self._one_head(h, m, turned)
            g.put(h, self.S.bank(m) @ at(0, self.S.deck, 0), name=f'bank_{m + 1}')

    def _one_head(self, g, m, turned):
        S, H = self.S, self.H[m]
        for which, thick, low in (('lower', 0.3, 0.0), ('middle', 0.4, 0.3), ('upper', 0.3, 0.7)):
            q = self.kind(head.gasket, S, H, thick, which)
            g.put(q, at(0, low, 0) @ q.meta['place'])
        key = f'head {m}'
        if key not in self._still:
            J = self.T.stub_head[m]
            here = np.linalg.inv(S.bank(m) @ at(0, S.deck, 0))
            self._still[key] = head.head(S, H, [replace(J, places=[here @ f for f in J.places])])
        g.put(self._still[key])
        low, plain, high = block.head_stud(S, 44.0)
        stud = stock.stud(12, low, plain, high, fine=1.25, name='head_stud', why=f'M12: {S.p_max / 10 * math.pi * S.R**2 / 4 / 1e3:.0f} kN of gas on each of the four round a bore')
        for z in S.studs(m):
            for u in (-S.stud_u, S.stud_u):
                self._stud(g, frame((u, -20.0, z), (0, 1, 0), (1, 0, 0)), stud, 20.0 + head.NUT_Y)
        for kind, side in (('in', H.side), ('ex', -H.side)):
            nest = self.group(f'valve_seat_{kind}_group', self._nest(kind))
            for z in H.z:
                for q in (-S.valve_z, S.valve_z):
                    g.put(nest, at(0, 0, z) @ S.valve(kind, side, q))
        pads = {}
        for kind, side in (('in', H.side), ('ex', -H.side)):
            moving, finger = self.group(f'valve_{kind}_group', self._valve(kind)), self.kind(cams.finger_part, S, kind)
            tp, sp = S.v[f'pivot_{kind}']
            for j, z in enumerate(H.z):
                y = self.lift(turned, kind, j, m)
                turned_down = math.degrees(float(cams.finger(S, kind, y)))
                for q in (-S.valve_z, S.valve_z):
                    f = at(0, 0, z) @ S.valve(kind, side, q)
                    g.put(moving, f @ at(0, 0, -y))
                    pivot = np.array([[1, 0, 0, tp], [0, 0, -1, 0], [0, 1, 0, sp], [0, 0, 0, 1.0]])
                    g.put(finger, f @ pivot @ turn('Z', turned_down))
            v = H.pivot(kind)
            pads[kind] = v
            g.put(self.kind(cams.finger_shaft, S, H, side), at(side * v['u'], v['y'], 0))
            plug = self.kind(cams.shaft_plug, S)
            f = at(side * v['u'], v['y'], H.rear - 0.05) @ turn('X', 180)
            g.put(plug, f)
            g.put(once(stock.o_ring, 8.8, 1.78, gap=1.6), f @ at(0, 0, 2.3))
            cx, cy = H.cam(kind)
            shaft = self.kind(cams.camshaft, S, H, kind)
            g.put(shaft, at(cx, cy, 0) @ turn('Z', turned / 2))
            cap = self.group_part('cam_cap', lambda: head.cam_cap(S, H))
            for z in H.bearings:
                g.put(cap if z in H.z else self.group_part('cam_cap_front', lambda: head.cam_cap(S, H, H.front_half - 0.1)), at(cx, cy, z))
        self._joint(g, H.caps)

    def group_part(self, key, make):
        if key not in self._still:
            self._still[key] = make()
        return self._still[key]

    def _put_front(self, g, turned):
        S, T, P = self.S, self.T, self.P
        front = S.main_z[0] - S.main_width / 2
        gear, shaft = self.kind(drive.crank_gear, T), self.kind(crank.shaft, S)
        R = turn('Z', -turned)
        g.put(self.kind(drive.plate, T))
        g.put(gear, R @ drive.on_plate(T, (0, 0)))
        g.put(once(stock.dowel, 5, 12), R @ turn('Z', 30) @ at(S.gear_bolts_r, 0, front))
        screw = once(stock.cap_screw, 6, 22)
        for i in range(6):
            f = R @ turn('Z', 60 * i) @ at(S.gear_bolts_r, 0, front) @ turn('X', 180)
            g.put(screw, f @ at(0, 0, 9.0) @ turn('Z', -stock.meshed(screw.meta['ridge'], 9.0, -shaft.meta['gear_ridge'], 1.0)))
        nest = self.group('gear_stub_group', self._gear_stub)
        for c, t in T.pairs:
            g.put(self.kind(drive.pair_gear, T), drive.on_plate(T, c, t - turned * T.speed['pair']))
            g.put(nest, drive.on_plate(T, c))
        for c, t in T.idlers:
            g.put(self.kind(drive.idler_gear, T), drive.on_plate(T, c, t - turned * T.speed['idler']))
            g.put(nest, drive.on_plate(T, c))
        self._joint(g, T.stub_block)
        for m in range(S.spokes):
            self._joint(g, T.stub_head[m], self.EYE)
        long = once(stock.cap_screw, 6, 18)
        for m, kind, c, t in T.cams:
            H = self.H[m]
            cam = self.kind(cams.camshaft, S, H, kind)
            a = -S.dirs[m] + turned / 2  # how far the holes of the cam stand turned about the engine's Z
            tooth = 360 / T.zc
            now = t - turned * T.speed['cam']
            k = min(range(T.zc), key=lambda q: abs((now + q * tooth - a + 30) % 60 - 30))
            g.put(self.kind(drive.cam_gear, T), drive.on_plate(T, c, now + k * tooth))
            for i in range(6):
                f = at(*c, H.front - S.cam_nose) @ turn('Z', a + 60 * i) @ at(S.cam_bolts_r, 0, 0) @ turn('X', 180)
                g.put(long, f @ at(0, 0, 8.0) @ turn('Z', -stock.meshed(long.meta['ridge'], 8.0, -cam.meta['ridge'], 1.0)))
        g.put(self.kind(drive.cover, T))
        self._joint(g, T.rim)
        for key, U, pieces in (('fuel', self.fuel_pump, fuel.pump_parts), ('oil', self.oil_pump, oil.pieces)):
            c, t = T.pumps[key]
            turnt = -turned * T.speed['pump'] * -1.0
            del turnt
            for part, f in pieces(U, turned):
                g.put(part, f)
            self._joint(g, T.pump_screws[key])
            g.put(self.kind(drive.pump_gear, T, key), drive.on_plate(T, c, t - turned * abs(T.speed['pump'])))
            end = self.kind(fuel.cam, U) if key == 'fuel' else self.kind(oil.shaft, U, True)
            f = drive.on_plate(T, c, t - turned * abs(T.speed['pump'])) @ at(0, 0, drive.HOLD)
            washer = self.group_part('pump_washer', drive.pump_washer)
            g.put(washer, f)
            bolt = once(stock.cap_screw, 6, 14)
            g.put(bolt, f @ at(0, 0, 2.0) @ turn('Z', -stock.meshed(bolt.meta['ridge'], 2.2, -end.meta['ridge'], 1.0)))
        self._joint(g, self.fuel_pump.head)

    EYE = EYE

    def _put_covers(self, g, turned):
        S = self.S
        shell, core = self.group_part('plug', lambda: misc.plug_parts(S))
        for m, H in enumerate(self.H):
            h = Group(f'cover_group_{m + 1}', f'Cam cover, plugs and coils, bank {m + 1}')
            ridge = self._still[f'head {m}'].meta['plug_ridge']
            for z in H.z:
                h.put(self.group_part('well ring', head.well_ring), at(0, 0, z) @ UP @ at(0, 0, head.WELL - 1.42))
            h.put(self.kind(misc.cover_gasket, S, H))
            h.put(self.kind(head.cover, S, H))
            self._joint(h, H.cover)
            for z in H.z:
                f = at(0, 0, z) @ UP
                h.put(shell, f @ turn('Z', -stock.meshed(shell.meta['ridge'], 0.0, ridge, 1.0)))
                h.put(core, f)
                h.put(self.group_part('coil', lambda H=H: misc.coil(S, H)), f)
            g.put(h, S.bank(m) @ at(0, S.deck, 0), name=f'bank_{m + 1}')

    def rails(self) -> list:
        """(rail, frame, frame of its front end, frame of its rear end) of every bank."""
        S, out = self.S, []
        for m, H in enumerate(self.H):
            r = self.group_part(f'rail {H.side}', lambda H=H: fuel.rail(S, H))
            f = S.bank(m) @ at(0, S.deck, H.z[0])
            x, y = r.meta['axis']
            out.append((r, f, f @ at(x, y, r.meta['lo']) @ turn('X', 180), f @ at(x, y, r.meta['hi'])))
        return out

    def _put_fuel(self, g, turned):
        S, P = self.S, self.P
        injector, tip, post, union, gauge = self.kind(fuel.injector, S), self.group_part('tip', fuel.tip_seal), self.group_part('post', lambda: fuel.rail_post(S, self.H[0])), self.group_part('union', fuel.union), self.group_part('gauge', fuel.pressure_sensor)
        rails = self.rails()
        for m, H in enumerate(self.H):
            b = S.bank(m) @ at(0, S.deck, 0)
            for z in H.z:
                f = b @ head.injector_place(S, H, z) @ turn('Z', fuel.PLUG_TURN * H.side)  # its plug looks away from the pipes of the air
                g.put(injector, f)
                g.put(tip, f)
                g.put(once(stock.o_ring, 8.4, 2.0, gap=1.9), f @ at(0, 0, 68.4))
            r, f, *_ = rails[m]
            g.put(r, f)
            for q in H.rail.places:
                g.put(post, b @ q)
            self._joint(g, H.rail, b)

        def screwed(part, f, ridge):
            g.put(part, f @ turn('Z', -stock.meshed(part.meta['ridge'], 0.0, -ridge, 1.5)))
        used = lines.fuel_lines(S, P, self.fuel_pump, [(a, b) for _, _, a, b in rails])
        pump = fuel.pump_head(self.fuel_pump)
        for line, (a, b) in used:
            g.put(line)
            for f in (a, b):
                ridge = pump.meta['ridge'] if any(np.allclose(f, self.fuel_pump.frame @ pump.meta[k]) for k in ('out', 'out2')) else rails[0][0].meta['ridge']
                screwed(union, f, ridge)
        screwed(gauge, rails[0][3], rails[0][0].meta['ridge'])
        screwed(self.group_part('plug m12', fuel.plug_m12), rails[-1][2], rails[-1][0].meta['ridge'])

    def _put_inlet(self, g, turned):
        S = self.S
        for B in self.boxes:
            key = 'valley' if B.valley else 'side'
            run, pad = self.kind(air.runner, S, B), self.group_part('inlet gasket', lambda B=B: air.runner_gasket(S, B))
            b = Group(f'air_box_group_{key}', f'Air box {"in the valley" if B.valley else "beside the outer bank"}')
            for m in B.banks:
                for z in S.bores(m):
                    f = air.place(S, m, z, S.inlet[m], air.GASKET)
                    b.put(run, f)
                    b.put(pad, air.place(S, m, z, S.inlet[m]) @ air.face_frame())
                    for s in (-1, 1):
                        b.put(air.o_ring(), f @ air.ring_place(B, s))
                self._joint(b, self.H[m].inlet, S.bank(m) @ at(0, S.deck, 0))
            F = B.frame()
            b.put(self.kind(air.floor, S, B, key), F)
            self._joint(b, B.hold)
            b.put(self.kind(air.lid, S, B, key), F)
            self._joint(b, B.lid)
            t = self.group_part(f'throttle {key}', lambda B=B: air.throttle(B))
            f = F @ at(0, B.throat_y, B.z[1] + 8.0)
            b.put(once(stock.o_ring, B.bore + 3.2, 2.0, gap=0.0, squeeze=0.31), f @ at(0, 0, -1.39))
            b.put(t['body'], f)
            b.put(t['motor'], f)
            for k in ('spindle', 'plate'):
                b.put(t[k], f)
            ball = stock.bearing('61900')
            for q in t['bearings']:
                self._ball(b, ball, f @ q)
            for q in t['screws']:
                b.put(once(air.plate_screw), f @ q)
            self._joint(b, B.throttle)
            g.put(b, name=key if len(self.boxes) < 3 or B.valley else f'{key}_{B.banks[0] + 1}')

    def _put_exhaust(self, g, turned):
        S, X = self.S, self.hot
        pad = self.kind(exhaust.gasket, S, X)
        for m, H in enumerate(self.H):
            zs = S.bores(m)
            for i, z in enumerate(zs):
                g.put(self.kind(exhaust.segment, S, X, m, 'first' if i == 0 else 'last' if i == len(zs) - 1 else 'mid') if i in (0, len(zs) - 1) else self.group_part(f'log {X.kinds[m][0]} {X.side[m]}', lambda m=m: exhaust.segment(S, X, m, 'mid')), X.at(m, z))
                g.put(pad, air.place(S, m, z, X.side[m]) @ air.face_frame())
            for f in exhaust.slips(S, X, m):
                g.put(self.group_part('slip ring', exhaust.slip_ring), f)
            self._joint(g, H.exhaust, S.bank(m) @ at(0, S.deck, 0))
        Y = self.pipes
        for k in ('left', 'right'):
            g.put(self.kind(hot.main, Y, k))
        for part, f in self.group_part('cross', lambda: hot.cross(Y)):
            g.put(part, f)
        for c, f in self.group_part('clamps', lambda: hot.clamps(Y)):
            self._clamp(g, c, f)
        for part, f in self.group_part('gate', hot.gate):
            g.put(part, hot.gate_place(Y) @ f)

    def _clamp(self, g, c, f):
        """A band with its screw and nut."""
        g.put(c['band'], f)
        screw, nut = once(stock.flange_screw, 6, 30), once(stock.nut, 6)
        q = f @ c['seat'] @ at(0, 0, 19.0)
        g.put(screw, q)
        g.put(nut, q @ at(0, 0, -19.0) @ turn('X', 180) @ turn('Z', -stock.meshed(screw.meta['ridge'], 19.0, -nut.meta['ridge'], 1.0)))

    def _put_turbos(self, g, turned):
        T = self.turbo

        def make(level):
            def fill(h):
                for part, f in turbo.parts(T, self.pipes.inlet, level, 45.0):
                    h.put(part, f)
                nut = once(stock.nut, 8)
                shaft = next(p for p, _ in turbo.parts(T, self.pipes.inlet) if p.name == 'turbine_shaft')
                h.put(nut, at(0, 0, -84.05) @ turn('X', 180) @ turn('Z', -stock.meshed(shaft.meta['ridge'], 84.05, -nut.meta['ridge'], 1.25)))
                h.put(once(stock.o_ring, 2 * (T.r2 + 32.1), 2.0, squeeze=0.31), at(0, 0, -46.79))
                self._joint(h, T.screws)
                self._clamp(h, self.group_part('turbo band', lambda: turbo.band(T)), at(0, 0, 43.3) @ turn('Z', 200))
            return fill
        for side, m in self.pipes.turbo.items():
            g.put(self.group(f'turbo_{side}', make(180.0 if m[1, 1] < 0 else 0.0)), m, name=side)

    def _put_water(self, g, turned):
        S, P = self.S, self.P
        for m, H in enumerate(self.H):
            b = S.bank(m) @ at(0, S.deck, 0)
            g.put(self.kind(water.rail, S, H), b)
            for f in H.outlets:
                g.put(water.spigot_ring(), b @ f @ at(0, 0, -3.4))
            self._joint(g, H.water, b)
        for part, f in self.group_part('water pump', lambda: water.pump_parts(self.water_pump)):
            g.put(part, f)
        self._joint(g, self.water_pump.case, self.water_pump.at)
        self._joint(g, self.T.mount)
        for pipe, ports, ends in self.group_part('water pipes', lambda: lines.water_pipes(S, P, self.water_pump, self.H)):
            g.put(pipe)
            self._port(g, *ports)
            for e in ends:
                g.put(water.elbow_ring(), e.at @ at(0, 0, 0.03))
                self._joint(g, e.joint)

    def _put_oil(self, g, turned):
        S, P = self.S, self.P
        for part, f in self.group_part('filter', self.filter.pieces):
            g.put(part, f)
        self._joint(g, self.filter.lid)
        self._port(g, P.oil_in)
        late = Group('turbo_oil_group', 'Oil lines of the turbochargers')
        for pipe, ports in self.group_part('oil pipes', lambda: lines.oil_pipes(S, P, self.oil_pump, self.filter, self.pipes.turbo, self.turbo)):
            h = late if pipe.name.startswith('turbo') else g
            h.put(pipe)
            self._port(h, *ports)
        g.put(late, name='turbos')

    def _put_wires(self, g, turned):
        rest, early = self.group_part('wiring', self._wiring)
        first = Group('injector_wires', 'Wires of the injectors')
        for group, pieces in ((first, early), (g, rest)):
            for part, f in pieces:
                group.put(part, f)
        g.put(first, name='injectors')

    def _wiring(self) -> tuple:
        """A bundle for every bank with a branch to each coil, and the sensors; and one for the injectors, which goes on before the pipes of the air cover it."""
        S, out, early = self.S, [], []
        coil, plug = self._still['coil'], self.group_part('connector', misc.connector)
        inj = self.kind(fuel.injector, S)
        lead = self.group_part('coil lead', misc.coil_lead)
        for m, H in enumerate(self.H):
            b = S.bank(m) @ at(0, S.deck, 0)
            _, y, q = coil.meta['plug']
            high = y + misc.OVER
            out.append((misc.trunk(f'coil_loom_{m + 1}', [(b @ np.array([0, high, z, 1]))[:3] for z in (H.z[0] + q + 24.0, H.z[-1] + q + 70.0)], 4.0, f'wiring of the coils, bank {m + 1}', 4 * S.rows), EYE))
            for z in H.z:
                out.append((plug, b @ frame((0, y, z + q), (0, 0, 1), (0, 1, 0))))
                out.append((lead, b @ frame((0, y, z + q + 24.0), (0, 0, 1), (0, 1, 0))))
            for z in H.z:
                f = b @ head.injector_place(S, H, z) @ turn('Z', fuel.PLUG_TURN * H.side) @ inj.meta['plug']
                early.append((plug, frame(f[:3, 3], f[:3, 0], (0, 0, 1))))
            ends = sorted((q[:3, 3] + 24.0 * q[:3, 2] for part, q in early[-len(H.z):]), key=lambda e: e[2])
            way, aside = f[:3, 0], np.array([*INJECTOR_LOOM[m], 0.0])
            early.append((misc.trunk(f'injector_loom_{m + 1}', [ends[0] + 7.0 * way + aside - (0, 0, 6), ends[-1] + 7.0 * way + aside + (0, 0, 60)], 3.2, f'wiring of the injectors, bank {m + 1}', 2 * S.rows), EYE))
            branch = misc.branch(f'injector_lead_{m + 1}', [0.02 * way, 7.0 * way, 7.0 * way + (1.0 - 3.18 / np.linalg.norm(aside)) * aside], f'lead of an injector, bank {m + 1}')
            early += [(branch, at(*e)) for e in ends]
        for b in self.sensors():
            out += b.pieces()
        return out, early

    def sensors(self) -> list:
        out = [*self.T.sensors, *[B.sensor for B in self.boxes], self.filter.sensor]
        for k in ('left', 'right'):
            out += hot.gas_sensors(self.pipes, k)
        out += [p.meta['sensor'] for p, *_ in self.group_part('water pipes', lambda: lines.water_pipes(self.S, self.P, self.water_pump, self.H)) if 'sensor' in p.meta]
        return out
