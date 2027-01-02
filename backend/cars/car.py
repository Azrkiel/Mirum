"""One whole car: from a plan and some 60 open numbers to where every part is, what it weighs, and what it asks of its neighbours.

The numbers are mostly *extras*: how much longer, higher or wider than the least that people, engine, wheels and crash need. So a random car is odd, but it is a car. ``Built`` holds everything that follows
from the numbers; ``judge.py`` drives it and holds it against its limits. Metres, kilograms, x from the nose, z from the road."""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass, field, fields, replace
from functools import cached_property

import numpy as np

from . import carbon, electric, motor
from .shape import Canopy, Fender, Lines, Shell
from .tyres import G, MAKES, Make, Tyre

INCH = 0.0254
PLACES = ('middle', 'front', 'rear', 'both', 'pair')
SEATS = ('side', 'stagger', 'line')
ALONE = 'one'  # one seat in the middle: only for who asks for it, so that a search for a car for two does not save the passenger


@dataclass(frozen=True)
class Plan:
    """What cannot be changed a little."""
    engine: motor.Engine
    place: str = 'middle'  # behind the people; in front of them; behind the rear axle; one at each end; two side by side behind the people
    seats: str = 'side'  # two next to each other; one a little behind; one behind the other; or one seat alone
    drive: str = 'rear'  # or all
    fan: bool = False  # sucks air from under a skirt
    hybrid: bool = False  # electric motors, a generator on every turbocharger's shaft and a battery
    motors: str = 'front'  # of a hybrid: one at each front wheel; one at the gearbox; all three
    pack: str = 'back'  # its battery: between the seats and the tank; or in two halves under the knees
    tyres: str = 'car'  # what it stands on: one of ``tyres.MAKES``
    carbon: bool = False  # what is still of metal and need not be: ``carbon.swaps``
    straight: bool = False  # open pipes behind the turbochargers: no catalysts, no silencer
    dam: bool = False  # of a car with a fan: a wall under the nose that slides on the road as the skirts do, so that the wind cannot push the nose up
    race: bool = False  # for closed tracks and records alone: nothing for comfort, light or rain, plastic for glass, a lid for doors, and fuel for a run in place of a journey
    passenger: bool = False  # it keeps its limits with somebody in the second seat too. Its times stay those of the driver alone
    lag: bool = False  # of a hybrid: laps and sprints wait for the turbochargers as their wheels, turbines and motors let them (``turbo``). Without it they give full power at once, which flatters a car with large ones by seconds a lap

    @property
    def engines(self) -> int:
        return 2 if self.place in ('both', 'pair') else 1

    @property
    def narrow(self) -> bool:
        """Who drives sits in the middle."""
        return self.seats in ('line', ALONE)

    def words(self) -> str:
        where = {'middle': 'behind the seats', 'front': 'in front of the seats', 'rear': 'behind the rear axle', 'both': 'one at each end', 'pair': 'two side by side behind the seats'}[self.place]
        seats = {'side': 'seats side by side', 'stagger': 'staggered seats', 'line': 'seats in line', ALONE: 'one seat'}[self.seats]
        return f'{self.engine.card["name"]} {where}, {seats}, {"all four wheels" if self.drive == "all" else "rear wheels"} driven' + (', fan' + (' and a wall under the nose' if self.dam else '') if self.fan else '') + (', hybrid with ' + {'front': 'motors at the front wheels', 'gearbox': 'a motor at the gearbox', 'both': 'motors at the front wheels and at the gearbox'}[self.motors] + {'back': ', battery behind the seats', 'knees': ', battery under the knees'}[self.pack] if self.hybrid else '') + (', open exhaust pipes' if self.straight else '') + (', turbochargers that take their time' if self.hybrid and self.lag else '') + (', carbon wherever it holds' if self.carbon else '') + (', for the track alone' if self.race else '') + (f', on {MAKES[self.tyres].words}' if self.tyres != 'car' else '')


