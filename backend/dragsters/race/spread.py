"""How sure a predicted time is, and how often the car beats a given one.

Two kinds of doubt are kept apart. What nobody knows about the model is the same in every race of one day: the push of a real
cartridge, how the skin's layer behaves, how far the air estimate is off, how the track rolls. What changes from race to race
is the cartridge's filling, the launch and small things about the build. Every range below is stated, and none was fitted to a
time that the car is compared with.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from .run import Car, Cartridge, race

# Standard deviations, or (low, high) for what may be anywhere in between. One draw holds for a whole day of races.
OF_THE_DAY = {
    'impulse': 0.05,  # push of the cartridge make and batch against the published fit
    'burn': 0.10,  # how long it lasts at the same total push
    'drag': 0.12,  # the air estimate against the truth, after the 3D check
    'rolling': (0.006, 0.018),  # rolling resistance: hard plastic on a clean metal track to a jointed one
    'line_n': (0.005, 0.04),  # drag of the guide line
    'mass_g': (0.0, 0.6),  # what the builder ends up above the plan; never below, the scale decides that
    'turning': 0.08,  # wheels as made against wheels as drawn
    'air': 0.02,  # weather
}
FROM_RACE_TO_RACE = {'impulse': 0.015, 'drag': 0.02, 'delay_s': (0.0, 0.012)}  # filling, alignment, and the pin and the gate


def _draw(rng, how, shape):
    return rng.uniform(*how, shape) if isinstance(how, tuple) else rng.standard_normal(shape) * how


def races(car: Car, *, rough: float, calm: float, days: int = 400, runs: int = 10, seed: int = 0, cartridge: Cartridge = Cartridge(), track_m: float = 20.0) -> np.ndarray:
    """Times ``(days, runs)``. ``rough`` and ``calm`` are the drag areas with a turbulent and with a mostly laminar skin; a day lies anywhere between."""
    rng = np.random.default_rng(seed)
    day = {k: _draw(rng, how, (days, 1)) for k, how in OF_THE_DAY.items()}
    each = {k: _draw(rng, how, (days, runs)) for k, how in FROM_RACE_TO_RACE.items()}
    area = calm + (rough - calm) * rng.uniform(0, 1, (days, 1))
    push = (1 + day['impulse']) * (1 + each['impulse'])
    burn = np.maximum(1 + day['burn'], 0.6)
    many = replace(car, mass_g=car.mass_g + day['mass_g'] + 0 * push, rolling_mass_g=car.rolling_mass_g * (1 + day['turning']), rolling=day['rolling'], line_n=day['line_n'],
                   drag_area=area * np.maximum(1 + day['drag'], 0.5) * (1 + np.abs(each['drag'])))
    shots = replace(cartridge, peak_n=cartridge.peak_n * push / burn, decay_s=cartridge.decay_s * burn, lasts_s=cartridge.lasts_s * burn)
    return race(many, shots, track_m=track_m, air=1.204 * (1 + day['air']), step=1e-3)['time_s'] + each['delay_s']


def summary(times: np.ndarray, beat: float | None = None) -> dict:
    out = {'middle_s': float(np.median(times)), 'low_s': float(np.quantile(times, .05)), 'high_s': float(np.quantile(times, .95)), 'slowest_s': float(times.max()),
           'days': times.shape[0], 'runs': times.shape[1], 'from_race_to_race_s': float(times.std(axis=1).mean())}
    if beat is not None:
        won = times < beat
        out.update(beat_s=beat, races_won=float(won.mean()), all_won=float(won.all(axis=1).mean()))
    return out
