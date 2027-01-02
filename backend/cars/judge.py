"""One car, driven and held against everything that it has to stand.

``judge`` gives seconds, speeds and ``misses``: how far each limit is overstepped, as a share of the limit, 0 when it is kept. The value that the search makes small is the time for a lap of
the test track plus the time from standing to 400 km/h and back, for cars that have the power for the highest speed that a tyre is rated for."""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

import numpy as np

from . import air, crash, electric, road, strength
from .car import BUMP, CLEAR, LOCK, SIDE, TRAVEL, Built, disc_kg
from .tyres import G, SURE, stretch

LIMITS = {
    'crash_g': 22.0,  # mean pull on people head on at 56 km/h; belts and bags of road cars work with 20 to 25
    'rear_m': 0.24,  # m that folds behind everything hard, for the 50 km/h crash from behind of UN R153
    'stiff': 30e3,  # Nm per degree; sports cars with a carbon tub have 25,000 to 65,000
    'tyre_fast': 0.66,  # of its load index that a tyre carries at top speed: what the record runs of the U9 Xtreme and the Chiron asked for
    'tyre_track': 1.60,  # of it for the seconds of a bend
    'front': (0.36, 0.58), 'length': 5.0, 'race_length': 5.6, 'height': 1.25,  # race cars for the longest tracks are 5.1 to 5.6 m long
    'disc': 1050.0,  # C: carbon with silicon carbide loses its bite and its skin above
    'minutes': 8.0,  # at top speed on a tank
    'race_minutes': 3.0,  # the same for a car that only races: it reaches its top speed in half a minute, and a record takes 1.6 km each way
    'generator': 4500.0,  # W at 12 V
    'droop': 0.050,  # m that a wheel hangs out on its wishbones: so far the car may rise when the fan stops
    'gust': 0.30,  # of the front tyres' grip that may be needed to hold the car against a side wind of 6 m/s at top speed; records are driven in calmer air
}


@lru_cache(maxsize=1)
def _ring():
    return road.ring()


def gears(car: Built) -> tuple:
    """Whole reductions, evenly spaced in ratio, no step wider than 0.76."""
    v, c = car.v, car.card
    wheel = car.tyres[1].rolling
    first = c['top_rpm'] * np.pi / 30 * wheel / (v['first'] / 3.6)
    last = c['rpm'] * np.pi / 30 * wheel / (car.make.rated * v['over'])
    n = int(np.clip(np.ceil(np.log(first / last) / np.log(1 / 0.76)) + 1, 5, 9))
    return tuple(float(x) for x in np.geomspace(first, last, n))


def runner(car: Built, slow: dict, fast: dict) -> road.Runner:
    """The car as the road feels it. ``slow`` and ``fast``: ``air.whole`` for the track and for top speed."""
    v, a, c, p = car.v, car.at, car.card, car.plan
    n = p.engines
    curve = np.array(c['curve'], float)
    lost = 0.0
    fan = {}
    if p.fan:
        lost = car.fan['watts'] / 0.85
        fan = {'fan': car.fan['force'], 'fan_front': v['suck_front']}
    curve = (tuple(curve[:, 0]), tuple(np.maximum(curve[:, 1] * n - lost, 1e3)))
    more = {}
    if p.hybrid:
        e = car.electric
        ends = v['motors_to'] / 3.6
        more = {'motors': e['front'], 'motors_torque': e['front'] / (ends / electric.WIDE / car.tyres[0].rolling), 'motors_end': ends, 'mate': e['rear'], 'made': e['made'], 'battery': e['pack']['joules'], 'battery_out': e['pack']['out'], 'battery_in': e['pack']['in'], 'battery_kg': e['pack']['kg']}
    if c.get('turbos'):
        from . import turbo
        more['shafts'] = turbo.shafts(c, lost)
    stiff = 0.5 * (v['stiff_front'] + v['stiff_rear'])
    return road.Runner(mass=car.mass, front=car.on_front, height=car.centre[1], wheelbase=a['wheelbase'], track=float(np.mean(car.tracks)), drag=slow['drag'], down_front=slow['front'], down_rear=slow['rear'], tyre_front=car.tyres[0],
                       tyre_rear=car.tyres[1], power=c['power'] * n, drive=p.drive, split=v['split'], slip=slow['drag'] - fast['drag'], down_fast=(fast['front'], fast['rear']), curve=curve, gears=gears(car), spin=c['spin'] * n + 0.03,
                       shift=0.03, lag=(0.12 if car.electric.get('made') else 0.35) if c['turbo'] else 0.0, compound=car.make.compound, held=0.94, roll_front=v['roll_front'], tuck=1 - 0.010 * max(stiff - 2.2, 0), brake_area=0.9 * slow['wing']['area'], **fan, **more)