# (name, low, high, in words)
OPEN = (
    ('lean', 22, 66, 'backs lean back, degrees from upright'),
    ('feet', 0.62, 1.30, 'pedals behind the nose'), ('axle', -0.42, 0.42, 'front axle behind the pedals'), ('slack', 0.0, 0.40, 'free length between engine and rear axle'), ('tail', 0.50, 1.50, 'body behind the rear axle'),
    ('wide', 1.78, 2.08, 'width over the wheels'), ('front_tyre', 0.225, 0.405, 'width of a front tyre'), ('rear_tyre', 0.265, 0.405, 'width of a rear tyre'), ('front_wheel', 0.62, 0.74, 'front tyre across'), ('rear_wheel', 0.66, 0.78, 'rear tyre across'),
    # skin
    ('ride', 0.045, 0.095, 'floor above the road, front'), ('rake', 0.0, 0.050, 'floor higher at the rear by'), ('lip', 0.0, 0.16, 'floor higher at the nose by'), ('throat', 0.0, 1.0, 'where the diffuser starts'), ('diffuser', 0.0, 15.0, 'diffuser for the track, degrees'),
    ('diffuser_fast', 0.0, 9.0, 'diffuser for top speed, degrees'),
    ('tip', 0.08, 0.42, 'height of the nose\'s tip'), ('nose_wide', 0.45, 1.0, 'width half way to the front axle'), ('waist', 0.0, 1.0, 'width between the wheels'), ('tail_wide', 0.40, 1.0, 'width of the tail'),
    ('nose_top', 0.0, 0.22, 'hood above what is under it'), ('cowl', 0.0, 0.36, 'body at the windscreen'), ('deck', 0.0, 0.20, 'body over the engine'), ('tail_top', -0.35, 0.2, 'tail against the deck'),
    ('wide_front', 0.0, 1.0, 'height of the widest line, front'), ('wide_mid', 0.0, 1.0, 'the same, middle'), ('wide_rear', 0.0, 1.0, 'the same, rear'), ('round_front', 2.0, 4.0, 'fullness above, front'), ('round_rear', 2.0, 4.0, 'fullness above, rear'), ('square', 3.0, 7.0, 'fullness below'),
    ('glass', 0.0, 1.0, 'windscreen starts'), ('roof', 0.0, 0.10, 'roof above the heads'), ('canopy_end', 0.0, 1.0, 'canopy ends'), ('canopy_wide', 0.0, 0.16, 'canopy wider than needed'), ('canopy_tail', 0.25, 1.0, 'canopy narrows to'), ('canopy_round', 1.9, 3.0, 'canopy fullness'),
    ('fender_front', 0.0, 0.10, 'front fender above the tyre'), ('fender_rear', 0.0, 0.14, 'rear fender above the tyre'), ('front_in', 0.0, 0.14, 'front fender towards the middle'), ('rear_in', 0.0, 0.16, 'rear fender towards the middle'),
    ('front_ahead', 0.0, 1.0, 'front fender runs out ahead'), ('front_behind', 0.0, 1.0, 'and behind'), ('rear_ahead', 0.0, 1.0, 'rear fender runs out ahead'), ('rear_behind', 0.0, 1.0, 'and behind'),
    # what presses it down
    ('span', 0.3, 1.0, 'wing over the width'), ('chord', 0.12, 0.46, 'depth of the wing'), ('above', 0.06, 0.40, 'wing above the tail'), ('lift', 0.0, 2.4, 'lift coefficient of the wing on the track'), ('flap', 0.0, 0.40, 'm2 of downforce area from flaps at the nose'),
    ('lift_fast', 0.0, 1.2, 'lift coefficient of the wing for top speed'), ('flap_fast', 0.0, 0.30, 'm2 from the flaps for top speed'),
    ('fin', 0.0, 0.70, 'm2 of upright fin at the tail'), ('suck', 0.0, 45.0, 'kN that the fan presses down with'), ('suck_front', 0.35, 0.60, 'share of that on the front axle'),
    # the rest
    ('radiator', 0.25, 1.30, 'm2 of radiator'), ('cooler', 0.10, 0.80, 'm2 of charge cooler'), ('grille', 0.15, 0.9, 'openings over the face behind them'), ('tank', 20, 120, 'litres'),
    ('front_disc', 0.34, 0.48, 'front brake disc across'), ('rear_disc', 0.32, 0.48, 'rear brake disc across'), ('front_thick', 0.030, 0.06, 'front disc, thick'), ('rear_thick', 0.026, 0.06, 'rear disc, thick'),
    ('stiff_front', 1.6, 6.5, 'front springs, own frequency in Hz'), ('stiff_rear', 1.6, 6.5, 'rear springs, own frequency in Hz'), ('roll_front', 0.35, 0.72, 'share of the roll stiffness in front'),
    ('sill', 0.20, 0.42, 'height of the sills'), ('sill_wide', 0.09, 0.20, 'width of the sills'), ('ply', 0.8, 3.0, 'mm of carbon on each face of the tub'),
    ('first', 82, 125, 'km/h in first gear'), ('over', 1.00, 1.16, 'top gear, over 530 km/h at the greatest power'), ('split', 0.10, 0.45, 'share of the push that can go to the front'),
    ('motors', 60, 1100, 'kW of motors in front'), ('battery', 0.2, 12.0, 'kWh'),
    ('brake_air', 0.0, 0.25, 'm2 of openings that blow air through the four brake discs, shut for top speed'),
    ('motor_rear', 40, 600, 'kW of the motor at the gearbox'), ('motors_to', 250, 560, 'km/h up to which the front motors turn along'), ('harvest', 0.0, 1.0, 'how much electricity the exhaust makes, of the most that the engine can bear'), ('chill', 0.03, 0.50, 'm2 of radiator for battery, motors and inverters'),
    ('keel', 0.0, 1.0, 'wall under the nose: a bow from the middle of the nose to the width of the fan\'s chamber (0), or along the skin and the wheels (1)'),
    ('small_turbines', 0.0, 0.70, 'turbines smaller than the engine was made with, by this share of their throats'), ('shaft_motor', 0.0, 110.0, 'kW of motor on the shaft of each turbocharger'), ('shaft_back', 0.0, 1.0, 'share of that which it gives back as a generator'), ('shaft_hold', 0.0, 0.95, 'of its greatest speed that it keeps the shaft at when the driver brakes'),
)
NAMES = tuple(r[0] for r in OPEN)
NEWER = ('motor_rear', 'motors_to', 'harvest', 'chill', 'keel', 'small_turbines', 'shaft_motor', 'shaft_back', 'shaft_hold')  # cars that were saved before there were hybrids of this kind, walls under the nose, or motors on the turbochargers, do not have them
# What the ranges were until January 2027. The best cars stood at their ends, where habit had set them and not physics
BEFORE = {'lean': (32, 66), 'tip': (0.16, 0.42), 'cowl': (0.0, 0.25), 'tail_top': (-0.35, 0.10), 'span': (0.55, 1.0), 'lift_fast': (0.0, 0.8), 'grille': (0.15, 0.80), 'front_disc': (0.34, 0.44), 'rear_disc': (0.32, 0.44), 'front_thick': (0.030, 0.046), 'rear_thick': (0.026, 0.044), 'battery': (0.6, 12.0), 'brake_air': (0.0, 0.10), 'canopy_tail': (0.25, 0.9)}
LOW, HIGH = np.array([r[1] for r in OPEN], float), np.array([r[2] for r in OPEN], float)

