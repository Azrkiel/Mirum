"""Two independent re-reads of a delivered STEP file (unification J1).

- OCCT XDE (``STEPCAFControl_Reader``) in a bounded worker process
  (``step_reader_occt_worker.py``), with the acceptance worker's limits.
- FreeCAD 1.0 ``FreeCADCmd`` (``step_reader_freecad.py``), found through ``MIRUM_FREECAD_BIN``
  or ``FreeCADCmd`` on ``PATH``. A missing binary or another major version is ``unavailable``,
  never skipped: without the second reader nothing reaches L1.

Each reader returns a plain dict. ``ok`` is true only for exactly one valid, closed solid with a
finite positive volume. Cylinder faces become holes through ``group_holes`` (pure, shared).
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIMEOUT_S = 60
FREECAD_MAJOR_MINOR = '1.0'
LINE_TOL_MM = 1e-6
PARALLEL_TOL = 1e-9
RADIUS_TOL_MM = 1e-6
ANGLE_TOL = 1e-6
TWO_PI = 2 * math.pi


def _sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _norm(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _unit(a):
    n = _norm(a)
    return [a[0] / n, a[1] / n, a[2] / n] if n > 0 else None


def same_axis(a: dict, b: dict) -> bool:
    """Two cylinder axes lie on one line (direction parallel up to sign, point on the other line)."""
    da, db = _unit(a['axis_dir']), _unit(b['axis_dir'])
    if da is None or db is None or _norm(_cross(da, db)) > PARALLEL_TOL:
        return False
    return _norm(_cross(_sub(b['axis_point'], a['axis_point']), da)) <= LINE_TOL_MM


def angular_union(ranges: list[list[float]]) -> float:
    """Length of the union of angular intervals on the circle, in [0, 2*pi]."""
    pieces = []
    for lo, hi in ranges:
        if not (math.isfinite(lo) and math.isfinite(hi)) or hi < lo:
            continue
        if hi - lo >= TWO_PI - ANGLE_TOL:
            return TWO_PI
        lo_m = lo % TWO_PI
        hi_m = lo_m + (hi - lo)
        if hi_m <= TWO_PI:
            pieces.append((lo_m, hi_m))
        else:
            pieces += [(lo_m, TWO_PI), (0.0, hi_m - TWO_PI)]
    pieces.sort()
    total, end = 0.0, -1.0
    for lo, hi in pieces:
        if lo > end:
            total += hi - lo
            end = hi
        elif hi > end:
            total += hi - end
            end = hi
    return min(total, TWO_PI)


def group_holes(cylinders: list[dict]) -> list[dict]:
    """Full holes: inward cylinder faces grouped by axis line and radius, covering the whole circle.

    A partial inward cylinder (a concave fillet, a slot end) is not a hole. Returned holes are
    sorted by diameter, then axis point, so both readers produce comparable lists.
    """
    groups: list[list[dict]] = []
    for cyl in cylinders:
        if not cyl.get('inward') or not (isinstance(cyl.get('radius'), (int, float)) and cyl['radius'] > 0):
            continue
        for group in groups:
            if abs(group[0]['radius'] - cyl['radius']) <= RADIUS_TOL_MM and same_axis(group[0], cyl):
                group.append(cyl)
                break
        else:
            groups.append([cyl])
    holes = []
    for group in groups:
        if angular_union([c['u_range'] for c in group]) >= TWO_PI - ANGLE_TOL:
            holes.append(dict(diameter_mm=2 * group[0]['radius'], axis_point=group[0]['axis_point'],
                              axis_dir=group[0]['axis_dir'], faces=len(group)))
    return sorted(holes, key=lambda h: (round(h['diameter_mm'], 9), [round(x, 6) for x in h['axis_point']]))


def finish(raw: dict) -> dict:
    """Raw reader JSON -> measurement with ``ok`` and a typed ``failure`` code."""
    out = dict(reader=raw.get('reader'), version=raw.get('version'), ok=False, failure=raw.get('failure'))
    if out['failure']:
        return out
    solids, loose = raw.get('solids'), (raw.get('loose_shells') or 0) + (raw.get('loose_faces') or 0)
    out.update(solids=solids)
    if solids != 1:
        out['failure'] = 'open_shell' if not solids and loose else 'not_one_solid'
        return out
    volume, lo, hi = raw.get('volume_mm3'), raw.get('bbox_min'), raw.get('bbox_max')
    if raw.get('valid') is not True:
        out['failure'] = 'invalid_solid'
    elif raw.get('closed') is not True:
        out['failure'] = 'open_shell'
    elif not (isinstance(volume, (int, float)) and math.isfinite(volume) and volume > 0) \
            or not (isinstance(lo, list) and isinstance(hi, list) and len(lo) == len(hi) == 3):
        out['failure'] = 'invalid_solid'
    if out['failure']:
        return out
    extents = [float(h - l) for l, h in zip(lo, hi)]
    if not all(math.isfinite(e) and e >= 0 for e in extents):
        out['failure'] = 'invalid_solid'
        return out
    out.update(ok=True, volume_mm3=float(volume), bbox_min=lo, bbox_max=hi, extents_mm=extents,
               holes=group_holes(raw.get('cylinders') or []))
    return out


def freecad_binary() -> str | None:
    configured = os.environ.get('MIRUM_FREECAD_BIN')
    if configured:
        return configured if os.path.isfile(configured) and os.access(configured, os.X_OK) else None
    return shutil.which('FreeCADCmd') or shutil.which('freecadcmd')


def _env(extra: dict | None = None) -> dict:
    # No provider keys or full inherited environment reach a reader.
    env = {name: os.environ[name] for name in ('PATH', 'HOME', 'LANG', 'TMPDIR') if name in os.environ}
    env.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1')
    env.update(extra or {})
    return env


async def _run(command: list[str], env: dict, cwd: str) -> bool:
    if __package__ and __package__.startswith('backend.'):
        from ..process_runner import ProcessRunner
    else:
        from process_runner import ProcessRunner
    runner = ProcessRunner(timeout=TIMEOUT_S, output_limit=1048576, memory_mb=3072)
    try:
        result = await runner.run(command, cwd=cwd, env=env)
    finally:
        await runner.close()
    return not result.get('code') and result.get('returncode') == 0


async def read_occt(step_path: str) -> dict:
    with tempfile.TemporaryDirectory(prefix='reread-occt-') as stage:
        out = Path(stage) / 'occt.json'
        ok = await _run([sys.executable, str(HERE / 'step_reader_occt_worker.py'), str(step_path), str(out)],
                        _env(), stage)
        if not ok or not out.is_file():
            return dict(reader='occt_xde', ok=False, failure='worker_failed')
        return finish(json.loads(out.read_text(encoding='utf-8')))


async def read_freecad(step_path: str) -> dict:
    binary = freecad_binary()
    if binary is None:
        return dict(reader='freecad', ok=False, failure='binary_missing')
    with tempfile.TemporaryDirectory(prefix='reread-freecad-') as stage:
        out = Path(stage) / 'freecad.json'
        ok = await _run([binary, str(HERE / 'step_reader_freecad.py')],
                        _env(dict(MIRUM_STEP_IN=str(step_path), MIRUM_STEP_OUT=str(out))), stage)
        if not ok or not out.is_file():
            return dict(reader='freecad', ok=False, failure='worker_failed')
        raw = json.loads(out.read_text(encoding='utf-8'))
        if not str(raw.get('version', '')).startswith(FREECAD_MAJOR_MINOR + '.'):
            return dict(reader='freecad', ok=False, failure='binary_missing', version=raw.get('version'))
        return finish(raw)


async def read_both(step_bytes: bytes) -> tuple[dict, dict]:
    """Write the delivered bytes once and read them with both readers."""
    with tempfile.TemporaryDirectory(prefix='reread-') as stage:
        path = Path(stage) / 'model.step'
        path.write_bytes(step_bytes)
        return await read_occt(str(path)), await read_freecad(str(path))