def swept(x, t, y, lock, clear=0.011) -> np.ndarray:
    """Where the inner half of a tyre's top gets to, turned as far as it goes and with the wheel at its stop; ``clear``: the skin and the air under it. The outer half comes out through the opening in the fender's side."""
    angle = np.radians(np.linspace(20, 160, 11))
    out = []
    for aside, less in ((-0.44, 0.0), (-0.5, 0.022)):  # its shoulder is round
        r = t.outer / 2 - less + clear
        for turn in np.radians(np.linspace(-lock, lock, 5) if lock else [0.0]):
            along, across = r * np.cos(angle), aside * t.width - clear
            out.append(np.stack([x + along * np.cos(turn) - across * np.sin(turn), y + along * np.sin(turn) + across * np.cos(turn), t.outer / 2 + BUMP + r * np.sin(angle)], -1))
    return np.concatenate(out)


def _inside(car: Built) -> dict:
    """How far (m, about) every part sticks out of the skin."""
    shell, out = car.shell(), {}
    groups = {}
    for b in car.room:
        q = b.corners()
        middle = q.mean(axis=0)
        if 'head' in b.name or 'engine' in b.name or 'gearbox' in b.name or 'legs' in b.name:  # these are round: their boxes' corners are empty
            d = (q - middle) / np.maximum((q.max(axis=0) - middle), 1e-6)
            flat = np.linalg.norm(d if 'head' in b.name else d[:, 1:], axis=1)
            q = middle + (q - middle) * (np.minimum(1, (1.0 if 'head' in b.name else 1.18) / np.maximum(flat, 1e-6)))[:, None]
        q = q + (q - middle) / np.maximum(np.linalg.norm(q - middle, axis=1), 1e-9)[:, None] * CLEAR * (1.3 if 'head' in b.name else 0.8)
        q[:, 2] = np.maximum(q[:, 2], car.floor_at(q[:, 0]) + 0.004)
        groups.setdefault(b.name.split(',')[0] if ',' in b.name else b.name, []).append(q)
    for x, t, wide, name in ((car.at['front'], car.tyres[0], car.tracks[0], 'front tyres'), (car.at['rear'], car.tyres[1], car.tracks[1], 'rear tyres')):
        angle = np.radians(np.linspace(35, 145, 9))
        r = t.outer / 2 + 0.012
        q = [np.stack([x + r * np.cos(angle), np.full(9, wide / 2 + s * t.width * 0.44), t.outer / 2 + r * np.sin(angle) + 0.6 * TRAVEL], -1) for s in (-1, 1)]
        groups[name] = [*q, swept(x, t, wide / 2, LOCK if name.startswith('front') else 0.0)]
    every = [(name, np.concatenate(q)) for name, q in groups.items()]
    points = np.concatenate([q for _, q in every])
    beyond = np.where((points[:, 0] < 0) | (points[:, 0] > shell.long), 1.5, 0.0)
    deep = np.maximum(shell.depth(np.clip(points[:, 0], 1e-3, shell.long), points[:, 1], points[:, 2]), beyond)
    k = 0
    for name, q in every:
        out[name] = float(deep[k:k + len(q)].max() - 1)
        k += len(q)
    return out