# People: tall adults (1.88 m) with helmets
HIP, SPINE, HEAD, LEG = 0.10, 0.60, 0.155, 0.96  # m: hip point above the floor, hip to the base of the head, half a helmet, hip to pedals
SIDE = {'side': 0.285, 'stagger': 0.235, 'line': 0.0, ALONE: 0.0}
PERSON = 75.0  # kg of one person with a helmet
BACK = {'side': 0.0, 'stagger': 0.30, 'line': 0.86, ALONE: 0.0}  # the second person sits further back
RACK, RACKS = -0.115, tuple(k * s / 1e3 for s in (-1, 1) for k in range(90, 171, 10))  # m: the steering rack ahead of the front axle or behind it
FLOOR = 0.037  # m of tub and floor under the people
BEHIND = 0.085  # m from the turbochargers of a drawn engine to the rear axle: the half shaft's joint and the front leg of a wishbone
TRAVEL = 0.055  # m that a wheel goes up into its arch
GAP = 0.020  # m between a tyre and its arch
LOCK, BUMP = 28.0, 0.050  # degrees that a front wheel turns either way, and m that any wheel can rise before its stop: all of it under a whole skin
FORGOTTEN = 0.20  # on every part but engine, gearbox and tyres: brackets, sealing, sound, joints. With it this sum gives the weight of the GMA T.50
CLEAR = 0.03  # m of air between a part and the skin or its neighbour


def decode(u) -> dict:
    return dict(zip(NAMES, map(float, LOW + (HIGH - LOW) * np.clip(np.asarray(u, float), 0, 1))))


def encode(v: dict) -> np.ndarray:
    return (np.array([v[n] for n in NAMES]) - LOW) / (HIGH - LOW)


def moved(u, ranges: dict | None = None) -> np.ndarray:
    """Numbers in the unit cube of other ranges, as a search of that time kept them, in the cube of today. ``ranges``: {name: (low, high)}; None: those before January 2027."""
    ranges = BEFORE if ranges is None else ranges
    low, high = (np.array([ranges.get(r[0], r[1:3])[k] for r in OPEN], float) for k in (0, 1))
    return np.clip((low + (high - low) * np.clip(np.asarray(u, float), 0, 1) - LOW) / (HIGH - LOW), 0, 1)


def tyre_of(width, outer) -> Tyre:
    """On the largest wheel, in whole inches, that leaves 75 mm of side wall."""
    return Tyre(width, outer, np.floor((outer - 0.150) / INCH) * INCH)


@dataclass(frozen=True)
class Part:
    name: str
    kg: float
    x: float
    z: float
    group: str = 'body'
    y: float = 0.0
    how: str = 'sized'  # designed, sized or stand-in


@dataclass(frozen=True)
class Box:
    """Room that a part needs: two corners. ``both``: also on the other side of the car."""
    name: str
    x: tuple
    y: tuple
    z: tuple
    both: bool = False

    def corners(self):
        n = 3
        g = np.stack(np.meshgrid(np.linspace(*self.x, n), np.linspace(*self.y, n), np.linspace(*self.z, n), indexing='ij'), axis=-1).reshape(-1, 3)
        return g


