"""A car's score in steps, cheapest first, each with a floor under what the whole score can still be.

``judge`` weighs the car, and for that measures its skin, before it asks whether the parts fit at all. Here the order is: room, weight, air, limits at top speed, lap and sprint. The arithmetic is ``judge``'s own and so is the final value.
``best`` uses the floors: an evolution strategy only needs the exact values of the better half of a generation, so whatever is surely in the worse half is left where it is. The search walks exactly the same way for less work."""
from __future__ import annotations

import numpy as np
from cars import air, electric, road, strength
from cars.car import Built, decode
from cars.judge import LIMITS, _apart, _inside, _ring, brakes_heat, runner, steady
from cars.tyres import G, SURE

QUICKEST = 60.0  # s: no lap and sprint together are quicker, so a floor under every time
SOFT = ('front crash', 'rear crash', 'stiffness of the tub', 'weight on the front wheels', 'length', 'sight over the hood')  # limits that a car can miss and still exist
SLOPE = 0.0  # ``judge`` counts no miss for more than 3: a car that misses a limit by 6 then looks no worse than one that misses it by 4, and the search has nothing to go by. With ``SLOPE`` (3 makes the join smooth) it still sees which way is better
STAGES = ('room', 'weight', 'air', 'top speed', 'lap')


def _sloped(m):
    return max(m, 0.0) if m < 3 else 3.0 + SLOPE * np.log(m / 3)