def _apart(car: Built) -> dict:
    """How far (m) parts are short of room beside each other."""
    a, v, (f, r) = car.at, car.v, car.tyres
    turn = np.radians(LOCK)
    inner = car.tracks[0] / 2 - f.width / 2 * np.cos(turn) - f.outer / 2 * np.sin(turn) - 0.02
    out = {}
    if a['feet'] < a['front'] + f.outer / 2 * 0.9 and a['hip'] > a['front'] - f.outer / 2:
        out['legs beside the front wheels'] = SIDE[car.plan.seats] + 0.17 + 0.02 - inner
    if 'front_engine' in a and a['front_engine'][0] < a['front'] + f.outer / 2 and a['front_engine'][1] > a['front'] - f.outer / 2:
        out['engine beside the front wheels'] = a['engine_wide'] / 2 + 0.02 - inner
    if a['hip'] - 0.05 < a['front'] + f.outer / 2 + 0.10:
        out['seats behind the front wheels'] = a['front'] + f.outer / 2 + 0.15 - a['hip']
    back = car.tracks[1] / 2 - r.width / 2 - 0.09
    if 'rear_engine' in a and a['rear_engine'][1] > a['rear'] - r.outer / 2 and a['rear_engine'][0] < a['rear'] + r.outer / 2:
        out['engine beside the rear wheels'] = a['engine_wide'] / 2 - back
    if a['wall'] > a['rear'] - r.outer / 2 - 0.05:
        out['people ahead of the rear wheels'] = a['wall'] - (a['rear'] - r.outer / 2 - 0.05)
    if 'front_engine' in a:
        out['front wheels under the nose'] = f.outer / 2 + 0.10 - a['front']
    else:
        out['front wheels under the nose'] = f.outer / 2 + 0.12 - a['front']
    out['room for the steering rack'] = a['rack_short']
    for end, t in (('front', f), ('rear', r)):
        out[f'{end} brake inside its wheel'] = v[f'{end}_disc'] / 2 + 0.036 - t.rim / 2
    out['tail behind the rear wheels'] = r.outer / 2 + 0.08 - v['tail']
    return out


def steady(car: Built, fast: dict, speed: float) -> dict:
    """Does it run straight at ``speed``? The two-wheel model with the air's own moments: a body wants to turn across the wind, tyres and fin hold it."""
    a, x = car.at, car.centre[0]
    q = 0.6 * speed**2
    load = car.mass * G
    front, rear = load * car.on_front + q * fast['front'], load * (1 - car.on_front) + q * fast['rear']
    cf, cr = 17.0 * max(front, 1), 17.0 * max(rear, 1) * 1.06  # N per radian; wide rear tyres are a little stiffer
    la, lb = x - a['front'], a['rear'] - x
    size = fast['size']
    turning = 2 * 0.42 * size['volume'] * q  # Nm per radian: slender bodies turn with 2 V q, and wind tunnels find some 0.4 of that for cars, whose air lets go at the back
    side = 1.05 * size['length'] * size['height'] * 0.62 * q  # N per radian on the body, taken at the middle of the car
    fin = 2.4 * car.v['fin'] * q
    arm = a['end'] - 0.40 - x
    ahead = x - 0.50 * size['length']
    y_b = -(cf + cr + side + fin)
    n_b = -(la * cf - lb * cr) - turning - side * ahead + fin * arm  # so that a positive number turns the nose into the slip
    inertia = car.mass * (0.27 * size['length']) ** 2
    m = car.mass
    matrix = np.array([[y_b / m / speed, -1 - (la * cf - lb * cr) / m / speed**2], [n_b / inertia, -(la**2 * cf + lb**2 * cr + fin * arm**2) / inertia / speed]])
    roots = np.linalg.eigvals(matrix)
    slip = 6.0 / speed  # rad that a side wind of 6 m/s makes
    push = abs(turning * slip + side * ahead * slip - fin * arm * slip) / a['wheelbase'] + (side + fin) * slip * lb / a['wheelbase']
    return {'slowest': float(roots.real.max()), 'aero': (-turning - side * ahead + fin * arm) / q, 'gust': float(push / max(front, 1) / 1.1)}


