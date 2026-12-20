"""J1: intent check and hole grouping, verified over finite domains (discrete) and by properties.

Pure: synthetic reader measurements, no CAD. The CAD path runs in the J1 gate (scripts/j1_gate.py)
and in test_step_readers_cad.py.
"""
import itertools
import math

import pytest
from hypothesis import given, settings, strategies as st

from tests.hypothesis_profiles import examples
from verification import intent_check as I
from verification.step_readers import angular_union, finish, group_holes, same_axis

PURE = settings(max_examples=examples(200))
GRID = [0.5, 1.0, 5.0, 9.99, 10.0, 10.01, 12.5, 25.4, 60.0, 100.0, 150.5, 1000.0, 5000.0]


# --- tolerance boundary (exact definition) --------------------------------------------------

@pytest.mark.parametrize('stated', GRID)
def test_tolerance_boundary(stated):
    tol = I.tolerance(stated)
    assert tol == max(0.01, 1e-3 * stated)
    for sign in (1, -1):
        assert I.matches(stated + sign * tol * (1 - 1e-12), stated)
        assert not I.matches(stated + sign * tol * (1 + 1e-9), stated)
    assert I.matches(stated, stated)
    assert not I.matches(float('nan'), stated) and not I.matches(float('inf'), stated)


@PURE
@given(st.floats(0.01, 1e5), st.floats(-1e3, 1e3))
def test_matches_is_exactly_the_written_rule(stated, delta):
    measured = stated + delta
    assert I.matches(measured, stated) == (abs(measured - stated) <= max(0.01, 1e-3 * stated))


# --- envelope assignment: exhaustive against an independent brute force ---------------------

def _oracle_assign(stated, extents):
    """Independent: try every choice of extent indices per item (diameter = ordered pair), require
    all indices distinct and every chosen extent to match."""
    options = []
    for kind, value in stated:
        width = 2 if kind == 'diameter' else 1
        options.append([c for c in itertools.permutations(range(len(extents)), width)
                        if all(abs(extents[i] - value) <= max(0.01, 1e-3 * value) for i in c)])
    for pick in itertools.product(*options):
        flat = [i for c in pick for i in c]
        if len(flat) == len(set(flat)):
            return True
    return False


VALUES = (10.0, 20.0, 30.0)
ITEMS = [(k, v) for k in ('length', 'diameter') for v in VALUES]


def test_envelope_assignment_exhaustive():
    checked = 0
    for extents in itertools.product(VALUES, repeat=3):
        for size in range(0, 4):
            for stated in itertools.product(ITEMS, repeat=size):
                got = I.assign_envelope(list(stated), list(extents)) is not None
                assert got == _oracle_assign(stated, extents), (stated, extents)
                checked += 1
    assert checked == 27 * (1 + 6 + 36 + 216)


# --- unit slips ------------------------------------------------------------------------------

ENVELOPES = [[('length', a), ('width', b), ('thickness', c)]
             for a, b, c in itertools.combinations([3.0, 5.0, 12.5, 40.0, 60.0, 100.0, 150.0], 3)]


@pytest.mark.parametrize('factor,hint', [(25.4, 'unit_slip_25_4'), (1 / 25.4, 'unit_slip_25_4'),
                                         (1000.0, 'unit_slip_1000'), (1e-3, 'unit_slip_1000')])
def test_unit_slips_always_fail_with_their_hint(factor, hint):
    for stated in ENVELOPES:
        extents = [v * factor for _, v in stated][::-1]
        assert I.assign_envelope(stated, extents) is None
        assert I._slip_hint(stated, extents) == hint
        result = I.check_intent(_record(stated), _reader(extents), _reader(extents))
        assert result['state'] == 'failed' and result['checks']['envelope']['hint'] == hint


@pytest.mark.parametrize('factor', [0.5, 0.9, 0.98, 1.02, 1.1, 2.0, 3.0, 10.0, 100.0])
def test_other_scale_errors_fail_without_a_slip_hint(factor):
    for stated in ENVELOPES:
        extents = [v * factor for _, v in stated]
        assert I.assign_envelope(stated, extents) is None
        assert I._slip_hint(stated, extents) is None


