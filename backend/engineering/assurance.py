"""One assurance ladder for every Mirum result (unification J0).

Stdlib only: no model, network, pydantic, numpy or CadQuery, so any layer can import it.

A result earns the highest level whose checks all ran and passed. The level is computed
here from check states and nothing else: never from the route, the model, the claim label
or the job outcome alone. A family's claim only sets a ceiling.

Levels:
    L0  geometry exists (the script or generator ran in its sandbox and produced bound geometry)
    L1  a valid solid that matches the stated dimensions
    L2  meets every requirement in the reviewed requirement block
    L3  L2 plus physics on the delivered B-rep, converged on three meshes
    L4  L3 plus a family qualified on reference cases
``none`` means no level was earned; it is the absence of a level, not a sixth one.

Rules (docs/plans/2026-12-20-unification-j0-j1.md, D4 and D5):
- every required check maps to one or more rungs in ``RUNG_TABLE``; a rung above the
  ceiling is clamped to the ceiling, so every failed or skipped required check lowers the level;
- rung k is earned only if it has at least one required check and every required check
  mapped to rungs 0..k is present exactly once with state ``passed``;
- an unmapped, unexpected or duplicated check, or an unknown family or claim, earns ``none``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

LADDER_VERSION = 'mirum_assurance_v1'
LEVELS = ('L0', 'L1', 'L2', 'L3', 'L4')
NONE = 'none'
PASSED = 'passed'
STATES = ('passed', 'failed', 'not_evaluated', 'unavailable')

LEVEL_TEXT = {
    NONE: 'No assurance level: no delivered geometry passed its checks',
    'L0': 'Geometry exists: the model ran in the sandbox',
    'L1': 'Valid solid matching the stated dimensions',
    'L2': 'Meets every reviewed requirement',
    'L3': 'Reviewed requirements plus converged physics on the delivered geometry',
    'L4': 'Converged physics plus a family qualified on reference cases',
}

# Claim -> ceiling (plan D3). "freeform" is the free-form CadQuery path, which has no family claim.
CLAIM_CEILING = {
    'checked_design': 'L4',
    'thermal_benchmark': 'L2',
    'geometry_checks_only': 'L1',
    'screening_only': 'L1',
    'freeform': 'L1',
}

FREEFORM = 'freeform_cadquery'

# family id -> claim. Mirrors the descriptors' own `claim` (the beam has none and is the checked design);
# backend/tests/test_assurance_ladder.py asserts the two never drift.
FAMILY_CLAIM = {
    'rectangular_cantilever': 'checked_design',
    'rectangular_plate': 'checked_design',
    'co2_dragster': 'geometry_checks_only',
    'regen_chamber': 'geometry_checks_only',
    'glider_cem': 'screening_only',
    'equipment_bay': 'geometry_checks_only',
    'editable_plate': 'geometry_checks_only',
    'thermal_bar': 'thermal_benchmark',
    FREEFORM: 'freeform',
}


def _rows(**rungs: str) -> dict[str, tuple[int, ...]]:
    """``_rows(L0='a b', L1='b c')`` -> ``{'a': (0,), 'b': (0, 1), 'c': (1,)}`` in first-seen order."""
    table: dict[str, list[int]] = {}
    for name, ids in rungs.items():
        for check in ids.split():
            table.setdefault(check, []).append(LEVELS.index(name))
    return {check: tuple(sorted(levels)) for check, levels in table.items()}


# check id -> rungs it evidences, per family (plan section 5).
RUNG_TABLE: dict[str, dict[str, tuple[int, ...]]] = {
    'rectangular_cantilever': _rows(
        L0='native_geometry',
        L1='dimensional_evidence_budget independent_step_read independent_step_transfer '
           'single_rectangular_solid planar_faces finite_measurements datum_frame axis_aligned_faces '
           'rectangular_face_pairs complete_prism_metrics measured_root_section',
        L2='size_requirements stress_allowable displacement_requirement',
        L3='mesh_convergence equilibrium small_deflection small_strain',
        L4='analytic_benchmark'),
    'rectangular_plate': _rows(
        L0='geometry',
        L1='geometry',
        L2='deflection_limit stress_limit',
        L3='thin_ratio aspect_ratio material small_deflection equilibrium mesh_convergence_deflection '
           'mesh_convergence_stress symmetry',
        L4='benchmark_deflection benchmark_stress'),
    'co2_dragster': _rows(
        L0='single_valid_solid',
        L1='single_valid_solid absolute_bounds symmetry reference_volume pocket_void front_axle_void '
           'rear_axle_void pocket_wall front_bore_wall rear_bore_wall spec_revalidation '
           'wheel_clearance_front wheel_clearance_rear body_above_ground'),
    'regen_chamber': _rows(
        L0='evidence_binding',
        L1='components edge_manifold winding bbox volume channel_count hot_wall cold_wall rib '
           'circuit_fidelity circuit_coverage wall_thickness'),
    'glider_cem': _rows(
        L0='artifact_binding design_binding',
        L1='discovery_archive candidate_selection closure part_accounting spar_enclosure foam_core '
           'segmented_structure',
        L2='mass_closure measured_mass_aero validity_envelope spar_structure uncertainty_bands '
           'minimum_performance'),
    'equipment_bay': _rows(
        L0='occurrence_binding',
        L1='bay_envelope mounting_alignment'),
    'editable_plate': _rows(
        L0='plate_binding',
        L1='plate_envelope plate_bores'),
    'thermal_bar': _rows(
        L0='bar_geometry',
        L1='bar_geometry',
        L2='conduction expansion clearance'),
    FREEFORM: _rows(
        L0='sandbox_execution',
        L1='geometry_certificate intent_check'),
}

FAMILIES = tuple(RUNG_TABLE)
# Free-form checks in the order the pipeline runs them.
FREEFORM_CHECKS = tuple(RUNG_TABLE[FREEFORM])


def _rank(level: str | None) -> int:
    if level in LEVELS:
        return LEVELS.index(level)
    return -1


def below(a: str, b: str) -> bool:
    """True when level ``a`` is strictly lower than level ``b`` (``none`` is lowest)."""
    return _rank(a) < _rank(b)


def ceiling_for_claim(claim: str | None) -> str | None:
    """The highest level a claim allows; None for an unknown claim (fails closed)."""
    return CLAIM_CEILING.get(claim) if isinstance(claim, str) else None


def family_ceiling(family: str) -> str | None:
    return ceiling_for_claim(FAMILY_CLAIM.get(family))


def required_checks(family: str) -> tuple[str, ...]:
    """Every check the table knows for a family (conditional ones included)."""
    return tuple(RUNG_TABLE.get(family, ()))


@dataclass(frozen=True)
class Assessment:
    family: str
    level: str
    ceiling: str | None
    earned: tuple[str, ...] = ()
    checks: tuple[tuple[str, tuple[str, ...], str], ...] = ()
    blocked_by: tuple[str, tuple[str, ...]] | None = None
    reason: str = ''
    ladder_version: str = field(default=LADDER_VERSION)

    def detail(self) -> dict:
        return dict(ladder_version=self.ladder_version, family=self.family, level=self.level,
                    ceiling=self.ceiling, level_text=LEVEL_TEXT[self.level],
                    checks=[dict(id=c, rungs=list(r), state=s) for c, r, s in self.checks],
                    blocked_by=None if self.blocked_by is None else dict(
                        rung=self.blocked_by[0], checks=list(self.blocked_by[1])),
                    reason=self.reason)


def _pairs(states: Mapping[str, str] | Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    items = states.items() if isinstance(states, Mapping) else states
    return [(str(c), s if isinstance(s, str) else repr(s)) for c, s in items]


def assess(family: str, required: Sequence[str], states: Mapping[str, str] | Iterable[tuple[str, str]],
           ceiling: str | None = None) -> Assessment:
    """Highest level whose required checks all ran and passed, never above the ceiling.

    ``required`` is the caller's exact required list (for families, the descriptor's
    ``required_checks`` for the reviewed specification). ``states`` holds what ran.
    ``ceiling`` may only lower the family's own ceiling.
    """
    table = RUNG_TABLE.get(family)
    own = family_ceiling(family)
    if ceiling is None or own is None:
        cap = own
    elif ceiling in LEVELS:
        cap = ceiling if _rank(ceiling) <= _rank(own) else own
    else:
        cap = None
    pairs = _pairs(states)
    seen: dict[str, list[str]] = {}
    for check, state in pairs:
        seen.setdefault(check, []).append(state)
    required = tuple(required)

    def state_of(check: str) -> str:
        got = seen.get(check)
        if not got:
            return 'missing'
        if len(got) > 1:
            return 'duplicated'
        return got[0] if got[0] in STATES else 'invalid'

    def finish(level: str, reason: str, rungs=None, earned=(), blocked=None) -> Assessment:
        rows = tuple((c, tuple(LEVELS[r] for r in (rungs or {}).get(c, ())), state_of(c))
                     for c in dict.fromkeys(required + tuple(seen)))
        return Assessment(family=family, level=level, ceiling=cap, earned=tuple(earned), checks=rows,
                          blocked_by=blocked, reason=reason)

    if table is None or cap is None:
        return finish(NONE, 'unknown family or ceiling')
    top = _rank(cap)
    rungs = {c: tuple(sorted({min(r, top) for r in table[c]})) for c in required if c in table}
    if len(set(required)) != len(required):
        return finish(NONE, 'required list has duplicate ids', rungs)
    unmapped = [c for c in required if c not in table]
    if unmapped:
        return finish(NONE, 'required check without a rung: ' + ', '.join(unmapped), rungs)
    unexpected = [c for c in seen if c not in required]
    if unexpected:
        return finish(NONE, 'check not in the required list: ' + ', '.join(unexpected), rungs)
    level, earned = NONE, []
    for k in range(top + 1):
        members = [c for c in required if k in rungs[c]]
        if not members:
            return finish(level, f'no required check evidences {LEVELS[k]}', rungs, earned,
                          (LEVELS[k], ()))
        bad = [c for c in members if state_of(c) != PASSED]
        if bad:
            return finish(level, f'{LEVELS[k]} not earned', rungs, earned, (LEVELS[k], tuple(bad)))
        level = LEVELS[k]
        earned += [c for c in members if c not in earned]
    return finish(level, 'ceiling reached', rungs, earned)


def complete_fields(family: str, states: Mapping[str, str] | Iterable[tuple[str, str]],
                    required: Sequence[str] | None = None, ceiling: str | None = None) -> dict:
    """The keys every result event carries: level, the checks that earned it, and the detail."""
    result = assess(family, required_checks(family) if required is None else required, states, ceiling)
    return dict(assurance_level=result.level, assurance_checks=list(result.earned),
                assurance_detail=result.detail())


def freeform_fields(**states: str) -> dict:
    """Free-form pipeline: checks not given are ``not_evaluated`` (they never ran)."""
    return complete_fields(FREEFORM, {c: states.get(c, 'not_evaluated') for c in FREEFORM_CHECKS})


def _undelivered(fields: dict) -> dict:
    detail = dict(fields['assurance_detail'], level=NONE, level_text=LEVEL_TEXT[NONE],
                  reason='no delivered result')
    return dict(assurance_level=NONE, assurance_checks=[], assurance_detail=detail)


def freeform_event_fields(delivered: bool, **states: str) -> dict:
    """Free-form ``complete`` event: an event that delivers no model earns none (plan D2, D6)."""
    fields = freeform_fields(**states)
    return fields if delivered is True else _undelivered(fields)


def report_check_states(report_checks: Mapping) -> dict[str, str]:
    """A generator report's ``checks`` mapping ({id: {'passed': bool, ...}}) as ladder states.

    Only an exact boolean ``passed`` counts; anything else is ``not_evaluated``.
    """
    out = {}
    for check, value in report_checks.items() if isinstance(report_checks, Mapping) else ():
        flag = value.get('passed') if isinstance(value, Mapping) else None
        out[str(check)] = PASSED if flag is True else 'failed' if flag is False else 'not_evaluated'
    return out


def run_fields(capability_id: str, outcome: str, required: Sequence[str],
               final_checks: Iterable[tuple[str, str]] | None) -> dict:
    """v1 job view: only a delivered (accepted) attempt can earn a level (plan D6)."""
    states = list(final_checks or ())
    if outcome != 'accepted':
        undelivered = assess(capability_id, required, states)
        detail = undelivered.detail()
        detail.update(level=NONE, level_text=LEVEL_TEXT[NONE], reason='no delivered result')
        return dict(level=NONE, checks=[], detail=detail)
    result = assess(capability_id, required, states)
    return dict(level=result.level, checks=list(result.earned), detail=result.detail())