def brakes_heat(car: Built, run: road.Runner, lap: dict | None) -> dict:
    """C of the front and rear discs: after one stop from 400 km/h with discs at 300 C, and going round the track for good."""
    v, out = car.v, {}
    front_part = 0.60
    blown = 62 * (1 + v['brake_air'] / 0.03) ** 0.6  # W/m2K: what a disc fans through its own vanes, and more from ducts
    energy = 0.5 * car.mass * (400 / 3.6) ** 2 * 0.72  # the rest goes into the air and the tyres
    for end, disc, thick, part in (('front', v['front_disc'], v['front_thick'], front_part), ('rear', v['rear_disc'], v['rear_thick'], 1 - front_part)):
        kg = disc_kg(disc, thick) - 1.4
        once = 300 + energy * part / 2 / kg / 1150
        round_ = 0.0
        if lap:
            taken = float((lap[f'regen_{end}_w'] * lap['t']).sum()) if f'regen_{end}_w' in lap else 0.0  # J that motors took and the discs did not
            stopped = max(float((lap['brake_w'] * lap['t']).sum()) * part - taken, 0.0)
            watts = stopped / lap['time'] * 0.94 / 2
            area = np.pi / 4 * disc**2 * 2 * 2.6  # both faces and the vanes inside
            t = 600.0
            for _ in range(40):
                t = 0.7 * t + 0.3 * (40 + watts / (area * (blown + 5.67e-8 * 0.8 * 0.30 * (t + 313 + 273) * ((t + 273) ** 2 + 313**2))))
            dip = stopped / 2 / kg / 1150 * 0.30  # the hardest stop of a lap has a third of its heat
            round_ = t + dip / 2
        out[end] = {'stop': once, 'track': round_, 'kg': kg}
    del run
    return out


LEAST = 60.0  # s: no lap and sprint together are quicker, so a floor under every time
LINE, LOG = 3.0, 3.0  # a miss counts as it is up to LINE and grows with its logarithm beyond: one wild number can't drown the others, and a search still feels which way is better
HOT = 1323.0  # K before a turbine, as in engines.engine
SOFT = ('front crash', 'rear crash', 'stiffness of the tub', 'weight on the front wheels', 'length', 'sight over the hood')  # a car can miss these and still exist
STAGES = ('room', 'weight', 'air', 'top speed', 'lap')
HARDER = {'grip': 0.90, 'power': 0.90, 'drag': 1.10, 'down': 0.90}  # a bad day: worn or cold tyres, a hot engine, and air that is worse than worked out


def counts(miss: float) -> float:
    """What one missed limit adds to ``bad``."""
    if not np.isfinite(miss):
        return LINE + 10 * LOG
    return max(miss, 0.0) if miss < LINE else LINE + LOG * float(np.log(miss / LINE))


