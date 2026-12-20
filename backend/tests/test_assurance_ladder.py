"""J0: the assurance ladder (backend/engineering/assurance.py).

Pure logic. The table tests tie RUNG_TABLE to the family descriptors so a new or renamed
check can never sit outside the ladder; the fault-injection tests are the J0 gate row
"injecting a failed or skipped check into each family drops its level".
"""
import itertools

import pytest
from hypothesis import given, settings, strategies as st

from engineering import assurance as A
from tests.hypothesis_profiles import examples

PURE = settings(max_examples=examples(200))


def _descriptors():
    from engineering.capabilities import CAPABILITY, GENERATORS, _PROGRAM_GENERATORS
    out = {CAPABILITY.id: ('checked_design', tuple(CAPABILITY.required_checks))}
    for g in GENERATORS + _PROGRAM_GENERATORS:
        out[g.id] = (g.claim, tuple(g.all_check_ids))
    return out


def _brute(family, required, states, ceiling):
    """Section 5 definition, written independently of assess()."""
    top = A.LEVELS.index(ceiling)
    clamp = {c: {min(r, top) for r in A.RUNG_TABLE[family][c]} for c in required}
    best = A.NONE
    for k in range(top + 1):
        ok = all(any(k in clamp[c] for c in required) and
                 all(states.get(c) == 'passed' for c in required if min(clamp[c]) <= j)
                 for j in range(k + 1))
        if not ok:
            break
        best = A.LEVELS[k]
    return best


def test_levels_and_text():
    assert A.LEVELS == ('L0', 'L1', 'L2', 'L3', 'L4')
    assert set(A.LEVEL_TEXT) == set(A.LEVELS) | {A.NONE}
    assert A.below(A.NONE, 'L0') and A.below('L3', 'L4') and not A.below('L2', 'L2')


def test_family_claims_match_the_descriptors():
    descriptors = _descriptors()
    families = {f: c for f, c in A.FAMILY_CLAIM.items() if f != A.FREEFORM}
    assert families == {f: claim for f, (claim, _) in descriptors.items()}


def test_every_descriptor_check_has_a_rung_and_nothing_else_does():
    for family, (_, checks) in _descriptors().items():
        assert set(A.RUNG_TABLE[family]) == set(checks), family


def test_every_rung_up_to_the_ceiling_has_a_check():
    for family in A.FAMILIES:
        top = A.LEVELS.index(A.family_ceiling(family))
        covered = {min(r, top) for rungs in A.RUNG_TABLE[family].values() for r in rungs}
        assert covered >= set(range(top + 1)), family


def test_claim_ceilings():
    assert A.ceiling_for_claim('checked_design') == 'L4'
    assert A.ceiling_for_claim('thermal_benchmark') == 'L2'
    assert A.ceiling_for_claim('geometry_checks_only') == 'L1'
    assert A.ceiling_for_claim('screening_only') == 'L1'
    assert A.ceiling_for_claim('unverified_geometry') is None
    assert A.ceiling_for_claim(None) is None


def test_checked_families_keep_l4():
    for family in ('rectangular_cantilever', 'rectangular_plate'):
        req = A.required_checks(family)
        assert A.assess(family, req, {c: 'passed' for c in req}).level == 'L4'


@pytest.mark.parametrize('family', A.FAMILIES)
def test_all_passed_reaches_the_ceiling(family):
    req = A.required_checks(family)
    got = A.assess(family, req, {c: 'passed' for c in req})
    assert got.level == A.family_ceiling(family) and set(got.earned) == set(req)


@pytest.mark.parametrize('family', A.FAMILIES)
@pytest.mark.parametrize('injection', ['dropped', 'failed', 'not_evaluated', 'unavailable', 'duplicated',
                                       'garbage'])
def test_any_injected_fault_drops_the_level(family, injection):
    req = A.required_checks(family)
    full = A.assess(family, req, {c: 'passed' for c in req}).level
    for check in req:
        states = [(c, 'passed') for c in req if not (injection == 'dropped' and c == check)]
        if injection == 'duplicated':
            states.append((check, 'passed'))
        elif injection in ('failed', 'not_evaluated', 'unavailable', 'garbage'):
            states = [(c, ('nope' if injection == 'garbage' else injection) if c == check else s)
                      for c, s in states]
        got = A.assess(family, req, states)
        assert A.below(got.level, full), (family, check, injection, got.level)
        assert check in (got.blocked_by[1] if got.blocked_by else ()) or got.level == A.NONE


