"""R15 settings and audit-identity regressions: the settings check reads what each solver path applies in a coarse
solve, not only the settings description, and the raw audit program is pinned apart from the solver identity."""
import asyncio
from copy import deepcopy
import hashlib

import pytest

from engineering.program import wide_beam_attempts as wba
from engineering.program.adapters import wide_beam as wb
from tests.test_wide_beam_attempts import bundle, compiled, hexid, lock, world  # noqa: F401
from tests.test_wide_beam_worker import ROOT, _check, _mismatched, _report, native

APPLIED = {
    'primary': {'force_n': [0.0, 0.0, 50.00000000000001], 'couple_n_mm': [-1.2e-13, 0.0, 0.0],
                'clamp_max_displacement_mm': 0.0, 'clamp_full_face': True, 'load_full_face': True,
                'load_distribution_error_n': 1e-13, 'readout_error_mm': 1e-16},
    'reference': {'force_n': [0.0, 0.0, 49.999999999999986], 'couple_n_mm': [7e-15, 0.0, 0.0],
                  'clamp_max_displacement_mm': 0.0, 'clamp_full_face': True, 'load_full_face': True,
                  'load_distribution_error_n': 1e-13, 'readout_error_mm': 1e-16},
    'tensile_patch': {'force_n': [49.999999999999986, 0.0, 0.0], 'modulus_mpa': 70000.0, 'poisson_ratio': 0.0}}


def _with(path=None, **changes):
    report = dict(_report(), applied=deepcopy(APPLIED))
    if path is not None:
        report['applied'][path].update(changes)
    return report


# ---- O-16, O-10, O-18: compare what the paths apply

def test_applied_boundary_conditions_are_compared_for_each_path():
    check = _check(_with())
    assert check['passed'] is True, check['mismatches']
    fields = [row['field'] for row in check['fields']]
    for path in ('primary', 'reference'):
        for name in ('load.resultant_n', 'load.tip_centroid_couple_n_mm', 'load.distribution', 'support',
                     'measurement.quantity'):
            assert fields.count(f'applied.{path}.{name}') == 1, (path, name)
    for name in ('load.resultant_n', 'material.youngs_modulus_mpa', 'material.poisson_ratio'):
        assert fields.count(f'applied.tensile_patch.{name}') == 1, name
    assert wba.settings_rows_agree(check)


@pytest.mark.parametrize('path, change, field', [
    ('primary', dict(force_n=[0.0, 0.0, 50.001]), 'applied.primary.load.resultant_n'),
    ('reference', dict(force_n=[0.0, 50.0, 0.0]), 'applied.reference.load.resultant_n'),
    ('primary', dict(couple_n_mm=[0.0, 1.0, 0.0]), 'applied.primary.load.tip_centroid_couple_n_mm'),
    ('reference', dict(load_distribution_error_n=1.0), 'applied.reference.load.distribution'),
    ('primary', dict(load_full_face=False), 'applied.primary.load.distribution'),
    ('reference', dict(clamp_full_face=False), 'applied.reference.support'),
    ('primary', dict(clamp_max_displacement_mm=1e-9), 'applied.primary.support'),
    ('reference', dict(readout_error_mm=1e-3), 'applied.reference.measurement.quantity'),
    ('tensile_patch', dict(poisson_ratio=0.3), 'applied.tensile_patch.material.poisson_ratio'),
    ('tensile_patch', dict(force_n=[0.0, 0.0, 50.0]), 'applied.tensile_patch.load.resultant_n')])
def test_a_path_that_applies_something_else_is_refused(path, change, field):
    assert _mismatched(_check(_with(path, **change))) == [field]


def test_a_reviewed_tip_couple_has_its_own_row():
    case = wb.load_reviewed_case()
    case['load']['tip_centroid_couple_n_mm'] = [0, 5, 0]
    found = _mismatched(_check(_with(), case))
    assert {'applied.primary.load.tip_centroid_couple_n_mm',
            'applied.reference.load.tip_centroid_couple_n_mm'} <= set(found)


def test_a_report_without_applied_conditions_is_not_a_settings_report():
    report = _with()
    del report['applied']
    with pytest.raises(KeyError):
        _check(report)


def test_units_are_read_from_the_reviewed_case():
    case = wb.load_reviewed_case()
    case['measurement']['limit_in'] = case['measurement'].pop('limit_mm')
    row, = [r for r in _check(_with(), case)['fields'] if r['field'] == 'units']
    assert row['agrees'] is False and 'in' in str(row['reviewed'])


def test_altered_applied_row_does_not_agree_on_reread():
    check = _check(_with())
    row, = [r for r in check['fields'] if r['field'] == 'applied.primary.load.resultant_n']
    row['effective'] = [0.0, 0.0, 50.001]
    assert not wba.settings_rows_agree(check)


@native
def test_native_probe_reports_applied_conditions():
    result = asyncio.run(wb.probe_wide_beam_settings(wb.load_reviewed_case()))
    assert result['outcome'] == 'ok', result['reason']
    applied = result['effective_settings']['applied']
    assert applied['tensile_patch']['poisson_ratio'] == 0.0 and applied['primary']['clamp_full_face'] is True
    assert wba.settings_rows_agree(result['settings_check'])


# ---- O-21: the raw audit program has its own pinned identity

def test_audit_program_pins_match_the_checked_in_files():
    for name, digest in wb.AUDITOR_SHA256.items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    assert wb.auditor_identity() == wb.AUDITOR_SHA256


def test_changed_audit_program_is_refused_before_it_runs(monkeypatch, tmp_path):
    from engineering.program.wide_beam_product import ProductGrader
    ran = []

    async def stage(*args, **kwargs):
        ran.append(args)

    monkeypatch.setattr(wb, '_stage', stage)
    monkeypatch.setattr(wb, 'auditor_identity', lambda: dict(wb.AUDITOR_SHA256, **{
        'tools/wide_beam_fea/field_audit.py': '0' * 64}))
    folder = tmp_path / ('a' * 32) / 'lease' / 'score'
    folder.mkdir(parents=True)
    with pytest.raises(ValueError, match='auditor_mismatch'):
        ProductGrader().verify(folder / 'x.step', folder / 'receipt.json', folder)
    assert not ran


def test_attempt_records_which_audit_program_ran(world):
    w = world()
    w.grader.auditor_identity = lambda: dict(wb.AUDITOR_SHA256)
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.attempt(rid).audit.program == wb.AUDITOR_SHA256
    done, = [e for e in w.attempts.journal(rid) if e['event'] == 'completed']
    assert done['detail']['audit_program'] == wb.AUDITOR_SHA256