class Trial:
    """One car on its way through all that it is judged by, the cheapest first: does everything have room, weight and strength, the air, the top speed, the lap.

    ``floor`` is never above the value that the car will have in the end, so a search can leave a car where it stands as soon as the floor says enough. ``value`` is None until then, and ``step`` or ``finish`` goes on from there at any time.
    With ``hasty`` a car whose parts do not fit into it ends after the second step: its air and its laps mean nothing. That is the only reason. A car that misses a limit by far is still a car, and goes on."""

    def __init__(self, car: Built, *, solved: tuple | None = None, detail: bool = False, hasty: bool = False, harder: dict | None = None):
        self.car, self.solved, self.detail, self.hasty, self.harder = car, solved, detail, hasty, harder
        self.stage, self.floor, self.value, self.why, self.miss, self.out = 0, 0.0, None, '', {}, {}

    @property
    def bad(self) -> float:
        return float(sum(counts(m) for m in self.miss.values()))

    @property
    def crowded(self) -> float:
        """How much does not fit, in all."""
        return float(sum(max(m, 0.0) for name, m in self.miss.items() if name not in SOFT))

    def step(self) -> None:
        if self.value is not None:
            return
        getattr(self, '_' + STAGES[self.stage].replace(' ', '_'))()
        self.stage += 1
        if self.value is None:
            self.floor = LEAST + 1000 * self.bad if self.stage >= 2 or self.crowded <= 0.6 else 1e5 * (1 + self.crowded) if self.hasty else LEAST
        else:
            self.floor = self.value

    def finish(self) -> float:
        while self.value is None:
            self.step()
        return self.value

    def _room(self):
        self.miss |= places(self.car)

    def _weight(self):
        self.miss |= weighs(self.car)
        crowded = self.crowded
        if self.hasty and crowded > 0.6:  # a search first puts everything in its place, and any car in which all has room is better than any in which it has not
            self.value, self.why = 1e5 * (1 + crowded), 'parts do not fit'

    def _air(self):
        car, solved = self.car, self.solved
        slow, fast = air.whole(car, False, solved and solved[0]), air.whole(car, True, solved and solved[1])
        if self.harder:
            slow, fast = ({**q, 'drag': q['drag'] * self.harder['drag'], **{k: q[k] * (self.harder['down'] if q[k] > 0 else 2 - self.harder['down']) for k in ('front', 'rear')}} for q in (slow, fast))
        run = runner(car, slow, fast)
        if self.harder:
            run = replace(run, power=run.power * self.harder['power'], curve=(run.curve[0], tuple(np.asarray(run.curve[1]) * self.harder['power'])))
        self.slow, self.fast, self.run = slow, fast, run
        self.miss['height'] = slow['size']['height'] / LIMITS['height'] - 1

    def _top_speed(self):
        car, miss, run, fast = self.car, self.miss, self.run, self.fast
        v, c, p, (f, r), mass = car.v, car.card, car.plan, car.tyres, car.mass
        rated = car.make.rated
        reach = road.top_speed(run)
        miss['power for the top speed'] = 1 - reach / max(rated, min(SURE, rated / 0.94))
        q = 0.6 * rated**2
        on = np.array([(mass * G * car.on_front + q * fast['front']) / 2 / f.carries / car.make.holds, (mass * G * (1 - car.on_front) + q * fast['rear']) / 2 / r.carries / car.make.holds])
        miss['tyre load at top speed'] = float(on.max()) / LIMITS['tyre_fast'] - 1
        miss['front stays down at top speed'] = (0.02 - fast['front']) * 5
        miss['rear stays down at top speed'] = (0.03 - fast['rear']) * 5
        straight = steady(car, fast, rated)
        miss['runs straight at top speed'] = (straight['slowest'] + 1.0) / 4
        miss['side wind at top speed'] = straight['gust'] / LIMITS['gust'] - 1
        helped = 0.0
        if p.hybrid:  # what the motors take off the engine for good
            way = road.shares(run, np.array([rated]), True, boost=False)
            helped = float(way['front'][0] + run.passes * max(way['mate'][0] if way['draw'][0] >= -1.0 else 0.0, 0.0) / rated)
            miss['motors at top speed'] = max(float(way['motor'][0]) / max(run.motors, 1.0), float(way['mate'][0]) / max(run.mate, 1.0)) / electric.STEADY - 1
        share = min((road.resists(run, rated, True) - helped) * rated / run.passes / run.power, 1.0)
        miss['cooling at top speed'] = air.cooling(car, rated, float(share), fast=True, electric=0.13 * car.electric.get('made', 0.0))['short']
        miss['tank'] = 1 - v['tank'] * 0.745 / (c['fuel'] * p.engines * share) / 60 / LIMITS['race_minutes' if p.race else 'minutes']
        miss['generator'] = car.wiring['steady'] / LIMITS['generator'] - 1
        if p.fan:
            miss['fan'] = car.fan['press'] / air.BUILT - 1
            for end, part, on_axle, hz in (('front', v['suck_front'], car.on_front, v['stiff_front']), ('rear', 1 - v['suck_front'], 1 - car.on_front, v['stiff_rear'])):
                miss[f'springs hold the fan, {end}'] = car.fan['force'] * part / ((2 * np.pi * hz) ** 2 * mass * on_axle) / LIMITS['droop'] - 1
        self.reach = reach
        self.out.update(quick=run, tyres_on=on, straight=straight, share=float(share))

    def _lap(self):
        car, miss, run, slow = self.car, self.miss, self.run, self.slow
        v, p, (f, r), mass = car.v, car.plan, car.tyres, car.mass
        s, bend = _ring()
        if car.make.laps_to < np.inf:  # racing tyres, perhaps on another set of wheels
            run = replace(run, compound=car.make.laps or car.make.compound, lap_top=car.make.laps_to)
        if self.harder:
            run = replace(run, compound=replace(run.compound, grip=run.compound.grip * self.harder['grip']))
        lap = road.lap(run, s, bend, detail=True)
        back = road.there_and_back(run, record=self.detail)
        duty = min(max(lap['duty'], 0.2), 1.0)
        miss['cooling on the track'] = air.cooling(car, 0.80 * float((lap['v'] * lap['t']).sum() / lap['time']), duty, electric=lap['cells_w'] + lap['machines_w'] if p.hybrid else 0.0)['short']
        speed = np.linspace(20, lap['fastest'], 12)
        front, rear = road.loads(run, speed)
        side = road.LAPS * road.corners(run, speed)
        lean = mass * side * run.height / run.track
        held = np.concatenate([(front / 2 + np.minimum(lean * run.roll_front, front / 2)) / f.carries, (rear / 2 + np.minimum(lean * (1 - run.roll_front), rear / 2)) / r.carries])
        heat = brakes_heat(car, run, lap)
        pieces = {'tyre load in a bend': held / car.make.holds / LIMITS['tyre_track'] - 1, **{f'{end} brakes': (np.array([heat[end]['stop'], heat[end]['track']]) - LIMITS['disc']) / 400 for end in ('front', 'rear')}}
        miss.update({name: float(each.max()) for name, each in pieces.items()})
        self.out['pieces'] = pieces  # what these limits are the worst of, for a search that follows their slopes
        # springs: what the air presses down must not put the floor on the road
        fastest = 0.6 * lap['fastest'] ** 2
        sink = []
        for down, load, hz in ((slow['front'], mass * car.on_front, v['stiff_front']), (slow['rear'], mass * (1 - car.on_front), v['stiff_rear'])):
            stiff = (2 * np.pi * hz) ** 2 * load
            sink.append(max(down, 0) * fastest * 0.75 / stiff)  # the dampers' platform takes up a quarter
        miss['floor above the road, front'] = (sink[0] + 0.022 - v['ride']) / 0.03
        miss['floor above the road, rear'] = (sink[1] + 0.022 - v['ride'] - v['rake']) / 0.03
        if p.hybrid:
            miss['front motors stay cool'] = lap['motor_rms'] / max(run.motors, 1.0) / electric.STEADY - 1
            miss['motor at the gearbox stays cool'] = lap['mate_rms'] / max(run.mate, 1.0) / electric.STEADY - 1
            if run.shafts:
                turbos = run.shafts.setup
                miss['exhaust no hotter than the turbines stand'] = car.card['exhaust_hot'] / HOT - 1
                if turbos.drives:
                    miss['motors on the turbochargers stay cool'] = lap['turbo_rms'] / max(turbos.drives, turbos.makes) / electric.STEADY - 1
            miss['cells stay cool in a sprint'] = back['run']['warmer'] / electric.RISES - 1
            miss['battery holds what a lap needs'] = lap['swing'] / max(run.battery, 1.0) - 1
            miss['every lap can be repeated'] = -lap['left'] / max(lap['used_j'], 1e3) - 0.03
        if car.wing:
            from .flex import WING, wing
            miss['wing that stays straight'] = (wing(car, lap['fastest'])['moves'] / WING) ** (1 / 3) - 1  # by how much its chord is too short
        if p.passenger and car.laden and 'passenger' not in (q.name for q in car.parts):
            self._with_passenger()
        self.lap, self.back, bad = lap['time'], back['time'], self.bad
        self.value = float(min(self.lap + self.back, 400.0) + 1000 * bad + min(bad, 0.02) * 50)
        self.out.update(runner=run, slow=slow, fast=self.fast, lap_run=lap, back_run=back, brakes=heat, tyre_bend=float(held.max()), sink=sink, duty=duty)

    def _with_passenger(self):
        """The limits once more for the car with both aboard. What weight has no say in is not asked again."""
        two = Trial(self.car.laden, solved=self.solved, harder=self.harder)
        two.stage = 1
        two.finish()
        same = {k for k, m in two.miss.items() if k in self.miss and abs(m - self.miss[k]) < 1e-9}
        self.miss |= {f'{k}, with a passenger': m for k, m in two.miss.items() if k not in same}
        self.out['pieces'] = {**self.out['pieces'], **{f'{k}, with a passenger': m for k, m in two.out['pieces'].items()}}
        self.out['laden'] = {'lap': two.lap, 'back': two.back, 'top': two.reach, 'mass': two.car.mass, **{k: two.out[k] for k in ('runner', 'quick', 'lap_run', 'tyre_bend')}}

    @property
    def goals(self) -> tuple | None:
        """(s for the lap, s to 400 km/h and back, kg) of a car that keeps every limit: what a list of trade-offs holds cars against."""
        return (self.lap, self.back, self.car.kerb) if self.stage == len(STAGES) and self.bad <= 1e-9 else None