@PURE
@given(st.lists(st.floats(1.0, 500.0), min_size=1, max_size=3), st.floats(0.0, 50.0))
def test_any_uniform_scale_outside_the_band_never_passes(values, log_factor):
    factor = math.exp(log_factor / 5.0) if log_factor else 1.0
    stated = [('length', v) for v in values]
    extents = [v * factor for v in values] + [values[0] * factor] * (3 - len(values))
    passes = I.assign_envelope(stated, extents) is not None
    if abs(factor - 1.0) > 1e-3 * 1.0001 + 0.01 / min(values):
        assert not passes  # the largest stated value cannot match any scaled extent


# --- holes: exhaustive against an independent count --------------------------------------------

DIAMETERS = (5.0, 6.0, 8.0)
REQS = ([dict(count=n, diameter_mm=d) for n in (1, 2, 3) for d in DIAMETERS] +
        [dict(count=None, diameter_mm=d) for d in DIAMETERS] +
        [dict(count=n, diameter_mm=None) for n in (1, 2, 3)])


def _oracle_holes(measured, reqs):
    claimed, dia_ok, count_ok = set(), True, True
    for d in sorted({r['diameter_mm'] for r in reqs if r['diameter_mm'] is not None}):
        group = [r for r in reqs if r['diameter_mm'] == d]
        hits = [i for i, m in enumerate(measured) if abs(m - d) <= max(0.01, 1e-3 * d)]
        claimed |= set(hits)
        dia_ok &= len(hits) >= 1
        if all(r['count'] is not None for r in group):
            count_ok &= len(hits) == sum(r['count'] for r in group)
        else:
            count_ok &= len(hits) >= max(1, sum(r['count'] or 0 for r in group))
    loose = [r for r in reqs if r['diameter_mm'] is None]
    if loose:
        count_ok &= len(measured) - len(claimed) == sum(r['count'] for r in loose)
    return dia_ok, count_ok


def test_hole_rules_exhaustive():
    checked = 0
    for size in range(0, 7):
        for measured in itertools.combinations_with_replacement(DIAMETERS, size):
            holes = [dict(diameter_mm=m) for m in measured]
            for k in (1, 2):
                for reqs in itertools.combinations(REQS, k):
                    got = I.check_holes(holes, list(reqs))
                    dia_ok, count_ok = _oracle_holes(list(measured), list(reqs))
                    assert (not got['diameter_failures']) == dia_ok, (measured, reqs)
                    assert (not got['count_failures']) == count_ok, (measured, reqs)
                    checked += 1
    assert checked == 84 * (15 + 105)


# --- the whole check ----------------------------------------------------------------------------

def _record(stated, holes=(), mass_limit=None, density=2700.0, reviewed=True, unmeasurable=()):
    return dict(schema_version='freeform_requirements_v1', reviewed=reviewed, source_sha256='0' * 64,
                dimensions=[dict(name=k, kind=k if k != 'width' else 'width', value_mm=v) for k, v in stated],
                holes=list(holes), mass_limit_kg=mass_limit, density_kg_m3=density,
                unmeasurable=list(unmeasurable))


def _reader(extents, holes=(), volume=None, name='occt_xde'):
    volume = volume if volume is not None else math.prod(extents) * 0.9
    return dict(reader=name, version='x', ok=True, failure=None, volume_mm3=volume, extents_mm=list(extents),
                holes=[dict(diameter_mm=d) for d in holes])


PLATE = [('length', 100.0), ('width', 60.0), ('thickness', 5.0)]


def test_a_matching_plate_passes():
    rec = _record(PLATE, holes=[dict(count=4, diameter_mm=6.0)], mass_limit=0.1)
    r = _reader([100, 60, 5], [6] * 4, volume=29434.5)
    out = I.check_intent(rec, r, dict(r, reader='freecad'))
    assert out['state'] == 'passed', out


