"""The quickest cars that anybody has timed, and how a car of Mirum does on the same tests. They are only ever compared with.

A mark counts against a car only on its own test. Where a test cannot be driven here (a road whose line or height nobody publishes), the mark stands in the list and says so. Sources: docs/cars/sources.md."""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from . import road
from .road import Runner
from .tyres import SLICK, Tyre

MILE, FOOT, INCH = 1609.344, 0.3048, 0.0254
FAR = {'1000 ft': 1000 * FOOT, '1/4 mile': MILE / 4, '1/2 mile': MILE / 2, '1 mile': MILE}
TIMES_OFF = 0.14  # the simulator's seconds for cars that it was not fitted to: up to so much too short


@dataclass(frozen=True)
class Mark:
    test: str  # a track, a distance, '0-97 km/h', '0-400-0', 'top', or a road that is not here
    who: str
    kind: str  # 'race car', 'tuned car', 'dragster', 'fan car', 'hill climb car', 'sold car'
    value: float
    unit: str  # s, or km/h at the end of a distance
    how: str = ''
    rolls: float = 0.0  # m before the clock starts


MARKS = (
    Mark('Spa', 'Formula 1, McLaren, 2025', 'race car', 100.501, 's', 'dry qualifying'), Mark('Spa', 'Porsche 919 Hybrid Evo, 2018', 'race car', 101.770, 's', 'freed of its rules'),
    Mark('Monza', 'Formula 1, Red Bull, 2025', 'race car', 78.792, 's', 'dry qualifying'), Mark('Suzuka', 'Formula 1, Red Bull, 2025', 'race car', 86.983, 's', 'dry qualifying'), Mark('Austin', 'Formula 1, Mercedes, 2019', 'race car', 92.029, 's', 'dry qualifying'),
    Mark('SaoPaulo', 'Formula 1, Mercedes, 2018', 'race car', 67.281, 's', 'dry qualifying'), Mark('Budapest', 'Formula 1, Mercedes, 2020', 'race car', 73.447, 's', 'dry qualifying'), Mark('Spielberg', 'Formula 1, Mercedes, 2020', 'race car', 62.939, 's', 'dry qualifying'),
    Mark('Hockenheim', 'Formula 1, Ferrari, 2018', 'race car', 71.212, 's', 'dry qualifying'), Mark('Hockenheim', 'McMurtry Speirling, 2024', 'fan car', 84.43, 's', 'at 75 % of its power and downforce'),
    Mark('1000 ft', 'Top Fuel dragster, 2019', 'dragster', 3.623, 's', 'glued track', FOOT), Mark('1/4 mile', 'Pro Mod, 2026', 'dragster', 5.596, 's', 'glued track', FOOT),
    Mark('1/4 mile', 'Ford Mustang of B. LaSala, 2026', 'tuned car', 5.879, 's', 'glued track', FOOT), Mark('1/4 mile', 'Dodge Viper of N. Dunphy, 2026', 'tuned car', 5.974, 's', 'glued track; drives on roads between the tracks', FOOT),
    Mark('1/4 mile', 'McMurtry Speirling', 'fan car', 7.97, 's', ''), Mark('0-97 km/h', 'McMurtry Speirling', 'fan car', 1.55, 's', ''), Mark('0-400-0', 'Koenigsegg Jesko Absolut, 2025', 'sold car', 25.21, 's', 'damp airfield'),
    Mark('1/2 mile', 'Lamborghini Huracan of Underground Racing', 'tuned car', 418.0, 'km/h', 'airfield'), Mark('1 mile', 'Ford GT of M2K Motorsports, 2019', 'tuned car', 483.4, 'km/h', 'runway'),
    Mark('top', 'Yangwang U9 Xtreme, 2026', 'sold car', 503.17, 'km/h', 'one way'),
    Mark('Nordschleife', 'Porsche 919 Hybrid Evo, 2018', 'race car', 319.546, 's', 'freed of its rules'), Mark('Pikes Peak', 'Volkswagen ID.R, 2018', 'hill climb car', 477.148, 's', ''), Mark('Goodwood hill', 'McMurtry Speirling, 2022', 'fan car', 39.08, 's', ''),
)

# Race cars as the simulator sees them, to learn how far off it is for cars that live of downforce or of a fan. Weights, power and tyres are published; the areas of drag and downforce are estimates of engineers outside of the teams
GRAND_PRIX = Runner(mass=745, front=0.453, height=0.335, wheelbase=3.6, track=1.6, drag=1.56, down_front=2.20, down_rear=2.68, tyre_front=Tyre(0.305, 0.670, 13 * INCH), tyre_rear=Tyre(0.405, 0.670, 13 * INCH), power=735e3, drive='rear', compound=SLICK, lag=0.0)
EVO = Runner(mass=908, front=0.48, height=0.32, wheelbase=2.95, track=1.6, drag=0.95, down_front=2.0, down_rear=2.6, tyre_front=Tyre(0.31, 0.71, 18 * INCH), tyre_rear=Tyre(0.31, 0.71, 18 * INCH), power=853e3, drive='all', split=0.40, compound=SLICK, lag=0.0)
SPEIRLING = Runner(mass=1075, front=0.45, height=0.35, wheelbase=2.2, track=1.35, drag=0.5, down_front=0.1, down_rear=0.1, tyre_front=Tyre(0.24, 0.65, 18 * INCH), tyre_rear=Tyre(0.30, 0.69, 18 * INCH), power=559e3, drive='rear', fan=14.7e3, fan_front=0.45, compound=SLICK, lag=0.0, lap_top=249 / 3.6)
RACERS = {'Formula 1': GRAND_PRIX, 'Porsche 919': EVO, 'McMurtry': SPEIRLING}


