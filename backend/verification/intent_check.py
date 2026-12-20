"""Measure a delivered free-form solid against its typed requirements record (unification J1).

Pure: takes the record and the two readers' measurements (``step_readers``) and returns the
``intent_check`` state for the assurance ladder plus a typed, per-item report. No CAD import.

Fixed rules (plan section 6, J1 table; written before the corpus was frozen):
- a stated length matches a measured one when |measured - stated| <= max(0.01 mm, 1e-3 * stated);
- readers agree when volumes differ by at most 1e-6 relative, every bounding-box extent by at
  most 1e-3 mm, and their hole lists have the same diameters within 1e-3 mm;
- stated overall dimensions are matched one to one with the three bounding-box extents; a
  stated diameter uses two extents;
- each stated hole requirement is checked on both readers; mass = volume * density <= limit.
State: ``failed`` if any measurement failed; else ``unavailable`` if a reader was unavailable;
else ``not_evaluated`` if anything stated could not be measured, nothing measurable was stated,
or the record was not reviewed; else ``passed``.
"""
from __future__ import annotations

import itertools
import math
from typing import Any

ABS_TOL_MM = 0.01
REL_TOL = 1e-3
AGREE_VOLUME_REL = 1e-6
AGREE_EXTENT_MM = 1e-3
AGREE_HOLE_MM = 1e-3
VOLUME_BOX_SLACK = 1e-9
SLIP_FACTORS = {'unit_slip_25_4': (25.4, 1 / 25.4), 'unit_slip_1000': (1000.0, 1e-3)}
SLIP_REL = 1e-3


def tolerance(stated: float) -> float:
    return max(ABS_TOL_MM, REL_TOL * stated)


def matches(measured: float, stated: float) -> bool:
    return math.isfinite(measured) and abs(measured - stated) <= tolerance(stated)


def assign_envelope(stated: list[tuple[str, float]], extents: list[float], match=matches) -> list[int] | None:
    """Indices of extents used by each stated dimension (two for a diameter), or None.

    Brute force over every injective assignment (at most 3 extents), so it is exact.
    """
    need = sum(2 if kind == 'diameter' else 1 for kind, _ in stated)
    if need > len(extents):
        return None
    for order in itertools.permutations(range(len(extents)), need):
        used, cursor, ok = [], 0, True
        for kind, value in stated:
            take = order[cursor:cursor + (2 if kind == 'diameter' else 1)]
            cursor += len(take)
            if not all(match(extents[i], value) for i in take):
                ok = False
                break
            used.append(list(take))
        if ok:
            return used
    return None


def _slip_hint(stated: list[tuple[str, float]], extents: list[float]) -> str | None:
    for hint, factors in SLIP_FACTORS.items():
        for f in factors:
            def scaled(measured, value, f=f):
                return value > 0 and abs(measured / (value * f) - 1.0) <= SLIP_REL
            if assign_envelope(stated, extents, scaled) is not None:
                return hint
    return None


def check_holes(holes: list[dict], requirements: list[dict]) -> dict:
    """Hole count and diameter rules for one reader's hole list (record semantics in requirements_record)."""
    diameters = [h['diameter_mm'] for h in holes]
    claimed: set[int] = set()
    diameter_fail, count_fail, rows = [], [], []
    by_diameter: dict[float, list[dict]] = {}
    for req in requirements:
        if req.get('diameter_mm') is not None:
            key = next((k for k in by_diameter if abs(k - req['diameter_mm']) <= 1e-9), req['diameter_mm'])
            by_diameter.setdefault(key, []).append(req)
    for d, reqs in by_diameter.items():
        hits = [i for i, m in enumerate(diameters) if matches(m, d)]
        claimed.update(hits)
        counts = [r['count'] for r in reqs if r.get('count') is not None]
        exact = len(counts) == len(reqs)
        need = sum(counts)
        ok_diameter = len(hits) >= 1
        ok_count = (len(hits) == need) if exact else (len(hits) >= max(1, need))
        rows.append(dict(diameter_mm=d, required=need if counts else None, exact=exact, found=len(hits),
                         passed=ok_diameter and ok_count))
        if not ok_diameter:
            diameter_fail.append(d)
        if not ok_count:
            count_fail.append(d)
    count_only = sum(r['count'] for r in requirements if r.get('diameter_mm') is None and r.get('count') is not None)
    has_count_only = any(r.get('diameter_mm') is None for r in requirements)
    others = len(diameters) - len(claimed)
    if has_count_only:
        rows.append(dict(diameter_mm=None, required=count_only, exact=True, found=others, passed=others == count_only))
        if others != count_only:
            count_fail.append(None)
    return dict(rows=rows, diameter_failures=diameter_fail, count_failures=count_fail)


