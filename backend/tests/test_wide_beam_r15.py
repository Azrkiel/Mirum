"""R15 regressions: settlement rereads the settings rows, a refused audit leaves the requirement unevaluated,
an expired download is reported as expired, invalid geometry keeps its reason and witness, recovery records the
interruption, and the work folder is bounded."""
import asyncio
import json
import threading

import pytest

from engineering.program import transactions
from engineering.program import wide_beam_attempts as wba
from engineering.program import wide_beam_product as product
from tests import test_wide_beam_attempts as fixtures
from tests.test_wide_beam_attempts import CLIENT, bundle, compiled, hexid, lock, settings_rows, sha, world  # noqa: F401


BAD_ROWS = {'row disagrees': settings_rows(effective=70001.0, agrees=False),
            'values differ under an agreeing flag': settings_rows(effective=70001.0),
            'no rows': [], 'row is not a record': [*settings_rows()[1:], 'primary.material.youngs_modulus_mpa']}


def _check(rows):
    return {'passed': True, 'mismatches': [], 'fields': rows}


def _store(w, rid, check):
    """Write the journal row directly, as an altered record would read: flags and digest are consistent."""
    a = w.attempt(rid)
    with w.host.transaction() as db:
        w.attempts._journal(db, a.program_id, a.revision_id, a.attempt_id, 'settings_checked',
                            {'basis': 'probe', 'passed': True, 'reviewed_case_sha256': a.case_sha256,
                             'settings_check': check, 'settings_check_sha256': wba.settings_check_sha256(check)})


# ---- O-1, O-9: the rows decide, not the summary flags

def test_agreeing_settings_rows_publish(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    w.grader.synthetic = False
    _store(w, rid, _check(settings_rows()))
    assert w.svc.settle(rid).state == 'published'


@pytest.mark.parametrize('name', BAD_ROWS)
def test_settlement_refuses_settings_rows_that_do_not_agree(world, name):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    w.grader.synthetic = False
    _store(w, rid, _check(BAD_ROWS[name]))
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('failed', 'wide_beam_settings_unchecked', hexid(1))


@pytest.mark.parametrize('name', BAD_ROWS)
def test_settings_rows_that_do_not_agree_are_never_recorded(world, name):
    w = world()
    attempt = w.attempt(w.candidate(1, None, thickness='8'))
    with pytest.raises(ValueError), w.host.transaction() as db:
        w.attempts.record_settings_check(db, attempt, {'settings_check': _check(BAD_ROWS[name]),
                                                       'reviewed_case_sha256': attempt.case_sha256})


# ---- O-2: a refused audit names its stage and runtime and leaves the requirement unevaluated

def test_refused_audit_is_unevaluated_and_names_its_stage(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')

    def refuse(step, receipt, artifacts):
        raise ValueError('raw audit refused')

    monkeypatch.setattr(w.grader, 'verify', refuse)
    w.grade(rid)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('failed', 'wide_beam_audit_failed', hexid(1))
    audit = w.attempt(rid).audit
    assert audit.stage == 'audit' and audit.runtime['grader'] == 'FixtureGrader'
    shown = w.attempts.report(rid, client=CLIENT)['attempts'][0]
    assert shown['verdict'] is None and shown['audited'] is False and shown['failed_stage'] == 'audit'
    assert 'displacement_mm' not in shown and 'signed_margin_mm' not in shown


def test_audit_record_written_before_stage_and_runtime_stays_readable():
    old = {'ok': True, 'reason': None, 'receipt_sha256': 'a' * 64, 'step_sha256': 'b' * 64, 'status': 'pass'}
    assert wba.Audit.from_dict(old).stage is None


# ---- O-4: an expired download is expired, not altered

@pytest.mark.parametrize('expired, reason', [(True, 'artifacts_expired'), (False, 'record_altered')])
def test_restore_of_a_compacted_job_reports_expiry(world, monkeypatch, expired, reason):
    w = world()
    w.land(1, None, '8')
    w.land(2, hexid(1), '7.25')
    job = hexid(0x1001)
    w.runs[job].bundle = None  # what bundles.cleanup leaves once the job has expired
    if expired:
        with w.host.transaction() as db:
            db.execute('UPDATE publications SET expires=0 WHERE job=?', (job,))
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert out == transactions.RevisionRefusal((reason,)) and w.head() == hexid(2)


# ---- O-6: invalid geometry is not a checker failure

def test_invalid_geometry_keeps_its_reason_and_witness(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    grader = product.ProductGrader()
    monkeypatch.setattr(fixtures, 'CASE', grader.case_sha256())
    w.attempts.grader = grader
    witness = {'role': 'support', 'face_count': 0}

    async def invalid(*, selected_thickness, reviewed_case, workspace, attempt_id, step):
        return product.native.WideBeamOutcome(
            outcome='invalid', reason='boundary_missing', publishable=False, attempt_id=attempt_id,
            attempt_dir=str(workspace), reviewed_case_sha256=grader.case_sha256(), selection={},
            step_sha256=sha(step), step_bytes=len(step), boundary=witness)

    monkeypatch.setattr(product.native, 'grade_wide_beam', invalid)
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    out = w.svc.settle(rid)
    a = w.attempt(rid)
    assert (out.state, out.reason, w.head()) == ('failed', 'wide_beam_invalid', hexid(1)), a.grade
    assert (a.state, a.grade.status, a.grade.reason) == ('withheld', 'invalid', 'boundary_missing')
    shown = w.attempts.report(rid, client=CLIENT)['attempts'][0]
    assert shown['grade_reason'] == 'boundary_missing' and shown['boundary'] == witness
    saved = json.loads((w.archive.root / a.attempt_id / 'native-outcome.json').read_text(encoding='utf-8'))
    assert saved['boundary'] == witness


# ---- O-22: recovery says where the run was interrupted

def test_recovery_journals_the_interruption_before_publishing(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.attempt(rid).state == 'complete'
    w.start()
    assert w.head() == rid
    entries = [(e['event'], e['detail']) for e in w.attempts.journal(rid)]
    assert [e for e, _ in entries][-3:] == ['completed', 'recovery_started', 'published']
    assert entries[-2][1] == {'interrupted_after': 'complete'}


# ---- O-20: the work folder is bounded while the solver runs

def test_work_folder_over_its_limit_stops_the_worker(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    w.attempts.work_limit_bytes = 1 << 20
    stopped = []
    halted = threading.Event()
    monkeypatch.setattr(w.grader, 'cancel', lambda aid: (stopped.append(aid), halted.set()), raising=False)

    def fill(order):
        folder = w.tmp / 'work' / order.attempt_id / order.lease
        (folder / 'mesh.bin').write_bytes(bytes(2 << 20))
        assert halted.wait(20), 'the worker was never stopped'
        raise RuntimeError('cancelled during native grade')

    w.grader.on_score = fill
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    out = w.svc.settle(rid)
    a = w.attempt(rid)
    assert out.state == 'failed' and w.head() == hexid(1)
    assert stopped == [a.attempt_id] and a.grade.reason == 'work_storage_limit' and a.grade.stage == 'score'
    assert not (w.tmp / 'work' / a.attempt_id).exists()
