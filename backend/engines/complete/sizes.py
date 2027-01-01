"""Every number that the parts are drawn from: what the evolved engine gives (bore, loads, valves, times) and what follows from it, mm, N, MPa and degrees.

``given`` takes the plain numbers out of a proven engine. ``Sizes`` works out the rest once, so that two parts that meet use the same number. Anything that is a choice and not a result
stands here with its reason."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .. import motion
from ..layout import Layout, turning

LEAN = 9.5  # degrees of the valves from the bore: the largest that keeps heads of 31 mm on a flat roof inside an 81 mm bore with a plug between them


def given(q: Layout, found: dict, *, rpm_top: float, fuel_bar: float = 350.0) -> dict:
    """Plain numbers of a proven engine, SI turned into mm: all that this package needs to know of it."""
    def one(x):
        return float(np.ravel(x)[0])
    s, e, c = found['sized'], found['chamber'], found['cycle']
    t = turning(q)
    out = {k: one(s[k]) * 1e3 for k in ('pin', 'main', 'web', 'main_width', 'pin_width', 'rod_width', 'wrist', 'pitch', 'deck', 'height', 'skirt', 'foot', 'swing', 'tip', 'length', 'fillet')}
    out.update({k: one(e[k]) * 1e3 for k in ('bore', 'stroke', 'rod', 'valve_in', 'valve_ex', 'lift_in', 'lift_ex', 'pipe_in', 'pipe_ex', 'length_in', 'length_ex')})
    out.update({k: one(e[k]) for k in ('ratio', 'open_in', 'open_ex', 'mid_in', 'mid_ex', 'p_plenum', 'T_plenum')})
    out.update(shank=one(s['shank']) * 1e6, pull=one(s['pull']), push=one(s['push']), piston_kg=one(s['one_piston']), rod_kg=one(s['one_rod']), p_max=one(c['p_max']) / 1e5, rpm=one(found['rpm']), rpm_top=rpm_top,
               power=one(found['power']), torque=one(found['torque']), air=one(found['air']), fuel=one(found['fuel_kg_s']), T_exhaust=one(c['T_exhaust']), p_exhaust=one(c['p_exhaust']) / 1e5, fuel_bar=fuel_bar,
               crown=one(found['metal']['crown_thick']) * 1e3, layout=q.record(), throws=list(t.throws), fires=list(t.fires), dirs=[float(x) for x in q.directions()],
               weights={k: one(x) for k, x in found['weight'].items()})
    return out


@dataclass
class Sizes:
    g: dict
    v: dict = field(default_factory=dict)

    def __getattr__(self, name):
        for d in (self.__dict__.get('v', {}), self.__dict__.get('g', {})):
            if name in d:
                return d[name]
        raise AttributeError(name)

    def __post_init__(self):
        g, v = self.g, self.v
        rows, spokes = g['layout']['rows'], g['layout']['spokes']
        if g['layout']['kind'] != 'crank' or g['layout']['shafts'] != 1 or spokes != 3:
            raise ValueError('Drawn complete are engines with one shaft and three banks, because the pipes, turbochargers and pumps are laid out round three; other layouts need a layout of these of their own')
        v.update(rows=rows, spokes=spokes, n=rows * spokes, R=g['bore'] / 2, r=g['stroke'] / 2)
        v['throw_z'] = [(k - (rows - 1) / 2) * g['pitch'] for k in range(rows)]
        v['main_z'] = [(k - rows / 2) * g['pitch'] for k in range(rows + 1)]
        v['part'] = [(m - (spokes - 1) / 2) * g['rod_width'] * 1.06 for m in range(spokes)]  # of the rods beside each other on a pin
        # crankshaft and its bearings
        v.update(pin_r=g['pin'] / 2, main_r=g['main'] / 2)
        v['main_gap'], v['pin_gap'] = 0.0005 * g['main'], 0.0005 * g['pin']  # of the oil film all round: half a thousandth of the diameter, as racing engines have it
        v['main_wall'], v['pin_wall'] = 2.2, 1.8  # of the shells
        v['main_house'] = v['main_r'] + v['main_gap'] + v['main_wall']
        v['pin_house'] = v['pin_r'] + v['pin_gap'] + v['pin_wall']
        v['bulk'] = round(g['main_width'] - 4.6 - 0.12, 2)  # thickness of a bulkhead: the middle one has a thrust washer of 2.3 mm on both sides and 0.12 mm of play
        v['web_pin'], v['web_main'] = v['pin_r'] + g['fillet'] + 2.0, v['main_r'] + g['fillet'] + 1.5
        # cylinder
        v['liner_wall'], v['jacket'], v['outer_wall'] = 3.0, 4.0, 4.5
        v['liner_r'] = v['R'] + v['liner_wall']
        v['jacket_r'] = v['liner_r'] + v['jacket']
        v['half'] = round(v['jacket_r'] + v['outer_wall'], 1)  # half the width of a bank
        v['stud_u'] = 42.0 * g['bore'] / 81.305
        # combustion chamber
        v['gasket'] = 1.0
        v['tan'] = math.tan(math.radians(LEAN))
        v['valve_u'], v['valve_z'] = 0.4085 * v['R'], 0.4182 * v['R']  # where the axes of the valves go through the roof
        v['roof_y'] = v['tan'] * (v['R'] - v['valve_u'])
        v['stem'] = 5.5
        for k in ('in', 'ex'):
            v[f'seat_{k}'] = g[f'valve_{k}'] / 2 + 0.7
        valleys = spokes - 1  # the pipes: air comes in through the last valley between two banks, gas leaves through the one before it, and so on in turn
        kinds = ['in' if (valleys - 1 - k) % 2 == 0 else 'ex' for k in range(valleys)]
        v['inlet'] = [1 if not kinds else ((1 if kinds[m] == 'in' else -1) if m < valleys else (-1 if kinds[m - 1] == 'in' else 1)) for m in range(spokes)]  # the side of each bank on which its air comes in
        self._train()
        self._ends()
        turned = np.arange(-120, 121, 0.5)
        drop = self.r + self.rod - self.piston(turned + self.dirs[0] - self.throws[0], 0, 0)
        for k, room in (('in', 1.0), ('ex', 1.3)):  # mm between an open valve and the crown near the top: usual for racing engines with chains or gears to their cams
            v[f'pocket_{k}'] = float(np.max(self.lift(k, turned + 360) - drop * math.cos(math.radians(LEAN)))) + room

        v['dome'] = self._dome()

    def _dome(self) -> float:
        """How high the crown has to stand in its middle for the compression that the search chose: 0 when a flat one is high enough already."""
        g, v, R = self.g, self.v, self.R
        x, z = (q.ravel() for q in np.meshgrid(*[np.linspace(-R, R, 241)[1:] - R / 240] * 2, indexing='ij'))
        inside = np.hypot(x, z) < R
        x, z = x[inside], z[inside]
        roof = v['gasket'] + v['tan'] * (R - np.abs(x))
        cell = (2 * R / 240) ** 2
        run = R - 4.5
        want = math.pi * R * R * g['stroke'] / (g['ratio'] - 1)
        more = 480.0 * (g['bore'] / 81.305) ** 3  # round the plug and the injector and above the first ring: measured on a drawn engine

        def room(dome):
            crown = np.where(np.hypot(x, z) < run + 0.6, np.clip((run - np.abs(x)) * v['tan'], 0, dome), 0.0)
            for kind, side in (('in', 1), ('ex', -1)):
                for q in (-v['valve_z'], v['valve_z']):
                    m = self.valve(kind, side, q)
                    n, o = m[:3, 2], m[:3, 3] - v[f'pocket_{kind}'] * m[:3, 2]
                    floor = o[1] - ((x - o[0]) * n[0] + (z - o[2]) * n[2]) / n[1]
                    p = np.stack([x, floor, z]) - o[:, None]
                    crown = np.where((p * p).sum(0) < (g[f'valve_{kind}'] / 2 + 1.6) ** 2, np.minimum(crown, floor), crown)
            return float((roof - crown).sum() * cell) + more
        low, high = 0.0, v['roof_y'] + v['tan'] * v['valve_u']
        if room(low) <= want:
            return 0.0
        for _ in range(40):
            middle = (low + high) / 2
            low, high = (middle, high) if room(middle) > want else (low, middle)
        return round((low + high) / 2, 3)

    def _train(self):
        """The valve train in the plane of a valve: ``t`` outward from its axis, ``s`` up along it from the roof."""
        g, v = self.g, self.v
        v['tip_s'] = 69.5  # top of the stem: seat, port, guide, seal, the stroke of the air spring, and the finger that dips into the spring's sleeve when the valve is open
        v['tip_r'], v['arm'], v['cam_t'], v['cam_base'] = 6.0, 30.0, 11.0, 12.0
        v['pad_r'], v['pad_top'] = 14.0, 3.0  # radius of the finger's pad under the cam, and how high it stands over the middle of the finger's tip
        for k in ('in', 'ex'):
            lift = g[f'lift_{k}']
            v[f'pivot_{k}'] = (v['arm'], v['tip_s'] + v['tip_r'] - lift / 2)  # so that the tip swings evenly about the stem's axis
        v['cam_journal'], v['cam_nose'], v['cam_flange'], v['cam_bolts_r'], v['finger_shaft'] = 12.0, 12.0, 17.0, 12.8, 4.48
        v['cam_reach'] = 21.5  # the farthest that a nose may stand from the cam's middle; ``cams.lobe`` says how far it does
        v['cam_s'] = v['tip_s'] + v['tip_r'] + v['pad_top'] + v['cam_base']

    def _ends(self):
        g, v = self.g, self.v
        inner = v['throw_z'][-1] + max(map(abs, v['part'])) + 46.0 + 10.5  # the last stud stands 46 mm from its bore, with metal round it
        v['face'] = round(max(inner, v['main_z'][-1] + g['main_width'] / 2 + 1.5), 1)  # front (-) and rear (+) face of block and heads
        v['stud_end'] = 46.0
        v['nose_r'], v['nose_long'] = 20.0, 6.0
        v['gear_bolts_r'] = 26.5
        v['flange_r'], v['flange_thick'], v['wheel_bolts_r'] = 42.0 * g['main'] / 68.679, 10.0, 29.0 * g['main'] / 68.679

    # ---------------------------------------------------------------- where things are
    def bank(self, m: int) -> np.ndarray:
        """The frame of a bank: X across it (``u``), Y out along its bores (``v``), Z along the shaft; its origin on the shaft."""
        a = math.radians(self.dirs[m])
        out = np.eye(4)
        out[:3, 0], out[:3, 1] = (math.cos(a), -math.sin(a), 0), (math.sin(a), math.cos(a), 0)
        return out

    def valve(self, kind, side, z) -> np.ndarray:
        """The frame of a valve in the frame of its cylinder (origin on the bore's axis at the deck): Z up along the stem, X outward, origin where the axis goes through the roof.
        ``side``: +1 when it stands on the side of +u. y counts from the deck of the block."""
        a = math.radians(LEAN)
        way = (side * math.sin(a), math.cos(a), 0)
        m = np.eye(4)
        m[:3, 2], m[:3, 0], m[:3, 3] = way, (side * math.cos(a), -math.sin(a), 0), (side * self.valve_u, self.gasket + self.roof_y, z)
        m[:3, 1] = np.cross(m[:3, 2], m[:3, 0])
        return m

    def bores(self, m: int) -> list:
        """z of the bores of a bank."""
        return [z + self.part[m] for z in self.throw_z]

    def studs(self, m: int) -> list:
        """z of the rows of head studs of a bank."""
        b = self.bores(m)
        return [b[0] - self.stud_end] + [(p + q) / 2 for p, q in zip(b, b[1:])] + [b[-1] + self.stud_end]

    def fires_at(self, row: int, m: int) -> float:
        return self.fires[row * self.spokes + m]

    # ---------------------------------------------------------------- motions, degrees of the shaft
    def piston(self, turned, row, m):
        """How far up its bore a piston's pin stands from the shaft."""
        a = np.radians(np.asarray(turned, float) + self.throws[row] - self.dirs[m])
        return self.r * np.cos(a) + np.sqrt(self.rod**2 - (self.r * np.sin(a)) ** 2)

    def lift(self, kind, after):
        """Lift of a valve ``after`` degrees from the firing top."""
        middle = 360 + self.mid_in if kind == 'in' else 360 - self.mid_ex  # the simulator counts from the top between the strokes
        away = (np.asarray(after, float) - middle + 360) % 720 - 360
        return self.g[f'lift_{kind}'] * motion.lift_shape(away / (self.g[f'open_{kind}'] / 2))