@pytest.mark.parametrize('change,failed', [
    (dict(extents=[101.0, 60, 5]), 'envelope'),
    (dict(holes=[6] * 3), 'hole_count'),
    (dict(holes=[6] * 3 + [8]), 'hole_count'),
    (dict(holes=[8] * 4), 'hole_diameters'),
    (dict(volume=100 * 60 * 5 * 1.01), 'volume'),
    (dict(volume=40000.0), 'mass'),
])
def test_each_measurement_fails_on_its_own(change, failed):
    rec = _record(PLATE, holes=[dict(count=4, diameter_mm=6.0)], mass_limit=0.1)
    r = _reader(change.get('extents', [100, 60, 5]), change.get('holes', [6] * 4), change.get('volume', 29434.5))
    out = I.check_intent(rec, r, dict(r, reader='freecad'))
    assert out['state'] == 'failed' and failed in out['failures'], out


def test_reader_agreement_is_symmetric_and_strict():
    a = _reader([100, 60, 5], [6] * 4, volume=29434.5)
    for b in (dict(a, volume_mm3=29434.5 * (1 + 2e-6)), dict(a, extents_mm=[100.002, 60, 5]),
              dict(a, holes=[dict(diameter_mm=6)] * 3)):
        for x, y in ((a, b), (b, a)):
            out = I.check_intent(_record(PLATE), x, dict(y, reader='freecad'))
            assert out['checks']['reader_agreement']['state'] == 'failed'
    same = I.check_intent(_record(PLATE), a, dict(a, volume_mm3=29434.5 * (1 + 5e-7), reader='freecad'))
    assert same['checks']['reader_agreement']['state'] == 'passed'


@pytest.mark.parametrize('failure,state', [('open_shell', 'failed'), ('not_one_solid', 'failed'),
                                           ('invalid_solid', 'failed'), ('read_failed', 'failed'),
                                           ('binary_missing', 'unavailable')])
def test_either_reader_failing_blocks_l1(failure, state):
    good = _reader([100, 60, 5])
    bad = dict(reader='freecad', ok=False, failure=failure)
    for occt, freecad in ((good, bad), (dict(bad, reader='occt_xde'), dict(good, reader='freecad'))):
        out = I.check_intent(_record(PLATE), occt, freecad)
        assert out['state'] != 'passed'
        if failure == 'binary_missing' and freecad is bad:
            assert out['state'] == 'unavailable'
        elif failure != 'binary_missing':
            assert out['state'] == 'failed'


def test_not_reviewed_unmeasurable_or_nothing_stated_is_not_evaluated():
    r = _reader([100, 60, 5])
    f = dict(r, reader='freecad')
    assert I.check_intent(_record(PLATE, reviewed=False), r, f)['state'] == 'not_evaluated'
    assert I.check_intent(_record(PLATE, unmeasurable=[dict(item='fillet_radius_mm',
                                                            reason='unclassified_dimension')]), r, f)['state'] == \
        'not_evaluated'
    assert I.check_intent(_record([]), r, f)['state'] == 'not_evaluated'
    assert I.check_intent(_record(PLATE, mass_limit=1.0, density=None), r, f)['state'] == 'not_evaluated'
    # A failed measurement dominates: an unreviewed wrong part is still a failure, never quietly skipped.
    assert I.check_intent(_record(PLATE, reviewed=False), _reader([90, 60, 5]),
                          _reader([90, 60, 5], name='freecad'))['state'] == 'failed'


def test_state_precedence_exhaustive():
    """failed > unavailable > not_evaluated > passed, over every combination of sub-check outcomes we can force."""
    good = _reader([100, 60, 5], [6] * 4, volume=29434.5)
    variants = dict(
        envelope=[good, _reader([90, 60, 5], [6] * 4, volume=29434.5)],
        freecad=[dict(good, reader='freecad'), dict(reader='freecad', ok=False, failure='binary_missing')],
        reviewed=[True, False],
    )
    for occt, freecad, reviewed in itertools.product(*variants.values()):
        out = I.check_intent(_record(PLATE, holes=[dict(count=4, diameter_mm=6.0)], reviewed=reviewed), occt, freecad)
        states = [c['state'] for c in out['checks'].values()]
        expected = ('failed' if 'failed' in states else 'unavailable' if 'unavailable' in states
                    else 'not_evaluated' if 'not_evaluated' in states else 'passed')
        assert out['state'] == expected
        assert (out['state'] == 'passed') == (occt is good and freecad.get('ok') and reviewed)