def places(car: Built) -> dict:
    """Does everything have its room? The misses that need no weight, and so not the skin's size either, which takes longer than all the rest here."""
    v, a, c = car.v, car.at, car.card
    miss = {}
    for name, m in _inside(car).items():
        miss[f'{name} inside the skin'] = m * 3
    for name, m in _apart(car).items():
        miss[name] = float(m / 0.15)
    if car.electric.get('front'):
        miss['front motors ahead of the feet'] = (a['front'] + electric.radius(v['motors']) + 0.03 - (a['feet'] - 0.07)) / 0.15
    if car.electric and car.plan.pack == 'knees':
        miss['battery under the knees'] = car.pack['litres'] / electric.KNEES - 1
    x = np.linspace(a['gearbox'][0], a['gearbox'][1], 9)
    low = (a['shaft'] if car.plan.place != 'front' else car.tyres[1].outer / 2 - 0.02) - max(0.108, a['mate'][0] if 'mate' in a else 0.0)  # clutch bell and motor; behind them the gears hang on the axle
    miss['gearbox above the diffuser'] = float(np.max(car.floor_at(x) + 0.006 - np.where(x < a['rear'] - 0.10, low, min(car.tyres[1].outer / 2 - 0.045, a['shaft'] if car.plan.place != 'front' else 1.0) - 0.074))) / 0.15
    miss['rear crash'] = 1 - car.crash['behind'] / LIMITS['rear_m']
    miss['crash tubes that do not buckle'] = 1 - min(crash.upright(car.crash).values()) / crash.SAFE
    miss['length'] = a['end'] / LIMITS['race_length' if car.plan.race else 'length'] - 1
    # a driver sees the road from 12 m ahead of the eyes
    eye = (a['head'] - 0.08, a['eyes'] + 0.02)
    ahead = np.linspace(0.1, eye[0] - 0.35, 15)
    hood = car.shell().hull(ahead)['top']
    miss['sight over the hood'] = float(np.max(hood - (eye[1] - (eye[0] - ahead) * eye[1] / 12.0))) / 0.15
    need = v['radiator'] * 0.27 + (v['cooler'] * 0.27 if c['turbo'] else 0.0) + (v['chill'] * 0.27 if car.plan.hybrid else 0.0)
    miss['room for the radiators'] = need / max(car.pods['volume'], 0.02) - 1
    return miss


