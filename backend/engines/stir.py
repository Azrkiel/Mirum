"""How the intake stirs the cylinder, and what of it is left when the spark comes: two equations over the turn of the shaft.

Gas shoots past the intake valves at the speed that the pressure gives it. The port turns part of that into one large roll across the bore, the **tumble**, and the rest breaks up into eddies, the **turbulence**. The roll lives while the room is about as high as it is wide. When the
piston comes up the roll is pressed flat, spins faster, shears itself to pieces and hands its energy to the eddies: that is what a fast flame needs, and why it comes just in time.

Per step: the turning of the roll (kg m2/s) grows by the jet and fades by shear; the energy of the eddies (J/kg) grows by that same shear, by the rest of the jet and by being squeezed, and is eaten by friction. One roll, one size of eddy, no walls in the way: not the flow itself, which only a 3D solution
knows. Four constants were set on Honda's measured good and plain port at 2,000 rpm, on the old rule of thumb for an engine without tumble, on the usual loss of eddies (0.16), and on two Formula 1 engines, which do burn their charge in time. No measured flow above 2,500 rpm was found. ``docs/engines/airflow.md`` says how far off
each of them comes out. An opposed-piston cylinder has ports in its wall that make a swirl instead of a tumble, so there the old rule stays."""
from __future__ import annotations

import numpy as np

CP, R, GAMMA, WARM = 1005.0, 287.0, 1.4, 310.0  # J/kgK, J/kgK, and K of the gas in the intake port
TURNS, REST, SHEAR, EATS = 0.234, 0.018, 0.89, 0.125  # of the jet: what a strong tumble port turns into the roll, and what becomes eddies at once; then how hard the roll is sheared and how fast eddies are eaten
SIZE = 0.22  # eddies over the height of the room, as in flame.py
WIDEST = 0.06  # and never more than this share of the square root of the bore's area


def jet(before, inside) -> np.ndarray:
    """m/s of gas through a valve from ``before`` to ``inside`` Pa; never faster than sound."""
    ratio = np.clip(np.asarray(inside, float) / np.asarray(before, float), 0.5283, 1.0)
    return np.sqrt(2 * CP * WARM * (1 - ratio ** ((GAMMA - 1) / GAMMA)))


def stir(trace: dict, bore: float, rpm: float, port: float = 1.0) -> dict:
    """``trace``: arrays over the last cycle as ``cycle.run`` keeps them (angle, V, p, T, p_in, in_kg_s, out_kg_s). ``port``: how much of the jet's turning the port keeps, 1 for a strong tumble port. Two rounds of the cycle, so that it begins as it ends.
    Gives for every angle the ``turbulence`` (rms, m/s) and the ``tumble`` (turns of the roll for one of the shaft)."""
    area = np.pi / 4 * bore**2
    a, V, p, T = (np.asarray(trace[k], float) for k in ('angle', 'V', 'p', 'T'))
    m = p * V / R / T
    h = V / area
    into, out = np.maximum(trace['in_kg_s'], 0.0), np.maximum(trace['out_kg_s'], 0.0) + np.maximum(-np.asarray(trace['in_kg_s'], float), 0.0)
    v = np.where(into > 0, jet(trace['p_in'], p), 0.0)
    dt = (a[1] - a[0]) / 6 / rpm
    squeeze = np.gradient(np.log(m / V), dt) * np.asarray(trace['closed'], float)
    heavy = bore**2 / 16 + h**2 / 12  # m2: how hard a kilogram is to turn about an axis across the bore
    flat = np.abs(bore / h - h / bore) / 2
    length = np.minimum(SIZE * h, WIDEST * np.sqrt(area))
    spin, k = 0.0, 1.0  # m2/s and J/kg
    w, q = np.zeros(len(a)), np.zeros(len(a))
    for _ in range(2):
        for i in range(len(a)):
            fresh = into[i] * dt / m[i]
            spin += fresh * (TURNS * port * v[i] * bore / 2 - spin)
            turn = spin / heavy[i]
            made = SHEAR * length[i] * np.sqrt(k) * (turn * flat[i]) ** 2  # W/kg that the shear of a flattened roll takes from it
            energy = spin**2 / heavy[i] / 2
            part = min(made * dt / max(energy, 1e-12), 0.5)
            spin *= np.sqrt(1 - part)
            k += part * energy + fresh * (REST * v[i] ** 2 / 2 - k) + 2 / 3 * k * squeeze[i] * dt
            k = k / (1 + EATS * np.sqrt(k) / length[i] * dt)
            w[i], q[i] = turn, k
    return {'angle': a, 'turbulence': np.sqrt(2 / 3 * q), 'tumble': w / (rpm * np.pi / 30), 'size': length, 'jet': v}