def test_fail_closed_inputs():
    req = A.required_checks('rectangular_plate')
    ok = {c: 'passed' for c in req}
    assert A.assess('no_such_family', req, ok).level == A.NONE
    assert A.assess('rectangular_plate', req + ('invented',), ok).level == A.NONE
    assert A.assess('rectangular_plate', req, {**ok, 'invented': 'passed'}).level == A.NONE
    assert A.assess('rectangular_plate', req + req[:1], ok).level == A.NONE
    assert A.assess('rectangular_plate', req, ok, ceiling='L9').level == A.NONE


def test_a_lower_ceiling_caps_and_a_higher_one_cannot_raise():
    req = A.required_checks('rectangular_plate')
    ok = {c: 'passed' for c in req}
    assert A.assess('rectangular_plate', req, ok, ceiling='L2').level == 'L2'
    dragster = A.required_checks('co2_dragster')
    assert A.assess('co2_dragster', dragster, {c: 'passed' for c in dragster}, ceiling='L4').level == 'L1'


def test_clamped_high_rung_check_still_counts():
    # minimum_performance evidences L2 but the glider ceiling is L1: failing it must drop the level.
    req = A.required_checks('glider_cem')
    states = {c: 'passed' for c in req}
    states['minimum_performance'] = 'failed'
    assert A.assess('glider_cem', req, states).level == 'L0'


def test_freeform_in_j0_stops_at_l0():
    assert A.freeform_fields(sandbox_execution='passed', geometry_certificate='passed')['assurance_level'] == 'L0'
    assert A.freeform_fields(sandbox_execution='failed')['assurance_level'] == A.NONE
    assert A.freeform_fields()['assurance_level'] == A.NONE
    full = A.freeform_fields(sandbox_execution='passed', geometry_certificate='passed', intent_check='passed')
    assert full['assurance_level'] == 'L1'
    assert full['assurance_checks'] == ['sandbox_execution', 'geometry_certificate', 'intent_check']


def test_complete_fields_shape():
    out = A.freeform_fields(sandbox_execution='passed', geometry_certificate='failed')
    assert out['assurance_level'] == 'L0' and out['assurance_checks'] == ['sandbox_execution']
    detail = out['assurance_detail']
    assert detail['ladder_version'] == A.LADDER_VERSION and detail['ceiling'] == 'L1'
    assert detail['blocked_by'] == {'rung': 'L1', 'checks': ['geometry_certificate', 'intent_check']}
    assert [c['id'] for c in detail['checks']] == list(A.FREEFORM_CHECKS)


def test_report_check_states_needs_exact_booleans():
    got = A.report_check_states({'a': {'passed': True}, 'b': {'passed': False}, 'c': {'passed': 1}, 'd': None})
    assert got == {'a': 'passed', 'b': 'failed', 'c': 'not_evaluated', 'd': 'not_evaluated'}


def test_run_fields_only_delivered_runs_earn():
    req = A.required_checks('rectangular_plate')
    ok = [(c, 'passed') for c in req]
    assert A.run_fields('rectangular_plate', 'accepted', req, ok)['level'] == 'L4'
    for outcome in ('rejected', 'not_evaluated'):
        got = A.run_fields('rectangular_plate', outcome, req, ok)
        assert got['level'] == A.NONE and got['checks'] == []


STATE = st.sampled_from(['passed', 'passed', 'passed', 'failed', 'not_evaluated', 'unavailable'])


@PURE
@given(st.sampled_from(A.FAMILIES), st.data())
def test_property_matches_definition_and_is_monotone(family, data):
    req = A.required_checks(family)
    ceiling = A.family_ceiling(family)
    states = {c: data.draw(STATE) for c in req}
    got = A.assess(family, req, states).level
    assert got == _brute(family, req, states, ceiling)
    assert not A.below(ceiling, got)
    # Turning any passed check into a non-passed one never raises the level.
    for c in [c for c in req if states[c] == 'passed']:
        worse = A.assess(family, req, {**states, c: data.draw(STATE.filter(lambda s: s != 'passed'))}).level
        assert not A.below(got, worse)


@PURE
@given(st.sampled_from(A.FAMILIES), st.randoms())
def test_property_order_independent(family, rnd):
    req = list(A.required_checks(family))
    states = [(c, rnd.choice(['passed', 'failed'])) for c in req]
    shuffled = states[:]
    rnd.shuffle(shuffled)
    assert A.assess(family, req, states).level == A.assess(family, req, shuffled).level


def test_small_families_exhaustive():
    for family in ('equipment_bay', 'editable_plate', 'thermal_bar', A.FREEFORM):
        req = A.required_checks(family)
        for combo in itertools.product(['passed', 'failed'], repeat=len(req)):
            states = dict(zip(req, combo))
            assert A.assess(family, req, states).level == _brute(family, req, states, A.family_ceiling(family))
