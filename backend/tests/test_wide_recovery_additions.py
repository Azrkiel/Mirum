"""Fail-closed wide-beam settlement and recovery with a synthetic grader."""

import pytest

from tests.test_wide_beam_attempts import CLIENT, bundle_with, sha
from tests.test_wide_beam_attempts import bundle, compiled, lock, world  # noqa: F401


def _assert_only_head(w, accepted, refused_id):
    assert w.head() == accepted.revision_id
    with w.svc.open_artifact(accepted.revision_id, 'step', client=CLIENT).file as step:
        assert sha(step.read()) == w.attempt(accepted.revision_id).step_sha256
    with pytest.raises(KeyError):
        w.svc.open_artifact(refused_id, 'step', client=CLIENT)
    assert 'published' not in w.events(refused_id)


@pytest.mark.parametrize('filename', ['candidate.step', 'worker.log'])
@pytest.mark.parametrize('restart', [False, True], ids=['settle', 'restart'])
def test_same_length_archive_change_prevents_publication(world, filename, restart):
    w = world()
    accepted = w.land(1)
    assert accepted.state == 'published'
    rid = w.candidate(2, accepted.revision_id)
    w.grade(rid)
    complete = w.attempt(rid)
    assert complete.state == 'complete' and complete.audit.ok
    assert w.archive.validate(complete.archive) is None

    directory = w.archive.root / complete.archive.location
    artifact = directory / filename
    manifest = (directory / 'manifest.json').read_bytes()
    original = artifact.read_bytes()
    artifact.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    assert artifact.stat().st_size == len(original)
    assert (directory / 'manifest.json').read_bytes() == manifest

    calls = w.grader.calls.copy()
    if restart:
        w.start()
        outcome = w.svc.view(rid, client=CLIENT).revision
    else:
        outcome = w.svc.settle(rid)

    assert outcome.state == 'failed'
    assert outcome.reason.startswith('wide_beam_archive_')
    assert w.attempt(rid).archive == complete.archive
    assert w.grader.calls == calls
    _assert_only_head(w, accepted, rid)


def test_restart_honors_durable_cancel_for_complete_audited_pass(world):
    w = world()
    accepted = w.land(1)
    assert accepted.state == 'published'
    rid = w.candidate(2, accepted.revision_id)
    w.grade(rid)
    complete = w.attempt(rid)
    assert complete.state == 'complete' and complete.grade.status == 'pass' and complete.audit.ok
    # Simulate a process interruption after the cancel flag became durable.
    with w.host.transaction() as db:
        w.rs.set_cancel(db, rid)

    calls = w.grader.calls.copy()
    for _ in range(2):
        w.start()
        outcome = w.svc.settle(rid)
        assert (outcome.state, outcome.reason) == ('cancelled', 'cancelled')
    cancelled = w.attempt(rid)
    assert cancelled.state == 'cancelled'
    assert (cancelled.grade, cancelled.audit, cancelled.archive) == (complete.grade, complete.audit, complete.archive)
    assert w.events(rid).count('cancelled') == 1
    assert w.grader.calls == calls
    _assert_only_head(w, accepted, rid)


def test_cancel_during_archive_reaps_worker_and_discards_late_archive(world, monkeypatch):
    w = world()
    accepted = w.land(1)
    assert accepted.state == 'published'
    rid = w.candidate(2, accepted.revision_id)
    attempt_id = w.attempt(rid).attempt_id
    locations, used_bytes = w.archive.locations(), w.archive.used_bytes()
    original_seal = w.archive.seal
    reaped, released = [], []
    monkeypatch.setattr(w.grader, 'cancel', reaped.append, raising=False)
    monkeypatch.setattr(w.grader, 'release', released.append, raising=False)

    def seal_then_cancel(location, directory):
        identity = original_seal(location, directory)
        assert w.attempt(rid).state == 'graded'
        assert identity.location == attempt_id
        assert w.archive.used_bytes() > used_bytes
        assert w.svc._cancel_sync(rid, client=CLIENT).state == 'cancelled'
        return identity

    monkeypatch.setattr(w.archive, 'seal', seal_then_cancel)
    w.grade(rid)

    cancelled = w.attempt(rid)
    assert cancelled.state == 'cancelled' and cancelled.grade.status == 'pass'
    assert cancelled.audit is None and cancelled.archive is None
    assert 'completed' not in w.events(rid)
    assert [event['detail']['stage'] for event in w.attempts.journal(rid)
            if event['event'] == 'late_output_refused'] == ['completion']
    assert reaped == released == [attempt_id]
    assert w.archive.locations() == locations and w.archive.used_bytes() == used_bytes
    assert not list((w.tmp / 'work').glob('*/*'))
    w.start()
    _assert_only_head(w, accepted, rid)


