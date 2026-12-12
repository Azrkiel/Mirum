"""Software contract tests. All fixtures are ephemeral, never bench evidence."""

from copy import deepcopy
from hashlib import sha256
import json
from math import sqrt

import pytest

from tools.wide_beam_fea import bench_campaign as bench


def digest(data):
    return sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, allow_nan=False).encode()


def export(capture, plan, put):
    return put(encoded(dict(schema=bench.EXPORT, run_id=capture['run_id'],
                            devices={ch: sensor['device_id'] for ch, sensor in plan['sensors'].items()},
                            frames=capture['frames'])))


@pytest.fixture
def campaign(tmp_path):
    def put(data):
        identity = digest(data)
        (tmp_path / identity).write_bytes(data)
        return identity

    refs = {role: put(role.encode()) for role in (
        'owner_plan', 'fixture', 'split_history', 'method', 'uncertainty',
        'operator_qualification', 'calibration', 'article', 'prediction', 'cad', 'export',
    )}
    sensors = {}
    for name, unit in [('force', 'N'), ('tip', 'mm'), ('reference', 'mm'),
                       ('rotation', 'rad'), ('ambient', 'degC')]:
        sensors[name] = dict(device_id=name, raw_unit='V', unit=unit, raw_range=[-20, 100],
                             resolution=0.00001, scale=2, offset=0,
                             calibrated_at='2026-01-01T00:00:00Z', valid_until='2027-01-01T00:00:00Z')
        sensors[name]['certificate'] = put(encoded(dict(schema=bench.CALIBRATION,
                                                       document=refs['calibration'], **sensors[name])))
    channels = ['force', 'tip', 'reference', 'rotation']
    variances = [.09, 1e-6, 1e-8, 1e-10]
    budget = dict(sources=[dict(id=ch, unit=sensors[ch]['unit'], basis='synthetic arithmetic input')
                           for ch in channels],
                  prediction_gradient=[.01, 0, 0, 0], observation_gradient=[0, 1, -1, -10],
                  covariance=[[v if i == j else 0 for j in range(4)] for i, v in enumerate(variances)])
    slope_budget = deepcopy(budget)
    # Perturbations of the peak readings in the equally spaced 0/10/20 N regression.
    slope_budget.update(prediction_gradient=[0]*4, observation_gradient=[-.0099/20, .05, -.05, -.5])
    runs = {
        'development': dict(article_id='D', remount_id='first', role='calibration',
                            article_record=refs['article'], span_range_mm=[99.9, 100.1]),
        'evaluation': dict(article_id='E', remount_id='first', role='held_out',
                           article_record=put(b'test-only second article record'),
                           span_range_mm=[99.9, 100.1], prediction=dict(
                               record=refs['prediction'], candidate=refs['cad'],
                               span_mm=100, slope_mm_per_N=0.01, mesh_allowance_mm=0.003,
                               force_range_N=[9, 30], displacement_budget=budget,
                               slope_budget=slope_budget)),
    }
    plan = dict(schema=bench.PLAN, protocol_id='test', bench_case='test-case/1',
                frozen_at='2026-12-12T00:00:00Z', owner_id='owner', operator_id='operator',
                reviewer_id='reviewer', intended_use='software test',
                evidence={role: refs[role] for role in (
                    'owner_plan', 'fixture', 'split_history', 'method', 'uncertainty',
                    'operator_qualification')},
                developed_article_ids=['D'], sensors=sensors, runs=runs,
                fixture=dict(tips={'tip': 1}, lever_mm=10, ambient_range_degC=[15, 25],
                             max_reference_mm=0.03, max_rotation_rad=0.001,
                             max_residual_mm=0.002, max_hysteresis_mm=0.003),
                steps=[dict(phase=phase, force_range_N=window) for phase, window in (
                    ('zero', [-1, 1]), ('load', [9, 11]), ('load', [19, 21]),
                    ('unload', [9, 11]), ('final_zero', [-1, 1]))],
                comparison_step=2, tolerance_mm=0.015, coverage_factor=2,
                coverage_statement='software test coverage',
                exclusion_codes=['slip'], campaign_rule='all_held_out')
    captures = {}
    for run_number, run in enumerate(runs):
        frames = []
        for i, (force, tip, reference, rotation) in enumerate([
            (0, 0, 0, 0), (10, 0.102, 0.006, 0.0001),
            (20, 0.209, 0.01, 0.0001), (10, 0.102, 0.006, 0.0001), (0, 0, 0, 0),
        ]):
            frames.append(dict(step=i, at=f'2026-12-12T00:01:{run_number}{i}Z', raw={
                'force': force / 2, 'tip': tip / 2, 'reference': reference / 2,
                'rotation': rotation / 2, 'ambient': 10,
            }))
        captures[run] = dict(schema=bench.CAPTURE, run_id=run, plan_sha256=None,
                             operator_id='operator',
                             installed_span_mm=100,
                             frames=frames, result='complete', events=[])
        captures[run]['original'] = export(captures[run], plan, put)
    return plan, captures, put