def weighs(car: Built) -> dict:
    """Is its weight in the right place, and is it strong enough for it?"""
    return {'front crash': strength.people(car, car.mass)['front_g'] / LIMITS['crash_g'] - 1, 'stiffness of the tub': 1 - car.tub['stiff'] / LIMITS['stiff'],
            'weight on the front wheels': max(LIMITS['front'][0] - car.on_front, car.on_front - LIMITS['front'][1]) * 8}


def judge(car: Built, *, solved: tuple | None = None, detail: bool = False, hasty: bool = False, harder: dict | None = None) -> dict:
    """``solved``: what ``flow.solve`` found for the track and for top speed, each with drag, down and at. ``harder``: how much worse a day to judge it on, such as ``HARDER``."""
    q = Trial(car, solved=solved, detail=detail, hasty=hasty, harder=harder)
    value, misses = q.finish(), {k: float(m) for k, m in q.miss.items()}
    if q.stage < len(STAGES):
        return {'value': value, 'bad': q.crowded, 'misses': misses, 'time': np.inf}
    out = {'time': q.lap + q.back, 'lap': q.lap, 'back': q.back, 'top': q.reach, 'mass': car.mass, 'kerb': car.kerb, 'bad': q.bad, 'misses': misses, 'value': value}
    return {**out, **q.out, 'stretch': [float(stretch(t, car.make.rated, car.make.tread, car.make.belts)) for t in car.tyres]} if detail else {**out, 'pieces': q.out['pieces']}
