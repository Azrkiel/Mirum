"""Optional compiled road integration for evolutionary scoring, not delivery."""
from __future__ import annotations

import ctypes
import os
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import road

BATCH = 64


@lru_cache(maxsize=2)
def _load(path, symbol):
    if not Path(path).is_absolute():
        raise ValueError('MIRUM_VEHICLE_LIB must be an absolute path')
    fn = getattr(ctypes.CDLL(path), symbol)
    size = ctypes.c_size_t
    vector = np.ctypeslib.ndpointer(dtype=np.float64, flags=('C_CONTIGUOUS', 'ALIGNED'))
    fn.argtypes = [size, size, vector, size, vector, size]
    fn.restype = ctypes.c_int
    return fn


def kernel():
    path = os.environ.get('MIRUM_VEHICLE_LIB')
    return _load(path, 'mirum_road_v1') if path else None


def integrate(runs, s, bend):
    """Return lap detail and 0–400–0 cost in order. No fallback on native errors."""
    if not runs:
        return []
    fn = kernel()
    if fn is None:
        return [(road.lap(run, s, bend, detail=True), road.there_and_back(run)['cost']) for run in runs]
    if not 1 <= len(runs) <= BATCH or not 2 <= len(s) <= 100_000 or len(s) != len(bend):
        raise ValueError('Invalid road batch dimensions')
    rows, finish = [], []
    for run in runs:
        table, back, k, ds, limit, curves = road._lap_table(run, s, bend)
        params = [run.mass, run.shift, run.lag, run.motors, run.battery, road.SLIPS]
        rows.extend([params, *road._sprint_table(run, False), *curves, limit])
        finish.append((run, table, back))
    data = np.concatenate([k, ds, *rows], dtype=np.float64)
    output = np.empty((len(runs), len(s) + 1), dtype=np.float64)
    status = fn(len(s), len(runs), data, data.size, output, output.size)
    if status:
        raise RuntimeError(f'Native road integration failed: {status}')
    results = []
    for (run, table, back), row in zip(finish, output):
        lap = road._lap_result(run, bend, table, back, ds, row[1:], True)
        # Positive = time to 400; negative = minus terminal speed in m/s.
        up = float(row[0])
        cost = up + road.stop(run, 400 / 3.6)[0] if up > 0 else 60.0 + (400 + up * 3.6) * 0.5
        results.append((lap, cost))
    return results


def outline(shell, x, count):
    """Scoring grid only; exported geometry still uses the reference outline."""
    from .shape import INNER, MELT

    path = os.environ.get('MIRUM_VEHICLE_LIB')
    if not path:
        return shell._outline(x, count)
    fn = _load(path, 'mirum_outline_v1')
    rows, y = shell._columns(x, count)
    if len(rows) != 4:
        raise ValueError('Expected hull, canopy and two fenders')
    bounds = [1.4 * np.max(rows[0][4]) + 0.05, 1.4 * max(float(np.max(rows[0][3])), shell.canopy.top, 0.3)]
    stations = np.hstack([field for row in rows for field in row] + [y])
    data = np.concatenate([bounds, [INNER, MELT], stations.ravel()], dtype=np.float64)
    out = np.empty((len(x), 2, y.shape[1]), dtype=np.float64)
    status = fn(len(x), y.shape[1], data, data.size, out, out.size)
    if status:
        raise RuntimeError(f'Native outline failed: {status}')
    return np.concatenate([y, y[:, -2::-1]], axis=1), np.concatenate([out[:, 0], out[:, 1, -2::-1]], axis=1)
