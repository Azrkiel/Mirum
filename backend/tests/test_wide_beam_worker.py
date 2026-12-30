"""H2 wide-beam worker adapter regressions.

Three tiers, each labelled by what it can establish:

* request tests run anywhere and start no process;
* fixture tests (``linux_only``) drive the real adapter, ProcessRunner, sealing and outcome parsing against a
  stub worker. Their verdicts are synthetic and say nothing about the beam;
* native tests (``native``) need the pinned wide-beam FEA image (``replay.runtime()`` must succeed). They generate,
  inspect, solve with both numerical paths and audit raw artifacts for real.
"""
import asyncio
import dataclasses
import json
from math import inf, nextafter
import os
from pathlib import Path
import shutil
import sys
import time

import pytest

from engineering.program.adapters import wide_beam as wb


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs' / 'cad-evaluations' / 'wide-beam-cli-evidence'
PILOT = ROOT / 'docs' / 'cad-evaluations' / 'wide-beam-evidence'


def _pinned_reason():
    if sys.platform != 'linux':
        return 'pinned linux/amd64 wide-beam image required'
    try:
        from tools.wide_beam_fea import replay
        replay.runtime()
    except Exception as exc:  # any import or fingerprint failure means "not the pinned image"
        return f'pinned wide-beam runtime unavailable: {type(exc).__name__}: {exc}'
    return None


_PINNED = _pinned_reason()
native = pytest.mark.skipif(_PINNED is not None, reason=_PINNED or '')
linux_only = pytest.mark.skipif(not (os.name == 'posix' and Path('/proc').is_dir()),
                                reason='ProcessRunner process groups and /proc required')


def _grade(workspace, **kwargs):
    kwargs.setdefault('reviewed_case', wb.load_reviewed_case())
    return asyncio.run(wb.grade_wide_beam(workspace=workspace, **kwargs))


def _alive(pid):
    try:
        state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return False
    return state not in ('Z', 'X')


