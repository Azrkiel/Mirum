"""R15 regressions from the fourth code review, and restore of revisions published before the applied rows existed."""
import asyncio
import dataclasses

import pytest

import process_runner
from engineering.program import wide_beam_attempts as wba
from engineering.program.adapters import wide_beam as wb
from engineering.program.revisions import ProgramRevision
from engineering.program.wide_beam_product import ProductGrader
from tests.test_wide_beam_attempts import CASE, CLIENT, bundle, compiled, hexid, lock, settings_rows, world  # noqa: F401
from tests.test_wide_beam_r14 import _published
from tests.test_wide_beam_r15 import _store
from tests.test_wide_beam_r15_settings import _check, _with


def _legacy():
    rows = [row for row in settings_rows() if not row['field'].startswith('applied.')]
    return {'passed': True, 'mismatches': [], 'fields': rows}


def test_revision_published_before_the_applied_rows_can_be_restored(world, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    second = _published(w, 2, first.revision_id, '7.25')
    w.grader.synthetic = False
    _store(w, first.revision_id, _legacy())
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    out = asyncio.run(w.svc.restore(first.revision_id, expected_head=second.revision_id, client=CLIENT))
    assert isinstance(out, ProgramRevision), out


def test_new_publication_still_needs_the_applied_rows(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    w.grader.synthetic = False
    _store(w, rid, _legacy())
    assert w.svc.settle(rid).reason == 'wide_beam_settings_unchecked'


def test_reviewed_values_come_from_the_reviewed_case():
    values = ProductGrader().reviewed_settings()
    assert values == {row['field']: row['reviewed'] for row in _check(_with())['fields']}
    assert set(values) == wba.SETTINGS_ROWS


@pytest.mark.parametrize('field, wrong', [('primary.material.youngs_modulus_mpa', 71000.0),
                                          ('decision.measurement.limit_mm', 0.6),
                                          ('load_and_modulus (beam estimate at probe depth)', 1.0)])
def test_rows_that_agree_on_a_wrong_reviewed_value_are_refused(world, field, wrong):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    w.grader.synthetic = False
    w.grader.reviewed_settings = ProductGrader().reviewed_settings
    check = _check(_with())
    row, = [r for r in check['fields'] if r['field'] == field]
    row.update(reviewed=wrong, effective=wrong)
    _store(w, rid, check)
    assert w.svc.settle(rid).reason == 'wide_beam_settings_unchecked'


def test_rows_with_the_reviewed_values_publish(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    w.grader.synthetic = False
    w.grader.reviewed_settings = ProductGrader().reviewed_settings
    _store(w, rid, _check(_with()))
    assert w.svc.settle(rid).state == 'published'


@pytest.mark.parametrize('factor, agrees', [(1 + 1e-13, True), (1 + 1e-11, False)])
def test_beam_estimate_row_uses_its_relative_tolerance(factor, agrees):
    check = _check(_with())
    row, = [r for r in check['fields'] if r['field'].startswith('load_and_modulus')]
    row['effective'] = row['reviewed'] * factor
    assert wba.settings_rows_agree(check) is agrees


@pytest.mark.parametrize('boundary', [['support'], 'support', {'x': float('nan')}, {'x': object()}])
def test_unusable_witness_leaves_a_readable_invalid_record(boundary):
    grade = wba.Grade(status='invalid', reason='boundary_missing', boundary=boundary)
    assert isinstance(grade.boundary, dict)
    assert wba.Grade.from_dict(dataclasses.asdict(grade)) == grade


def test_audit_program_replaced_while_it_runs_is_refused(monkeypatch, tmp_path):
    seen = []

    def identity():
        seen.append(1)
        changed = {} if len(seen) == 1 else {'tools/wide_beam_fea/field_audit.py': '0' * 64}
        return dict(wb.AUDITOR_SHA256, **changed)

    async def stage(*args, **kwargs):
        return dict(returncode=0, code=None, stdout='{}')

    monkeypatch.setattr(wb, 'auditor_identity', identity)
    monkeypatch.setattr(wb, '_stage', stage)
    folder = tmp_path / ('a' * 32) / 'lease' / 'score'
    folder.mkdir(parents=True)
    with pytest.raises(ValueError, match='auditor_mismatch'):
        ProductGrader().verify(folder / 'x.step', folder / 'receipt.json', folder)


def _proc(root, pid, parent, own, waited):
    fields = ['S', parent, *[0] * 9, own, 0, waited, 0, *[0] * 4, 5]
    (root / str(pid)).mkdir(exist_ok=True)
    (root / str(pid) / 'stat').write_text(f'{pid} (x) ' + ' '.join(map(str, fields)))


def _gone(root, pid):
    (root / str(pid) / 'stat').unlink()
    (root / str(pid)).rmdir()


def test_cpu_of_an_orphan_is_not_taken_from_its_dead_parent(monkeypatch, tmp_path):
    monkeypatch.setattr(process_runner, '_PROC', tmp_path)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: ([10, 11], True))
    meter = process_runner._CpuMeter('a' * 32)
    _proc(tmp_path, 10, 1, 0, 10000)  # collected a child that no sample saw
    _proc(tmp_path, 11, 10, 5000, 0)
    first = meter.seconds()
    _gone(tmp_path, 10)
    _gone(tmp_path, 11)
    assert first > 0 and meter.seconds() == first


@pytest.mark.skipif(process_runner.os.name != 'posix', reason='needs POSIX processes')
def test_cpu_that_cannot_be_measured_stops_the_call(monkeypatch):
    def broken(self):
        raise OSError('proc')

    monkeypatch.setattr(process_runner._CpuMeter, 'seconds', broken)
    result = asyncio.run(process_runner.ProcessRunner(timeout=20, cpu_seconds=5).run(
        [process_runner.sys.executable, '-c', 'import time; time.sleep(60)']))
    assert result['code'] == 'CPU_UNMEASURED'
    assert wb._process_problem(result, 'score') == ('unavailable', 'score_cpu_unmeasured')