def _agree(a: dict, b: dict) -> tuple[bool, dict]:
    va, vb = a['volume_mm3'], b['volume_mm3']
    rel = abs(va - vb) / max(abs(va), abs(vb))
    extents = max(abs(x - y) for x, y in zip(a['extents_mm'], b['extents_mm']))
    da = [h['diameter_mm'] for h in a['holes']]
    db = [h['diameter_mm'] for h in b['holes']]
    holes = len(da) == len(db) and all(abs(x - y) <= AGREE_HOLE_MM for x, y in zip(da, db))
    ok = rel <= AGREE_VOLUME_REL and extents <= AGREE_EXTENT_MM and holes
    return ok, dict(volume_relative_difference=rel, max_extent_difference_mm=extents,
                    hole_lists_equal=holes, holes=[len(da), len(db)])


def check_intent(record: Any, occt: dict, freecad: dict) -> dict:
    """The ``intent_check`` result: ``state`` for the ladder, ``checks`` per item, typed ``failures``."""
    rec = record.model_dump(mode='json') if hasattr(record, 'model_dump') else dict(record)
    checks: dict[str, dict] = {}
    failures: list[str] = []
    hints: list[str] = []

    def put(name, state, **detail):
        checks[name] = dict(state=state, **detail)
        if state == 'failed':
            failures.append(name)

    for name, reader in (('reader_occt_xde', occt), ('reader_freecad', freecad)):
        if reader.get('ok') is True:
            put(name, 'passed', version=reader.get('version'))
        elif reader.get('failure') == 'binary_missing':
            put(name, 'unavailable', reason='binary_missing', version=reader.get('version'))
        else:
            put(name, 'failed', reason=reader.get('failure') or 'read_failed', version=reader.get('version'))
    readers = [r for r in (occt, freecad) if r.get('ok') is True]
    if len(readers) == 2:
        ok, detail = _agree(occt, freecad)
        put('reader_agreement', 'passed' if ok else 'failed', **detail)
    else:
        put('reader_agreement', 'not_evaluated', reason='a reader did not produce a solid')

    stated = [(d['kind'], d['value_mm']) for d in rec.get('dimensions', ())]
    if not readers:
        for name in ('envelope', 'hole_diameters', 'hole_count', 'volume', 'mass'):
            put(name, 'not_evaluated', reason='no reader produced a solid')
    else:
        if not stated:
            put('envelope', 'not_evaluated', reason='no_stated_dimensions')
        else:
            per = [assign_envelope(stated, r['extents_mm']) for r in readers]
            if all(p is not None for p in per):
                put('envelope', 'passed', stated=stated, extents=[r['extents_mm'] for r in readers])
            else:
                hint = next((h for r in readers if (h := _slip_hint(stated, r['extents_mm']))), None)
                if hint:
                    hints.append(hint)
                put('envelope', 'failed', stated=stated, extents=[r['extents_mm'] for r in readers], hint=hint)
        requirements = list(rec.get('holes', ()))
        if not requirements:
            put('hole_diameters', 'not_applicable')
            put('hole_count', 'not_applicable')
        else:
            results = [check_holes(r['holes'], requirements) for r in readers]
            found = [[h['diameter_mm'] for h in r['holes']] for r in readers]
            put('hole_diameters', 'failed' if any(x['diameter_failures'] for x in results) else 'passed',
                rows=[x['rows'] for x in results], measured=found)
            put('hole_count', 'failed' if any(x['count_failures'] for x in results) else 'passed',
                rows=[x['rows'] for x in results], measured=found)
        boxes = [math.prod(r['extents_mm']) for r in readers]
        volumes = [r['volume_mm3'] for r in readers]
        put('volume', 'passed' if all(0 < v <= b * (1 + VOLUME_BOX_SLACK) for v, b in zip(volumes, boxes))
            else 'failed', volumes_mm3=volumes, bbox_volumes_mm3=boxes)
        limit, density = rec.get('mass_limit_kg'), rec.get('density_kg_m3')
        if limit is None:
            put('mass', 'not_applicable')
        elif density is None:
            put('mass', 'not_evaluated', reason='unknown_material')
        else:
            masses = [v * 1e-9 * density for v in volumes]
            put('mass', 'passed' if all(m <= limit for m in masses) else 'failed', masses_kg=masses,
                limit_kg=limit, density_kg_m3=density)
    unmeasurable = list(rec.get('unmeasurable', ()))
    put('stated_items_measurable', 'not_evaluated' if unmeasurable else 'passed', items=unmeasurable)
    put('record_reviewed', 'passed' if rec.get('reviewed') is True else 'not_evaluated')

    states = [c['state'] for c in checks.values()]
    if 'failed' in states:
        state = 'failed'
    elif 'unavailable' in states:
        state = 'unavailable'
    elif 'not_evaluated' in states:
        state = 'not_evaluated'
    else:
        state = 'passed'
    return dict(state=state, checks=checks, failures=failures, hints=hints,
                record_sha256=rec.get('source_sha256'), record_version=rec.get('schema_version'))


def not_evaluated(reason: str) -> dict:
    """The intent check could not run at all (for example a multi-part assembly)."""
    return dict(state='not_evaluated', checks={}, failures=[], hints=[], reason=reason)