def test_restart_refuses_current_bundle_with_previous_step_after_audit(world):
    w = world()
    accepted = w.land(1, thickness='8.00')
    assert accepted.state == 'published'
    rid = w.candidate(2, accepted.revision_id)
    w.grade(rid)
    complete = w.attempt(rid)
    assert complete.state == 'complete' and complete.audit.ok
    previous_step = w.steps[accepted.job_id]
    assert len(previous_step) == complete.step_bytes
    assert sha(previous_step) != complete.step_sha256
    w.steps[complete.job_id] = previous_step
    w.runs[complete.job_id].bundle = bundle_with(w.bundle, previous_step)

    calls = w.grader.calls.copy()
    w.start()

    outcome = w.svc.view(rid, client=CLIENT).revision
    assert (outcome.state, outcome.reason) == ('failed', 'wide_beam_step_mismatch')
    refused = w.attempt(rid)
    assert (refused.grade, refused.audit, refused.archive) == (complete.grade, complete.audit, complete.archive)
    assert w.grader.calls == calls
    _assert_only_head(w, accepted, rid)


def test_restart_refuses_complete_candidate_after_sibling_advances_head(world):
    w = world()
    parent = w.land(1)
    assert parent.state == 'published'
    stale = w.candidate(2, parent.revision_id)
    w.grade(stale)
    complete = w.attempt(stale)
    assert complete.state == 'complete' and complete.audit.ok
    winner = w.land(3, parent.revision_id)
    assert winner.state == 'published'

    calls = w.grader.calls.copy()
    for _ in range(2):
        w.start()
        outcome = w.svc.view(stale, client=CLIENT).revision
        assert (outcome.state, outcome.reason) == ('conflict', 'stale_parent')

    refused = w.attempt(stale)
    assert (refused.state, refused.reason) == ('stale', 'stale_parent')
    assert (refused.grade, refused.audit, refused.archive) == (complete.grade, complete.audit, complete.archive)
    assert w.events(stale).count('stale') == 1
    assert w.events(winner.revision_id).count('published') == 1
    assert w.grader.calls == calls
    _assert_only_head(w, winner, stale)


def test_recheck_delivered_bytes_before_promotion(world, monkeypatch):
    from io import BytesIO
    w = world()
    accepted = w.land(1)
    rid = w.candidate(2, accepted.revision_id)
    w.grade(rid)
    job = w.attempt(rid).job_id
    original = w.pub.open_lease
    def corrupt(job_id, *args, **kwargs):
        result = original(job_id, *args, **kwargs)
        if job_id == job:
            raw = result.file.read()
            result.file = BytesIO(bytes([raw[0] ^ 1]) + raw[1:])
        return result
    monkeypatch.setattr(w, 'open_lease', corrupt)
    assert w.svc.settle(rid).state == 'failed'
    _assert_only_head(w, accepted, rid)


def test_native_slot_covers_grading_and_audit(world, monkeypatch):
    from engineering.admission import native_slot
    w = world()
    rid = w.candidate(1)
    seen = []
    for name in ('score', 'verify'):
        original = getattr(w.grader, name)
        def observe(*args, old=original, stage=name, **kwargs):
            seen.append((stage, native_slot.owner is not None))
            return old(*args, **kwargs)
        monkeypatch.setattr(w.grader, name, observe)
    w.grade(rid)
    assert seen == [('score', True), ('verify', True)]
    assert native_slot.owner is None