def timed(run: Runner, metres: float, *, ahead: float = 0.0, fast: bool = False) -> tuple[float, float]:
    """(s, km/h at the end) over a distance from standing. ``ahead``: m that it rolls before the clock starts, one foot on a drag strip."""
    way = np.array(road.sprint(replace(run, launch=ahead), to=900.0, fast=fast)['trace'])
    t, v, x = np.concatenate([[[0.0, 0.0, -ahead]], way]).T
    if x[-1] < metres:  # at its top speed by then
        t, v, x = np.append(t, t[-1] + (metres - x[-1]) / v[-1] + 1.0), np.append(v, v[-1]), np.append(x, metres + v[-1])
    return float(np.interp(metres, x, t) - np.interp(0.0, x, t)), float(np.interp(metres, x, v) * 3.6)


def found(run: Runner, mark: Mark, *, tracks: dict | None = None, fast: Runner | None = None) -> float | None:
    """What the simulator gives a car on the test of a mark. ``tracks``: {name: (s, bend)} of real race lines. ``fast``: the car as set for top speed, for the tests on a runway. None: that test cannot be driven here."""
    if mark.test in FAR:
        best = [timed(run, FAR[mark.test], ahead=mark.rolls)] + ([timed(fast, FAR[mark.test], ahead=mark.rolls, fast=True)] if fast else [])
        return min(t for t, _ in best) if mark.unit == 's' else max(v for _, v in best)
    if mark.test == '0-97 km/h':
        way = np.array(road.sprint(replace(run, launch=0.0), to=120.0)['trace'])
        return float(np.interp(60 * MILE / 3600, np.append(0.0, way[:, 1]), np.append(0.0, way[:, 0])))
    if mark.test == '0-400-0':
        return road.there_and_back(run)['time']
    if mark.test == 'top':
        return road.top_speed(fast or run) * 3.6
    if tracks and mark.test in tracks:
        s, bend = (np.asarray(q, float) for q in tracks[mark.test])
        return float(road.lap(run, s, bend, last=True))
    return None


def against(run: Runner, *, tracks: dict | None = None, fast: Runner | None = None, rated: float = np.inf) -> list[dict]:
    """A row for every mark: what the car does there, and whether it wins: 'yes' when it still does with the simulator as far off as it can be, 'likely' when only its likely number does, 'no', or 'not driven'."""
    rows = []
    for m in MARKS:
        mine = found(run, m, tracks=tracks, fast=fast)
        row = {'test': m.test, 'rival': m.who, 'kind': m.kind, 'theirs': m.value, 'unit': m.unit, 'how': m.how, 'ours': None, 'worst': None, 'wins': 'not driven'}
        if mine is not None:
            if m.unit == 's':
                worst = mine * (1 + TIMES_OFF)
                wins = 'yes' if worst < m.value else 'likely' if mine < m.value else 'no'
            else:
                mine = min(mine, rated * 3.6)
                worst = mine / (1 + TIMES_OFF / 2)  # speeds grow with about the half power of what is pushed for
                wins = 'yes' if worst > m.value else 'likely' if mine > m.value else 'no'
            row.update(ours=round(mine, 2), worst=round(worst, 2), wins=wins)
        rows.append(row)
    return rows


def table(rows: list[dict]) -> list[str]:
    """For the scorecard: every mark whose test was driven."""
    def say(x, unit):
        return f'{x:.0f} km/h' if unit == 'km/h' else f'{x:.2f} s'
    driven = [r for r in rows if r['ours'] is not None]
    if not driven:
        return []
    return ['## Against the quickest cars', '', f'Theirs are measured. This car\'s are simulated, and the simulator has been up to {TIMES_OFF:.0%} too quick, so a win counts only if it stands at the far end of that.', '', '| Test | Rival | Theirs | This car | At worst | Quicker? |', '|---|---|---|---|---|---|',
            *(f'| {r["test"]} | {r["rival"]}{" (" + r["how"] + ")" if r["how"] else ""} | {say(r["theirs"], r["unit"])} | {say(r["ours"], r["unit"])} | {say(r["worst"], r["unit"])} | {r["wins"]} |' for r in driven), '']


__all__ = ['MARKS', 'RACERS', 'Mark', 'against', 'found', 'table', 'timed']
