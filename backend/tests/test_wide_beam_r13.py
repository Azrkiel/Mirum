"""R13 regressions: refusal diagnostics name the method, archive faults keep their reason, and published
evidence stays readable while the study is disabled (handbook Table 13 row 4, sections 16 and 17)."""
import asyncio
import copy
import os

import pytest

from engineering.program import facade
from engineering.program import interface as api
from engineering.program import wide_beam_attempts as wba
from engineering.program.adapters import wide_beam as native
from tests.test_wide_beam_attempts import (CLIENT, RANGE, FixtureGrader, bundle, compiled, configure_run,  # noqa: F401
                                           hexid, lock, world)


def test_settings_refusal_journals_the_consuming_method_versions(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    rev = w.stage(2, hexid(1))
    w.select(rev.revision_id, '7.25')
    brief_id, _ = configure_run(w, monkeypatch, rev)
    case = w.attempts.selection_for(rev.revision_id).case_sha256

    class Grader(FixtureGrader):
        synthetic = False

        async def probe_settings(self):
            return {'outcome': 'settings_mismatch', 'reason': 'primary.load.resultant_n', 'reviewed_case_sha256': case,
                    'adapter_version': 'adapter/x', 'solver_version': 'solver/y',
                    'settings_check': {'passed': False, 'fields': [], 'mismatches': [{'field': 'f'}]}}

    w.attempts.grader = Grader()
    out = asyncio.run(w.svc.run(rev.revision_id, brief_id, client=CLIENT))
    assert out.reason == 'settings_mismatch' and w.head() == hexid(1)
    detail = w.attempts.journal(rev.revision_id)[-2]['detail']
    assert (detail['adapter_version'], detail['solver_version']) == ('adapter/x', 'solver/y')
    shown, = [e for e in w.attempts.report(rev.revision_id, client=CLIENT)['journal']
              if e['event'] == 'settings_refused']
    assert shown['detail']['solver_version'] == 'solver/y'


@pytest.mark.skipif(os.name != 'posix', reason='the settings worker needs a POSIX process group')
def test_real_settings_worker_reports_the_solver_version():
    from tools.wide_beam_fea import replay
    case = copy.deepcopy(native.load_reviewed_case())
    case['measurement']['limit_mm'] = 0.45
    result = asyncio.run(native.probe_wide_beam_settings(case))
    assert result['outcome'] == 'settings_mismatch', result['reason']
    assert (result['adapter_version'], result['solver_version']) == (native.ADAPTER_VERSION, replay.SOLVER_VERSION)


@pytest.mark.parametrize('damage, reason', [('altered', 'wide_beam_archive_altered'),
                                            ('truncated', 'wide_beam_archive_altered'),
                                            ('directory', 'wide_beam_archive_altered'),
                                            ('missing', 'wide_beam_archive_missing')])
@pytest.mark.parametrize('name', ['candidate.step', 'receipt.json', 'worker.log', 'manifest.json'])
def test_archive_fault_keeps_its_reason(world, damage, reason, name):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    path = w.archive.root / w.attempt(rid).archive.location / name
    path.chmod(0o644)
    if damage == 'missing':
        path.unlink()
    elif damage == 'directory':
        path.unlink()
        path.mkdir()
    elif damage == 'truncated':
        path.write_bytes(path.read_bytes()[:-1])
    else:
        data = bytearray(path.read_bytes())
        data[-3] ^= 1
        path.write_bytes(data)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('failed', reason, hexid(1))


def _interface(service):
    face = facade.ProgramInterface.__new__(facade.ProgramInterface)
    face.service = service
    return face


def _inspect(face, rid, client=CLIENT):
    return asyncio.run(face.inspect(api.InspectRequest(revision_id=rid), client=client))


def _rows(w):
    tables = ('wide_beam_attempts', 'wide_beam_selections', 'wide_beam_attempt_journal')
    return {t: [tuple(r) for r in w.host.db.execute(f'SELECT * FROM {t}').fetchall()] for t in tables}


def test_disabled_study_keeps_every_verdict_readable_and_admits_nothing(world):
    w = world()
    w.land(1, None, '8')
    for n, h in ((2, '6'), (3, '6.56162')):
        w.land(n, hexid(1), h)
    rids = [hexid(n) for n in (1, 2, 3)]
    before = [_inspect(_interface(w.svc), r) for r in rids]
    assert [b.wide_beam['attempts'][0]['verdict'] for b in before] == ['pass', 'fail', 'inconclusive']
    stored = _rows(w)
    w.wide = False
    w.start()
    face = _interface(w.svc)
    assert w.svc.wide_beam is None
    assert [_inspect(face, r) for r in rids] == before
    with pytest.raises(api.InterfaceFailure):
        _inspect(face, rids[0], client='another-client')
    assert _rows(w) == stored
    rid = w.candidate(4, hexid(1), select=False, admit=False)
    assert w.svc.settle(rid).reason == 'wide_beam_unavailable' and _rows(w) == stored


def test_reader_creates_no_tables_when_the_study_never_ran(world):
    w = world(wide=False)
    rev = w.stage(1)
    bundle_ = _inspect(_interface(w.svc), rev.revision_id)
    assert type(bundle_) is api.InspectBundle
    assert w.host.db.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE 'wide_beam_%'").fetchone()[0] == 0


@pytest.mark.parametrize('state', ['admitted', 'dispatched', 'graded', 'complete'])
def test_disabled_restart_ends_in_flight_attempts(world, state):
    """Handbook section 17: in-flight work is finished or cancelled when admission is disabled."""
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    if state == 'complete':
        w.grade(rid)
    elif state != 'admitted':
        with w.host.transaction() as db:
            attempt, _ = w.attempts.latest(db, rid)
            w.attempts._write(db, w.attempts._evolve(attempt, state=state, job_id=hexid(0x1002)),
                              expected_state='admitted')
    w.host.root = w.tmp / 'store'  # SQLiteStore.root; the in-memory stand-in has none
    scratch = wba.study_root(w.host.root) / 'work' / w.attempt(rid).attempt_id
    scratch.mkdir(parents=True, exist_ok=True)
    w.wide = False
    w.start()
    bundle_ = _inspect(_interface(w.svc), rid)
    assert bundle_.revision.state == 'failed' and w.head() == hexid(1)
    assert bundle_.wide_beam['attempts'][0]['state'] in ('failed', 'interrupted')
    assert not scratch.exists()
    settled = _rows(w)
    w.start()
    assert _rows(w) == settled


def test_cancel_while_disabled_ends_the_attempt(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    w.admit(rev)
    monkeypatch.setattr(wba.WideBeamAttempts, 'recover', lambda self: None)  # leave the attempt active
    w.wide = False
    w.start()
    assert asyncio.run(w.svc.cancel(rev.revision_id, client=CLIENT)).state == 'cancelled'
    assert _inspect(_interface(w.svc), rev.revision_id).wide_beam['attempts'][0]['state'] == 'cancelled'


def test_altered_attempt_record_does_not_stop_a_disabled_service(world):
    w = world()
    w.land(1, None, '8')
    w.candidate(2, hexid(1), thickness='7.25')
    w.candidate(3, hexid(1), thickness='7.25')
    before = _inspect(_interface(w.svc), hexid(1))
    # A staged revision keeps its terminal attempt, which recovery reads by revision rather than by state.
    rev = w.stage(4, hexid(1))
    w.select(rev.revision_id, '7.25')
    w.admit(rev)
    with w.host.transaction() as db:
        w.attempts.refuse_settings(db, rev.revision_id, 'settings_mismatch', {})
    w.host.db.execute("UPDATE wide_beam_attempts SET record='{}' WHERE revision_id IN (?,?)", (hexid(2), hexid(4)))
    w.wide = False
    w.start()
    face = _interface(w.svc)
    assert isinstance(w.svc.wide_beam_retained.last_error, RuntimeError)
    after = _inspect(face, hexid(1))  # the program journal gains the other revisions' settlement entries
    assert (after.revision, after.evidence, after.wide_beam) == (before.revision, before.evidence, before.wide_beam)
    assert _inspect(face, hexid(3)).wide_beam['attempts'][0]['state'] == 'interrupted'
    with pytest.raises(api.InterfaceFailure):  # the altered record itself is never shown as evidence
        _inspect(face, hexid(2))


def test_disabled_restore_is_unavailable_not_altered(world):
    w = world()
    w.land(1, None, '8')
    w.land(2, hexid(1), '7.25')
    w.wide = False
    w.start()
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert out == wba.AttemptRefusal('wide_beam_unavailable') and w.head() == hexid(2)


@pytest.mark.parametrize('reason, code, kind', [
    ('settings_mismatch', 'settings_mismatch', 'refused'), ('case_mismatch', 'review_mismatch', 'refused'),
    ('settings_unavailable', 'runtime_missing', 'unavailable'), ('unavailable', 'runtime_missing', 'unavailable'),
    ('wide_beam_unavailable', 'runtime_missing', 'unavailable'), ('archive_capacity', 'capacity', 'busy'),
    ('cancelled', 'revision_conflict', 'conflict'), ('grader_failure', 'service_unavailable', 'unavailable')])
def test_attempt_refusal_reaches_the_client_with_its_code(reason, code, kind):
    face = _interface(None)
    with pytest.raises(api.InterfaceFailure) as exc:
        face._revision_result(wba.AttemptRefusal(reason), CLIENT)
    assert (exc.value.error.code, exc.value.error.kind) == (code, kind)


def _graded(world):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    return w, rid, w.archive.root / w.attempt(rid).archive.location


@pytest.mark.parametrize('change, reason', [('altered', 'wide_beam_evidence_changed'),
                                            ('missing', 'wide_beam_archive_missing')])
def test_archive_change_after_validation_is_named(world, monkeypatch, change, reason):
    w, rid, folder = _graded(world)
    validate = w.svc._validated_attempt

    def then_change(revision_id):
        result = validate(revision_id)
        path = folder / 'worker.log'
        path.chmod(0o644)
        if change == 'missing':
            path.unlink()
        else:
            data = path.read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            os.utime(path, ns=(1, 1))
        return result

    monkeypatch.setattr(w.svc, '_validated_attempt', then_change)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('failed', reason, hexid(1))


@pytest.mark.parametrize('kind', ['file', 'directory'])
def test_unexpected_archive_member_is_altered(world, kind):
    w, rid, folder = _graded(world)
    (folder / 'extra').mkdir() if kind == 'directory' else (folder / 'extra').write_bytes(b'unlisted')
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('failed', 'wide_beam_archive_altered', hexid(1))


def test_altered_bundle_is_not_blamed_on_the_archive(world, monkeypatch):
    w, rid, _ = _graded(world)

    def altered(job, bundle_):
        raise ValueError('altered bundle')

    monkeypatch.setattr(w.pub, 'validate', altered)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('failed', 'artifacts_invalid', hexid(1))


@pytest.mark.parametrize('damage, reason', [('altered', 'wide_beam_archive_altered'),
                                            ('missing', 'wide_beam_archive_missing')])
def test_recovery_names_the_archive_fault(world, damage, reason):
    w, rid, folder = _graded(world)
    path = folder / 'worker.log'
    path.chmod(0o644)
    path.unlink() if damage == 'missing' else path.write_bytes(b'x' * path.stat().st_size)
    w.start()
    view = w.svc.view(rid, client=CLIENT).revision
    assert (view.state, view.reason, w.head()) == ('failed', reason, hexid(1))


def test_restore_reports_a_missing_archive_as_missing(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    w.land(2, hexid(1), '7.25')
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda *args: None)
    (w.archive.root / w.attempt(hexid(1)).archive.location / 'worker.log').unlink()
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert out.reasons == ('artifacts_missing',) and w.head() == hexid(2)


def test_unlistable_scratch_does_not_stop_a_disabled_service(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    w.host.root = w.tmp / 'store'
    work = wba.study_root(w.host.root) / 'work'
    work.mkdir(parents=True)
    iterdir = type(work).iterdir

    def locked(path):
        if path == work:
            raise PermissionError('locked')
        return iterdir(path)

    monkeypatch.setattr(type(work), 'iterdir', locked)
    w.wide = False
    w.start()
    assert isinstance(w.svc.wide_beam_retained.last_error, PermissionError)
    assert _inspect(_interface(w.svc), hexid(1)).wide_beam['attempts'][0]['verdict'] == 'pass'


@pytest.mark.parametrize('damage, reason', [('missing', 'artifacts_missing'), ('altered', 'record_altered'),
                                            (None, None)])
def test_restore_names_an_archive_fault_found_after_the_first_check(world, monkeypatch, damage, reason):
    w = world()
    w.land(1, None, '8')
    w.land(2, hexid(1), '7.25')
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda *args: None)
    # The stand-in publisher has no manifest lease; the bundle check is not under test.
    monkeypatch.setattr(w.svc, '_validate_pinned', lambda *args: None)
    path = w.archive.root / w.attempt(hexid(1)).archive.location / 'worker.log'
    reached = []

    def damage_now(point):
        if point == 'restore_after_validate':
            reached.append(point)
            if damage is None:
                return
            path.chmod(0o644)
            path.unlink() if damage == 'missing' else path.write_bytes(b'x' * path.stat().st_size)

    monkeypatch.setattr(w.svc, '_crash_point', damage_now)
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert reached
    if damage is None:  # control: the same path restores when nothing is wrong
        assert out.kind == 'restore' and w.head() == out.revision_id
    else:
        assert out.reasons == (reason,) and w.head() == hexid(2)


def test_undeletable_scratch_does_not_stop_a_disabled_service(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    before = _inspect(_interface(w.svc), hexid(1))
    w.host.root = w.tmp / 'store'
    work = wba.study_root(w.host.root) / 'work'
    stuck, free = work / hexid(0xA), work / hexid(0xB)
    stuck.mkdir(parents=True)
    free.mkdir()
    rmtree = wba.shutil.rmtree

    def locked(path, *args, **kwargs):
        if path == stuck:
            raise PermissionError('locked')
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(wba.shutil, 'rmtree', locked)
    w.wide = False
    w.start()
    assert isinstance(w.svc.wide_beam_retained.last_error, PermissionError)
    assert stuck.exists() and not free.exists()
    assert _inspect(_interface(w.svc), hexid(1)) == before


def test_settings_mismatch_message_points_to_the_attempt_journal():
    assert 'wide_beam journal' in api.error('settings_mismatch').model_dump_json()