def test_cancel_in_audit_does_not_start_archive(world, monkeypatch):
    w = world()
    rid = w.candidate(1)
    verify = w.grader.verify
    def interrupt(*args):
        result = verify(*args)
        assert w.svc._cancel_sync(rid, client=CLIENT).state == 'cancelled'
        return result
    monkeypatch.setattr(w.grader, 'verify', interrupt)
    monkeypatch.setattr(w.archive, 'seal', lambda *a: pytest.fail('cancelled audit started archive'))
    w.grade(rid)
    assert w.attempt(rid).state == 'cancelled'
    assert not w.archive.locations()


def test_busy_native_slot_never_enters_grader(world):
    from engineering.admission import native_slot
    w = world()
    rid = w.candidate(1)
    owner = object()
    native_slot.claim(owner)
    try:
        w.grade(rid)
        assert native_slot.owner is owner
        assert not w.grader.calls
        assert w.svc.settle(rid).state == 'failed'
    finally:
        native_slot.release(owner)


def test_restore_rejects_same_size_audit_damage(world, monkeypatch):
    import asyncio
    w = world()
    old = w.land(1)
    current = w.land(2, old.revision_id, '7.25')
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda *args: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    raw = w.archive.root / w.attempt(old.revision_id).archive.location / 'worker.log'
    data = raw.read_bytes()
    raw.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    calls = list(w.grader.calls)
    result = asyncio.run(w.svc.restore(old.revision_id, expected_head=current.revision_id, client=CLIENT))
    assert w.head() == current.revision_id
    assert result.reasons == ('record_altered',)
    assert w.grader.calls == calls


def test_package_damage_before_promotion(world, monkeypatch):
    w = world()
    rid = w.candidate(1)
    w.grade(rid)
    def damaged(*args):
        raise ValueError('package digest mismatch')
    monkeypatch.setattr(w.pub, 'validate', damaged)
    assert w.svc.settle(rid).state != 'published'
    assert w.head() is None


def test_native_reread_is_reserved(world, monkeypatch):
    from engineering.admission import native_slot
    import asyncio
    w = world()
    rid = w.candidate(1)
    seen = []
    async def reread(revision_id):
        seen.append(native_slot.owner is not None)
    monkeypatch.setattr(w.svc, '_verify_if_accepted', reread)
    monkeypatch.setattr(w.svc, 'verifier', object())
    asyncio.run(w.svc._grade_wide_beam(rid))
    assert seen == [True]
    assert native_slot.owner is None


def test_deadline_covers_settlement_after_grading(world):
    w = world()
    base = w.land(1)
    rid = w.candidate(2, base.revision_id, thickness='7.25')
    w.grade(rid)
    w.clock.t += 421
    result = w.svc.settle(rid)
    assert (result.state, result.reason) == ('failed', 'wide_beam_deadline')
    assert w.head() == base.revision_id
    assert w.attempt(rid).state != 'published'


def test_expired_admission_does_not_start_grader(world):
    w = world()
    rid = w.candidate(1)
    w.clock.t += 421
    w.grade(rid)
    assert not w.grader.calls
    assert w.svc.settle(rid).reason == 'wide_beam_deadline'


def test_package_replaced_inside_validation_window(world, monkeypatch, tmp_path):
    w = world()
    rid = w.candidate(1)
    w.grade(rid)
    folder = tmp_path / 'published-files'
    folder.mkdir()
    package = folder / 'package.zip'
    package.write_bytes(b'original')
    monkeypatch.setattr(w.pub, 'directory', lambda job: folder, raising=False)
    original = w.svc._read_candidate_step
    def replace(*args):
        package.write_bytes(b'modified')
        return original(*args)
    monkeypatch.setattr(w.svc, '_read_candidate_step', replace)
    assert w.svc.settle(rid).state != 'published'


