"""R15 regressions from the code review: the full settings row set is required, CPU of exited children counts,
records stay readable, the audit is bounded too, and budgets and verdicts wait for settlement and audit."""
import asyncio
import dataclasses
import os
import sys

import pytest

import process_runner
from engineering.jobs import ExpiredRun
from engineering.program import transactions
from engineering.program import wide_beam_attempts as wba
from tests.test_wide_beam_attempts import CLIENT, bundle, compiled, hexid, lock, world  # noqa: F401
from tests.test_wide_beam_r15_settings import _check, _with

PATH_ROWS = ('load.resultant_n', 'material.youngs_modulus_mpa', 'material.poisson_ratio')
APPLIED_ROWS = ('load.resultant_n', 'load.tip_centroid_couple_n_mm', 'load.distribution', 'support',
                'measurement.quantity')
REGISTERED = {
    'case_sha256', 'contract', 'case_id', 'receipt_schema', 'units', 'load.distribution', 'support',
    'equilibrium.load.resultant_n', 'calibration.load.magnitude_n', 'calibration.material.youngs_modulus_mpa',
    'decision.measurement.limit_mm', 'decision.verdict_binding', 'effective.consumed_summary',
    'receipt_settings.measurement.limit_mm', 'material.model', 'measurement.quantity',
    'geometry.dimension_tolerance_mm', 'measurement.comparator', 'measurement.minimum_allowance_mm',
    'measurement.limit_mm (comparator)', 'load_and_modulus (beam estimate at probe depth)',
    *(f'{p}.{n}' for p in ('primary', 'reference', 'receipt_settings') for n in PATH_ROWS),
    *(f'applied.{p}.{n}' for p in ('primary', 'reference') for n in APPLIED_ROWS),
    *(f'applied.tensile_patch.{n}' for n in PATH_ROWS)}


def test_a_complete_check_has_exactly_the_registered_rows():
    check = _check(_with())
    names = [row['field'] for row in check['fields']]
    assert set(names) == REGISTERED and len(names) == len(REGISTERED)
    assert wba.settings_rows_agree(check)


@pytest.mark.parametrize('name', sorted(REGISTERED))
def test_a_missing_settings_row_is_refused(name):
    check = _check(_with())
    check['fields'] = [row for row in check['fields'] if row['field'] != name]
    assert not wba.settings_rows_agree(check)


def test_repeated_or_unknown_settings_rows_are_refused():
    rows = _check(_with())['fields']
    assert not wba.settings_rows_agree({'fields': [*rows, dict(rows[0])]})
    assert not wba.settings_rows_agree({'fields': [*rows, dict(rows[0], field='other')]})


@pytest.mark.skipif(os.name != 'posix', reason='needs /proc')
def test_cpu_of_children_nobody_waited_for_counts():
    burn = 'import time\nwhile time.process_time() < 0.7: pass'
    parent = ('import subprocess, sys, time\nkeep = []\n'
              f'for _ in range(3):\n    keep.append(subprocess.Popen([sys.executable, "-c", {burn!r}]))\n'
              '    time.sleep(1.5)\ntime.sleep(60)')
    result = asyncio.run(process_runner.ProcessRunner(timeout=15, cpu_seconds=1.5).run([sys.executable, '-c', parent]))
    assert result['code'] == 'CPU_LIMIT'


def test_oversized_witness_leaves_a_readable_record():
    grade = wba.grade_from_receipt({'status': 'invalid', 'reason': 'boundary_missing', 'boundary': {'x': 'a' * 6000}})
    assert wba.Grade.from_dict(dataclasses.asdict(grade)) == grade
    assert grade.boundary['omitted_bytes'] > 6000 and len(grade.boundary['sha256']) == 64


def test_audit_that_overfills_the_work_folder_is_refused(world):
    w = world()
    w.attempts.work_limit_bytes = 200_000
    verify = w.grader.verify

    def heavy(step, receipt, artifacts):
        (artifacts / 'big').write_bytes(bytes(1_000_000))
        return verify(step, receipt, artifacts)

    w.grader.verify = heavy
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    audit = w.attempt(rid).audit
    assert (audit.ok, audit.reason, audit.stage) == (False, 'work_storage_limit', 'audit')
    assert w.svc.settle(rid).state == 'failed' and w.head() is None


@pytest.mark.parametrize('state', ['graded', 'complete'])
def test_verdict_is_not_shown_before_its_audit(world, state):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    attempt = w.attempt(rid)
    assert attempt.summary()['verdict'] == 'pass'
    shown = dataclasses.replace(attempt, state=state, audit=None).summary()
    assert shown['verdict'] is None and 'displacement_mm' not in shown


def test_refused_audit_program_is_not_named_as_the_one_that_ran(world):
    w = world()
    w.grader.auditor_identity = lambda: {'tools/wide_beam_fea/field_audit.py': '0' * 64}

    def refused(*args):
        raise ValueError('auditor_mismatch: tools/wide_beam_fea/field_audit.py')

    w.grader.verify = refused
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    audit = w.attempt(rid).audit
    assert audit.program is None and 'auditor_mismatch' in audit.reason


def test_reservation_is_kept_while_the_revision_is_unsettled(world, monkeypatch):
    w = world()
    rid, seen = w.candidate(1, None, thickness='8'), []

    async def done(job_id):
        pass

    def broken(*args, **kwargs):
        raise RuntimeError('settle failed')

    w.svc.jobs.wait = done
    w.svc.jobs.release_reservation = seen.append
    settle = w.svc.settle
    monkeypatch.setattr(w.svc, 'settle', broken)
    asyncio.run(w.svc._settle_when_done(rid, hexid(0x1001)))
    assert seen == []
    assert settle(rid).state == 'published' and set(seen) == {hexid(0x1001)}


def _two(w, monkeypatch):
    w.land(1, None, '8')
    w.land(2, hexid(1), '7.25')
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)


def _expire(w):
    with w.host.transaction() as db:
        db.execute('UPDATE publications SET expires=0 WHERE job=?', (hexid(0x1001),))


def test_restore_reads_the_real_compacted_record_as_expired(world, monkeypatch):
    w = world()
    _two(w, monkeypatch)
    run = w.runs[hexid(0x1001)]
    w.runs[hexid(0x1001)] = ExpiredRun.model_construct(**{
        k: getattr(run, k, None) for k in ExpiredRun.model_fields if k not in ('schema_version', 'expired')})
    _expire(w)
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert out == transactions.RevisionRefusal(('artifacts_expired',))


def test_cleanup_during_a_restore_reports_expiry(world, monkeypatch):
    w = world()
    _two(w, monkeypatch)

    def cleaned(point):
        if point == 'restore_after_validate':
            _expire(w)

            def gone(job, envelope):
                raise KeyError(job)

            w.pub.quick_check = gone

    monkeypatch.setattr(w.svc, '_crash_point', cleaned)
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert out == transactions.RevisionRefusal(('artifacts_expired',)) and w.head() == hexid(2)