@dataclass
class Built:
    plan: Plan
    v: dict
    ply_gears: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- the engine and its places
    @cached_property
    def card(self) -> dict:
        c = self.plan.engine.card
        if self.plan.hybrid or self.plan.straight:
            c = motor.harvested(c, self.v['harvest'] if self.plan.hybrid and not self.plan.lag else 0.0, self.plan.straight)
        if self.plan.hybrid and self.plan.lag and c.get('map'):
            from . import turbo
            c = turbo.fitted(c, self.v, self.plan.straight)
        return c

    @cached_property
    def electric(self) -> dict:
        return electric.equip(self)

    @property
    def make(self) -> Make:
        return MAKES[self.plan.tyres]

    @cached_property
    def tyres(self) -> tuple[Tyre, Tyre]:
        v = self.v
        if self.make.size:
            return (tyre_of(*self.make.size),) * 2
        return tyre_of(v['front_tyre'], v['front_wheel']), tyre_of(v['rear_tyre'], v['rear_wheel'])

    @cached_property
    def at(self) -> dict:
        """Where everything is along the car, and how high."""
        v, p, c = self.v, self.plan, self.card
        lean = np.radians(v['lean'])
        long, wide = c['length'], c['width'] + (0.16 if c['turbo'] else 0.0)
        tall = c['tall'] + 0.13  # with the intake
        drawn = c.get('drawn')  # an engine with every part drawn tells what it really takes
        below = c['below']
        if drawn:
            wide, tall, below = max(wide, 2 * drawn['half']), drawn['below'] + drawn['above'], drawn['below']
        if p.place == 'pair':
            wide = 2 * wide + 0.05
        out = {'engine_long': long, 'engine_wide': wide, 'engine_tall': tall}
        feet = v['feet']
        if p.place in ('front', 'both'):  # nose, crush space, engine, clutch, feet
            out['front_engine'] = (0.50 + 0.6 * (feet - 0.62), 0.50 + 0.6 * (feet - 0.62) + long)
            feet = out['front_engine'][1] + 0.19  # the shaft to the gearbox, and the steering rack under it
        hip = feet + LEG
        back = BACK[p.seats]
        head = hip + SPINE * np.sin(lean) - 0.03  # the neck bends forwards
        wall = hip + back + SPINE * np.sin(lean) + 0.13  # the wall behind the people
        tank_long = max(v['tank'] / 1e3 / (1.05 * 0.40), 0.10)
        e = self.electric
        slab = max(e['pack']['litres'] / 1e3 / (1.05 * 0.40) * 1.08 + 0.012, 0.06) if e and p.pack == 'back' else 0.0  # the traction battery stands between the seats and the tank, with an arch for what passes under it
        out['pack'] = (wall + 0.01, wall + 0.01 + slab)
        wall_ = wall
        wall = wall + slab
        ahead = 0.055  # water and oil go in here
        if drawn:  # a drawn engine has its pumps in front of its face; the tank has a pocket for them as deep as it can, and is longer by what that takes. Between tank and face the pipes still need their way
            pocket = float(np.clip(min(drawn['ahead'] + 0.010 - ahead, tank_long - 0.05), 0.0, None))
            out['pocket'] = pocket
            tank_long += pocket * drawn['pocket'] / (1.05 * 0.40)
            ahead = drawn['ahead'] + 0.010 - pocket
        after = wall + tank_long + ahead
        front = feet + v['axle']
        if p.place in ('middle', 'pair', 'both'):
            out['rear_engine'] = (after, after + long)
            rear = after + long + 0.19 + v['slack']  # the clutch and the differential come before the axle, the gears behind it
            box = (after + long, rear + 0.40)
        elif p.place == 'rear':
            rear = after + 0.44 + v['slack']
            out['rear_engine'] = (rear + 0.17, rear + 0.17 + long)
            box = (after, rear + 0.17)
        else:
            rear = after + 0.46 + v['slack']
            box = (after, rear + 0.20)
        if e.get('rear'):  # the motor at the gearbox makes it longer
            out['mate'] = electric.around(v['motor_rear'], 0.150 if p.place == 'front' else below + 0.012)
            more = out['mate'][1] + 0.014
            rear += more
            box = (box[0], box[1] + more)
            if p.place == 'rear':
                out['rear_engine'] = tuple(x + more for x in out['rear_engine'])
        if drawn and p.place == 'middle':  # half shafts and wishbones pass behind its turbochargers
            more = max(after + long + drawn['behind'] + BEHIND - rear, 0.0)
            rear, box = rear + more, (box[0], box[1] + more)
        tank_at, wall = (wall + 0.01, wall + 0.01 + tank_long), wall_
        end = rear + v['tail']
        under = lambda x: v['ride'] + v['rake'] * float(np.clip((x - front) / (rear - front), 0, 1))  # noqa: E731
        floor = under(wall) + FLOOR  # the car's underside rises to the rear, and the tub lies level on its highest place
        eyes = floor + HIP + SPINE * np.cos(lean) + 0.145
        shaft = max(under(out[k][1]) for k in ('front_engine', 'rear_engine') if k in out) + 0.022 + below  # the crankshaft above the road
        # the steering rack lies ahead of the feet; with the engine in front, ahead of that or between the two
        free = [(0.10, feet - 0.12)]
        if 'front_engine' in out:
            free = [(0.10, out['front_engine'][0] - 0.045), (out['front_engine'][1] + 0.066, feet - 0.115)]
        clear = electric.radius(v['motors']) + 0.035 if e.get('front') else 0.0  # motors at the front axle push it away
        found = [(max(lo - q, q - hi, 0.0), abs(d - RACK), d) for d in (RACK, *RACKS) if abs(d) >= clear for q in (front + d,) for lo, hi in free]
        short, _, rack = min(found)
        f, up = self.tyres[0], 0.0
        if 'front_engine' in out and front + rack > out['front_engine'][1]:  # there it passes over the shaft to the gearbox, or well under it
            low = f.rolling - 0.31 * f.rim + 0.062
            up = shaft + 0.085 - low if shaft - low < 0.085 else 0.0
            short = max(short, up - 0.16)
        out.update(rack=rack, rack_short=short, rack_up=max(up, 0.0))
        out.update(floor=floor, feet=feet, hip=hip, head=head, eyes=eyes, top=eyes + HEAD, wall=wall, tank=tank_at, gearbox=box, front=front, rear=rear, end=end, wheelbase=rear - front, shaft=shaft, second=back)
        return out

    # ---------------------------------------------------------------- the skin
    @cached_property
    def half(self) -> float:
        return self.v['wide'] / 2

    @cached_property
    def tracks(self) -> tuple[float, float]:
        """m between the middles of the tyres."""
        f, r = self.tyres
        return self.v['wide'] - f.width - 0.03, self.v['wide'] - r.width - 0.03

    def floor_at(self, x, fast=False):
        """Height of the underside, for the track or for top speed (the car stands 20 mm higher and the diffuser is folded up)."""
        v, a = self.v, self.at
        lift = 0.020 if fast else 0.0
        start = a['wall'] + (a['rear'] + 0.10 - a['wall']) * v['throat']
        angle = np.tan(np.radians(v['diffuser_fast'] if fast else v['diffuser']))
        return v['ride'] + lift + v['rake'] * np.clip((np.asarray(x) - a['front']) / a['wheelbase'], 0, 1) + np.clip(np.asarray(x) - start, 0, None) * angle

    def under(self, x, y, fast=False) -> np.ndarray:
        """Height of the skin's underside at ``x`` and ``y`` m from the middle: round a nose it is well above ``floor_at``."""
        x, y = np.broadcast_arrays(np.atleast_1d(np.asarray(x, float)), np.abs(np.asarray(y, float)))
        across, high = self.shell(fast)._outline(np.clip(x, 2e-3, self.at['end'] - 2e-3), 241)
        n = across.shape[1] // 2 + 1  # from the middle below to the widest line
        return np.array([np.interp(b, p[:n], q[:n]) for b, p, q in zip(y, across, high)])

    def shell(self, fast=False) -> Shell:
        return self._shells[bool(fast)]

    @cached_property
    def _shells(self) -> tuple:
        return self._shell(False), self._shell(True)

    def _shell(self, fast) -> Shell:
        v, a, p = self.v, self.at, self.plan
        f, r = self.tyres
        front, rear, end = a['front'], a['rear'], a['end']
        lift = 0.020 if fast else 0.0
        half = self.half + 0.012
        tub = SIDE[p.seats] + 0.27 + v['sill_wide']
        mid = (a['hip'] + a['wall']) / 2
        pod = max(tub + 0.04, 0.60 * half)
        waist = pod + (half - pod) * v['waist']
        nose = max(front * 0.42, 0.16)
        # heights of the hull: never below what is under it
        z0 = lambda x: float(self.floor_at(x, fast))  # noqa: E731
        hood = max(a['floor'] + 0.36, z0(front) + 0.30) + v['nose_top'] + lift  # feet, or the engine below
        if 'front_engine' in a:
            hood = max(hood, v['ride'] + 0.022 + a['engine_tall'] + CLEAR + lift + v['nose_top'])
        cowl = max(a['floor'] + v['sill'] + 0.10, a['floor'] + 0.42) + v['cowl'] + lift
        deck = 0.0
        if 'rear_engine' in a:
            deck = v['ride'] + 0.022 + a['engine_tall'] + CLEAR
        deck = max(deck, 0.50) + v['deck'] + lift
        tail = max(deck + v['tail_top'], z0(end) + 0.16)
        x_deck = min(sum(a.get('rear_engine', (a['wall'], rear))) / 2, end - 0.25)
        x_deck = max(x_deck, mid + 0.45)
        widest = lambda x, top, share: z0(x) + (top - z0(x)) * (0.28 + 0.44 * share)  # noqa: E731
        tip = max(v['tip'] + lift, z0(0) + 0.05)
        lip = v['lip'] * 1.0
        rows_x = sorted({round(rear, 4), round(end, 4)})
        start = a['wall'] + (rear + 0.10 - a['wall']) * v['throat']
        bottom = [(0, tip), (nose, z0(0) + lip), (front, z0(front)), (mid, z0(mid))] + [(x, z0(x)) for x in sorted({round(start, 4), *rows_x}) if x > mid + 0.10]
        bottom = [q for k, q in enumerate(bottom) if k == 0 or q[0] - bottom[k - 1][0] > 0.08]
        lines = Lines(half=((0, 0), (nose, half * (0.55 + 0.45 * v['nose_wide'])), (front, half), (mid, waist), (rear, half), (end, half * v['tail_wide'])),
                      top=((0, tip), (front, hood), (a['hip'] - 0.15, cowl), (x_deck, deck), (end, tail)), bottom=tuple(bottom),
                      wide=((0, tip), (front, widest(front, hood, v['wide_front'])), (mid, widest(mid, cowl, v['wide_mid'])), (rear, widest(rear, deck, v['wide_rear'])), (end, widest(end, tail, v['wide_rear']))),
                      top_power=((0, 2.2), (front, v['round_front']), (rear, v['round_rear']), (end, v['round_rear'])), bottom_power=((0, 2.4), (front, v['square']), (end, v['square'])))
        # canopy: over helmets, with a windscreen no steeper than 60 degrees from the road
        top = a['top'] + 0.045 + v['roof'] + lift
        peak = a['head'] + 0.04 + (0.35 * a['second'] if p.seats == 'line' else 0.5 * a['second'])
        begins = peak - max((top - cowl) * 1.6, 0.55) - 0.75 * v['glass']
        ends = min(peak + 1.0 + a['second'] * 0.5 + 1.8 * v['canopy_end'], end + 0.35)
        ends = max(ends, a['wall'] + 0.45)
        canopy = Canopy(begins, peak, ends, SIDE[p.seats] + 0.24 + v['canopy_wide'], top, v['canopy_round'], v['canopy_tail'])
        fenders = []
        for x, t, over, inner, ahead, behind in ((front, f, v['fender_front'], v['front_in'], v['front_ahead'], v['front_behind']), (rear, r, v['fender_rear'], v['rear_in'], v['rear_ahead'], v['rear_behind'])):
            least = 1.25 * t.outer  # from the axle to where the fender ends: it has to go over the tyre
            wide = t.width / 2 + 0.03 + inner / 2
            fenders.append(Fender(x, half - 0.005 - wide, wide, t.outer + TRAVEL + GAP + 0.015 + over, least * (1 + 0.7 * ahead), least * (1 + 0.9 * behind), 3.2))
        return Shell(end, lines, canopy, tuple(fenders))

    # ---------------------------------------------------------------- the room that every part needs
    @cached_property
    def room(self) -> list[Box]:
        v, a, p = self.v, self.at, self.plan
        r = self.tyres[1]
        z = a['floor']
        out = []
        for n, (side, back) in enumerate(((SIDE[p.seats], 0.0), (-SIDE[p.seats], a['second']))[:1 if p.seats == ALONE else 2]):
            y = 0.0 if p.narrow else side
            name = ('driver', 'passenger')[n]
            lean = np.radians(v['lean'])
            wide = 0.24
            out.append(Box(f'{name}, head', (a['head'] + back - HEAD, a['head'] + back + HEAD), (y - 0.125, y + 0.125), (a['eyes'] - HEAD, a['eyes'] + HEAD)))
            out.append(Box(f'{name}, body', (a['hip'] + back - 0.05, a['hip'] + back + SPINE * np.sin(lean) + 0.10), (y - wide, y + wide), (z, z + HIP + 0.45 * np.cos(lean) + 0.10)))
            legs = 0.17
            if p.seats != 'line' or n == 0:
                out.append(Box(f'{name}, legs', (a['feet'] + back, a['hip'] + back), (y - legs, y + legs), (z, z + 0.36)))
        for key in ('front_engine', 'rear_engine'):
            if key in a:
                out.append(Box(key.replace('_', ' '), a[key], (-a['engine_wide'] / 2, a['engine_wide'] / 2), (v['ride'] + 0.022, v['ride'] + 0.022 + a['engine_tall'])))
        drawn = self.card.get('drawn')
        if drawn and 'rear_engine' in a:  # its turbochargers stand beside the clutch
            x = a['rear_engine'][1]
            out.append(Box('turbochargers', (x, x + drawn['behind']), drawn['turbos'], (a['shaft'] - drawn['turbos_low'], a['shaft'] + drawn['turbos_high']), both=True))
        high = max(a['shaft'] + 0.16, r.rolling + 0.12)
        out.append(Box('gearbox', a['gearbox'], (-0.17, 0.17), (max(min(a['shaft'], r.rolling) - 0.16, v['ride'] + 0.02), high)))
        out.append(Box('tank', a['tank'], (-0.525, 0.525), (z, z + 0.40)))
        e = self.electric
        if e and p.pack == 'back':
            out.append(Box('traction battery', a['pack'], (-0.525, 0.525), (z, z + 0.40)))
        if e.get('front'):
            m, mid = electric.radius(v['motors']), self.tyres[0].outer / 2
            out.append(Box('front motors', (a['front'] - m, a['front'] + m), (-0.13, 0.13), (mid - m, mid + m)))
        t = self.tub
        out.append(Box('sills', (t['wide_from'], a['wall']), (-t['wide'] / 2 - 0.012, t['wide'] / 2 + 0.012), (z - 0.024, z + v['sill'])))
        out.append(Box('front of the tub', (a['feet'] - 0.07, t['wide_from']), (-t['legs'] - 0.012, t['legs'] + 0.012), (z - 0.024, z + 0.38)))
        return out

    @property
    def wing(self) -> bool:
        return max(self.v['lift'], self.v['lift_fast']) > 0.05

    @cached_property
    def pods(self) -> dict:
        """Room at both sides, between the tub and the skin, ahead of the rear wheels: for radiators and coolers with their ducts."""
        a, v = self.at, self.v
        tub = SIDE[self.plan.seats] + 0.27 + v['sill_wide']
        x = np.linspace(a['hip'], a['rear'] - self.tyres[1].outer / 2 - 0.06, 9)
        h = self.shell().hull(x)
        low, high = v['ride'] + 0.03, np.minimum(h['top'], h['wide'] + 0.9 * (h['top'] - h['wide'])) - 0.02
        behind = x > a['wall']  # behind the people the sides are free up to the tank and the engine
        inner = np.where(behind, max(0.55, a['engine_wide'] / 2 + 0.05 if self.plan.place in ('middle', 'pair', 'both') else 0.55), tub)
        deep = np.maximum(h['half'] - 0.02 - inner, 0)
        return {'volume': 2 * float(np.trapezoid(deep * np.maximum(high - low, 0) * 0.90, x)), 'x': float(np.average(x, weights=deep + 1e-6)), 'y': float(np.mean(inner + deep / 2)), 'z': float(np.mean((low + high) / 2)), 'tub': tub}

    # ---------------------------------------------------------------- weight
    @cached_property
    def parts(self) -> list[Part]:
        from engines.car import gearbox_kg
        v, a, p, c = self.v, self.at, self.plan, self.card
        f, r = self.tyres
        n, z = p.engines, a['floor']
        out = []

        def add(name, kg, x, h, group='body', y=0.0, how='sized'):
            out.append(Part(name, float(kg), float(x), float(h), group, float(y), how))
        # engine and driveline
        for key in ('front_engine', 'rear_engine'):
            if key in a:
                each = 2 if p.place == 'pair' else 1
                add('engine' if n == 1 else f'{"front" if key[0] == "f" else "rear"} engine' + ('s' if each == 2 else ''), c['mass'] * each, sum(a[key]) / 2, v['ride'] + 0.022 + 0.5 * a['engine_tall'], 'engine', how='designed')
        torque = c['torque'] * 1.12 * n
        joined = 14.0 if n == 2 else 0.0
        box = sum(a['gearbox']) / 2
        add('gearbox with clutch and rear differential', gearbox_kg(torque) + joined, box, max(a['shaft'], r.rolling), 'driveline')
        add('rear half shafts', 7.0 + 0.004 * torque, a['rear'], r.rolling, 'driveline')
        if p.drive == 'all' or p.place in ('front', 'both'):
            add('shaft along the car', 4.0 + 3.2 * (a['rear'] - a['front']), (a['front'] + a['rear']) / 2, z + 0.22, 'driveline')
        if p.drive == 'all':
            add('front differential and half shafts', 19.0 + 0.012 * torque * v['split'], a['front'], f.rolling, 'driveline')
        # wheels, brakes, suspension
        if v['brake_air'] > 0.002:
            add('brake ducts with their shutters', 1.0 + 60 * v['brake_air'], a['wall'], 0.35, 'brakes')
        for end, t, disc, thick, x, wide in (('front', f, v['front_disc'], v['front_thick'], a['front'], self.tracks[0]), ('rear', r, v['rear_disc'], v['rear_thick'], a['rear'], self.tracks[1])):
            rim = 6.3 * (t.rim * (t.width + 0.02)) / (0.508 * 0.260) * 1.12
            add(f'{end} wheels', 2 * rim, x, t.rolling, 'wheels', how='designed')
            add(f'{end} tyres', 2 * t.mass * self.make.heavy, x, t.rolling, 'wheels')
            add(f'{end} brake discs', 2 * disc_kg(disc, thick), x, t.rolling, 'brakes')
            add(f'{end} calipers and pads', 2 * (4.1 * disc / 0.40 * (1.0 if end == 'front' else 0.85)), x, t.rolling, 'brakes')
            add(f'{end} uprights, hubs and bearings', 2 * 6.3, x, t.rolling, 'suspension', how='designed')
            add(f'{end} wishbones and pushrods', 2 * 3.6, x, t.rolling, 'suspension', how='designed')
            add(f'{end} springs, dampers and roll bar', 2 * 3.5 + 2.2, x + (0.25 if end == 'front' else -0.2), t.rolling + 0.12, 'suspension', how='designed')
        add('steering rack and column', 8.5, a['front'] + 0.1, z + 0.22, 'suspension')
        # chassis
        tub = self.tub
        add('tub', tub['mass'], a['feet'] + 0.60 * (a['wall'] - a['feet']), z + 0.25, 'chassis', how='designed')
        add('roll hoop and roof frame', 9.0, a['wall'] - 0.05, a['top'] - 0.15, 'chassis')
        add('front crash structure', 5.0 + self.crash['front_kg'], a['feet'] * 0.55, z + 0.18, 'chassis')
        add('rear frame and crash structure', 13.0 + self.crash['rear_kg'], a['rear'] + 0.25, z + 0.25, 'chassis')
        # body
        skin = self.shell().sized
        glass = 1.75 if not p.narrow else 1.20 if p.seats == ALONE else 1.45
        middle = a['end'] * 0.52
        add('shell, floor and fenders', max(skin['skin'] - glass - 1.6, 8.0) * 2.35, middle, 0.45 * skin['height'], 'body', how='designed')
        add('cores and stays that hold the skin in the wind', self.held['kg'], middle, 0.45 * skin['height'], 'body', how='designed')
        add('windscreen and windows', glass * (4.8 if p.race else 8.6), a['head'] - 0.35, 0.80 * a['top'], 'body')
        add('doors: hinges, latches, seals', 5.0 if p.race else 13.0, a['hip'], z + 0.40, 'body')
        area = v['span'] * v['wide'] * v['chord']
        if self.wing:
            add('wing with its drive', 3.5 + 7.5 * area, a['end'] - v['chord'] / 2, self.shell().hull(a['end'])['top'] + v['above'], 'body', how='designed')
        if v['fin'] > 0.02:
            add('fin', 0.4 + 5.0 * v['fin'], a['end'] - 0.35, self.shell().hull(a['end'])['top'] + 0.18, 'body', how='designed')
        add('moving flaps and diffuser', 4.0 + 4.0 * max(v['flap'] if not (p.fan and p.dam) else 0.0, v['flap_fast']), a['end'] * 0.6, v['ride'] + 0.05, 'body')
        add('lights, wiper, cameras', 4.0 if p.race else 11.0, 0.35 * a['end'], 0.50, 'body')
        add('paint, screws, glue', 7.0 if p.race else 13.0, middle, 0.45, 'body')
        # cabin
        seat = a['hip'] + a['second'] / 2 + 0.15
        add('seats and belts', (9.5 if p.race else 10.5) * (1 if p.seats == ALONE else 2), seat, z + 0.28, 'cabin', how='stand-in')
        add('steering wheel, pedals, screen', 7.0 if p.race else 10.0, a['feet'] + 0.45, z + 0.35, 'cabin', how='stand-in')
        add('trim, airbags, climate' if not p.race else 'fire extinguisher, nets and fresh air', 6.0 if p.race else 27.0, seat - 0.3, z + 0.35, 'cabin', how='stand-in')
        # heat, fuel, exhaust
        pod = self.pods
        add('radiators with water', 13.0 * v['radiator'] + 0.75 * 9.0 * v['radiator'], pod['x'], pod['z'], 'cooling')
        if c['turbo']:
            add('charge coolers', 12.5 * v['cooler'], pod['x'], pod['z'], 'cooling')
        add('water pipes, pumps and water', 11.0 + 0.0065 * c['power'] * n / 1e3, a['wall'], z + 0.15, 'cooling')
        add('oil, its tank and cooler', 9.0 + 0.012 * c['power'] * n / 1e3, a['wall'] + 0.2, z + 0.25, 'cooling')
        add('tank, pumps and lines', 6.0 + 0.075 * v['tank'], sum(a['tank']) / 2, z + 0.2, 'fuel')
        add('half a tank of petrol', 0.745 * v['tank'] / 2, sum(a['tank']) / 2, z + 0.12, 'load')
        out_x = (a['end'] + a['rear']) / 2 if p.place != 'front' else a['end'] * 0.6
        if p.straight:
            add('open exhaust pipes', 3.0 + 0.003 * c['power'] * n / 1e3, out_x, 0.45, 'exhaust')  # two titanium pipes of 110 mm with 1 mm of wall, their joints and a shield against their heat
        else:
            add('exhaust, catalysts and silencers', 7.0 + 0.010 * c['power'] * n / 1e3, out_x, 0.45, 'exhaust')
        # electrics
        w = self.wiring
        add('battery', w['battery_kg'], a['feet'] + 0.75, z + 0.08, 'electrics')
        add('wires, relays and fuses', w['wires_kg'] + w['relays_kg'], a['hip'], z + 0.12, 'electrics', how='designed')
        add('control units and sensors', 7.5, a['wall'], z + 0.15, 'electrics')
        if p.fan:
            q = self.fan
            add('fans with motors', q['kg'], a['rear'] + 0.35, 0.35, 'fan')
            if p.dam:
                add('wall under the nose with its drive', 1.5 + 2.2 * (2 * a['front'] + v['wide'] * 0.5), a['front'] * 0.45, v['ride'] / 2 + 0.02, 'fan')
            add('skirts with their drive', q['skirt_kg'], (a['front'] + a['rear']) / 2, v['ride'] / 2 + 0.02, 'fan')
            add('floor that the fan pulls at, and its hangers', q['floor_kg'], a['rear'] - 0.6, v['ride'] + 0.02, 'fan')
        e = self.electric
        if e:
            at_pack = sum(a['pack']) / 2 if p.pack == 'back' else a['hip'] - 0.28
            engine_at = np.mean([sum(a[k]) / 2 for k in ('front_engine', 'rear_engine') if k in a])
            add('traction battery', e['pack']['kg'], at_pack, z + (0.20 if p.pack == 'back' else 0.05), 'hybrid')
            wires = 3.5  # switches, fuses and the converter that feeds 12 V
            if e['front']:
                add('front motors, gears and inverters', e['front_kg'], a['front'], f.rolling, 'hybrid')
                wires += electric.cable(e['front'] / electric.GOOD, abs(at_pack - a['front']) + 0.4)['kg']
            if e['rear']:
                add('motor at the gearbox with its inverter', e['rear_kg'], a['gearbox'][0] + 0.05, max(a['shaft'], r.rolling), 'hybrid')
                wires += electric.cable(e['rear'] / electric.GOOD, abs(at_pack - a['gearbox'][0]) + 0.4)['kg']
            if e['shafts']:
                add('motors on the turbochargers with their inverters', e['shafts_kg'], engine_at, z + 0.30, 'hybrid')
                wires += electric.cable(2 * e['shafts'], abs(at_pack - engine_at) + 0.6)['kg']
            if e['made']:
                add('generators on the turbochargers with their inverters', e['made_kg'], engine_at, z + 0.30, 'hybrid')
                wires += electric.cable(e['made'], abs(at_pack - engine_at) + 0.6)['kg']
            add('high-voltage cables, switches and converter', wires, (a['front'] + a['rear']) / 2, z + 0.12, 'hybrid')
            add('radiator, pump and liquid of the electric loop', 19.75 * v['chill'] + 3.0, pod['x'], pod['z'], 'hybrid')
        if p.carbon:
            for swap in carbon.swaps(self, out):
                k = next(k for k, q in enumerate(out) if q.name == swap['part'])
                out[k] = replace(out[k], kg=out[k].kg - swap['goes'] + swap['comes'])
        own = [q for q in out if q.group not in ('engine', 'load') and q.name not in ('gearbox with clutch and rear differential',) and 'tyres' not in q.name]
        heavy = sum(q.kg for q in own) * FORGOTTEN
        add('what a first design forgets', heavy, sum(q.kg * q.x for q in own) / sum(q.kg for q in own), sum(q.kg * q.z for q in own) / sum(q.kg for q in own), 'reserve')
        add('driver', PERSON, a['hip'] + 0.12, z + 0.30, 'load')
        return out

    @cached_property
    def mass(self) -> float:
        """With driver and half a tank."""
        return sum(q.kg for q in self.parts)

    @cached_property
    def kerb(self) -> float:
        """As cars are weighed for sale: a full tank, 90 % of it here, and no driver."""
        return self.mass - sum(q.kg for q in self.parts if q.name in ('driver', 'passenger')) + 0.40 * 0.745 * self.v['tank']

    @cached_property
    def centre(self) -> tuple[float, float]:
        return tuple(sum(q.kg * getattr(q, k) for q in self.parts) / self.mass for k in ('x', 'z'))

    @cached_property
    def on_front(self) -> float:
        return (self.at['rear'] - self.centre[0]) / self.at['wheelbase']

    @cached_property
    def laden(self) -> Built | None:
        """The same car with a passenger; None when it has one seat. Its springs stay as they are, so what rides on them swings slower, and their perches are set for the same height."""
        if self.plan.seats == ALONE:
            return None
        two = copy(self)
        for name in ('mass', 'kerb', 'centre', 'on_front', 'laden'):
            two.__dict__.pop(name, None)
        driver = next(q for q in self.parts if q.name == 'driver')
        two.parts = [*self.parts, replace(driver, name='passenger', x=driver.x + self.at['second'])]
        carried = self.mass * self.on_front / (two.mass * two.on_front), self.mass * (1 - self.on_front) / (two.mass * (1 - two.on_front))
        two.v = {**self.v, **{f'stiff_{end}': self.v[f'stiff_{end}'] * share ** 0.5 for end, share in zip(('front', 'rear'), carried)}}
        return two

    # ---------------------------------------------------------------- the tub, crash, fan, pack
    @cached_property
    def tub(self) -> dict:
        from .strength import tub
        return tub(self)

    @cached_property
    def crash(self) -> dict:
        from .strength import crash
        return crash(self)

    @cached_property
    def held(self) -> dict:
        from .flex import skin
        return skin(self)

    @cached_property
    def fan(self) -> dict:
        from .air import fan
        return fan(self)

    @property
    def pack(self) -> dict:
        return self.electric['pack']

    @cached_property
    def wiring(self) -> dict:
        from .wires import harness
        return harness(self)

    def record(self) -> dict:
        plan = {f.name: getattr(self.plan, f.name) for f in fields(self.plan)}
        return {'plan': {**plan, 'engine': self.plan.engine.key}, 'engine': {**self.card['engine'], **({'drawn': self.card['drawn']} if self.card.get('drawn') else {})}, 'numbers': {k: round(x, 5) for k, x in self.v.items()}}