def report(campaign, objects, *, omitted=()):
    plan, captures, put = campaign
    plan_bytes = encoded(plan)
    pretest = digest(plan_bytes)
    for entry in captures.values():
        entry['plan_sha256'] = pretest
    manifest = encoded(dict(schema=bench.MANIFEST, plan_sha256=pretest,
                            sealed_at='2026-12-12T00:02:00Z', captures={
                                run: put(encoded(entry)) for run, entry in captures.items()
                                if run not in omitted
                            }))
    return bench.audit(plan_bytes, pretest, manifest, digest(manifest), objects)


def test_audited_report_reduces_calibrated_comparable_conditions(campaign, tmp_path):
    result = report(campaign, tmp_path)
    assert result['held_out'] == dict(planned=1, distinct_articles=1, compared=1, withheld=0,
                                      within=1, outside=0, inconclusive=0)
    assert result['campaign_screen'] == 'within'
    rows = result['runs']
    assert rows['development']['status'] == 'calibration_only'
    evaluation = rows['evaluation']
    assert evaluation['comparison_force_N'] == 20
    assert evaluation['observed_mm'] == pytest.approx(0.198)
    assert evaluation['displacement']['discrepancy_mm'] == pytest.approx(0.002)
    assert evaluation['displacement']['standard_mm'] == pytest.approx(sqrt(.003**2 + .001**2 + 2e-8))
    assert evaluation['displacement']['mesh_mm'] == 0.003
    assert evaluation['slope']['observed_mm_per_N'] == pytest.approx(0.0099)
    assert result['screen_scope'] == {'displacement': 'each_load', 'slope': 'reported_not_screened',
                                      'mesh': 'widens_decision_bounds_only'}
    assert any('widens the decision bounds' in text for text in result['limitations'])
    assert result['decision'] == 'withheld_for_independent_review'


def test_original_is_authoritative(campaign, tmp_path):
    campaign[1]['evaluation']['frames'][2]['raw']['tip'] += .01
    result = report(campaign, tmp_path)
    assert result['runs']['evaluation']['status'] == 'invalid'
    assert 'export differs' in result['runs']['evaluation']['reason']
    assert result['campaign_screen'] == 'withheld'


def test_overlapping_fixture_intervals_invalidate_both(campaign, tmp_path):
    plan, captures, put = campaign
    run = captures['evaluation']
    for frame, other in zip(run['frames'], captures['development']['frames']):
        frame['at'] = other['at']
    run['original'] = export(run, plan, put)
    result = report(campaign, tmp_path)
    assert all(row['status'] == 'invalid' and 'overlapping' in row['reason'] for row in result['runs'].values())
    assert result['campaign_screen'] == 'withheld'


def test_nonlinear_intermediate_step_prevents_peak_only_pass(campaign, tmp_path):
    plan, captures, put = campaign
    run = captures['evaluation']
    for i in (1, 3):  # equal loading and unloading observations, no hysteresis
        run['frames'][i]['raw']['tip'] += .025
    run['original'] = export(run, plan, put)
    result = report(campaign, tmp_path)
    assert result['runs']['evaluation']['displacement']['disposition'] == 'within'
    assert result['campaign_screen'] == 'outside'


@pytest.mark.parametrize('k', [0, 1e-9])
def test_unqualified_coverage_factor_rejected(campaign, tmp_path, k):
    campaign[0]['coverage_factor'] = k
    with pytest.raises(ValueError, match='coverage factor'):
        report(campaign, tmp_path)


def test_missing_capture_is_counted_and_withheld(campaign, tmp_path):
    result = report(campaign, tmp_path, omitted=('evaluation',))
    assert result['held_out']['planned'] == result['held_out']['withheld'] == 1
    assert result['campaign_screen'] == 'withheld'
    assert result['runs']['evaluation']['status'] == 'missing'