class Staged:
    """One car on its way through the steps. ``floor`` never lies above the final value."""

    def __init__(self, plan, u, solved=None, v=None, aim=0.5, fits=False):
        self.car = Built(plan, v if v is not None else decode(u))
        self.solved, self.stage, self.floor, self.value, self.miss, self.why = solved, 0, 0.0, None, {}, None
        self.fits = fits  # stop a car early only when its parts do not fit, not when it misses a limit
        self.aim, self.least, self.plain = aim, QUICKEST if aim == 0.5 else 2 * (45 * aim + 6 * (1 - aim)), None  # ``aim``: how much of the score is the lap; the rest is the sprint

    def _bad(self):
        if SLOPE:
            return sum(_sloped(m) if np.isfinite(m) else 3.0 + 10 * SLOPE for m in self.miss.values())
        return sum(min(max(m, 0.0), 3.0) if np.isfinite(m) else 3.0 for m in self.miss.values())

    def _crowded(self):
        return sum(max(m, 0.0) for n, m in self.miss.items() if not (self.fits and n in SOFT))

    def step(self) -> None:
        try:
            getattr(self, '_' + STAGES[self.stage].replace(' ', '_'))()
        except (ValueError, FloatingPointError, np.linalg.LinAlgError, ZeroDivisionError):
            self.value, self.why = 1e6, 'no car can be worked out'
        self.stage += 1
        if self.value is not None:
            self.floor = self.value

    def finish(self) -> float:
        while self.value is None:
            self.step()
        return self.value

    # ---- the steps
    def _room(self):
        car, miss = self.car, self.miss
        v, a, c = car.v, car.at, car.card
        for name, m in _inside(car).items():
            miss[f'{name} inside the skin'] = m * 3
        for name, m in _apart(car).items():
            miss[name] = float(m / 0.15)
        if car.electric.get('front'):
            miss['front motors ahead of the feet'] = (a['front'] + electric.radius(v['motors']) + 0.03 - (a['feet'] - 0.07)) / 0.15
        if car.electric and car.plan.pack == 'knees':
            miss['battery under the knees'] = car.pack['litres'] / electric.KNEES - 1
        x = np.linspace(a['gearbox'][0], a['gearbox'][1], 9)
        low = (a['shaft'] if car.plan.place != 'front' else car.tyres[1].outer / 2 - 0.02) - max(0.108, a['mate'][0] if 'mate' in a else 0.0)
        miss['gearbox above the diffuser'] = float(np.max(car.floor_at(x) + 0.006 - np.where(x < a['rear'] - 0.10, low, min(car.tyres[1].outer / 2 - 0.045, a['shaft'] if car.plan.place != 'front' else 1.0) - 0.074))) / 0.15
        miss['rear crash'] = 1 - car.crash['behind'] / LIMITS['rear_m']
        miss['length'] = a['end'] / LIMITS['length'] - 1
        eye = (a['head'] - 0.08, a['eyes'] + 0.02)
        ahead = np.linspace(0.1, eye[0] - 0.35, 15)
        hood = car.shell().hull(ahead)['top']
        miss['sight over the hood'] = float(np.max(hood - (eye[1] - (eye[0] - ahead) * eye[1] / 12.0))) / 0.15
        need = v['radiator'] * 0.27 + (v['cooler'] * 0.27 if c['turbo'] else 0.0) + (v['chill'] * 0.27 if car.plan.hybrid else 0.0)
        miss['room for the radiators'] = need / max(car.pods['volume'], 0.02) - 1
        crowded = self._crowded()
        self.floor = 1e5 * (1 + crowded) if crowded > 0.6 else self.least + 1000 * self._bad()

    def _weight(self):
        car, miss = self.car, self.miss
        miss['front crash'] = strength.people(car, car.mass)['front_g'] / LIMITS['crash_g'] - 1
        miss['stiffness of the tub'] = 1 - car.tub['stiff'] / LIMITS['stiff']
        miss['weight on the front wheels'] = max(LIMITS['front'][0] - car.on_front, car.on_front - LIMITS['front'][1]) * 8
        crowded = self._crowded()
        if crowded > 0.6:
            self.value, self.why = 1e5 * (1 + crowded), 'no room'
        self.floor = self.least + 1000 * self._bad()

    def _air(self):
        car, solved = self.car, self.solved
        self.slow, self.fast = air.whole(car, False, solved and solved[0]), air.whole(car, True, solved and solved[1])
        self.run = runner(car, self.slow, self.fast)
        self.miss['height'] = self.slow['size']['height'] / LIMITS['height'] - 1
        self.floor = self.least + 1000 * self._bad()

    def _top_speed(self):
        car, miss, run, fast = self.car, self.miss, self.run, self.fast
        v, c, p, (f, r) = car.v, car.card, car.plan, car.tyres
        mass, n = car.mass, p.engines
        rated = car.make.rated
        self.reach = road.top_speed(run)
        miss['power for the top speed'] = 1 - self.reach / max(rated, SURE)
        q = 0.6 * rated**2
        on = np.array([(mass * G * car.on_front + q * fast['front']) / 2 / f.carries / car.make.holds, (mass * G * (1 - car.on_front) + q * fast['rear']) / 2 / r.carries / car.make.holds])
        miss['tyre load at top speed'] = float(on.max()) / LIMITS['tyre_fast'] - 1
        miss['front stays down at top speed'] = (0.02 - fast['front']) * 5
        miss['rear stays down at top speed'] = (0.03 - fast['rear']) * 5
        straight = steady(car, fast, rated)
        miss['runs straight at top speed'] = (straight['slowest'] + 1.0) / 4
        miss['side wind at top speed'] = straight['gust'] / LIMITS['gust'] - 1
        helped = 0.0
        if p.hybrid:
            way = road.shares(run, np.array([rated]), True, boost=False)
            helped = float(way['front'][0] + run.passes * max(way['mate'][0] if way['draw'][0] >= -1.0 else 0.0, 0.0) / rated)
            miss['motors at top speed'] = max(float(way['motor'][0]) / max(run.motors, 1.0), float(way['mate'][0]) / max(run.mate, 1.0)) / electric.STEADY - 1
        share = min((road.resists(run, rated, True) - helped) * rated / run.passes / run.power, 1.0)
        miss['cooling at top speed'] = air.cooling(car, rated, float(share), fast=True, electric=0.13 * car.electric.get('made', 0.0))['short']
        miss['tank'] = 1 - v['tank'] * 0.745 / (c['fuel'] * n * share) / 60 / LIMITS['minutes']
        miss['generator'] = car.wiring['steady'] / LIMITS['generator'] - 1
        if p.fan:
            miss['fan'] = car.fan['press'] / 9000 - 1
        self.floor = self.least + 1000 * self._bad()

    def _lap(self):
        car, miss, run, slow = self.car, self.miss, self.run, self.slow
        v, p, (f, r), mass = car.v, car.plan, car.tyres, car.mass
        s, bend = _ring()
        lap = road.lap(run, s, bend, detail=True)
        back = road.there_and_back(run)
        duty = min(max(lap['duty'], 0.2), 1.0)
        miss['cooling on the track'] = air.cooling(car, 0.80 * float((lap['v'] * lap['t']).sum() / lap['time']), duty, electric=lap['cells_w'] + lap['machines_w'] if p.hybrid else 0.0)['short']
        speed = np.linspace(20, lap['fastest'], 12)
        front, rear = road.loads(run, speed)
        side = road.LAPS * road.corners(run, speed)
        lean = mass * side * run.height / run.track
        held = max(float(((front / 2 + np.minimum(lean * run.roll_front, front / 2)) / f.carries).max()), float(((rear / 2 + np.minimum(lean * (1 - run.roll_front), rear / 2)) / r.carries).max()))
        miss['tyre load in a bend'] = held / car.make.holds / LIMITS['tyre_track'] - 1
        heat = brakes_heat(car, run, lap)
        miss['front brakes'] = (max(heat['front']['stop'], heat['front']['track']) - LIMITS['disc']) / 400
        miss['rear brakes'] = (max(heat['rear']['stop'], heat['rear']['track']) - LIMITS['disc']) / 400
        fastest, sink = 0.6 * lap['fastest'] ** 2, []
        for down, load, hz in ((slow['front'], mass * car.on_front, v['stiff_front']), (slow['rear'], mass * (1 - car.on_front), v['stiff_rear'])):
            sink.append(max(down, 0) * fastest * 0.75 / ((2 * np.pi * hz) ** 2 * load))
        miss['floor above the road, front'] = (sink[0] + 0.022 - v['ride']) / 0.03
        miss['floor above the road, rear'] = (sink[1] + 0.022 - v['ride'] - v['rake']) / 0.03
        if p.hybrid:
            miss['front motors stay cool'] = lap['motor_rms'] / max(run.motors, 1.0) / electric.STEADY - 1
            miss['motor at the gearbox stays cool'] = lap['mate_rms'] / max(run.mate, 1.0) / electric.STEADY - 1
            miss['cells stay cool in a sprint'] = back['run']['warmer'] / electric.RISES - 1
            miss['battery holds what a lap needs'] = lap['swing'] / max(run.battery, 1.0) - 1
            miss['every lap can be repeated'] = -lap['left'] / max(lap['used_j'], 1e3) - 0.03
        self.lap_s, self.back_s, bad = lap['time'], back['time'], self._bad()
        self.plain = float(min(self.lap_s + self.back_s, 400.0) + 1000 * bad + min(bad, 0.02) * 50)
        self.value = self.plain if self.aim == 0.5 else float(min(2 * (self.aim * self.lap_s + (1 - self.aim) * self.back_s), 400.0) + 1000 * bad + min(bad, 0.02) * 50)
        self.goals = (self.lap_s, self.back_s, car.kerb) if bad <= 1e-9 else None


def best(cars: list, need: int) -> np.ndarray:
    """Values of a generation: exact for its ``need`` best, a floor that lies above all of those for the others."""
    for q in cars:
        q.step()
    while True:
        order = sorted(cars, key=lambda q: q.floor)
        todo = next((q for q in order[:need] if q.value is None), None)
        if todo is None:
            return np.array([q.floor for q in cars])
        todo.step()
