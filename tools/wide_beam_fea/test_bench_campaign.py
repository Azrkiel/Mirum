"""Software contract tests. All fixtures are ephemeral, never bench evidence."""

from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree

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
def legacy_campaign(tmp_path):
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
    plan = dict(schema='mirum-bench-pretest/2', protocol_id='test', bench_case='test-case/1',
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


@pytest.fixture
def campaign(legacy_campaign):
    return versioned(legacy_campaign)


@pytest.fixture
def current(campaign):
    """pretest/4 with index/2: the only inputs that can yield a campaign screen."""
    current_plan(campaign)
    return campaign


def assert_withheld_only_for(result, *reasons):
    # On current inputs the unaffected campaign screens 'within', so these
    # reasons are the sole cause of withholding.
    assert result['campaign_screen'] == 'withheld'
    assert result['campaign_withholding_reasons'] == list(reasons)


def indexed(campaign, identities, exports=None):
    plan, captures, _ = campaign
    if plan['schema'] == 'mirum-bench-pretest/2':
        return dict(schema='mirum-bench-capture-index/1', captures=identities)
    if exports is None:
        exports = {run: capture['original'] for run, capture in captures.items()}
    return dict(schema='mirum-bench-capture-index/2', captures={
        run: dict(capture_sha256=identity, export_sha256=exports[run]) for run, identity in identities.items()
    })


def report(campaign, objects, *, omitted=()):
    plan, captures, put = campaign
    plan_bytes = encoded(plan)
    pretest = digest(plan_bytes)
    for entry in captures.values():
        entry['plan_sha256'] = pretest
    identities = {run: put(encoded(entry)) for run, entry in captures.items() if run not in omitted}
    manifest = encoded(dict(plan_sha256=pretest, sealed_at='2026-12-12T00:02:00Z', **indexed(campaign, identities)))
    return bench.audit(plan_bytes, pretest, manifest, digest(manifest), objects)


def test_audited_report_reduces_calibrated_comparable_conditions(campaign, tmp_path):
    current_plan(campaign)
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
    assert evaluation['displacement']['standard_mm'] == pytest.approx(sqrt(.003**2 + 2 * (.001**2 + 2e-8)))
    assert evaluation['displacement']['mesh_mm'] == 0.003
    assert evaluation['slope']['observed_mm_per_N'] == pytest.approx(0.0099)
    assert result['screen_scope'] == {'displacement': 'each_load', 'slope': 'reported_not_screened',
                                      'mesh': 'widens_decision_bounds_only'}
    assert any('widens the decision bounds' in text for text in result['limitations'])
    assert result['decision'] == 'withheld_for_independent_review'


def test_original_is_authoritative(current, tmp_path):
    current[1]['evaluation']['frames'][2]['raw']['tip'] += .01
    result = report(current, tmp_path)
    assert result['runs']['evaluation']['status'] == 'invalid'
    assert 'export differs' in result['runs']['evaluation']['reason']
    assert_withheld_only_for(result, 'evaluation (held-out) is invalid.')


def test_overlapping_fixture_intervals_invalidate_both(current, tmp_path):
    plan, captures, put = current
    run = captures['evaluation']
    for frame, other in zip(run['frames'], captures['development']['frames']):
        frame['at'] = other['at']
    run['original'] = export(run, plan, put)
    result = report(current, tmp_path)
    assert all(row['status'] == 'invalid' and 'overlapping' in row['reason'] for row in result['runs'].values())
    assert_withheld_only_for(result, 'development (calibration) is invalid.', 'evaluation (held-out) is invalid.')


def test_nonlinear_intermediate_step_prevents_peak_only_pass(campaign, tmp_path):
    current_plan(campaign)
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


def test_missing_capture_is_counted_and_withheld(current, tmp_path):
    result = report(current, tmp_path, omitted=('evaluation',))
    assert result['held_out']['planned'] == result['held_out']['withheld'] == 1
    assert_withheld_only_for(result, 'evaluation (held-out) is missing.')
    assert result['runs']['evaluation']['status'] == 'missing'


@pytest.mark.parametrize('fault', ['raw_range', 'early', 'residual', 'stop', 'channel'])
def test_affected_run_is_retained_and_withheld(current, tmp_path, fault):
    plan, captures, put = current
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
    result = report(current, tmp_path)
    row = result['runs']['evaluation']
    status = 'stopped' if fault == 'stop' else 'invalid'
    assert row['status'] == status
    assert row['capture_sha256']
    assert 'displacement' not in row
    assert_withheld_only_for(result, f'evaluation (held-out) is {status}.')


def test_split_blocks_reuse_of_development_article(campaign, tmp_path):
    plan, _, _ = campaign
    plan['runs']['evaluation']['article_id'] = 'D'
    plan['runs']['evaluation']['remount_id'] = 'other'
    with pytest.raises(ValueError, match='held-out.*development'):
        report(campaign, tmp_path)


def test_changed_plan_bytes_refused_before_parsing():
    with pytest.raises(ValueError, match='pretest digest'):
        bench.audit(b'{', digest(b'{}'), b'{}', digest(b'{}'), None)


def test_shared_original_export_invalidates_every_sharing_run(current, tmp_path):
    _, captures, _ = current
    captures['evaluation']['original'] = captures['development']['original']
    result = report(current, tmp_path)
    assert {row['status'] for row in result['runs'].values()} == {'invalid'}
    assert_withheld_only_for(result, 'development (calibration) is invalid.', 'evaluation (held-out) is invalid.')


@pytest.mark.parametrize('fault', ['unplanned', 'early_seal'])
def test_index_faults_refuse_whole_report(campaign, tmp_path, fault):
    plan, captures, put = campaign
    plan_bytes = encoded(plan)
    pretest = digest(plan_bytes)
    for entry in captures.values():
        entry['plan_sha256'] = pretest
    index = indexed(campaign, {run: put(encoded(entry)) for run, entry in captures.items()})
    sealed = '2026-12-12T00:02:00Z'
    if fault == 'unplanned':
        index['captures']['extra'] = dict(capture_sha256=put(b'test-only unplanned capture'),
                                          export_sha256=captures['evaluation']['original'])
    else:
        sealed = plan['frozen_at']
    manifest = encoded(dict(plan_sha256=pretest, sealed_at=sealed, **index))
    with pytest.raises(ValueError, match='unplanned|sealed before'):
        bench.audit(plan_bytes, pretest, manifest, digest(manifest), tmp_path)


@pytest.mark.parametrize('kind', ['pretest', 'capture', 'index', 'prediction'])
def test_templates_are_unfilled_and_refused(campaign, tmp_path, kind):
    skeleton = bench.template(kind)
    assert skeleton['schema'] in (bench.PLAN, bench.CAPTURE, bench.MANIFEST, bench.PREDICTION)
    if kind == 'prediction':
        assert set(skeleton) == set(f'schema bench_case document {bench._PREDICTION_PARAMETERS}'.split())
        plan, _, put = campaign
        plan['runs']['evaluation']['prediction']['record'] = put(encoded(skeleton))
        with pytest.raises(ValueError, match='prediction record'):
            bound_index(campaign, tmp_path)
    elif kind == 'pretest':
        data = encoded(skeleton)
        with pytest.raises(ValueError, match='UTC timestamp'):
            bench.audit(data, digest(data), b'{}', digest(b'{}'), tmp_path)
    elif kind == 'capture':
        exports = {run: capture['original'] for run, capture in campaign[1].items()}
        campaign[1]['evaluation'] = skeleton
        row = bound_index(campaign, tmp_path, exports)['runs']['evaluation']
        assert row['status'] == 'invalid' and 'binding or operator' in row['reason']
    else:
        plan, index = encoded(campaign[0]), encoded(skeleton)
        with pytest.raises(ValueError, match='SHA-256'):
            bench.audit(plan, digest(plan), index, digest(index), tmp_path)


def test_cli_writes_report_once_and_refuses_overwrite(campaign, tmp_path, capsys):
    current_plan(campaign)
    plan, captures, put = campaign
    plan_bytes = encoded(plan)
    pretest = digest(plan_bytes)
    for entry in captures.values():
        entry['plan_sha256'] = pretest
    identities = {run: put(encoded(entry)) for run, entry in captures.items()}
    manifest = encoded(dict(plan_sha256=pretest, sealed_at='2026-12-12T00:02:00Z', **indexed(campaign, identities)))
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


def test_cli_import_seal_and_plot_a_campaign(campaign, tmp_path, capsys):
    plan, captures, _ = campaign
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    assert bench.main(['preflight', str(plan_file), str(tmp_path)]) == 0
    plan_sha = capsys.readouterr().out.strip()
    assert plan_sha == digest(plan_file.read_bytes())
    capture_args = []
    for run_id, capture in captures.items():
        original = tmp_path / capture['original']
        export_file = original.rename(tmp_path / f'{run_id}-export.json')
        assert bench.main([
            'import-capture', str(plan_file), plan_sha, str(tmp_path), run_id,
            str(export_file), capture['original'], '--operator-id', 'operator', '--span-mm', '100',
        ]) == 0
        capture_sha = capsys.readouterr().out.strip()
        assert original.read_bytes() == export_file.read_bytes()
        stored = (tmp_path / capture_sha).read_bytes()
        assert digest(stored) == capture_sha
        assert json.loads(stored)['original'] == capture['original']
        capture_args.extend(['--capture', f'{run_id}={capture_sha}',
                             '--export-sha256', f"{run_id}={capture['original']}"])

    index = tmp_path / 'index.json'
    assert bench.main([
        'seal-index', str(plan_file), plan_sha, str(tmp_path), '2026-12-12T00:02:00Z',
        *capture_args, '--output', str(index),
    ]) == 0
    index_sha = capsys.readouterr().out.strip()
    assert index_sha == digest(index.read_bytes())
    assert json.loads(index.read_bytes())['schema'] == bench.MANIFEST
    report_file, plot_file = tmp_path / 'report.json', tmp_path / 'response.svg'
    args = ['audit', str(plan_file), plan_sha, str(index), index_sha, str(tmp_path)]
    assert bench.main(args + ['--output', str(report_file), '--plot', str(plot_file)]) == 0
    result = json.loads(report_file.read_bytes())
    assert result['runs']['evaluation']['disposition'] == 'within'
    assert 'disposition' not in result['runs']['evaluation']['slope']
    root = ElementTree.parse(plot_file).getroot()
    assert root.get('data-capture-index-sha256') == index_sha
    predicted = root.findall(".//*[@data-series='predicted']")
    measured = root.findall(".//*[@data-series='measured']")
    assert len(predicted) == len(measured) == 1
    assert len(predicted[0].get('points').split()) == 2
    assert len(measured[0].get('points').split()) == 5
    assert 'evaluation' in ''.join(root.itertext())
    assert 'development' not in ''.join(root.itertext())
    assert bench.main(args + ['--output', str(tmp_path / 'second.json'), '--plot', str(plot_file)]) == 2
    assert not (tmp_path / 'second.json').exists()


@pytest.mark.parametrize('fault', ['digest', 'device', 'operator', 'unknown_run'])
def test_import_refuses_wrong_original_or_binding(campaign, tmp_path, capsys, fault):
    plan, captures, _ = campaign
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    identity = captures['evaluation']['original']
    data = (tmp_path / identity).read_bytes()
    export_file = tmp_path / 'input.json'
    operator, run = 'operator', 'evaluation'
    if fault == 'digest':
        data += b' '
    elif fault == 'device':
        payload = json.loads(data)
        payload['devices']['force'] = 'unregistered channel'
        data = encoded(payload)
        identity = digest(data)
    elif fault == 'operator':
        operator = 'other'
    else:
        run = 'unknown'
    export_file.write_bytes(data)
    before = set(tmp_path.iterdir())
    assert bench.main([
        'import-capture', str(plan_file), digest(plan_file.read_bytes()), str(tmp_path),
        run, str(export_file), identity, '--operator-id', operator, '--span-mm', '100',
    ]) == 2
    assert fault.replace('unknown_run', 'unplanned run') in capsys.readouterr().err
    assert set(tmp_path.iterdir()) == before


def test_audit_retains_run_with_tampered_stored_original(current, tmp_path):
    original = tmp_path / current[1]['evaluation']['original']
    original.write_bytes(original.read_bytes() + b' ')
    result = report(current, tmp_path)
    assert_withheld_only_for(result, 'evaluation (held-out) is invalid.')
    row = result['runs']['evaluation']
    assert row['status'] == 'invalid'
    assert row['original_sha256'] == original.name
    assert 'digest mismatch' in row['reason']


def test_plot_with_no_compared_runs_draws_no_series(campaign, tmp_path):
    result = report(campaign, tmp_path, omitted=('evaluation',))
    root = ElementTree.fromstring(bench.response_plot(result))
    assert root.findall('.//*[@data-series]') == []
    assert 'No compared held-out runs' in ''.join(root.itertext())


def preparation(campaign, tmp_path):
    plan, captures, put = campaign
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    plan_sha = digest(plan_file.read_bytes())
    for capture in captures.values():
        capture['plan_sha256'] = plan_sha
    return plan_file, plan_sha, {run: put(encoded(capture)) for run, capture in captures.items()}


def audit_args(campaign, tmp_path):
    plan_file, plan_sha, identities = preparation(campaign, tmp_path)
    index_file = tmp_path / 'index.json'
    index_file.write_bytes(encoded(dict(plan_sha256=plan_sha, sealed_at='2026-12-12T00:02:00Z',
                                        **indexed(campaign, identities))))
    return ['audit', str(plan_file), plan_sha, str(index_file), digest(index_file.read_bytes()), str(tmp_path)]


def test_seal_refuses_capture_bound_to_wrong_operator(legacy_campaign, tmp_path, capsys):
    legacy_campaign[1]['evaluation']['operator_id'] = 'other'
    plan_file, plan_sha, identities = preparation(legacy_campaign, tmp_path)
    index = tmp_path / 'index.json'
    assert bench.main(['seal-index', str(plan_file), plan_sha, str(tmp_path), '2026-12-12T00:02:00Z',
                       '--capture', f"evaluation={identities['evaluation']}", '--output', str(index)]) == 2
    assert 'binding or operator' in capsys.readouterr().err
    assert not index.exists()


@pytest.mark.parametrize('unverified', ['opaque', 'prediction', 'export', 'slope'])
def test_legacy_files_replay_with_missing_assurances_exposed(legacy_campaign, tmp_path, unverified):
    plan, captures, put = legacy_campaign
    prediction = plan['runs']['evaluation']['prediction']
    if unverified == 'prediction':
        prediction['record'] = put(encoded(dict(
            schema='mirum-bench-prediction/1', bench_case=plan['bench_case'], document=prediction['record'],
            candidate=prediction['candidate'], span_mm=100, slope_mm_per_N=.02,
            mesh_allowance_mm=.003, force_range_N=[9, 30],
        )))
    elif unverified == 'export':
        capture = captures['evaluation']
        capture['frames'][2]['raw']['tip'] = .1055
        capture['original'] = export(capture, plan, put)
    elif unverified == 'slope':
        budget = prediction['slope_budget']
        budget['sources'].append(dict(id='extra', unit='mm/N', basis='synthetic arithmetic input'))
        budget['prediction_gradient'] = [0, 0, 0, 0, 1]
        budget['observation_gradient'] = [0] * 5
        for row in budget['covariance']:
            row.append(0)
        budget['covariance'].append([0, 0, 0, 0, 1e-16])
    result = report(legacy_campaign, tmp_path)
    assert result['runs']['evaluation']['status'] == 'compared'
    assert result['campaign_screen'] == 'withheld'
    assert 'prediction' in ' '.join(result['campaign_withholding_reasons'])
    assert 'acquisition' in ' '.join(result['campaign_withholding_reasons'])


def test_plot_shows_campaign_withheld_when_calibration_missing(campaign, tmp_path):
    result = report(campaign, tmp_path, omitted=('development',))
    root = ElementTree.fromstring(bench.response_plot(result))
    assert root.findall(".//*[@data-series='measured']")
    assert root.get('data-campaign-screen') == result['campaign_screen'] == 'withheld'
    assert 'development (calibration) is missing' in ' '.join(root.itertext())


def test_svg_uses_actual_coordinates_and_common_axes_across_remounts(campaign, tmp_path):
    plan, captures, put = campaign
    plan['runs']['remount'] = dict(plan['runs']['evaluation'], remount_id='second')
    remount = captures['remount'] = deepcopy(captures['evaluation'])
    remount['run_id'] = 'remount'
    for i, frame in enumerate(remount['frames']):
        frame['at'] = f'2026-12-12T00:01:2{i}Z'
    remount['frames'][2]['raw'].update(force=10.5, tip=.1145)
    remount['original'] = export(remount, plan, put)
    root = ElementTree.fromstring(bench.response_plot(report(campaign, tmp_path)))
    measured = root.findall(".//*[@data-series='measured']")
    predicted = root.findall(".//*[@data-series='predicted']")
    assert len(measured) == len(predicted) == 2

    def points(series):
        return [tuple(map(float, pair.split(','))) for pair in series.get('points').split()]

    for actual, model, force, deflection in zip(measured, predicted, (20, 21), (.198, .218)):
        actual_points = points(actual)
        bottom = actual_points[0][1]
        for (x, y), f, d in zip(actual_points, (0, 10, force, 10, 0), (0, .095, deflection, .095, 0), strict=True):
            assert x == pytest.approx(90 + f / 21 * 640, abs=.001)
            assert y == pytest.approx(bottom - d / .218 * 172, abs=.001)
        for (x, y), f in zip(points(model), (10, force), strict=True):
            assert x == pytest.approx(90 + f / 21 * 640, abs=.001)
            assert y == pytest.approx(bottom - .01 * f / .218 * 172, abs=.001)


def test_audit_can_retry_after_plot_parent_is_created(campaign, tmp_path, capsys):
    plot = tmp_path / 'plots' / 'response.svg'
    report_file = tmp_path / 'report.json'
    args = audit_args(campaign, tmp_path) + ['--output', str(report_file), '--plot', str(plot)]
    before = set(tmp_path.iterdir())
    assert bench.main(args) == 2
    assert 'refused' in capsys.readouterr().err
    assert set(tmp_path.iterdir()) == before
    plot.parent.mkdir()
    assert bench.main(args) == 0
    assert json.loads(report_file.read_bytes())['plot_sha256'] == digest(plot.read_bytes())


@pytest.mark.parametrize('failed_name', ['response.svg', 'report.json'])
def test_audit_cleans_up_a_late_publication_failure(campaign, tmp_path, monkeypatch, capsys, failed_name):
    args = audit_args(campaign, tmp_path) + ['--output', str(tmp_path / 'report.json'),
                                            '--plot', str(tmp_path / 'response.svg')]
    before = set(tmp_path.iterdir())
    real_link = bench.link

    def fail_link(source, destination):
        if destination.name == failed_name:
            raise OSError('synthetic publication failure')
        real_link(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(bench, 'link', fail_link)
        assert bench.main(args) == 2
    assert 'synthetic publication failure' in capsys.readouterr().err
    assert set(tmp_path.iterdir()) == before
    assert bench.main(args) == 0


def test_audit_cleans_up_a_partial_plot_stage_write(campaign, tmp_path, monkeypatch, capsys):
    plots = tmp_path / 'plots'
    plots.mkdir()
    args = audit_args(campaign, tmp_path) + ['--output', str(tmp_path / 'report.json'),
                                            '--plot', str(plots / 'response.svg')]
    before = set(tmp_path.iterdir())
    open_temp = bench.NamedTemporaryFile

    def stage(*args, **kwargs):
        stream = open_temp(*args, **kwargs)
        if kwargs['dir'] == plots:
            write = stream.write

            def partial_write(data):
                write(data[:16])
                raise OSError('synthetic partial plot write')

            stream.write = partial_write
        return stream

    with monkeypatch.context() as patch:
        patch.setattr(bench, 'NamedTemporaryFile', stage)
        assert bench.main(args) == 2
    assert 'synthetic partial plot write' in capsys.readouterr().err
    assert set(tmp_path.iterdir()) == before
    assert list(plots.iterdir()) == []
    assert bench.main(args) == 0


def test_correlated_channels_cannot_cancel_resolution_floors(campaign, tmp_path):
    # Review finding: force–tip correlation of exactly 1 reduced the standard
    # uncertainty to 1e-6 mm, below the independent quantization of either reading.
    budget = campaign[0]['runs']['evaluation']['prediction']['displacement_budget']
    budget['covariance'] = [[.01, .0001, 0, 0], [.0001, 1e-6, 0, 0],
                            [0, 0, 1e-8, -1e-9], [0, 0, -1e-9, 1.0001e-10]]
    with pytest.raises(ValueError, match='resolution floor'):
        report(campaign, tmp_path)


def test_partial_correlation_above_resolution_floors_is_accepted(campaign, tmp_path):
    budget = campaign[0]['runs']['evaluation']['prediction']['displacement_budget']
    budget['covariance'][0][1] = budget['covariance'][1][0] = .5 * sqrt(.09 * 1e-6)
    standard = report(campaign, tmp_path)['runs']['evaluation']['displacement']['standard_mm']
    assert standard == pytest.approx(sqrt(.003**2 + 1e-6 - 2 * .01 * .5 * sqrt(.09 * 1e-6) + 1e-8 + 1e-8))


def test_v4_rank_one_sample_covariance_cannot_zero_the_displacement_interval(current, tmp_path):
    # Force/load, tip/load and tip/zero have displacement sensitivities
    # (.01, -1, +1). v = (.3, .004, .001) satisfies .01·.3 − .004 + .001 = 0,
    # so v·vᵀ passes every diagonal floor but cancels in the quadratic form.
    budget = current[0]['runs']['evaluation']['prediction']['displacement_budget']
    v = {0: .3, 1: .004, 4: .001}
    for i, a in v.items():
        for j, b in v.items():
            budget['covariance'][i][j] = a * b
    with pytest.raises(ValueError, match='resolution floor'):
        report(current, tmp_path)


def versioned(campaign):
    plan, _, put = campaign
    plan['schema'] = 'mirum-bench-pretest/3'
    prediction = plan['runs']['evaluation']['prediction']
    prediction['record'] = put(encoded(dict(
        schema='mirum-bench-prediction/1', bench_case=plan['bench_case'], document=prediction['record'],
        **{key: prediction[key] for key in ('candidate', 'span_mm', 'slope_mm_per_N',
                                            'mesh_allowance_mm', 'force_range_N')},
    )))
    prediction['slope_budget'] = sample_budget(prediction['displacement_budget'])
    return campaign


def sample_budget(displacement, steps=(0, 1, 2)):
    sources = [dict(source, id=f"{source['id']}/{step}", channel=source['id'], step=step)
               for step in steps for source in displacement['sources']]
    variances = [displacement['covariance'][i][i] for i in range(len(displacement['sources']))] * len(steps)
    size = len(sources)
    return dict(sources=sources, prediction_gradient=[None] * size, observation_gradient=[None] * size,
                covariance=[[variance if i == j else 0 for j in range(size)]
                            for i, variance in enumerate(variances)])


@pytest.mark.parametrize('field, changed', [('slope_mm_per_N', .012), ('span_mm', 100.05),
                                            ('force_range_N', [8, 32]), ('mesh_allowance_mm', 0)])
def test_preflight_checks_archived_prediction_parameters(campaign, tmp_path, capsys, field, changed):
    plan, _, _ = campaign
    prediction = plan['runs']['evaluation']['prediction']
    prediction[field] = changed
    if field == 'slope_mm_per_N':
        prediction['displacement_budget']['prediction_gradient'][0] = changed
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    assert bench.main(['preflight', str(plan_file), str(tmp_path)]) == 2
    assert f'prediction record differs in {field}' in capsys.readouterr().err


def bound_index(campaign, tmp_path, exports=None):
    plan_file, plan_sha, captures = preparation(campaign, tmp_path)
    index = encoded(dict(plan_sha256=plan_sha, sealed_at='2026-12-12T00:02:00Z',
                         **indexed(campaign, captures, exports)))
    return bench.audit(plan_file.read_bytes(), plan_sha, index, digest(index), tmp_path)


def test_audit_reconciles_sealed_export_against_acquisition_digest(current, tmp_path):
    plan, captures, put = current
    exports = {run: capture['original'] for run, capture in captures.items()}
    capture = captures['evaluation']
    capture['frames'][2]['raw']['tip'] = .1055
    capture['original'] = export(capture, plan, put)
    result = bound_index(current, tmp_path, exports)
    row = result['runs']['evaluation']
    assert row['status'] == 'invalid'
    assert row['acquisition_export_sha256'] == exports['evaluation']
    assert row['original_sha256'] == capture['original']
    assert 'acquisition export digest' in row['reason']
    assert_withheld_only_for(result, 'evaluation (held-out) is invalid.')


def test_unreconciled_original_does_not_invalidate_another_run(campaign, tmp_path):
    _, captures, _ = campaign
    exports = {run: capture['original'] for run, capture in captures.items()}
    captures['development']['original'] = exports['evaluation']
    rows = bound_index(campaign, tmp_path, exports)['runs']
    assert rows['evaluation']['status'] == 'compared'
    assert rows['development']['status'] == 'invalid'
    assert rows['development']['original_sha256'] == exports['evaluation']
    assert 'acquisition export digest' in rows['development']['reason']


@pytest.mark.parametrize('depth', [65, 10000])
def test_deeply_nested_indexed_capture_is_retained_as_invalid(current, tmp_path, depth):
    _, _, put = current
    plan_file, plan_sha, identities = preparation(current, tmp_path)
    identities['evaluation'] = put(b'{"a":' * depth + b'0' + b'}' * depth)
    index = encoded(dict(plan_sha256=plan_sha, sealed_at='2026-12-12T00:02:00Z',
                         **indexed(current, identities)))
    result = bench.audit(plan_file.read_bytes(), plan_sha, index, digest(index), tmp_path)
    assert_withheld_only_for(result, 'evaluation (held-out) is invalid.')
    assert result['held_out']['planned'] == 1
    assert result['runs']['development']['status'] == 'calibration_only'
    row = result['runs']['evaluation']
    assert row['status'] == 'invalid'
    assert row['capture_sha256'] == identities['evaluation']
    assert 'nesting' in row['reason']


def test_calibration_record_rejects_boolean_range_endpoints(campaign, tmp_path):
    plan, _, put = campaign
    sensor = plan['sensors']['ambient']
    record = json.loads((tmp_path / sensor['certificate']).read_bytes())
    sensor['raw_range'] = [0, 1]
    sensor['certificate'] = put(encoded(dict(record, raw_range=[False, True])))
    with pytest.raises(ValueError, match='calibration record raw range'):
        bound_index(campaign, tmp_path)


def current_plan(campaign):
    plan = campaign[0]
    plan['schema'] = bench.PLAN
    prediction = plan['runs']['evaluation']['prediction']
    budget = prediction['displacement_budget']
    sources = [dict(src, id=src['id'] + '/' + phase, channel=src['id'], sample=phase)
               for phase in ('load', 'zero') for src in budget['sources']
               if phase == 'load' or src['id'] != 'force']
    diagonal = [row[i] for i, row in enumerate(budget['covariance'])]
    variances = diagonal + diagonal[1:]
    n = len(sources)
    prediction['displacement_budget'] = dict(sources=sources, prediction_gradient=[None]*n,
        observation_gradient=[None]*n, covariance=[[v if i == j else 0 for j in range(n)]
                                                  for i,v in enumerate(variances)])


def test_v3_withholds_without_zero_budget(campaign, tmp_path):
    assert report(campaign, tmp_path)['campaign_screen'] == 'withheld'


def test_initial_zero_uncertainty_changes_the_displacement_screen(campaign, tmp_path):
    current_plan(campaign)
    campaign[0]['tolerance_mm'] = .0145
    result = report(campaign, tmp_path)
    comparison = result['runs']['evaluation']['trace'][1]['displacement']
    assert comparison['standard_mm'] == pytest.approx(sqrt(.003**2 + 2 * (.001**2 + 2e-8)))
    assert comparison['disposition'] == 'inconclusive'
    assert result['campaign_screen'] == 'inconclusive'


@pytest.mark.parametrize('field', ['run_id', 'article_id', 'remount_id'])
def test_preflight_refuses_ids_with_forbidden_characters(campaign, tmp_path, capsys, field):
    # Review finding: NUL in an ID passed preflight and import and was only
    # refused when the plot was built.
    plan, captures, put = campaign
    run = plan['runs']['evaluation']
    if field == 'run_id':
        plan['runs']['evaluation\x00'] = plan['runs'].pop('evaluation')
    else:
        run[field] += '\x00'
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    assert bench.main(['preflight', str(plan_file), str(tmp_path)]) == 2
    assert 'forbidden' in capsys.readouterr().err


@pytest.mark.parametrize('text', ['a\x00b', 'tab\there', 'a\x1fb', 'a' + chr(0xFFFE) + 'b',
                                  'a' + chr(0xFFFF) + 'b', 'a\ud800b', 'a\udfffb'])
def test_label_refuses_control_noncharacter_and_lone_surrogate(text):
    with pytest.raises(ValueError, match='forbidden'):
        bench.label(text, 'ID')


def test_label_accepts_paired_non_bmp_text():
    assert bench.label(json.loads('"spec \\ud83d\\ude00 one"'), 'ID') == 'spec \U0001f600 one'


def test_plot_xml_parse_back_still_refuses_unpublishable_text(campaign, tmp_path):
    result = report(campaign, tmp_path)
    result['runs']['evaluation']['article_id'] = 'E\x00'
    output, plot = tmp_path / 'report.json', tmp_path / 'response.svg'
    with pytest.raises(ValueError, match='XML'):
        bench._publish_report(result, output, plot)
    assert not output.exists() and not plot.exists()


@pytest.mark.parametrize('field', ['run_id', 'article_id', 'remount_id'])
def test_audit_refuses_forbidden_id_characters_before_publishing(campaign, tmp_path, capsys, field):
    # label() refuses these IDs while the pretest is read, before any XML is
    # built; test_plot_xml_parse_back_still_refuses_unpublishable_text covers
    # the XML parse-back itself.
    plan, captures, put = campaign
    run = plan['runs']['evaluation']
    if field == 'run_id':
        plan['runs']['evaluation\x00'] = plan['runs'].pop('evaluation')
        capture = captures['evaluation\x00'] = captures.pop('evaluation')
        capture['run_id'] = 'evaluation\x00'
        capture['original'] = export(capture, plan, put)
    else:
        run[field] += '\x00'
    output, plot = tmp_path / 'report.json', tmp_path / 'response.svg'
    args = audit_args(campaign, tmp_path) + ['--output', str(output), '--plot', str(plot)]
    assert bench.main(args) == 2
    assert 'forbidden' in capsys.readouterr().err
    assert not output.exists()
    assert not plot.exists()


def test_audit_recovers_same_paths_after_process_exits_between_publications(campaign, tmp_path):
    output, plot = tmp_path / 'report.json', tmp_path / 'response.svg'
    args = audit_args(campaign, tmp_path)
    destinations = ['--output', str(output), '--plot', str(plot)]
    crash = """
import os
import sys
from tools.wide_beam_fea import bench_campaign as bench

real_link = bench.link

def link(source, destination):
    if destination.name == 'report.json':
        os._exit(73)
    real_link(source, destination)

bench.link = link
sys.exit(bench.main(sys.argv[1:]))
"""
    child = subprocess.run([sys.executable, '-B', '-c', crash, *args, *destinations],
                           capture_output=True, check=False, timeout=30)
    assert child.returncode == 73, child.stderr
    original_plot = plot.read_bytes()
    assert not output.exists()
    other_output = tmp_path / 'other.json'
    assert bench.main(args + ['--output', str(other_output), '--plot', str(plot)]) == 2
    assert not other_output.exists()
    assert bench.main(args + destinations) == 0
    assert plot.read_bytes() == original_plot
    assert json.loads(output.read_bytes())['plot_sha256'] == digest(original_plot)
    assert bench.main(args + destinations) == 2


def test_temporary_cleanup_failure_does_not_fail_published_report(campaign, tmp_path, monkeypatch):
    output, plot = tmp_path / 'report.json', tmp_path / 'response.svg'
    args = audit_args(campaign, tmp_path) + ['--output', str(output), '--plot', str(plot)]
    path_type = type(tmp_path)
    unlink = path_type.unlink
    blocked = []

    def fail_cleanup(path, *args, **kwargs):
        if path.name.startswith('.bench-') and output.exists() and plot.exists():
            blocked.append(path)
            raise PermissionError('synthetic temporary cleanup failure')
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(path_type, 'unlink', fail_cleanup)
    assert bench.main(args) == 0
    assert blocked
    assert json.loads(output.read_bytes())['plot_sha256'] == digest(plot.read_bytes())


@pytest.mark.parametrize('case', ['missing_digest', 'wrong_digest', 'stopped', 'invalid'])
def test_bound_seal_checks_digests_but_keeps_measurement_failures(campaign, tmp_path, capsys, case):
    plan, captures, put = campaign
    capture = captures['evaluation']
    acquisition = capture['original']
    if case == 'stopped':
        capture['frames'] = capture['frames'][:2]
        capture.update(result='stopped', events=[dict(code='slip', at=capture['frames'][-1]['at'], detail='test')])
    elif case in ('invalid', 'wrong_digest'):
        capture['frames'][2]['raw']['tip'] = 200 if case == 'invalid' else .1055
    capture['original'] = export(capture, plan, put)
    if case != 'wrong_digest':
        acquisition = capture['original']
    plan_file, plan_sha, identities = preparation(campaign, tmp_path)
    index = tmp_path / 'index.json'
    args = ['seal-index', str(plan_file), plan_sha, str(tmp_path), '2026-12-12T00:02:00Z',
            '--capture', f"evaluation={identities['evaluation']}", '--output', str(index)]
    if case != 'missing_digest':
        args.extend(['--export-sha256', f'evaluation={acquisition}'])
    if case in ('missing_digest', 'wrong_digest'):
        assert bench.main(args) == 2
        assert 'acquisition export digest' in capsys.readouterr().err
        assert not index.exists()
    else:
        assert bench.main(args) == 0
        result = bench.audit(plan_file.read_bytes(), plan_sha, index.read_bytes(),
                             capsys.readouterr().out.strip(), tmp_path)
        row = result['runs']['evaluation']
        assert row['status'] == case
        assert row['original_sha256'] == row['acquisition_export_sha256'] == acquisition
        assert row['capture_sha256'] == identities['evaluation']
        if case == 'stopped':
            assert row['events'] == capture['events']


def test_versioned_slope_refuses_caller_channel_gradients(campaign, tmp_path):
    plan, _, _ = campaign
    budget = plan['runs']['evaluation']['prediction']['slope_budget']
    budget['observation_gradient'] = [0] * len(budget['sources'])
    with pytest.raises(ValueError, match='derived slope sensitivity'):
        bound_index(campaign, tmp_path)


def test_versioned_slope_uses_unequal_forces_and_weighted_zeroed_tips(campaign, tmp_path):
    plan, captures, put = campaign
    plan['fixture']['tips'] = {'tip': .25, 'tip_b': .75}
    sensor = plan['sensors']['tip_b'] = dict(plan['sensors']['tip'], device_id='tip_b')
    certificate = json.loads((tmp_path / sensor.pop('certificate')).read_bytes())
    sensor['certificate'] = put(encoded(dict(certificate, device_id='tip_b')))
    prediction = plan['runs']['evaluation']['prediction']
    budget = prediction['displacement_budget']
    budget['sources'].append(dict(budget['sources'][1], id='tip_b'))
    for row in budget['covariance']:
        row.append(0)
    budget['covariance'].append([0, 0, 0, 0, 4e-6])
    budget['prediction_gradient'].append(0)
    budget['observation_gradient'][1] = .25
    budget['observation_gradient'].append(.75)
    prediction['slope_budget'] = sample_budget(budget)
    for capture in captures.values():
        for frame, raw in zip(capture['frames'], [
            (0, .1, .3, .015, .0002), (4.5, .155, .349, .017, .00025),
            (10.5, .22, .41, .02, .00025), (4.5, .155, .349, .017, .00025),
            (0, .1, .3, .015, .0002),
        ]):
            frame['raw'].update(zip(('force', 'tip', 'tip_b', 'reference', 'rotation'), raw))
        capture['original'] = export(capture, plan, put)
    row = bound_index(campaign, tmp_path)['runs']['evaluation']
    # Corrected values at 0, 9 and 21 N are 0, .096 and .214 mm.
    assert [sample['observed_mm'] for sample in row['trace']] == pytest.approx([0, .096, .214, .096, 0])
    expected_slope = (-10 * 0 - .096 + 11 * .214) / 222
    displacement_sum = (100 + 1 + 121) / 222**2
    force_sum = sum(((y - (.096 + .214) / 3 - 2 * x * expected_slope) / 222)**2
                    for x, y in [(-10, 0), (-1, .096), (11, .214)])
    assert row['slope']['observed_mm_per_N'] == pytest.approx(expected_slope)
    assert row['slope']['standard_mm_per_N'] == pytest.approx(sqrt(
        .09 * force_sum + displacement_sum * (.25**2 * 1e-6 + .75**2 * 4e-6 + 2e-8),
    ))


def test_preflight_refuses_load_after_unload(campaign, tmp_path):
    # Pins the setup rule that keeps fitted steps contiguous after the zero.
    campaign[0]['steps'] = [dict(phase=phase, force_range_N=window) for phase, window in (
        ('zero', [-1, 1]), ('load', [9, 11]), ('unload', [4, 6]), ('load', [19, 21]), ('final_zero', [-1, 1]))]
    with pytest.raises(ValueError, match='require zero'):
        report(campaign, tmp_path)


def test_slope_gradients_map_plan_steps_to_fitted_frames():
    # Review finding: sample step indices were used directly as positions in
    # the filtered fitted-frame list.
    fixture = dict(tips={'tip': 1}, lever_mm=10)

    def trace(spec):
        return [dict(phase=phase, force_N=force, observed_mm=depth) for phase, force, depth in spec]

    def budget(steps):
        sources = [dict(id=f'{ch}/{step}', unit='u', basis='synthetic', channel=ch, step=step)
                   for step in steps for ch in ('force', 'tip')]
        n = len(sources)
        return dict(sources=sources, prediction_gradient=[None] * n, observation_gradient=[None] * n,
                    covariance=[[float(i == j) for j in range(n)] for i in range(n)])

    contiguous = trace([('zero', 0, 0), ('load', 10, .1), ('load', 20, .2), ('unload', 10, .1), ('final_zero', 0, 0)])
    interleaved = trace([('zero', 0, 0), ('load', 10, .1), ('unload', 5, .05), ('load', 20, .2), ('final_zero', 0, 0)])
    expected = bench._slope_gradients(budget((0, 1, 2)), contiguous, .01, fixture)[1]
    actual = bench._slope_gradients(budget((0, 1, 3)), interleaved, .01, fixture)[1]
    assert actual == pytest.approx(expected)


_CRASH_BEFORE_REPORT = """
import os
import sys
from tools.wide_beam_fea import bench_campaign as bench

real_link = bench.link

def link(source, destination):
    if destination.name == 'report.json':
        os._exit(73)
    real_link(source, destination)

bench.link = link
sys.exit(bench.main(sys.argv[1:]))
"""


def test_failed_resume_keeps_the_recovery_link(campaign, tmp_path, monkeypatch, capsys):
    # Review finding: a resumed run that failed to link report.json deleted
    # the inherited recovery link, making the orphaned SVG unrecoverable.
    output, plot = tmp_path / 'report.json', tmp_path / 'response.svg'
    args = audit_args(campaign, tmp_path)
    destinations = ['--output', str(output), '--plot', str(plot)]
    child = subprocess.run([sys.executable, '-B', '-c', _CRASH_BEFORE_REPORT, *args, *destinations],
                           capture_output=True, check=False, timeout=30)
    assert child.returncode == 73, child.stderr
    leftovers = {path.name for path in tmp_path.iterdir() if path.name.startswith('.bench-')}
    assert leftovers
    real_link = bench.link

    def fail_report(source, destination):
        if destination.name == 'report.json':
            raise OSError('synthetic resume failure')
        real_link(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(bench, 'link', fail_report)
        assert bench.main(args + destinations) == 2
    assert 'synthetic resume failure' in capsys.readouterr().err
    assert leftovers <= {path.name for path in tmp_path.iterdir()}
    assert plot.exists() and not output.exists()
    assert bench.main(args + destinations) == 0
    assert json.loads(output.read_bytes())['plot_sha256'] == digest(plot.read_bytes())


@pytest.mark.parametrize('reused', ['candidate', 'evidence'])
def test_prediction_package_must_differ_from_candidate_and_evidence(campaign, tmp_path, capsys, reused):
    plan, _, put = campaign
    prediction = plan['runs']['evaluation']['prediction']
    record = json.loads((tmp_path / prediction['record']).read_bytes())
    document = prediction['candidate'] if reused == 'candidate' else plan['evidence']['method']
    prediction['record'] = put(encoded(dict(record, document=document)))
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    assert bench.main(['preflight', str(plan_file), str(tmp_path)]) == 2
    assert 'archived prediction package' in capsys.readouterr().err


def test_current_plan_with_legacy_index_withholds(current, tmp_path):
    plan_file, plan_sha, identities = preparation(current, tmp_path)
    index = encoded(dict(schema=bench.LEGACY_MANIFEST, plan_sha256=plan_sha,
                         sealed_at='2026-12-12T00:02:00Z', captures=identities))
    result = bench.audit(plan_file.read_bytes(), plan_sha, index, digest(index), tmp_path)
    assert result['runs']['evaluation']['status'] == 'compared'
    assert_withheld_only_for(result, 'Legacy index lacks independently recorded acquisition export digests.')


def test_json_depth_scan_ignores_brackets_and_escapes_inside_strings():
    value = {'a': '\\"' + '[{' * 100 + '\\', 'b': [[1]], 'c': '"]}' * 100}
    assert bench._json(json.dumps(value).encode()) == value
    nested = '{"s": "\\\\", "x": ' + '[' * 65 + ']' * 65 + '}'
    with pytest.raises(ValueError, match='nesting exceeds'):
        bench._json(nested.encode())


def test_cli_maps_unexpected_input_errors_to_refusal(campaign, tmp_path, monkeypatch, capsys):
    args = audit_args(campaign, tmp_path)

    def broken(*_args, **_kwargs):
        raise KeyError('synthetic missing field')

    monkeypatch.setattr(bench, 'audit', broken)
    assert bench.main(args) == 2
    assert 'refused: KeyError' in capsys.readouterr().err


def test_preflight_warns_only_for_legacy_schemas(campaign, tmp_path, capsys):
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(campaign[0]))
    assert bench.main(['preflight', str(plan_file), str(tmp_path)]) == 0
    assert 'legacy pretest schema' in capsys.readouterr().err
    current_plan(campaign)
    plan_file.write_bytes(encoded(campaign[0]))
    assert bench.main(['preflight', str(plan_file), str(tmp_path)]) == 0
    assert 'warning' not in capsys.readouterr().err


def test_published_files_are_flushed_before_linking(current, tmp_path, monkeypatch):
    synced = []
    real_fsync = bench.fsync

    def record(descriptor):
        synced.append(descriptor)
        real_fsync(descriptor)

    monkeypatch.setattr(bench, 'fsync', record)
    args = audit_args(current, tmp_path) + ['--output', str(tmp_path / 'report.json'),
                                           '--plot', str(tmp_path / 'response.svg')]
    assert bench.main(args) == 0
    assert len(synced) >= 2


def large_dyadic_rank_one(current):
    """Rank-1 v·vᵀ over the six v4 displacement samples, with g·v = −2^-16.

    The force/load sample stays independent at a small variance. Every
    diagonal exceeds its floor by more than float resolution, so removing the
    floor from the diagonal leaves the covariance bit-for-bit unchanged.
    """
    budget = current[0]['runs']['evaluation']['prediction']['displacement_budget']
    a, b = 2.0**10, 2.0**10 + 2.0**-16
    v = {1: b, 2: a, 3: a, 4: a, 5: a, 6: a}
    cov = budget['covariance']
    cov[0][0] = 1e-10
    for i, x in v.items():
        for j, y in v.items():
            cov[i][j] = x * y
            assert Fraction(cov[i][j]) == Fraction(x) * Fraction(y)
    # Derived displacement sensitivities g_pred − g_obs for the v4 samples.
    g = [.01, -1, 1, 10, 1, -1, -10]
    exact = sum(Fraction(g[i]) * Fraction(cov[i][j]) * Fraction(g[j]) for i in range(7) for j in range(7))
    floor = (2 * 1e-5)**2 / 12
    assert all(cov[i][i] - floor == cov[i][i] for i in v)
    assert exact < sum(Fraction(x)**2 for x in g) * Fraction(floor) / 2
    return budget


def test_v4_large_dyadic_rank_one_is_refused_at_preflight(current, tmp_path):
    # Review finding (medium): the floor subtraction was a float no-op, so the
    # preflight PSD check could not see this cancellation.
    large_dyadic_rank_one(current)
    with pytest.raises(ValueError, match='beyond float resolution'):
        report(current, tmp_path)


def test_v4_large_dyadic_rank_one_is_refused_at_comparison(current, tmp_path, monkeypatch):
    # Defence in depth: even if preflight admitted the budget, the comparison
    # enforces variance >= Σ g²·floor with the derived gradients.
    large_dyadic_rank_one(current)
    monkeypatch.setattr(bench.bench_comparison, 'require_independent_floors', lambda *_a, **_k: None)
    result = report(current, tmp_path)
    row = result['runs']['evaluation']
    assert row['status'] == 'invalid'
    assert 'below the independent resolution floor' in row['reason']
    assert_withheld_only_for(result, 'evaluation (held-out) is invalid.')


def test_recovery_anchor_is_distinguishable_from_temporary_files(campaign, tmp_path):
    # Review finding: orphaned staged files and the recovery anchor shared the
    # '.bench-' prefix, so operators could not tell which one to keep.
    output, plot = tmp_path / 'report.json', tmp_path / 'response.svg'
    args = audit_args(campaign, tmp_path)
    destinations = ['--output', str(output), '--plot', str(plot)]
    child = subprocess.run([sys.executable, '-B', '-c', _CRASH_BEFORE_REPORT, *args, *destinations],
                           capture_output=True, check=False, timeout=30)
    assert child.returncode == 73, child.stderr
    leftovers = [path for path in tmp_path.iterdir() if path.name.startswith('.bench-')]
    anchors = [path for path in leftovers if path.name.startswith('.bench-recovery-')]
    assert len(anchors) == 1 and re.fullmatch(r'\.bench-recovery-[0-9a-f]{64}', anchors[0].name)
    temporaries = [path for path in leftovers if path not in anchors]
    assert temporaries and all(path.name.startswith('.bench-tmp-') for path in temporaries)
    for path in temporaries:  # documented as safe to delete when no audit runs
        path.unlink()
    assert bench.main(args + destinations) == 0
    assert json.loads(output.read_bytes())['plot_sha256'] == digest(plot.read_bytes())
    assert not any(path.name.startswith('.bench-') for path in tmp_path.iterdir())


def test_artifact_store_syncs_the_object_directory(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr(bench, '_sync_directory', synced.append)
    identity = bench._Artifacts(tmp_path).store(b'test-only artifact')
    assert (tmp_path / identity).read_bytes() == b'test-only artifact'
    assert tmp_path in synced


def test_run_bindings_split_on_the_last_equals_sign():
    identity = '0' * 64
    assert bench._run_bindings([f'run=a={identity}']) == {'run=a': identity}


def import_events(campaign, tmp_path, capsys, events):
    plan, captures, _ = campaign
    plan_file = tmp_path / 'plan.json'
    plan_file.write_bytes(encoded(plan))
    events_file = tmp_path / 'events.json'
    events_file.write_bytes(encoded(events))
    identity = captures['evaluation']['original']
    before = set(tmp_path.iterdir())
    code = bench.main([
        'import-capture', str(plan_file), digest(plan_file.read_bytes()), str(tmp_path), 'evaluation',
        str(tmp_path / identity), identity, '--operator-id', 'operator', '--span-mm', '100',
        '--events', str(events_file),
    ])
    return code, capsys.readouterr(), set(tmp_path.iterdir()) - before


_EVENT_AT = '2026-12-12T00:01:15Z'


@pytest.mark.parametrize('events, message', [
    ([dict(code='slip', at=_EVENT_AT, detail='bad\x00detail')], 'forbidden'),
    ([dict(code='sl\tip', at=_EVENT_AT, detail='detail')], 'forbidden'),
    ([dict(code='slip', at=_EVENT_AT)], 'expected fields'),
    (['slip'], 'expected fields'),
    ([dict(code='slip', at='2026-12-12 00:01:15', detail='d')], 'UTC timestamp'),
    ([dict(code='slip', at='2026-12-11T00:00:00Z', detail='before freeze')], 'ordered'),
    ([dict(code='slip', at=_EVENT_AT, detail='first'),
      dict(code='slip', at='2026-12-12T00:01:14Z', detail='earlier')], 'ordered'),
])
def test_import_validates_stop_events(campaign, tmp_path, capsys, events, message):
    # Review finding: import accepted malformed or control-character events and
    # sealed them into a capture that only failed at audit.
    code, streams, created = import_events(campaign, tmp_path, capsys, events)
    assert code == 2
    assert message in streams.err
    assert created == set()


def test_import_accepts_multiline_event_detail(campaign, tmp_path, capsys):
    events = [dict(code='slip', at=_EVENT_AT, detail='first line\nsecond line\twith tab')]
    code, streams, created = import_events(campaign, tmp_path, capsys, events)
    assert code == 0, streams.err
    stored = json.loads((tmp_path / streams.out.strip()).read_bytes())
    assert stored['result'] == 'stopped' and stored['events'] == events
    assert {path.name for path in created} == {streams.out.strip()}


def test_legacy_multiline_free_text_still_audits(legacy_campaign, tmp_path):
    # Review finding: tightening label() to refuse tab and newline in every
    # text field broke replay of legacy plans and captures with multi-line
    # free text. Identifiers remain strict; free text admits \t, \n and \r.
    plan, captures, _ = legacy_campaign
    plan['intended_use'] = 'software test\r\nsecond line'
    plan['coverage_statement'] = 'k = 2\tjustified in the worksheet\nsecond line'
    for budget in plan['runs']['evaluation']['prediction'].values():
        if isinstance(budget, dict) and 'sources' in budget:
            for source in budget['sources']:
                source['basis'] = 'synthetic\narithmetic input'
    capture = captures['evaluation']
    capture.update(result='stopped', events=[dict(code='slip', at=capture['frames'][-1]['at'],
                                                  detail='operator note\nsecond line')])
    result = report(legacy_campaign, tmp_path)
    assert result['intended_use'] == plan['intended_use']
    assert result['coverage_statement'] == plan['coverage_statement']
    assert result['runs']['evaluation']['status'] == 'stopped'
    assert result['runs']['evaluation']['events'] == capture['events']


@pytest.mark.parametrize('text', ['line\nline', 'tab\there', 'cr\r\nlf'])
def test_free_text_admits_xml_whitespace(text):
    assert bench.free_text(text, 'detail') == text


@pytest.mark.parametrize('text', ['a\x00b', 'a\x0bb', 'a\x1fb', 'a' + chr(0xFFFE) + 'b', 'a\ud800b', ' lead'])
def test_free_text_refuses_other_controls(text):
    with pytest.raises(ValueError):
        bench.free_text(text, 'detail')


def test_campaign_paths_are_ignored_by_version_control():
    # Review finding: the documented data directory and pytest basetemp sit
    # inside the worktree without ignore rules.
    ignore = Path(bench.__file__).resolve().parents[2] / '.gitignore'
    rules = ignore.read_text(encoding='utf-8').splitlines()
    assert 'tools/wide_beam_fea/bench-local/' in rules
    assert 'tools/wide_beam_fea/.bench-test/' in rules
