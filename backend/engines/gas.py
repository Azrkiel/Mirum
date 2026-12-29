"""What the charge of an engine holds: fresh mixture, and burned gas with its dissociation at high temperature.

The burned gas comes from ``gas_table.json``, made with Cantera (``tools/burned_gas.py``: equilibrium with GRI-Mech 3.0 thermodynamics) for 20 and
120 bar, frozen below 1700 K. Energies count from 298 K. SI units, and every function takes arrays. A fuel is its number in ``FUELS``."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

_TABLE = json.loads(Path(__file__).with_name('gas_table.json').read_text(encoding='utf-8'))
FUELS = tuple(_TABLE['fuels'])  # petrol, e85
_ROWS = [_TABLE['fuels'][f] for f in FUELS]
AFR = np.array([r['afr'] for r in _ROWS])  # kg of air that just burns 1 kg
LHV = np.array([float(r['lhv']) for r in _ROWS])  # J/kg
EVAPORATION = np.array([350e3, 840e3])  # J/kg to become vapour
OCTANE = np.array([98.0, 107.0])  # research octane number as sold
DENSITY = np.array([745.0, 781.0])  # kg/m3, liquid
R_AIR, R_FUEL = 287.0, np.array([73.0, 168.0])
_VAPOUR = np.array([[330.0, 4.55, -1.72e-3], [470.0, 3.10, -7.0e-4]])  # cv = a + b T + c T2: iso-octane; ethanol with a little petrol
_PHI, _P = np.array(_TABLE['phi']), np.array(_TABLE['p_bar']) * 1e5
_STEP = _TABLE['T'][1] - _TABLE['T'][0]
_U, _R = np.array([r['u'] for r in _ROWS]) * 1e3, np.array([r['R'] for r in _ROWS])
_COMPLETE = np.array([r['complete'] for r in _ROWS])
_LN = np.log(_P[1] / _P[0])
_AIR = (725.4, -0.16549, 5.14e-4, -2.196e-7)  # cv of air, 280 to 1300 K within 0.4 % of Cantera's


def _between(phi):
    phi = np.clip(np.asarray(phi, float), _PHI[0], _PHI[-1])
    k = np.clip(np.searchsorted(_PHI, phi) - 1, 0, len(_PHI) - 2)
    return k, (phi - _PHI[k]) / (_PHI[k + 1] - _PHI[k])


def released(phi, fuel=0):
    """J that 1 kg of fuel gives when it burns at ``phi`` (1 is just enough air): rich mixtures leave CO and H2 behind."""
    k, t = _between(phi)
    fuel = np.asarray(fuel, int)
    return LHV[fuel] * (_COMPLETE[fuel, k] * (1 - t) + _COMPLETE[fuel, k + 1] * t)


def fuel_share(phi, fuel=0):
    """kg of fuel in 1 kg of fresh mixture."""
    return phi / (AFR[np.asarray(fuel, int)] + phi)


class Burned:
    """Energy and gas constant of burned gas for one mixture and fuel per element."""

    def __init__(self, phi, fuel=0):
        phi = np.atleast_1d(np.asarray(phi, float))
        fuel = np.broadcast_to(np.asarray(fuel, int), phi.shape)
        k, t = _between(phi)
        t = t[:, None, None]
        self.u_rows = _U[fuel, k] * (1 - t) + _U[fuel, k + 1] * t
        self.r_rows = _R[fuel, k] * (1 - t) + _R[fuel, k + 1] * t
        self.rows = np.arange(len(phi))
        self.cool = self.r_rows[:, 0, 0]

    def _at(self, T):
        x = (T - 300.0) / _STEP
        n = np.clip(x.astype(int), 0, self.u_rows.shape[2] - 2)
        return n, x - n

    def state(self, T, p):
        """(u, cv, R) at temperature ``T`` and pressure ``p``."""
        n, f = self._at(T)
        w = np.clip(np.log(np.maximum(p, 1e3) / _P[0]) / _LN, -0.4, 1.4)
        i = self.rows
        a0, a1, b0, b1 = self.u_rows[i, 0, n], self.u_rows[i, 0, n + 1], self.u_rows[i, 1, n], self.u_rows[i, 1, n + 1]
        low, high = a0 + w * (b0 - a0), a1 + w * (b1 - a1)
        r0, r1 = self.r_rows[i, 0, n], self.r_rows[i, 0, n + 1]
        return low + f * (high - low), (high - low) / _STEP, r0 + np.clip(f, 0, 1) * (r1 - r0)

    def cv_cool(self, T):
        """cv where nothing dissociates any more."""
        n, _ = self._at(np.minimum(T, 1650.0))
        i = self.rows
        return (self.u_rows[i, 0, n + 1] - self.u_rows[i, 0, n]) / _STEP

    def u_cool(self, T):
        n, f = self._at(np.minimum(T, 1650.0))
        i = self.rows
        return self.u_rows[i, 0, n] + f * (self.u_rows[i, 0, n + 1] - self.u_rows[i, 0, n])


def fresh_cv(T, share, fuel=0):
    """cv of air with the share ``share`` of fuel vapour."""
    a, b, c, d = _AIR
    v = _VAPOUR[np.asarray(fuel, int)]
    return (1 - share) * (a + T * (b + T * (c + T * d))) + share * (v[..., 0] + T * (v[..., 1] + T * v[..., 2]))


def fresh_u(T, share, fuel=0):
    """Energy of fresh mixture from 298 K."""
    a, b, c, d = _AIR
    v = _VAPOUR[np.asarray(fuel, int)]

    def whole(t):
        return (1 - share) * t * (a + t * (b / 2 + t * (c / 3 + t * d / 4))) + share * t * (v[..., 0] + t * (v[..., 1] / 2 + t * v[..., 2] / 3))
    return whole(T) - whole(298.0)


def fresh_r(share, fuel=0):
    return (1 - share) * R_AIR + share * R_FUEL[np.asarray(fuel, int)]