def _wait_dead(pid, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return not _alive(pid)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / 'attempts'
    path.mkdir()
    return path


# --------------------------------------------------------------------------- stub worker (fixture tier)

STUB = r'''
import hashlib, json, subprocess, sys, time
from pathlib import Path

SCENARIO = json.loads(Path(__file__).with_name('scenario.json').read_text())
CASE = json.loads(Path(SCENARIO['case_path']).read_text())


def digest(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def sha(data):
    return hashlib.sha256(data).hexdigest()


stage = sys.argv[1]
with open(SCENARIO['log'], 'a') as log:
    log.write(stage + '\n')

if stage == 'settings':
    probe = json.load(sys.stdin)['probe']
    depth = 7.0
    inertia = probe['width_mm'] * depth ** 3 / 12
    grader_case = {'contract': CASE['contract'], 'case_id': CASE['case_id'],
                   'receipt_schema': CASE['receipt_schema'], 'case_sha256': digest(CASE)}
    euler = 50.0 * probe['length_mm'] ** 3 / (3 * 70000.0 * inertia)
    common = {'units': {'length': 'mm', 'force': 'N', 'stress': 'MPa'},
              'load_distribution': 'uniform traction on full +X face',
              'support': 'zero XYZ displacement on full -X face',
              'readout': 'area-weighted mean +Z displacement over the tip', 'geometry_tolerance_mm': 1e-6,
              'runtime': {'platform': 'stub'}, 'runtime_error': None}
    seen = {'force_n': [0.0, 0.0, 50.0], 'couple_n_mm': [0.0, 0.0, 0.0], 'clamp_max_displacement_mm': 0.0,
              'clamp_full_face': True, 'load_full_face': True, 'load_distribution_error_n': 0.0, 'readout_error_mm': 0.0}
    common['applied'] = {'primary': seen, 'reference': seen,
                         'tensile_patch': {'force_n': [50.0, 0.0, 0.0], 'modulus_mpa': 70000.0, 'poisson_ratio': 0.0}}
    if SCENARIO.get('settings') == 'pre_path_report':
        # The report shape before per-path consumed values existed: flat copies only.
        print(json.dumps({'effective': {
            'grader_case': grader_case, 'settings_sha256': 'stub', **common,
            'modulus_mpa': 70000.0, 'poisson_ratio': 0.3, 'force_n': 50.0, 'load_resultant_n': [0, 0, 50.0],
            'limit_mm': 0.5, 'settings_limit_mm': 0.5,
            'probe': {'comparator': {'below': 'pass', 'lower_contact': 'inconclusive',
                                     'upper_contact': 'inconclusive', 'above': 'fail'},
                      'allowance_mm': probe['allowance_floor_mm'], 'limit_mm': probe['limit_mm'],
                      'depth_mm': depth, 'euler_bernoulli_mm': euler}}}))
        sys.exit(0)
    paths = {'primary': {'load_resultant_n': [0.0, 0.0, 50.0], 'modulus_mpa': 70000.0, 'poisson_ratio': 0.3},
             'reference': {'load_resultant_n': [0.0, 0.0, 50.0], 'modulus_mpa': 70000.0, 'poisson_ratio': 0.3},
             'equilibrium': {'load_resultant_n': [0.0, 0.0, 50.0]},
             'calibration': {'force_n': 50.0, 'modulus_mpa': 70000.0},
             'decision': {'limit_mm': 0.5, 'verdict_bound': True}}
    for dotted, value in SCENARIO.get('paths', {}).items():
        name, key = dotted.split('.')
        paths[name][key] = value
    effective = {
        'grader_case': grader_case, 'settings_sha256': 'stub', **common, 'paths': paths,
        'receipt_settings': {'modulus_mpa': 70000.0, 'poisson_ratio': 0.3, 'load_resultant_n': [0, 0, 50.0],
                             'limit_mm': 0.5},
        'modulus_mpa': 70000.0, 'poisson_ratio': 0.3, 'force_n': 50.0, 'load_resultant_n': [0.0, 0.0, 50.0],
        'limit_mm': 0.5, 'settings_limit_mm': 0.5,
        'probe': {'comparator': {'below_lower': 'pass', 'lower_contact': 'inconclusive',
                                 'above_lower': 'inconclusive', 'below_upper': 'inconclusive',
                                 'upper_contact': 'inconclusive', 'above_upper': 'fail'},
                  'allowance_mm': probe['allowance_floor_mm'], 'limit_mm': probe['limit_mm'], 'depth_mm': depth,
                  'euler_bernoulli_mm': euler}}
    effective.update(SCENARIO.get('effective', {}))
    print(json.dumps({'effective': effective}))
elif stage == 'generate':
    request = json.load(sys.stdin)
    data = ('STUB STEP %r' % request['thickness_mm']).encode()
    (Path(request['directory']) / 'fixture.step').write_bytes(data)
    print(json.dumps({'path': 'fixture.step', 'step_sha256': sha(data), 'bytes': len(data)}))
elif stage == 'inspect':
    request = json.load(sys.stdin)
    data = Path(request['step']).read_bytes()
    depth = SCENARIO['measured_mm'] if 'measured_mm' in SCENARIO else float(data.decode().split()[-1])
    print(json.dumps({'step_sha256': sha(data), 'bytes': len(data),
                      'independent': {'method': 'stub', 'solid_count': 1, 'closed_solid_count': 1,
                                      'bounds_mm': [0.0, 0.0, 0.0, 100.0, 20.0, depth],
                                      'volume_mm3': 2000.0 * depth},
                      'admission': {'geometry': {'dimensions_mm': [100.0, 20.0, depth]}}}))
elif stage == 'score':
    step, out = Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir()
    mode = SCENARIO['score']
    if mode == 'hang':
        # Mimic the CLI: the solver runs in its own session, outside the runner's process group.
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], start_new_session=True)
        (out.parent / 'grandchild.pid').write_text(str(child.pid))
        time.sleep(600)
    if mode == 'unknown_status':
        print(json.dumps({'status': 'certified'}))
        sys.exit(0)
    data = step.read_bytes()
    step_sha = SCENARIO.get('receipt_step_sha256') or sha(data)
    measurement = {'status': 'pass', 'displacement_mm': 0.371, 'limit_mm': 0.5, 'signed_margin_mm': 0.129,
                   'numerical_uncertainty_mm': 0.0019, 'displacement_interval_mm': [0.3691, 0.3729]}
    record = {'schema': CASE['receipt_schema'], 'status': 'pass', 'measurement': measurement,
              'binding': {'contract': CASE['contract'], 'case_id': CASE['case_id'], 'case_sha256': digest(CASE),
                          'step_sha256': step_sha},
              'geometry': {'dimensions_mm': [100.0, 20.0, float(data.decode().split()[-1])]}}
    record['receipt_sha256'] = digest(record)
    (out / 'receipt.json').write_text(json.dumps(record))
    print(json.dumps({'status': 'pass', 'measurement': measurement, 'receipt_sha256': record['receipt_sha256'],
                      'step_sha256': step_sha}))
elif stage == 'verify':
    receipt = Path(sys.argv[3])
    if SCENARIO.get('verify') == 'tampered':
        sys.stderr.write('artifact_digest: primary-0.npz\n')
        sys.exit(2)
    record = json.loads(receipt.read_text())
    print(json.dumps({'receipt_sha256': record['receipt_sha256'], 'step_sha256': record['binding']['step_sha256'],
                      **record['measurement']}))
'''


@pytest.fixture
def stub(tmp_path, monkeypatch):
    directory = tmp_path / 'stub'
    directory.mkdir()
    script = directory / 'stub_worker.py'
    script.write_text(STUB, encoding='utf-8')
    log = directory / 'stages.log'

    def configure(**scenario):
        scenario = {'case_path': str(wb.CASE_PATH), 'log': str(log), 'score': 'pass', **scenario}
        (directory / 'scenario.json').write_text(json.dumps(scenario), encoding='utf-8')
        return lambda: log.read_text(encoding='utf-8').split() if log.exists() else []

    monkeypatch.setattr(wb, '_stage_argv',
                        lambda python, stage, args: [sys.executable, str(script), stage, *map(str, args)])
    return configure


# --------------------------------------------------------------------------- first regression: wrong design


@linux_only
def test_wrong_design_is_refused_before_any_grade(stub, workspace):
    """Section 5.1: a reviewed 7.25 mm selection whose bytes measure 8 mm never reaches the solver."""
    stages = stub(measured_mm=8.0)
    outcome = _grade(workspace, selected_thickness=7.25)
    assert outcome.outcome == 'delivery_mismatch'
    assert outcome.publishable is False
    check = outcome.dimension_check
    assert check['selected_mm'] == 7.25 and check['measured_mm'] == 8.0
    assert check['difference_mm'] == 0.75 and check['tolerance_mm'] == 1e-6 and check['agrees'] is False
    assert stages() == ['settings', 'generate', 'inspect']
    assert [stage['stage'] for stage in outcome.stages] == ['settings', 'generate', 'inspect']
    assert outcome.receipt_sha256 is None and outcome.measurement is None


# --------------------------------------------------------------------------- request tier (no process)


def test_reviewed_case_digest_matches_committed_receipts():
    committed = json.loads((EVIDENCE / 'borderline.json').read_text(encoding='utf-8'))
    current = wb.load_reviewed_case()
    assert current['receipt_schema'] == 'mirum-cad-wide-beam-score/2'
    assert committed['schema'] == 'mirum-cad-wide-beam-score/1'
    assert wb.case_sha256(dict(current, receipt_schema=committed['schema'])) == committed['binding']['case_sha256']
    assert wb.case_sha256(current) == 'cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806'


@pytest.mark.parametrize(('selected', 'measured', 'agrees'), [
    (1e-6, 0.0, True),                    # exact contact with the tolerance is inside (inclusive)
    (8.0, 8.0 + 2.0 ** -20, True),        # 9.54e-7 mm, representable
    (8.0, 8.0 + 2.0 ** -19, False),       # 1.91e-6 mm
    (7.25, 8.0, False),
    (8.0, float('nan'), False),
])
def test_dimension_agreement_is_inclusive_and_unrounded(selected, measured, agrees):
    check = wb.dimension_agreement(selected, measured)
    assert check['agrees'] is agrees
    assert check['rule'] == wb.DIMENSION_AGREEMENT and check['tolerance_mm'] == wb.AGREEMENT_TOLERANCE_MM == 1e-6


def test_dimension_agreement_at_adjacent_representable_values():
    # Use zero as one operand so subtraction yields the registered tolerance exactly.
    tolerance = wb.AGREEMENT_TOLERANCE_MM
    for measured, agrees in ((nextafter(tolerance, 0), True), (tolerance, True),
                              (nextafter(tolerance, inf), False)):
        check = wb.dimension_agreement(0, measured)
        assert check['difference_mm'] == measured
        assert check['agrees'] is agrees


@pytest.mark.parametrize('unit, value', [('mm', 7.25), ('cm', 0.725), ('m', 0.00725), ('um', 7250)])
def test_equivalent_selection_matches_measured_dimensions(unit, value):
    selection = wb.normalize_selection(value, unit, wb.load_reviewed_case())
    check = wb.dimension_agreement(selection['thickness_mm'], 7.25)
    assert (selection['value'], selection['unit']) == (value, unit)
    assert check['agrees'] and check['difference_mm'] == 0.0


@pytest.mark.parametrize('endpoint, outside', [(6.0, 0.0), (8.0, inf)])
def test_selection_domain_includes_endpoints_and_refuses_adjacent_outside(endpoint, outside):
    case = wb.load_reviewed_case()
    assert wb.normalize_selection(endpoint, 'mm', case)['thickness_mm'] == endpoint
    with pytest.raises(wb.WideBeamRequestError, match='selection_out_of_domain'):
        wb.normalize_selection(nextafter(endpoint, outside), 'mm', case)


def test_equivalent_unit_normalizes_to_the_same_selection():
    case = wb.load_reviewed_case()
    selection = wb.normalize_selection(0.725, 'cm', case)
    assert selection == {'value': 0.725, 'unit': 'cm', 'thickness_mm': 7.25, 'domain_mm': [6, 8]}
    assert wb.normalize_selection(8, 'mm', case)['thickness_mm'] == 8.0


@pytest.mark.parametrize(('kwargs', 'message'), [
    ({'selected_thickness': 5.999}, 'selection_out_of_domain'),
    ({'selected_thickness': 8.000001}, 'selection_out_of_domain'),
    ({'selected_thickness': 7.25, 'unit': 'furlong'}, 'selection_unit'),
    ({'selected_thickness': 7.25, 'unit': 'N'}, 'selection_unit'),
    ({'selected_thickness': True}, 'selection_unit'),
    ({'selected_thickness': float('nan')}, 'selection_unit'),
    ({'selected_thickness': 7.25, 'attempt_id': '../escape'}, 'attempt_id'),
    ({'selected_thickness': 7.25, 'step': 'not bytes'}, 'step'),
    ({'selected_thickness': 7.25, 'reviewed_case': {'contract': 'x'}}, 'reviewed_case_incomplete'),
])
def test_unusable_requests_start_nothing(workspace, kwargs, message):
    with pytest.raises(wb.WideBeamRequestError, match=message):
        _grade(workspace, **kwargs)
    assert list(workspace.iterdir()) == []


def test_missing_workspace_is_a_request_error(tmp_path):
    with pytest.raises(wb.WideBeamRequestError, match='workspace'):
        _grade(tmp_path / 'absent', selected_thickness=8)


def test_profile_is_fixed_and_bounded():
    profile = wb.PROFILE
    assert profile.name == 'wide-beam-study-local-v1'
    case = wb.load_reviewed_case()
    assert profile.max_step_bytes == case['max_step_bytes']
    # The CLI enforces the registered 900 s wall itself; the outer kill must leave it room to write a receipt.
    assert profile.score_seconds > case['runtime']['wall_limit_seconds']
    assert profile.memory_mb * 1024 * 1024 == case['runtime']['container_memory_limit_bytes']


# --------------------------------------------------------------------------- settings comparison (no process)

SIX_POINT_COMPARATOR = {'below_lower': 'pass', 'lower_contact': 'inconclusive', 'above_lower': 'inconclusive',
                        'below_upper': 'inconclusive', 'upper_contact': 'inconclusive', 'above_upper': 'fail'}


def _fake_modules(**overrides):
    """Stand-ins for tools.wide_beam_fea.{model,primary,reference,replay} carrying only the consumed constants.

    Each module owns its own attribute, as `from .model import FORCE` does in the real paths, so one path can be
    changed without the others."""
    from types import SimpleNamespace

    def verdict(displacement, uncertainty):
        raise AssertionError('not called by _consumed')

    model = SimpleNamespace(FORCE=50.0, LIMIT=0.5, verdict=verdict)
    modules = {'model': model,
               'primary': SimpleNamespace(FORCE=50.0, MODULUS=70_000.0, POISSON=0.30),
               'reference': SimpleNamespace(FORCE=50.0, MODULUS=70_000.0, POISSON=0.30),
               'replay': SimpleNamespace(FORCE=50.0, MODULUS=70_000.0, verdict=verdict)}
    for dotted, value in overrides.items():
        name, attribute = dotted.split('.')
        setattr(modules[name], attribute, value)
    return modules


def _report(case=None, *, modules=None, summary=None, receipt=None, comparator=None):
    """A worker settings report built the way _wide_beam_worker.settings builds it, from (fake) module constants.

    `summary` overrides the derived top-level keys (to model a worker that copies instead of deriving)."""
    from engineering.program.adapters import _wide_beam_worker as worker

    case = case or wb.load_reviewed_case()
    m = modules or _fake_modules()
    paths = worker._consumed(m['model'], m['primary'], m['reference'], m['replay'])
    recorded = {'modulus_mpa': 70_000.0, 'poisson_ratio': 0.30, 'load_resultant_n': [0, 0, 50.0], 'limit_mm': 0.5,
                **(receipt or {})}
    depth = 7.0
    seen = {'force_n': [0.0, 0.0, 50.0], 'couple_n_mm': [0.0, 0.0, 0.0], 'clamp_max_displacement_mm': 0.0,
              'clamp_full_face': True, 'load_full_face': True, 'load_distribution_error_n': 0.0, 'readout_error_mm': 0.0}
    return {
        'applied': {'primary': dict(seen), 'reference': dict(seen),
                    'tensile_patch': {'force_n': [50.0, 0.0, 0.0], 'modulus_mpa': 70000.0, 'poisson_ratio': 0.0}},
        'grader_case': {key: case[key] for key in ('contract', 'case_id', 'receipt_schema')}
        | {'case_sha256': wb.case_sha256(wb.load_reviewed_case())},
        'settings_sha256': 'fixture', 'units': {'length': 'mm', 'force': 'N', 'stress': 'MPa'},
        'paths': paths, 'receipt_settings': recorded,
        **worker.consumed_summary(paths, recorded), **(summary or {}),
        'load_distribution': 'uniform traction on full +X face', 'support': 'zero XYZ displacement on full -X face',
        'readout': 'area-weighted mean +Z displacement over the tip', 'geometry_tolerance_mm': 1e-6,
        'probe': {'comparator': dict(SIX_POINT_COMPARATOR, **(comparator or {})), 'points_mm': {}, 'points_hex': {},
                  'allowance_mm': 0.001, 'limit_mm': 0.5, 'depth_mm': depth,
                  'euler_bernoulli_mm': 50.0 * 100 ** 3 / (3 * 70000 * (20 * depth ** 3 / 12))},
        'runtime': {'platform': 'fixture'}, 'runtime_error': None}


def _check(report, case=None):
    case = case or wb.load_reviewed_case()
    return wb.compare_settings(case, wb.case_sha256(case), report)


def _mismatched(check):
    return [row['field'] for row in check['mismatches']]


def test_consistent_report_passes_and_reports_every_consumer():
    check = _check(_report())
    assert check['passed'] is True and check['mismatches'] == []
    fields = [row['field'] for row in check['fields']]
    for consumer in ('primary.load.resultant_n', 'primary.material.youngs_modulus_mpa', 'primary.material.poisson_ratio',
                     'reference.load.resultant_n', 'reference.material.youngs_modulus_mpa',
                     'reference.material.poisson_ratio', 'equilibrium.load.resultant_n', 'calibration.load.magnitude_n',
                     'calibration.material.youngs_modulus_mpa', 'decision.measurement.limit_mm',
                     'decision.verdict_binding', 'effective.consumed_summary', 'measurement.comparator'):
        assert fields.count(consumer) == 1, consumer


def test_summary_keys_are_derived_from_consumers_not_copied():
    """Historical top-level keys survive, but each is the value every consuming path agrees on, or None."""
    from engineering.program.adapters import _wide_beam_worker as worker

    agreed = _report()
    assert (agreed['modulus_mpa'], agreed['poisson_ratio'], agreed['force_n']) == (70_000.0, 0.30, 50.0)
    assert agreed['load_resultant_n'] == [0.0, 0.0, 50.0] and agreed['limit_mm'] == 0.5
    assert agreed['settings_limit_mm'] == 0.5
    for dotted, key in (('reference.MODULUS', 'modulus_mpa'), ('replay.MODULUS', 'modulus_mpa'),
                        ('primary.POISSON', 'poisson_ratio'), ('model.FORCE', 'force_n'),
                        ('replay.FORCE', 'force_n'), ('primary.FORCE', 'load_resultant_n')):
        split = _report(modules=_fake_modules(**{dotted: 1.0}))
        assert split[key] is None, dotted
    # A comparator that is not model.verdict yields no single decision limit.
    unbound = _fake_modules()
    unbound['replay'].verdict = lambda displacement, uncertainty: None
    assert _report(modules=unbound)['limit_mm'] is None
    # The receipt's descriptive limit is reported as such and never becomes the decision limit.
    m = _fake_modules()
    paths = worker._consumed(m['model'], m['primary'], m['reference'], m['replay'])
    summary = worker.consumed_summary(paths, {'limit_mm': 0.45})
    assert summary['settings_limit_mm'] == 0.45 and summary['limit_mm'] == 0.5


@pytest.mark.parametrize(('dotted', 'value', 'field', 'reviewed', 'unit'), [
    ('reference.MODULUS', 70.0, 'reference.material.youngs_modulus_mpa', 70000, 'MPa'),   # GPa in one path only
    ('primary.POISSON', 0.25, 'primary.material.poisson_ratio', 0.3, '1'),
    ('primary.FORCE', 0.05, 'primary.load.resultant_n', [0.0, 0.0, 50.0], 'N'),           # kN in one path only
    ('model.FORCE', 0.05, 'equilibrium.load.resultant_n', [0.0, 0.0, 50.0], 'N'),
    ('replay.MODULUS', 70.0, 'calibration.material.youngs_modulus_mpa', 70000, 'MPa'),
    ('model.LIMIT', 0.45, 'decision.measurement.limit_mm', 0.5, 'mm'),
])
def test_one_consumer_changed_is_one_named_mismatch(dotted, value, field, reviewed, unit):
    report = _report(modules=_fake_modules(**{dotted: value}))
    check = _check(report)
    assert check['passed'] is False
    assert check['mismatches'] == [{'field': field, 'reviewed': reviewed, 'effective': report['paths'][
        field.split('.')[0]][{'N': 'load_resultant_n', 'MPa': 'modulus_mpa', '1': 'poisson_ratio',
                              'mm': 'limit_mm'}[unit]], 'unit': unit, 'agrees': False}]


def test_copied_summary_that_hides_a_split_is_refused():
    """A worker that reports the reviewed modulus at top level while the reference path consumes 70 MPa."""
    report = _report(modules=_fake_modules(**{'reference.MODULUS': 70.0}), summary={'modulus_mpa': 70_000.0})
    check = _check(report)
    assert _mismatched(check) == ['reference.material.youngs_modulus_mpa', 'effective.consumed_summary']
    summary = check['mismatches'][1]
    assert summary['reviewed']['modulus_mpa'] is None and summary['effective']['modulus_mpa'] == 70_000.0


def test_receipt_document_disagreeing_with_consumers_is_refused():
    check = _check(_report(receipt={'modulus_mpa': 69_000.0}))
    assert _mismatched(check) == ['receipt_settings.material.youngs_modulus_mpa']


def test_unbound_comparator_is_refused():
    modules = _fake_modules()
    modules['replay'].verdict = lambda displacement, uncertainty: None
    check = _check(_report(modules=modules))
    assert _mismatched(check) == ['decision.verdict_binding']


@pytest.mark.parametrize('point, status', [('lower_contact', 'pass'), ('above_lower', 'pass'),
                                            ('upper_contact', 'fail'), ('below_upper', 'fail'),
                                            ('below_lower', 'inconclusive'), ('above_upper', 'inconclusive')])
def test_comparator_change_at_any_probed_point_is_refused(point, status):
    check = _check(_report(comparator={point: status}))
    assert _mismatched(check) == ['measurement.comparator']
    assert check['mismatches'][0]['reviewed'] == SIX_POINT_COMPARATOR


@pytest.mark.parametrize(('section', 'key', 'value', 'rows'), [
    ('measurement', 'limit_mm', 0.45, ('decision.measurement.limit_mm', 'receipt_settings.measurement.limit_mm')),
    ('material', 'youngs_modulus_mpa', 70, ('primary.material.youngs_modulus_mpa',
                                            'reference.material.youngs_modulus_mpa',
                                            'calibration.material.youngs_modulus_mpa',
                                            'receipt_settings.material.youngs_modulus_mpa')),
    ('load', 'resultant_n', [0, 0, 0.05], ('primary.load.resultant_n', 'reference.load.resultant_n',
                                           'equilibrium.load.resultant_n', 'receipt_settings.load.resultant_n')),
])
def test_reviewed_case_change_is_reported_at_every_consumer(section, key, value, rows):
    case = wb.load_reviewed_case()
    case[section][key] = value
    check = _check(_report(), case)
    fields = {row['field']: row for row in check['mismatches']}
    assert 'case_sha256' in fields
    for name in rows:
        assert fields[name]['reviewed'] == value, name
    assert 'effective.consumed_summary' not in fields  # the worker's own derivation is still consistent


def test_pre_path_report_shape_is_not_a_settings_report():
    report = _report()
    for key in ('paths', 'receipt_settings'):
        partial = {k: v for k, v in report.items() if k != key}
        with pytest.raises(KeyError):
            _check(partial)


def test_material_model_row_is_labelled_as_adapter_supported():
    row = next(r for r in _check(_report())['fields'] if r['field'] == 'material.model')
    assert row['source'] == 'adapter_supported_model' and row['agrees'] is True


# --------------------------------------------------------------------------- fixture tier (stub worker)


@linux_only
def test_stub_pass_is_publishable_only_after_audit(stub, workspace):
    stages = stub()
    outcome = _grade(workspace, selected_thickness=0.725, unit='cm', attempt_id='attempt-1')
    assert outcome.outcome == 'pass' and outcome.publishable is True
    assert outcome.selection['thickness_mm'] == 7.25 and outcome.dimension_check['agrees'] is True
    assert outcome.audit['ok'] is True and outcome.audit['status'] == 'pass'
    assert stages() == ['settings', 'generate', 'inspect', 'score', 'verify']
    sealed = Path(outcome.sealed_step)
    assert wb.file_sha256(sealed) == outcome.step_sha256
    assert not os.stat(sealed).st_mode & 0o222  # sealed bytes are read-only
    record = json.loads((Path(outcome.attempt_dir) / 'outcome.json').read_text(encoding='utf-8'))
    assert record == json.loads(json.dumps(outcome.as_record()))
    assert record['attempt_id'] == 'attempt-1' and record['schema'] == wb.OUTCOME_SCHEMA


@linux_only
def test_stub_tampered_artifacts_withhold_a_pass(stub, workspace):
    stub(verify='tampered')
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'audit_failed' and outcome.publishable is False
    assert 'artifact_digest: primary-0.npz' in outcome.reason
    assert outcome.measurement is None


@linux_only
def test_stub_postscore_mismatch_exposes_both_depths(stub, workspace):
    stages = stub(measured_mm=7.25)
    outcome = _grade(workspace, selected_thickness=7.25, step=b'STEP 8')
    assert outcome.outcome == 'delivery_mismatch' and outcome.receipt_sha256
    assert outcome.dimension_check['measured_mm'] == 7.25
    assert outcome.measured_thickness_mm == 8
    assert not outcome.publishable and 'verify' not in stages()


@linux_only
def test_stub_receipt_for_other_bytes_is_refused(stub, workspace):
    stages = stub(receipt_step_sha256='f' * 64)
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'evidence_invalid' and outcome.reason == 'receipt_bound_to_other_step'
    assert 'verify' not in stages()


@linux_only
def test_stub_unknown_status_is_not_a_grade(stub, workspace):
    stages = stub(score='unknown_status')
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'evidence_invalid' and outcome.reason.startswith('unknown_score_status')
    assert outcome.publishable is False and 'verify' not in stages()


@linux_only
def test_stub_empty_supplied_step_is_missing(stub, workspace):
    stages = stub()
    outcome = _grade(workspace, selected_thickness=8, step=b'')
    assert outcome.outcome == 'missing' and outcome.reason == 'empty_or_absent_step'
    assert stages() == ['settings'] and outcome.step_sha256 is None


@linux_only
def test_stub_pre_path_settings_report_starts_no_geometry(stub, workspace):
    """A flat report of copied constants (no per-path consumed values) is not evidence of what the solver uses."""
    stages = stub(settings='pre_path_report')
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'evidence_invalid' and outcome.reason.startswith('settings_output_shape: KeyError')
    assert outcome.publishable is False and outcome.settings_check is None
    assert stages() == ['settings'] and outcome.step_sha256 is None
    assert not (Path(outcome.attempt_dir) / 'sealed').exists()


@linux_only
def test_stub_one_path_consuming_another_modulus_refuses_dispatch(stub, workspace):
    stages = stub(paths={'reference.modulus_mpa': 70.0}, effective={'modulus_mpa': None})
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'settings_mismatch' and outcome.publishable is False
    assert outcome.settings_check['mismatches'] == [{
        'field': 'reference.material.youngs_modulus_mpa', 'reviewed': 70000, 'effective': 70.0, 'unit': 'MPa',
        'agrees': False}]
    assert outcome.reason == 'effective_settings_disagree_with_reviewed_case: reference.material.youngs_modulus_mpa'
    assert outcome.effective_settings['modulus_mpa'] is None  # no single modulus is claimed for a split
    assert stages() == ['settings'] and outcome.step_sha256 is None


@linux_only
def test_stub_copied_summary_over_split_paths_refuses_dispatch(stub, workspace):
    stages = stub(paths={'reference.modulus_mpa': 70.0})  # top-level modulus_mpa still claims 70000
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'settings_mismatch'
    assert [row['field'] for row in outcome.settings_check['mismatches']] == [
        'reference.material.youngs_modulus_mpa', 'effective.consumed_summary']
    assert stages() == ['settings']


@linux_only
def test_timeout_terminates_the_whole_process_tree(stub, workspace, monkeypatch):
    stub(score='hang')
    monkeypatch.setattr(wb, 'PROFILE', dataclasses.replace(wb.PROFILE, score_seconds=3))
    outcome = _grade(workspace, selected_thickness=8)
    assert outcome.outcome == 'timeout' and outcome.reason == 'score_deadline'
    assert outcome.publishable is False and outcome.stages[-1]['code'] == 'TIMEOUT'
    pid = int((Path(outcome.attempt_dir) / 'grandchild.pid').read_text())
    assert _wait_dead(pid), f'solver grandchild {pid} survived the deadline'
    assert outcome.stages[-1]['lingering_pids_killed'] is not None
    assert Path(outcome.sealed_step).is_file()  # the attempt's evidence is retained for diagnosis


@linux_only
def test_cancellation_terminates_the_tree_and_records_it(stub, workspace):
    stub(score='hang')

    async def scenario():
        task = asyncio.create_task(wb.grade_wide_beam(selected_thickness=8, reviewed_case=wb.load_reviewed_case(),
                                                      workspace=workspace))
        pid_text = ''
        for _ in range(1000):
            found = list(workspace.glob('wide-beam-*/grandchild.pid'))
            if found and (pid_text := found[0].read_text()):
                break
            await asyncio.sleep(0.02)
        assert pid_text, 'stub solver never started'
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return found[0].parent, int(pid_text)

    attempt, pid = asyncio.run(scenario())
    assert _wait_dead(pid), f'solver grandchild {pid} survived cancellation'
    record = json.loads((attempt / 'outcome.json').read_text(encoding='utf-8'))
    assert record['outcome'] == 'cancelled' and record['publishable'] is False
    assert record['stages'][-1]['stage'] == 'score' and record['stages'][-1]['code'] == 'CANCELLED'


# --------------------------------------------------------------------------- native tier (pinned image)


@native
def test_native_effective_settings_match_reviewed_case():
    probe = asyncio.run(wb.probe_wide_beam_settings(wb.load_reviewed_case()))
    assert probe['outcome'] == 'ok', probe
    assert probe['settings_check']['passed'] is True and probe['settings_check']['mismatches'] == []
    effective = probe['effective_settings']
    # Historical top-level keys, now the value every consuming path agrees on (None if they split).
    assert effective['modulus_mpa'] == 70000 and effective['poisson_ratio'] == 0.3 and effective['limit_mm'] == 0.5
    assert effective['force_n'] == 50 and effective['load_resultant_n'] == [0, 0, 50]
    assert effective['settings_limit_mm'] == 0.5
    paths = effective['paths']
    for name in ('primary', 'reference'):
        assert paths[name] == {'load_resultant_n': [0, 0, 50], 'modulus_mpa': 70000, 'poisson_ratio': 0.3}
    assert paths['equilibrium'] == {'load_resultant_n': [0, 0, 50]}
    assert paths['calibration'] == {'force_n': 50, 'modulus_mpa': 70000}
    assert paths['decision'] == {'limit_mm': 0.5, 'verdict_bound': True}
    # Intentionally new exact shape: each contact and both of its adjacent doubles are probed separately.
    assert effective['probe']['comparator'] == {'below_lower': 'pass', 'lower_contact': 'inconclusive',
                                                'above_lower': 'inconclusive', 'below_upper': 'inconclusive',
                                                'upper_contact': 'inconclusive', 'above_upper': 'fail'}


@native
@pytest.mark.parametrize(('section', 'key', 'value', 'fields', 'effective'), [
    ('measurement', 'limit_mm', 0.45,
     ('decision.measurement.limit_mm', 'receipt_settings.measurement.limit_mm', 'measurement.limit_mm (comparator)'),
     0.5),
    ('load', 'resultant_n', [0, 0, 0.05],                                   # kN written where N is declared
     ('primary.load.resultant_n', 'reference.load.resultant_n', 'equilibrium.load.resultant_n',
      'receipt_settings.load.resultant_n'), [0, 0, 50]),
    ('material', 'youngs_modulus_mpa', 70,                                  # GPa written where MPa is declared
     ('primary.material.youngs_modulus_mpa', 'reference.material.youngs_modulus_mpa',
      'calibration.material.youngs_modulus_mpa', 'receipt_settings.material.youngs_modulus_mpa'), 70000),
])
def test_native_settings_mismatch_refuses_dispatch(workspace, section, key, value, fields, effective):
    """Every consumer of the changed value is named with the reviewed and consumed numbers (formerly one
    aggregate row per value: 'measurement.limit_mm', 'load.resultant_n', 'material.youngs_modulus_mpa')."""
    case = wb.load_reviewed_case()
    case[section][key] = value
    outcome = _grade(workspace, selected_thickness=8, reviewed_case=case)
    assert outcome.outcome == 'settings_mismatch' and outcome.publishable is False
    rows = {row['field']: row for row in outcome.settings_check['mismatches']}
    for field in fields:
        assert rows[field]['reviewed'] == value and rows[field]['effective'] == effective, field
    assert 'case_sha256' in rows and 'effective.consumed_summary' not in rows
    assert [stage['stage'] for stage in outcome.stages] == ['settings']
    assert outcome.step_sha256 is None and not (Path(outcome.attempt_dir) / 'sealed').exists()


@native
def test_native_wrong_design_is_refused(workspace):
    eight = (PILOT / '8mm.step').read_bytes()
    outcome = _grade(workspace, selected_thickness=7.25, step=eight)
    assert outcome.outcome == 'delivery_mismatch' and outcome.publishable is False
    assert abs(outcome.dimension_check['measured_mm'] - 8.0) <= 1e-6
    assert outcome.dimension_check['difference_mm'] > 0.7499
    assert 'score' not in [stage['stage'] for stage in outcome.stages]


@native
@pytest.mark.parametrize(('step', 'status', 'reason'), [
    (b'this is not a STEP file', 'invalid', 'single_valid_solid'),
    (b'', 'missing', 'empty_or_absent_step'),
])
def test_native_unusable_supplied_bytes(workspace, step, status, reason):
    outcome = _grade(workspace, selected_thickness=8, step=step)
    assert (outcome.outcome, outcome.reason, outcome.publishable) == (status, reason, False)


@native
@pytest.mark.parametrize(('control', 'value', 'unit', 'expected'), [
    ('weak', 6, 'mm', 'fail'),
    ('lower-interior', 6.25, 'mm', 'fail'),
    ('borderline', 6.56162, 'mm', 'inconclusive'),
    ('alternate', 0.725, 'cm', 'pass'),
    ('reference', 8, 'mm', 'pass'),
])
def test_native_controls_from_generated_bytes(workspace, tmp_path, control, value, unit, expected):
    """Fresh generation, sealing, independent inspection, two-solver score and raw-artifact audit."""
    committed = json.loads((EVIDENCE / f'{control}.json').read_text(encoding='utf-8'))
    outcome = _grade(workspace, selected_thickness=value, unit=unit, attempt_id=f'control-{control}')
    assert outcome.outcome == expected, (outcome.reason, outcome.stages)
    assert outcome.publishable is (expected == 'pass')
    # Deterministic generation reproduces the committed control bytes exactly.
    assert outcome.step_source == 'generated'
    assert outcome.step_sha256 == committed['binding']['step_sha256']
    assert outcome.dimension_check['agrees'] is True
    assert outcome.settings_check['passed'] is True
    assert outcome.audit['ok'] is True and outcome.audit['status'] == expected
    measurement = outcome.measurement
    assert measurement['status'] == expected
    assert abs(measurement['displacement_mm'] - committed['measurement']['displacement_mm']) <= 1e-6
    low, high = measurement['displacement_interval_mm']
    if expected == 'inconclusive':
        assert low <= 0.5 <= high and measurement['displacement_mm'] < 0.5
    assert all(stage['lingering_pids_killed'] == 0 for stage in outcome.stages)
    assert outcome.runtime_measurements['wall_seconds'] <= 900
    if control != 'reference':
        return
    # The retained evidence re-audits before settlement; one altered raw artifact is caught.
    again = asyncio.run(wb.reaudit_wide_beam(outcome.attempt_dir, step_sha256=outcome.step_sha256,
                                             receipt_sha256=outcome.receipt_sha256))
    assert again['ok'] is True and again['status'] == 'pass'
    copy = tmp_path / 'tampered'
    shutil.copytree(outcome.attempt_dir, copy)
    with (copy / 'score' / 'primary-0.npz').open('ab') as target:
        target.write(b'\0')
    tampered = asyncio.run(wb.reaudit_wide_beam(copy, step_sha256=outcome.step_sha256,
                                                receipt_sha256=outcome.receipt_sha256))
    assert tampered['ok'] is False and tampered['outcome'] == 'audit_failed'
    assert 'primary-0.npz' in tampered['reason']
