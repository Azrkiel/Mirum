"""The run down the track, and what the axles carry on the way. Numpy only; every input may be an array (one entry per race).

Straight-line motion of one mass with turning wheels, pushed by the cartridge and held back by the air, the rolling wheels,
the bearings and the guide line. What is not in it: the wheels hopping, the car weaving on its line, or how fast the pin
punctures the cartridge.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from smooth import loops

G = 9.81
AIR = 1.204  # kg/m3 at 20 C, sea level
REFERENCE_SPEED = 20.0  # m/s, at which drag and lift areas are given


@dataclass(frozen=True)
class Cartridge:
    """An 8 g CO2 cartridge. The push is a published fit to measured Pitsco 8 g cartridges (AeroTune by J. Pua, MIT licence):
    ``peak * exp(-t / decay)`` until ``lasts``. Shell and gas together are 28 to 29 g on makers' data sheets."""
    peak_n: float = 9.2
    decay_s: float = 0.25
    lasts_s: float = 0.5
    gas_g: float = 8.0
    shell_g: float = 20.5

    @property
    def impulse(self):
        return self.peak_n * self.decay_s * (1 - np.exp(-self.lasts_s / self.decay_s))


@dataclass(frozen=True)
class Car:
    """What the run needs to know of a car. Lengths in mm, masses in g, areas in mm2."""
    mass_g: float  # finished car without its cartridge, as the rules weigh it
    rolling_mass_g: float  # what the turning wheels and axles add to the mass that has to be sped up
    drag_area: float  # drag / (air density / 2 * speed^2), at REFERENCE_SPEED
    lift_area: float = 0.0  # upward
    pitch_volume: float = 0.0  # nose-up moment about the track below the front axle, same scaling, mm3
    friction_share: float = 0.4  # part of the drag that is skin friction, which grows slower than speed squared
    rolling: float = 0.010  # rolling resistance per load, hard plastic on a smooth track
    bearing: float = 0.0015  # friction of the bearings per load, at the axle's surface
    axle_over_wheel: float = 0.06  # axle radius / wheel radius
    line_n: float = 0.01  # the guide line through its eyes
    wheelbase: float = 150.0
    front_axle_x: float = 60.0
    cg_x: float = 150.0  # of the car without its cartridge
    cg_z: float = 25.0
    cartridge_x: float = 250.0  # of the cartridge's own balance point
    thrust_z: float = 35.5


def race(car: Car, cartridge: Cartridge = Cartridge(), *, track_m: float = 20.0, air: float = AIR, step: float = 2e-4,
         longest_s: float = 4.0, history: bool = True) -> dict:
    """Time, speeds and axle loads, and for one race the ``history`` of it, which a search does not need. ``time_s`` is nan for a car that does not arrive."""
    every = (*vars(car).values(), *vars(cartridge).values(), air)
    quick = None if history or any(np.ndim(v) for v in every) else loops.here()
    if quick is not None:
        found = quick('race', np.array([*every, track_m, step, longest_s], float), (5,))
        return dict(zip(('time_s', 'top_speed_m_s', 'top_acceleration_m_s2', 'least_front_n', 'least_rear_n'), found.tolist())) | {'history': []}
    fields = np.broadcast_arrays(*[np.asarray(v, float) for v in (*vars(car).values(), *vars(cartridge).values(), air)])
    shape = fields[0].shape
    c = Car(*[f.ravel() for f in fields[:len(vars(car))]])
    g = Cartridge(*[f.ravel() for f in fields[len(vars(car)):-1]])
    rho = fields[-1].ravel()
    n = len(rho)
    mass, rolling, gas0 = c.mass_g / 1e3 + g.shell_g / 1e3, c.rolling_mass_g / 1e3, g.gas_g / 1e3
    half = rho / 2 * 1e-6
    x, v, t, burned = np.zeros(n), np.zeros(n), 0.0, np.zeros(n)
    done, finish, top_v, top_a = np.zeros(n, bool), np.full(n, np.nan), np.zeros(n), np.zeros(n)
    least_front, least_rear = np.full(n, np.inf), np.full(n, np.inf)
    base = c.wheelbase / 1e3
    rows = []
    while t < longest_s and not done.all():
        push = np.where(t + step / 2 <= g.lasts_s, g.peak_n * np.exp(-(t + step / 2) / g.decay_s), 0.0)  # in the middle of the step, so that a long one costs little
        gas = gas0 * np.clip(1 - burned / g.impulse, 0, 1)
        total = mass + gas
        q = half * v * v
        slower = np.maximum(v / REFERENCE_SPEED, 0.05) ** -0.35
        drag = q * c.drag_area * (1 - c.friction_share + c.friction_share * slower)
        lift = q * c.lift_area
        carried = np.maximum(total * G - lift, 0.0)
        held = drag + (c.rolling + c.bearing * c.axle_over_wheel) * carried + np.where(v > 0, c.line_n, 0.0)
        a = np.maximum(push - held, np.where(v > 0, -np.inf, 0.0)) / (total + rolling)
        # Moments about the front contact: weight, the push and the inertia of the mass above the track, and the air
        cart = (g.shell_g / 1e3 + gas)
        x_cg = (c.mass_g / 1e3 * c.cg_x + cart * c.cartridge_x) / (c.mass_g / 1e3 + cart)
        z_cg = (c.mass_g / 1e3 * c.cg_z + cart * c.thrust_z) / (c.mass_g / 1e3 + cart)
        rear = (total * G * (x_cg - c.front_axle_x) / 1e3 - push * c.thrust_z / 1e3 + total * a * z_cg / 1e3 + q * c.pitch_volume / 1e3) / base
        front = total * G - lift - rear
        least_front, least_rear = np.where(done, least_front, np.minimum(least_front, front)), np.where(done, least_rear, np.minimum(least_rear, rear))
        if n == 1:
            rows.append((t, float(x[0]), float(v[0]), float(a[0]), float(push[0]) if np.ndim(push) else float(push), float(drag[0]), float(front[0]), float(rear[0])))
        v_new = np.maximum(v + a * step, 0.0)
        x_new = x + (v + v_new) / 2 * step
        now = ~done & (x_new >= track_m)
        finish = np.where(now, t + step * (track_m - x) / np.maximum(x_new - x, 1e-12), finish)
        done |= now
        burned = burned + push * step
        x, v, t = x_new, v_new, t + step
        top_v, top_a = np.where(done & ~now, top_v, np.maximum(top_v, v)), np.maximum(top_a, a)

    def back(value):
        return value.reshape(shape) if shape else float(value[0])
    return {'time_s': back(finish), 'top_speed_m_s': back(top_v), 'top_acceleration_m_s2': back(top_a),
            'least_front_n': back(least_front), 'least_rear_n': back(least_rear), 'history': rows}


def without(car: Car, **changes) -> Car:
    return replace(car, **changes)