@pytest.mark.parametrize('fault', ['raw_range', 'early', 'residual', 'stop', 'channel'])
def test_affected_run_is_retained_and_withheld(campaign, tmp_path, fault):
    plan, captures, put = campaign
    capture = captures['evaluation']
    frames = capture['frames']
    if fault == 'raw_range':
        frames[0]['raw']['reference'] = 200
    elif fault == 'early':
        frames[0]['at'] = '2026-12-11T23:59:59Z'
    elif fault == 'residual':
        frames[-1]['raw']['tip'] = 0.1
    elif fault == 'stop':
        capture['result'] = 'stopped'
        capture['events'] = [dict(code='slip', at=frames[-1]['at'], detail='test-only event')]
    else:
        del frames[0]['raw']['tip']
    capture['original'] = export(capture, plan, put)
    result = report(campaign, tmp_path)
    row = result['runs']['evaluation']
    assert row['status'] == ('stopped' if fault == 'stop' else 'invalid')
    assert row['capture_sha256']
    assert 'displacement' not in row
    assert result['campaign_screen'] == 'withheld'


def test_split_blocks_reuse_of_development_article(campaign, tmp_path):
    plan, _, _ = campaign
    plan['runs']['evaluation']['article_id'] = 'D'
    plan['runs']['evaluation']['remount_id'] = 'other'
    with pytest.raises(ValueError, match='held-out.*development'):
        report(campaign, tmp_path)


def test_changed_plan_bytes_refused_before_parsing():
    with pytest.raises(ValueError, match='pretest digest'):
        bench.audit(b'{', digest(b'{}'), b'{}', digest(b'{}'), None)


def test_shared_original_export_invalidates_every_sharing_run(campaign, tmp_path):
    _, captures, _ = campaign
    captures['evaluation']['original'] = captures['development']['original']
    result = report(campaign, tmp_path)
    assert {row['status'] for row in result['runs'].values()} == {'invalid'}
    assert result['campaign_screen'] == 'withheld'


@pytest.mark.parametrize('fault', ['unplanned', 'early_seal'])
def test_index_faults_refuse_whole_report(campaign, tmp_path, fault):
    plan, captures, put = campaign
    plan_bytes = encoded(plan)
    pretest = digest(plan_bytes)
    for entry in captures.values():
        entry['plan_sha256'] = pretest
    index = {run: put(encoded(entry)) for run, entry in captures.items()}
    sealed = '2026-12-12T00:02:00Z'
    if fault == 'unplanned':
        index['extra'] = put(b'test-only unplanned capture')
    else:
        sealed = plan['frozen_at']
    manifest = encoded(dict(schema=bench.MANIFEST, plan_sha256=pretest, sealed_at=sealed, captures=index))
    with pytest.raises(ValueError, match='unplanned|sealed before'):
        bench.audit(plan_bytes, pretest, manifest, digest(manifest), tmp_path)


@pytest.mark.parametrize('kind', ['pretest', 'capture', 'index'])
def test_templates_are_unfilled_and_refused(campaign, tmp_path, kind):
    skeleton = bench.template(kind)
    assert skeleton['schema'] in (bench.PLAN, bench.CAPTURE, bench.MANIFEST)
    if kind == 'pretest':
        data = encoded(skeleton)
        with pytest.raises(ValueError, match='UTC timestamp'):
            bench.audit(data, digest(data), b'{}', digest(b'{}'), tmp_path)
    elif kind == 'capture':
        campaign[1]['evaluation'] = skeleton
        row = report(campaign, tmp_path)['runs']['evaluation']
        assert row['status'] == 'invalid' and 'binding or operator' in row['reason']
    else:
        plan, index = encoded(campaign[0]), encoded(skeleton)
        with pytest.raises(ValueError, match='SHA-256'):
            bench.audit(plan, digest(plan), index, digest(index), tmp_path)


def test_cli_writes_report_once_and_refuses_overwrite(campaign, tmp_path, capsys):
    plan, captures, put = campaign
    plan_bytes = encoded(plan)
    pretest = digest(plan_bytes)
    for entry in captures.values():
        entry['plan_sha256'] = pretest
    manifest = encoded(dict(schema=bench.MANIFEST, plan_sha256=pretest, sealed_at='2026-12-12T00:02:00Z',
                            captures={run: put(encoded(entry)) for run, entry in captures.items()}))
    work = tmp_path / 'work'
    work.mkdir()
    (work / 'plan.json').write_bytes(plan_bytes)
    (work / 'index.json').write_bytes(manifest)
    args = ['audit', str(work / 'plan.json'), pretest, str(work / 'index.json'), digest(manifest),
            str(tmp_path), '--output', str(work / 'report.json')]
    assert bench.main(args) == 0
    written = json.loads((work / 'report.json').read_text(encoding='utf-8'))
    assert written['decision'] == bench.REVIEW
    assert written['campaign_screen'] == 'within'
    assert bench.main(args) == 2
    assert 'refused' in capsys.readouterr().err
    assert bench.main(['template', 'index']) == 0