# --- hole grouping and the reader finish step ----------------------------------------------------

def _cyl(r=3.0, point=(0, 0, 0), direction=(0, 0, 1), u=(0.0, 2 * math.pi), inward=True):
    return dict(radius=r, axis_point=list(point), axis_dir=list(direction), u_range=list(u), inward=inward)


def test_angular_union_exhaustive_on_a_grid():
    step = math.pi / 4
    arcs = [(a * step, b * step) for a in range(-8, 9) for b in range(a, a + 9)]
    for x, y in itertools.product(arcs[::7], repeat=2):
        cells = set()
        for lo, hi in (x, y):
            for k in range(round(lo / step), round(hi / step)):
                cells.add(k % 8)
        assert math.isclose(angular_union([list(x), list(y)]), len(cells) * step, abs_tol=1e-9), (x, y)


def test_group_holes_cases():
    half = [_cyl(u=(0, math.pi)), _cyl(u=(math.pi, 2 * math.pi))]
    assert [h['diameter_mm'] for h in group_holes(half)] == [6.0]
    assert group_holes([_cyl(u=(0, math.pi))]) == []  # a half cylinder is not a hole
    assert group_holes([_cyl(inward=False)]) == []  # an outer surface is not a hole
    assert len(group_holes([_cyl(point=(0, 0, 0)), _cyl(point=(10, 0, 0))])) == 2
    assert len(group_holes([_cyl(point=(0, 0, 0)), _cyl(point=(0, 0, 50), direction=(0, 0, -1))])) == 1
    assert len(group_holes([_cyl(r=3.0), _cyl(r=4.0)])) == 2


@PURE
@given(st.lists(st.tuples(st.floats(-20, 20), st.floats(0, 7)), min_size=1, max_size=6), st.randoms())
def test_angular_union_bounds_and_order(arcs, rnd):
    ranges = [[a, a + w] for a, w in arcs]
    total = angular_union(ranges)
    assert 0 <= total <= 2 * math.pi + 1e-12
    assert total >= max(min(w, 2 * math.pi) for _, w in arcs) - 1e-9
    shuffled = ranges[:]
    rnd.shuffle(shuffled)
    assert math.isclose(total, angular_union(shuffled), abs_tol=1e-9)


def test_same_axis():
    assert same_axis(_cyl(), _cyl(point=(0, 0, 7), direction=(0, 0, -2)))
    assert not same_axis(_cyl(), _cyl(point=(1e-3, 0, 0)))
    assert not same_axis(_cyl(), _cyl(direction=(0, 1, 0)))


@pytest.mark.parametrize('raw,failure', [
    (dict(solids=0, loose_shells=1), 'open_shell'),
    (dict(solids=0, loose_shells=0), 'not_one_solid'),
    (dict(solids=2), 'not_one_solid'),
    (dict(solids=1, valid=False, closed=True), 'invalid_solid'),
    (dict(solids=1, valid=True, closed=False), 'open_shell'),
    (dict(solids=1, valid=True, closed=True, volume_mm3=0.0, bbox_min=[0, 0, 0], bbox_max=[1, 1, 1]), 'invalid_solid'),
    (dict(solids=1, valid=True, closed=True, volume_mm3=float('nan'), bbox_min=[0, 0, 0], bbox_max=[1, 1, 1]),
     'invalid_solid'),
    (dict(failure='read_failed'), 'read_failed'),
])
def test_finish_refuses_with_a_typed_code(raw, failure):
    out = finish(dict(reader='occt_xde', **raw))
    assert out['ok'] is False and out['failure'] == failure