def test_restore_damage_after_digest(world, monkeypatch):
    import asyncio
    w = world()
    old = w.land(1)
    current = w.land(2, old.revision_id, '7.25')
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda *args: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    validate = w.archive.validate
    def damage(identity):
        result = validate(identity)
        raw = w.archive.root / identity.location / 'worker.log'
        data = raw.read_bytes()
        raw.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        return result
    monkeypatch.setattr(w.archive, 'validate', damage)
    asyncio.run(w.svc.restore(old.revision_id, expected_head=current.revision_id, client=CLIENT))
    assert w.head() == current.revision_id


def test_expiry_after_publication_checks(world, monkeypatch):
    w = world()
    rid = w.candidate(1)
    w.grade(rid)
    original = w.svc._verified_publication
    def advance(*args):
        result = original(*args)
        w.clock.t += 421
        return result
    monkeypatch.setattr(w.svc, '_verified_publication', advance)
    assert w.svc.settle(rid).reason == 'wide_beam_deadline'


def test_recovery_reclaims_interrupted_attempt_scratch(world):
    w = world()
    base = w.land(1)
    rid = w.candidate(2, base.revision_id)
    attempt = w.attempt(rid)
    order = w.attempts.claim(attempt.attempt_id, step_sha256=sha(b'input'), step_bytes=5)
    scratch = w.tmp / 'work' / attempt.attempt_id / order.lease
    scratch.mkdir(parents=True)
    (scratch / 'receipt.json').write_bytes(b'{')
    w.start()
    assert not scratch.parent.exists()
    assert w.attempt(rid).state == 'interrupted'
    _assert_only_head(w, base, rid)


def test_archive_quota_includes_manifest_bytes(tmp_path):
    from engineering.program.wide_beam_attempts import DirectoryArchive

    source = tmp_path / 'source'
    source.mkdir()
    (source / 'receipt.json').write_bytes(b'{}')
    archive = DirectoryArchive(tmp_path / 'archive', max_bytes=2)
    with pytest.raises(ValueError, match='archive_capacity'):
        archive.seal('a' * 32, source)
    assert archive.used_bytes() == 0
    assert archive.locations() == []


def test_grade_and_reread_inherit_durable_controller_owner(world, monkeypatch):
    from process_runner import process_owner

    w = world()
    rid = w.candidate(1)
    owner = 'a' * 32
    w.svc.jobs.process_owner = owner
    seen = []
    score = w.grader.score

    def grade(*args):
        seen.append(process_owner.get())
        return score(*args)

    async def reread(revision_id):
        seen.append(process_owner.get())

    monkeypatch.setattr(w.grader, 'score', grade)
    monkeypatch.setattr(w.svc, '_verify_if_accepted', reread)
    monkeypatch.setattr(w.svc, 'verifier', object())
    w.grade(rid)
    assert seen == [owner, owner]
    assert process_owner.get() is None


def test_resource_profile_measures_scratch_and_reports_budget(tmp_path, caplog):
    import json
    import logging

    from engineering.program.wide_beam_resources import AttemptResources, current_resources, stage

    resources = AttemptResources('a' * 32, 'b' * 32, 420, tmp_path, None)
    token = current_resources.set(resources)
    try:
        with stage('archive'):
            resources.scratch.mkdir(parents=True)
            path = resources.scratch / 'receipt.json'
            path.write_bytes(b'{}')
        path.unlink()
        with stage('cleanup'):
            resources.scratch.rmdir()
    finally:
        current_resources.reset(token)
    with caplog.at_level(logging.INFO):
        resources.finish(state='cancelled', reason='cancelled', job_id='c' * 32,
                         bundle_bytes=0, archive_bytes=0, job_reserved_bytes=0, native_slot_busy=False)
    report = json.loads(caplog.messages[-1].split(' ', 1)[1])
    assert report['budget_seconds'] == 420
    assert report['peak_scratch_bytes_sampled'] == 2
    assert report['scratch_bytes_after_cleanup'] == 0
    assert report['native_slot_busy'] is False
    assert report['state'] == 'cancelled'
    assert [row['stage'] for row in report['stages']] == ['archive', 'cleanup']
    assert all(0 <= row['wall_seconds'] <= report['wall_seconds'] for row in report['stages'])
