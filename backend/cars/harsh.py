"""Bad days: what a finished car does when grip, fan, battery, brakes or weight are not what it was designed for.

The same runner that drove the car's lap drives it again with one thing worse at a time, in its skin and with its gears as they are. Nothing is set anew for the day, so each row is what a driver would meet."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import road
from .car import G, PERSON, Built
from .judge import HARDER, brakes_heat, judge, _ring

BEND = (30.0, 50.0, 70.0, 90.0)  # m/s


def days(car: Built, detail: dict) -> list[dict]:
    """Rows of (day, what it means, lap, to_400_and_back, front_disc, rear_disc). ``detail``: ``judge(car, detail=True)`` with the air that the car is believed to have."""
    run, track, out = detail['runner'], _ring(), []

    def go(day, means, r):
        lap = road.lap(r, *track, detail=True)
        heat = brakes_heat(car, r, lap)
        out.append({'day': day, 'means': means, 'lap': float(lap['time']), 'to_400_and_back': float(road.there_and_back(r)['time']), **{f'{end}_disc': float(max(heat[end]['track'], heat[end]['stop'])) for end in ('front', 'rear')}})
    go('as designed', '', run)
    go('a bad day', 'engine, grip and downforce weaker and drag higher, all at once', _all(run, detail))
    go('grip 20 % less', 'cold or worn slicks', replace(run, compound=replace(run.compound, grip=run.compound.grip * 0.8)))
    if run.fan:
        go('skirts twice as far from the road', 'the same fan power gives 63 % of the force', replace(run, fan=run.fan * 0.63))
        go('one of two fans stops', 'half the flow through the same leaks gives about 40 % of the force', replace(run, fan=run.fan * 0.4))
        go('both fans stop', 'driven on carefully', replace(run, fan=0.0))
    if run.battery:
        go('battery empty', 'the motors only get what the exhaust gives', replace(run, battery_out=1e3, battery=1.0))
        go('battery full', 'the motors cannot brake, so the discs take it all', replace(run, battery_in=1.0))
    if run.shafts and run.shafts.setup.drives:
        go('the motors on the turbochargers stop', 'exhaust alone turns them', replace(run, shafts=replace(run.shafts, setup=replace(run.shafts.setup, drives=0.0, makes=0.0, holds=0.0))))
    if car.laden:
        two = car.laden
        go('with a passenger', f'{PERSON:.0f} kg in the second seat', replace(run, mass=two.mass, front=two.on_front, height=two.centre[1]))
    go('100 kg heavier', '', replace(run, mass=run.mass + 100))
    low = car.card['low'] / car.card['power']
    go("the engine gives the low end of its range", '', replace(run, power=run.power * low, curve=(run.curve[0], tuple(np.asarray(run.curve[1]) * low))))
    return out


def _all(run, detail):
    down = {k: getattr(run, k) * (HARDER['down'] if getattr(run, k) > 0 else 2 - HARDER['down']) for k in ('down_front', 'down_rear')}
    return replace(run, compound=replace(run.compound, grip=run.compound.grip * HARDER['grip']), drag=run.drag * HARDER['drag'], power=run.power * HARDER['power'], curve=(run.curve[0], tuple(np.asarray(run.curve[1]) * HARDER['power'])), **down)


def in_a_bend(run) -> list[dict]:
    """Both fans stop in the middle of a bend: the pull that the bend asks for, and what the tyres still hold, in g."""
    speed = np.array(BEND)
    asked, left = (road.corners(r, speed) * road.LAPS / G for r in (run, replace(run, fan=0.0)))
    return [{'kmh': float(v * 3.6), 'asked_g': float(a), 'left_g': float(b)} for v, a, b in zip(speed, asked, left)]


def table(rows: list[dict]) -> list[str]:
    """For the scorecard."""
    out = ['## Bad days', '', 'One thing worse at a time, and nothing set anew for it.', '', '| Day | Lap, s | 0 to 400 to 0 km/h, s | Hottest discs front and rear, C |', '|---|---|---|---|']
    return [*out, *(f'| {r["day"]}{": " + r["means"] if r["means"] else ""} | {r["lap"]:.1f} | {r["to_400_and_back"]:.1f} | {r["front_disc"]:.0f}, {r["rear_disc"]:.0f} |' for r in rows), '']