def disc_kg(across, thick) -> float:
    """A vented disc of carbon and silicon carbide with its bell."""
    return np.pi / 4 * across**2 * (1 - 0.58**2) * thick * 0.62 * 2450 + 1.4


def read(data: dict) -> Built:
    """A car that ``record`` saved; ``ValueError`` in words when it is none."""
    try:
        plan = dict(data['plan'])
        if 'engine' not in data:
            raise ValueError(f'the engine {plan["engine"]} is named, but its own numbers are not in the file')
        numbers = {n: float(data['numbers'].get(n, LOW[NAMES.index(n)]) if n in NEWER else data['numbers'][n]) for n in NAMES}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'Not a car that Mirum saved: {type(exc).__name__} {exc}') from None
    if plan.get('place', 'middle') not in PLACES or plan.get('seats', 'side') not in (*SEATS, ALONE) or plan.get('drive', 'rear') not in ('rear', 'all') or plan.get('motors', 'front') not in electric.MOTORS or plan.get('pack', 'back') not in electric.PACKS or plan.get('tyres', 'car') not in MAKES or set(plan) - {f.name for f in fields(Plan)}:
        raise ValueError('This car asks for a place, seats, a drive or something else that Mirum does not know')
    for row in OPEN:
        if not row[1] - 1e-3 <= numbers[row[0]] <= row[2] + 1e-3:
            raise ValueError(f'{row[3]}: {numbers[row[0]]:g} is outside {row[1]:g} to {row[2]:g}')
    engine = motor.known(data['engine'])
    if plan.get('hybrid') and plan.get('lag'):
        engine = motor.mapped(engine)
    if plan.get('hybrid'):
        if plan.get('motors', 'front') != 'gearbox' and (plan.get('drive') == 'all' or plan.get('place') in ('front', 'both')):
            raise ValueError('Motors at the front wheels need the place that an engine or a differential has in this car')
        engine = engine if plan.get('lag') else motor.turbined(engine)
    if plan.get('straight'):
        engine = motor.piped(engine)
    return Built(Plan(**{**plan, 'engine': motor.Engine(plan['engine'], engine.card)}), numbers)


__all__ = ['ALONE', 'SEATS', 'PLACES', 'Built', 'Plan', 'PERSON', 'OPEN', 'NAMES', 'decode', 'encode', 'read', 'replace', 'G']
