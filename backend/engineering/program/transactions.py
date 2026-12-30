"""F06 RevisionService: stage, run, settle, cancel and snapshot views of transactional program revisions.

Execution reuses B09/B10 unchanged (D2): ``run`` authorizes a run (fresh probe, lock and semantic
checks), admits a job through the existing JobController, links the job to the revision and starts it.
Evidence comes from the existing search, ``policy.assess`` and BundlePublisher; every run is a fresh
job. Promotion happens only in ``settle`` (one store transaction, D6) through ``RevisionStore.promote``,
which moves the program head and publishes the revision together. Reads are one-transaction snapshots
(D7) and never settle. No transaction spans an await (D14). There is no route or runtime wiring here
(D15): the history API is these Python methods.

Wide-beam runs consume the build controller's completed geometry_built envelope. The STEP stays
private to the job and is leased internally for grading. The revision exposes the exact envelope
after the audited attempt, verifier evidence and expected head agree in settlement.

Importing this module loads no native kernel, web framework or client library.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
import time
import uuid
from collections import Counter
from contextlib import ExitStack, nullcontext
from datetime import datetime, timezone
from hashlib import sha256

from engineering.jobs import TERMINAL, parse_run
from engineering.capabilities import CAPABILITY
from engineering.store import TOMBSTONE, WIDE_BEAM_JOB_KEY_PREFIX, ArtifactExpired
from engineering.language.semantic import compile_source
from engineering.language.diagnostics import ReverieError

from . import delivered
from .adapters import adapter_for
from .delivered import DeliveredVerifier, EvidenceRowInvalid
from .evidence import evidence_sha256
from .planning import (
    adapter_for_program,
    PlanRefusal, ProgramReview, authorize_run, lock_program, open_review, plan_program,
)
from .hashing import execution_lock_v0_2_sha256, semantic_sha256, source_sha256
from .ir import load_execution_lock_json, load_program_json
from .revision_store import ELIGIBILITY_KEY, RevisionStore, published_revision, revision_view
from .revisions import (
    ProgramRevision, RevisionDiff, RevisionRefusal, RevisionView, build_payload, diff, evidence_from_run, revision_model,
)
from .wide_beam_attempts import (MAX_STEP_BYTES, AttemptRefusal, EligibilityRefused, WideBeamAttempts, bundle_step,
                                 is_wide_beam, settings_check_sha256)

__all__ = ['RevisionService']

_DEFAULT = object()  # RevisionService(verifier=...) sentinel: build the real DeliveredVerifier
_ATTEMPT_CHANGED = object()
_CRASH_POINTS = ('after_admit_before_link', 'after_link_before_start', 'before_settle_commit',
                 'restore_after_validate')


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def _built_for_publication(rev, run) -> bool:
    """The private wide-beam build has its own terminal outcome."""
    expected = 'geometry_built' if is_wide_beam(rev) else 'accepted'
    return run.lifecycle.value == 'completed' and run.outcome.value == expected


def _log_drained(exc: BaseException) -> None:
    logging.getLogger(__name__).warning('owned work failed while draining for cancellation: %s',
                                        type(exc).__name__)


async def _await_owned(work, *, cancel=False, record=_log_drained):
    """Drain owned work before propagating cancellation, including repeated cancellation.

    The cancellation always propagates (a wait_for deadline stays a timeout). A failure
    of the drained work is handed to ``record`` instead of replacing it.
    """
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        if cancel and not work.done():
            work.cancel()
        while not work.done():
            try:
                await asyncio.wait({work})
            except asyncio.CancelledError:
                continue
        if not work.cancelled() and (failure := work.exception()) is not None:
            record(failure)
        raise


class _ShutdownBeforePublication(Exception):
    """Roll back a wide-beam settlement interrupted before commit."""


class RevisionService:
    def __init__(self, store, jobs, publisher, briefs, adapter_factory=adapter_for, *, clock=time.time,
                 verifier=_DEFAULT, publication_archive=None, wide_beam=None):
        if getattr(getattr(briefs, 'repository', None), 'store', None) is not store:
            raise ValueError('briefs must use the same store')
        if getattr(jobs, 'store', None) is not store or getattr(jobs, 'publisher', None) is not publisher:
            raise ValueError('jobs must use the same store and publisher')
        if wide_beam is not None and wide_beam.store is not store:
            raise ValueError('wide-beam attempts must use the same store')
        self.store = store
        self.jobs = jobs
        self.publisher = publisher
        self.briefs = briefs
        self.adapter_factory = adapter_factory
        self.clock = clock
        # F07 D9: a monotone gate. Default is the real verifier (fail closed); None disables it (F06 behaviour).
        self.verifier = DeliveredVerifier(store, publisher, adapter_factory) if verifier is _DEFAULT else verifier
        if publication_archive is not None and self.verifier is None:
            raise ValueError('publication archival requires delivered verification')
        self.publication_archive = publication_archive
        self.wide_beam = wide_beam
        # Disabled study: retained attempts stay readable and end with their revision; nothing is admitted.
        self.wide_beam_retained = None if wide_beam is not None else WideBeamAttempts.retained(store, clock=clock)
        self._archive_lock = threading.Lock()
        self.revision_store = RevisionStore(store, clock=clock)
        self._tasks: dict[str, asyncio.Task] = {}
        self._runs: set[asyncio.Task] = set()
        self._grading: dict[str, tuple[asyncio.Task, asyncio.Task]] = {}
        self._pending_grade: set[str] = set()
        self._publication_commit = threading.Lock()
        self._close_task: asyncio.Task | None = None
        self._closing = False
        self._admitting: Counter = Counter()
        self._admit_lock = threading.Lock()
        self.last_settle_error: BaseException | None = None
        self.last_resource_error: BaseException | None = None  # wide-beam resource report only
        self.recover()

    # ------------------------------------------------------------------ seams

    def _record_drained(self, exc: BaseException) -> None:
        """A drained task failed after cancellation: keep it as a diagnostic, never as the outcome."""
        self.last_settle_error = exc

    def _crash_point(self, name: str) -> None:
        """Crash-injection seam. A no-op unless a test overrides it (names in _CRASH_POINTS)."""
        return None

    def recover(self) -> None:
        """Startup reconciliation (D12). One pass, bounded by the row count; runs in the constructor, after
        the JobController (and so the publisher) already recovered: every job is terminal by now.

        1. Fail closed: every program head must be a published revision of that program (RuntimeError,
           nothing modified, otherwise).
        2. A staged revision whose journal holds an admit_intent was interrupted between intent and link
           (a job may exist that no revision references): staged -> failed, reason 'interrupted', journaled
           as ONE 'recovered' entry. A staged revision without an intent stays staged.
        3. A running revision settles through the normal D6 transaction after a FULL publisher.validate of
           its bundle (outside the transaction): CAS roll-forward to published, conflict when the head
           moved, else cancelled/rejected/failed. A 'recovered' entry follows the terminal entry.

        Never starts native work, never admits, never extends any expiry."""
        rs = self.revision_store
        with self.store.transaction() as db:
            for program in db.execute('SELECT id, head FROM programs WHERE head IS NOT NULL ORDER BY id').fetchall():
                got = rs.get(db, program['head'])
                if got is None or got[0].program_id != program['id'] or got[0].state != 'published':
                    raise RuntimeError('Program head does not point to a published revision of that program')
            pending = rs.staged_or_running(db)
            intents = {row[0] for row in db.execute(
                "SELECT DISTINCT revision_id FROM program_journal WHERE event='admit_intent'").fetchall()}
        if self.wide_beam is not None:
            self.wide_beam.recover()
        elif self.wide_beam_retained is not None:
            self.wide_beam_retained.recover()
        for rev in pending:
            if rev.state == 'staged':
                if is_wide_beam(rev):
                    self._recover_staged_wide_beam(rev.revision_id)
                elif rev.revision_id in intents:
                    with self.store.transaction() as db:
                        failed = self._evolve(rev, state='failed', reason='interrupted')
                        rs.transition(db, failed, expected_state='staged', event='recovered',
                                      detail={'reason': 'interrupted'})
                continue
            problem = None
            with self.store.transaction() as db:
                row = db.execute('SELECT record FROM jobs WHERE id=?', (rev.job_id,)).fetchone()
            run = None
            if row is not None:
                try:
                    run = parse_run(row['record'])
                except ValueError:
                    run = None
            if (run is not None and _built_for_publication(rev, run)
                    and getattr(run, 'bundle', None) is not None):
                try:
                    self.publisher.validate(rev.job_id, run.bundle)  # full digest check, outside any transaction
                except Exception:
                    problem = 'artifacts_invalid'
            self.settle(rev.revision_id, recovered=True, validation_problem=problem)

    def _recover_staged_wide_beam(self, revision_id) -> None:
        rs = self.revision_store
        with self.store.transaction() as db:
            rev, cancel, _ = rs.get(db, revision_id)
            if rev.state != 'staged':
                return
            attempts = self.wide_beam or self.wide_beam_retained
            got = None if attempts is None else attempts.latest(db, revision_id)
            if cancel or (got and got[0].state == 'cancelled'):
                new = self._evolve(rev, state='cancelled', reason='cancelled')
            elif got and got[0].state == 'interrupted':
                new = self._evolve(rev, state='failed', reason='wide_beam_interrupted')
            else:
                return
            rs.transition(db, new, expected_state='staged', event='recovered', detail={'reason': new.reason})
            self._settle_attempt(db, new)

    # ------------------------------------------------------------------ helpers

    def _now(self) -> datetime:
        return _utc(self.clock())

    def _evolve(self, rev: ProgramRevision, **changes) -> ProgramRevision:
        return ProgramRevision.model_validate(dict(rev.model_dump(), updated_at=max(self._now(), rev.updated_at), **changes))

    def _owned_program(self, db, program_id, client):
        row = self.revision_store.program(db, program_id) if type(program_id) is str else None
        if row is None or row['client'] != client:
            raise KeyError('Unknown program')
        return row

    def _load(self, db, revision_id, client):
        """(revision, cancel flag, payload or None); KeyError for an unknown or foreign revision."""
        got = self.revision_store.get(db, revision_id) if type(revision_id) is str else None
        if got is None:
            raise KeyError('Unknown revision')
        program = self.revision_store.program(db, got[0].program_id)
        if program is None or program['client'] != client:
            raise KeyError('Unknown revision')
        return got

    def _gate(self, db, revision_id, client):
        """Common pre-admit check inside the caller's transaction.

        Returns (result, loaded). ``result`` is not None when run must stop and return it: the record
        itself (not staged, or cancel requested) or a stale_parent refusal after a staged -> conflict CAS."""
        loaded = self._load(db, revision_id, client)
        rev, cancel, _ = loaded
        if rev.state != 'staged' or cancel:
            return rev, loaded
        head = self.revision_store.program(db, rev.program_id)['head']
        if head != rev.parent:
            moved = self._evolve(rev, state='conflict', reason='stale_parent')
            if self.revision_store.transition(db, moved, expected_state='staged', event='conflict',
                                              detail={'reason': 'stale_parent'}):
                self._settle_attempt(db, moved)
                return RevisionRefusal(('stale_parent',)), loaded
            return self.revision_store.get(db, revision_id)[0], loaded
        return None, loaded

    def _settle_attempt(self, db, revision):
        attempts = self.wide_beam or self.wide_beam_retained
        if attempts is not None and is_wide_beam(revision):
            attempts.settled(db, revision)

    # ------------------------------------------------------------------ programs and staging

    def create_program(self, client: str) -> str:
        with self.store.transaction() as db:
            return self.revision_store.create_program(db, client)

    def expire_staged(self, now, *, ttl_seconds=None) -> int:
        """F08 D10 (K47): fail every staged revision whose review can no longer be finalized or run.

        A staged row moves to failed (reason 'review_expired', journal event 'failed') in one
        transaction when its draft is missing or tombstoned, or when its age is at least the draft
        retention (``ttl_seconds``; the configured draft TTL by default). Rows being admitted by a
        run() in flight (``_admitting``) are skipped. Never probes, admits or touches a job. Returns the
        number of rows failed."""
        if ttl_seconds is None:
            import config
            ttl_seconds = config.ENGINEERING_DRAFT_TTL_SECONDS
        rs = self.revision_store
        failed_count = 0
        with self.store.transaction() as db:
            rows = db.execute("SELECT id, created FROM program_revisions WHERE state='staged' "
                              'ORDER BY created, id').fetchall()
            for row in rows:
                revision_id = row['id']
                with self._admit_lock:
                    in_flight = self._admitting.get(revision_id, 0) > 0
                if in_flight:
                    continue
                try:
                    got = rs.get(db, revision_id)
                except RuntimeError:
                    continue  # an altered row is reported by the reads that touch it, not here
                if got is None or got[0].state != 'staged':
                    continue
                rev = got[0]
                if row['created'] + ttl_seconds > now:
                    draft = db.execute('SELECT record FROM drafts WHERE id=?', (rev.draft_id,)).fetchone()
                    if draft is not None and draft[0] != TOMBSTONE:
                        continue
                failed = self._evolve(rev, state='failed', reason='review_expired')
                if rs.transition(db, failed, expected_state='staged', event='failed',
                                 detail={'reason': 'review_expired'}):
                    self._settle_attempt(db, failed)
                    failed_count += 1
        return failed_count

    async def stage(self, program_id, source, *, source_id, expected_parent, client):
        """Compile, plan, lock and open a review, then stage one revision.

        A stale parent or capacity refusal is decided in a first transaction, before any compile, probe
        or draft, so it writes nothing at all. ReverieError propagates unchanged and PlanRefusal is returned;
        neither writes anything. The final insert repeats the parent CAS: a race lost there returns the
        refusal and leaves the freshly opened draft orphaned, which expires under the existing draft
        retention (nothing else references it)."""
        return await self._stage(program_id, source, source_id=source_id, expected_parent=expected_parent,
                                 client=client, kind='edit', derived_from=None)

    async def _stage(self, program_id, source, *, source_id, expected_parent, client, kind, derived_from):
        """Shared staging path of stage() (kind 'edit') and rebuild() (kind 'rebuild')."""
        if not isinstance(source_id, str) or not source_id:
            raise ValueError('source_id is required')
        rs = self.revision_store
        with self.store.transaction() as db:
            rs.compact(db, now=self.clock())
            program = self._owned_program(db, program_id, client)
            if program['head'] != expected_parent:
                return RevisionRefusal(('stale_parent',))
            refusal = rs._capacity(db, program_id, staged=True, payload_bytes=0)
            if refusal is not None:
                return refusal
            parent = self._load(db, expected_parent, client)[0] if expected_parent else None
        compiled = await asyncio.to_thread(compile_source, source, source_id=source_id)
        if kind == 'edit' and parent is not None and 'editable_plate' in (parent.lock.capability_id,
                                                                          compiled.ir.capability.id):
            if parent.fixed_requirements_sha256 != compiled.brief_content.fixed_requirements_sha256:
                return RevisionRefusal(('requirements_changed',))
        if kind == 'edit' and parent is not None:
            before, after = parent.lock.backend_lock.backend, compiled.ir.execution.backend
            if before != after and 'mirum-native' in (before, after):
                # An edit never switches a program into or out of the native kernel.
                return RevisionRefusal(('backend_changed',))
        text = source if isinstance(source, str) else bytes(source).decode('utf-8')
        adapter = adapter_for_program(self.adapter_factory, compiled)
        plan = plan_program(compiled, mode='native', adapter_factory=lambda _backend, **kwargs: adapter)
        if isinstance(plan, PlanRefusal):
            return plan
        lock = await lock_program(plan, adapter=adapter)
        if isinstance(lock, PlanRefusal):
            return lock
        payload = build_payload(source_id, text, compiled.ir, lock)
        review = open_review(plan, lock, self.briefs)
        revision_id = uuid.uuid4().hex
        now = self._now()
        revision = ProgramRevision(
            revision_id=revision_id, program_id=program_id, parent=expected_parent, kind=kind,
            derived_from=derived_from, evidence_revision_id=revision_id, state='staged', source_sha256=compiled.source_sha256,
            semantic_sha256=compiled.semantic_sha256, brief_sha256=review.brief_sha256,
            fixed_requirements_sha256=compiled.brief_content.fixed_requirements_sha256,
            lock_sha256=review.lock_sha256, lock=lock, draft_id=review.draft_id,
            draft_revision=review.draft_revision, created_at=now, updated_at=now)
        with self.store.transaction() as db:
            rs.compact(db, now=self.clock())
            self._owned_program(db, program_id, client)
            refusal = rs.insert_staged(db, revision, payload, expected_parent=expected_parent)
        return revision if refusal is None else refusal

    # ------------------------------------------------------------------ run

    async def run(self, revision_id, brief_id, *, client):
        if self._close_task is not None:
            raise RuntimeError('Revision service is closed')
        work = asyncio.create_task(self._run(revision_id, brief_id, client=client))
        self._runs.add(work)
        try:
            return await _await_owned(work, cancel=True, record=self._record_drained)
        finally:
            self._runs.discard(work)

    async def _run(self, revision_id, brief_id, *, client):
        rs = self.revision_store
        with self.store.transaction() as db:
            rs.compact(db, now=self.clock())
            stop, (rev, _cancel, payload) = self._gate(db, revision_id, client)
        if stop is not None:
            if (is_wide_beam(rev) and rev.brief_id is not None and rev.brief_id != brief_id):
                return AttemptRefusal('idempotency_conflict')
            return stop
        wide = is_wide_beam(rev)
        if wide and self.wide_beam is None:
            return AttemptRefusal('wide_beam_unavailable')
        if payload is None:
            return RevisionRefusal(('history_expired',))
        try:
            self.briefs.repository.read(rev.draft_id)
        except (ArtifactExpired, KeyError):
            return RevisionRefusal(('review_expired',))
        try:
            self.briefs.read_brief(brief_id)
        except ArtifactExpired:
            return RevisionRefusal(('review_expired',))
        except KeyError:
            pass  # an unknown brief id is reported by authorize_run as not_finalized
        try:
            compiled = await asyncio.to_thread(compile_source, payload.source, source_id=payload.source_id)
        except ReverieError as exc:
            # A deadline is not evidence of tampering. Never admit on an incomplete compile.
            if exc.diagnostic.code == 'MEL-S018' and source_sha256(payload.source) == rev.source_sha256:
                return PlanRefusal('unavailable', ('deadline_exceeded',))
            return RevisionRefusal(('record_altered',))
        if compiled.source_sha256 != rev.source_sha256 or compiled.semantic_sha256 != rev.semantic_sha256:
            return RevisionRefusal(('record_altered',))
        try:
            review = ProgramReview(
                draft_id=rev.draft_id, draft_revision=rev.draft_revision, brief_sha256=rev.brief_sha256,
                semantic_sha256=rev.semantic_sha256, lock=rev.lock, lock_sha256=rev.lock_sha256,
                source_sha256=rev.source_sha256)
        except ValueError:
            return RevisionRefusal(('record_altered',))
        adapter = adapter_for_program(self.adapter_factory, compiled)
        auth = await authorize_run(review, compiled, self.briefs, brief_id, adapter=adapter)
        if isinstance(auth, PlanRefusal):
            return auth

        # The probe above awaited: re-check state, cancel flag and parent, then journal the intent.
        key = (WIDE_BEAM_JOB_KEY_PREFIX if wide else 'program-revision:') + revision_id
        with self.store.transaction() as db:
            stop, (rev, _cancel, _payload) = self._gate(db, revision_id, client)
            if stop is not None:
                if wide and rev.brief_id is not None and rev.brief_id != brief_id:
                    return AttemptRefusal('idempotency_conflict')
                return stop
            if wide:
                attempt = self.wide_beam.admit(db, rev, request_id=key, brief_id=brief_id)
                if isinstance(attempt, AttemptRefusal):
                    return attempt
                if attempt.state != 'admitted':
                    return AttemptRefusal(attempt.reason or 'attempt_unavailable')
            with self._admit_lock:
                if wide and self._admitting.get(revision_id):
                    return rev
                rs.append_journal(db, rev.program_id, revision_id, 'admit_intent', {'brief_id': brief_id})
                self._admitting[revision_id] += 1
        try:
            if wide:
                try:
                    refusal = await self._settings_gate(revision_id, attempt, client)
                except (asyncio.CancelledError, Exception):
                    # No job thread exists yet. Release the durable reservation.
                    with self.store.transaction() as db:
                        self.wide_beam.release_admission(db, revision_id)
                    raise
                if refusal is not None:
                    return refusal
            # A wide-beam job key names one attempt. JobController.admit replays any job already
            # persisted under a key, including one cancelled by a shutdown during admission; a
            # rerun under a revision-wide key would link that cancelled job. A duplicate request
            # returns the same active attempt and so still replays its own job.
            job_key = key + ':' + attempt.attempt_id if wide else key
            work = asyncio.create_task(self._admit_link_start(rev, brief_id, client, key=job_key))
            # The admission thread can already own a native slot. Finish linking or release it.
            return await _await_owned(work, record=self._record_drained)
        finally:
            with self._admit_lock:
                self._admitting[revision_id] -= 1
                if self._admitting[revision_id] <= 0:
                    del self._admitting[revision_id]

    async def _settings_gate(self, revision_id, attempt, client):
        """Refuse before native job admission when the consumed solver settings disagree with the reviewed case.

        Graders without a settings probe (synthetic test graders) are not gated here; their grade path is not
        native. Any probe outcome other than 'ok', including an unavailable runtime, fails closed."""
        probe = getattr(self.wide_beam.grader, 'probe_settings', None)
        if probe is None and self.wide_beam.synthetic_grader:
            return None
        from process_runner import process_owner
        token = process_owner.set(getattr(self.jobs, 'process_owner', None))
        try:
            result = (await probe() if probe is not None else
                      {'outcome': 'settings_unavailable', 'reason': 'no_settings_probe'})
            outcome, reason = result.get('outcome'), result.get('reason')
        except Exception as exc:  # the settings stage could not establish agreement
            result, outcome, reason = {}, 'grader_failure', f'settings_probe: {type(exc).__name__}'
        finally:
            process_owner.reset(token)
        # The refusal names the method that reported the settings; None when the probe itself failed.
        versions = {key: value if isinstance(value := result.get(key), str) else None
                    for key in ('adapter_version', 'solver_version')} if isinstance(result, dict) else {}
        if settings_check_sha256(result) is None:
            result, outcome, reason = {}, 'settings_mismatch', 'settings_check'
        if outcome == 'ok':
            check = result.get('settings_check')
            if result.get('reviewed_case_sha256') != attempt.case_sha256:
                outcome, reason = 'case_mismatch', 'reviewed_case_sha256'
            elif (not isinstance(check, dict) or check.get('passed') is not True or check.get('mismatches') != []
                  or not self.wide_beam.settings_agree(check, attempt)):
                outcome, reason = 'settings_mismatch', 'settings_check'
            else:
                with self.store.transaction() as db:
                    stop, _ = self._gate(db, revision_id, client)
                    current = self.wide_beam.latest(db, revision_id)
                    if stop is not None:
                        return stop
                    if (current is None or current[1] or current[0].attempt_id != attempt.attempt_id
                            or current[0].state != 'admitted'):
                        return AttemptRefusal('attempt_unavailable')
                    self.wide_beam.record_settings_check(db, current[0], result)
                return None
        outcome = outcome if isinstance(outcome, str) and outcome else 'grader_failure'
        detail = {'outcome': outcome, 'reason': reason, 'reviewed_case_sha256': result.get('reviewed_case_sha256'),
                  'settings_check': result.get('settings_check'), **versions}
        with self.store.transaction() as db:
            stop, _ = self._gate(db, revision_id, client)
            if stop is not None:
                return stop
            current = self.wide_beam.latest(db, revision_id)
            if (current is None or current[1] or current[0].attempt_id != attempt.attempt_id
                    or current[0].state != 'admitted'):
                return AttemptRefusal('attempt_unavailable')
            self.wide_beam.refuse_settings(db, revision_id, outcome, detail)
        return AttemptRefusal(outcome, reason)

    async def _admit_link_start(self, rev, brief_id, client, *, key):
        rs = self.revision_store
        revision_id = rev.revision_id
        # AdmissionBusy and the like propagate: the revision stays staged.
        # Only mirum-native carries a backend into the job controller (it routes by capability and backend);
        # every other backend keeps the unchanged call.
        extra = {'backend': 'mirum-native'} if rev.lock.backend_lock.backend == 'mirum-native' else {}
        wide = is_wide_beam(rev)
        try:
            admitted = await asyncio.to_thread(self.jobs.admit, brief_id, key, client, **extra)
        except Exception:
            if wide:
                with self.store.transaction() as db:
                    self.wide_beam.release_admission(db, revision_id)
            raise
        holds_slot = admitted.owner is not None
        if self._close_task is not None:
            try:
                if holds_slot:
                    try:
                        self._release_slot(admitted)
                    finally:
                        await self.jobs.wait(admitted.job.job_id)
            finally:
                if wide:
                    with self.store.transaction() as db:
                        self.wide_beam.release_admission(db, revision_id)
            return rev
        started = False
        try:
            self._crash_point('after_admit_before_link')
            job_id = admitted.job.job_id
            flagged = False
            linked = None
            with self.store.transaction() as db:
                stop, loaded = self._gate(db, revision_id, client) if wide else (
                    None, self._load(db, revision_id, client))
                current, cancel, _ = loaded
                flagged = cancel
                if stop is None and current.state == 'staged':
                    new = self._evolve(current, state='running', job_id=job_id, brief_id=brief_id)
                    if rs.transition(db, new, expected_state='staged', event='linked', detail={'job_id': job_id}):
                        linked = new
                if linked is None:
                    current = rs.get(db, revision_id)[0]
            if linked is None:
                # Another caller linked (same idempotent job) or the revision left staged meanwhile.
                if holds_slot:
                    started = True
                    if current.job_id == job_id and current.state == 'running':
                        self.jobs.start(admitted)
                        self._own_settle(revision_id, job_id)
                    else:
                        self._release_slot(admitted)
                return current
            if flagged:
                # D13: link anyway, then cancel and start so the native slot is released.
                self.jobs.cancel(job_id)
            self._crash_point('after_link_before_start')
            started = True
            self.jobs.start(admitted)
            self._own_settle(revision_id, job_id)
            return linked
        except BaseException:
            if holds_slot and not started:
                self._release_slot(admitted)
            raise

    def _release_slot(self, admitted) -> None:
        """Cancel an admitted job and start it so its task ends and the native slot is released."""
        try:
            try:
                self.jobs.cancel(admitted.job.job_id)
            except KeyError:
                pass
        finally:
            try:
                self.jobs.start(admitted)
            except Exception:
                pass  # start() already released the slot on failure

    def _own_settle(self, revision_id, job_id) -> None:
        if self._close_task is not None:
            return
        existing = self._tasks.get(revision_id)
        if existing is not None and not existing.done():
            return
        self._pending_grade.add(revision_id)
        self._tasks[revision_id] = asyncio.create_task(self._settle_when_done(revision_id, job_id))

    async def _settle_when_done(self, revision_id, job_id) -> None:
        try:
            try:
                await self.jobs.wait(job_id)
                await self._grade_wide_beam(revision_id)
            finally:
                self._pending_grade.discard(revision_id)
            with self.store.transaction() as db:
                record = self.revision_store.get(db, revision_id)
                wide = record is not None and is_wide_beam(record[0])
            if self.verifier is not None and not wide:
                try:
                    await self._verify_if_accepted(revision_id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # settle still runs and fails closed (delivered_unverified)
                    self.last_settle_error = exc
            if self.publication_archive is None:
                self.settle(revision_id)
            else:
                await _await_owned(asyncio.create_task(asyncio.to_thread(self.settle, revision_id)),
                                   record=self._record_drained)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the revision stays running; recovery (task 5) or a later settle finishes it
            self.last_settle_error = exc

    def _release_reservation(self, revision) -> None:
        """A settled wide-beam revision no longer needs the run budget its job held through the solve."""
        release = getattr(self.jobs, 'release_reservation', None)
        if (release is None or revision.job_id is None or revision.state in ('staged', 'running')
                or not is_wide_beam(revision)):
            return
        try:
            release(revision.job_id)
        except Exception as exc:  # the settlement stands; startup recovery releases what is left
            self.last_settle_error = exc

    def _remaining_study_time(self, attempt):
        budget = min(420.0, getattr(self.jobs, 'seconds', 420.0))
        elapsed = self.clock() - attempt.created_at
        return budget - elapsed if elapsed >= 0 else 0.0

    async def _grade_wide_beam(self, revision_id) -> None:
        if self.wide_beam is None or self._close_task is not None or revision_id in self._grading:
            return
        work = asyncio.create_task(self._grade_wide_beam_work(revision_id))
        self._grading[revision_id] = work, asyncio.current_task()
        try:
            await _await_owned(work, cancel=True, record=self._record_drained)
        finally:
            del self._grading[revision_id]

    async def _grade_wide_beam_work(self, revision_id) -> None:
        attempts = self.wide_beam
        with self.store.transaction() as db:
            rev, cancel, _payload, run = self._settle_inputs(db, revision_id)
            if (not is_wide_beam(rev) or rev.state != 'running' or cancel or not run
                    or not _built_for_publication(rev, run)
                    or self._acceptance_problem(rev, run) is not None):
                return
            got = attempts.latest(db, revision_id)
            if got is None or got[1] or got[0].state != 'admitted':
                return
            attempt = got[0]
            bundle = run.bundle
        # Attempt-local resource report (H3 section 12). Instrumentation never decides or blocks the grade.
        from .wide_beam_resources import AttemptResources, current_resources, stage
        try:
            resources = AttemptResources(attempt.attempt_id, revision_id,
                                         min(420.0, getattr(self.jobs, 'seconds', 420.0)),
                                         attempts.work_root, attempts.archive)
        except Exception as exc:
            self.last_resource_error, resources = exc, None
        resource_token = current_resources.set(resources)
        facts = {'native_slot_busy': False, 'outcome': 'not_started', 'run': run}
        try:
            await self._grade_wide_beam_admitted(rev, attempt, bundle, facts, stage)
        finally:
            current_resources.reset(resource_token)
            if resources is not None:
                self._finish_resources(resources, rev, attempt, bundle, facts)

    async def _grade_wide_beam_admitted(self, rev, attempt, bundle, facts, stage) -> None:
        attempts = self.wide_beam
        revision_id = rev.revision_id
        try:
            with stage('read_step'):
                work = asyncio.create_task(asyncio.to_thread(self._read_candidate_step, rev.job_id, bundle))
                step = await _await_owned(work, record=self._record_drained)
        except (KeyError, ValueError, OSError) as exc:
            self._stage_failed(attempt, 'read_step', exc, facts, reason='step_unavailable')
            return
        except Exception as exc:
            self._stage_failed(attempt, 'read_step', exc, facts)
            return
        from ..admission import native_slot, AdmissionBusy
        owner = object()
        try:
            native_slot.claim(owner)
        except AdmissionBusy:
            with self.store.transaction() as db:
                attempts.release_admission(db, revision_id, reason='native_capacity_busy')
            facts.update(native_slot_busy=True, outcome='native_capacity_busy')
            return
        # Scoring, raw audit and delivered reread run after the build task, so
        # inherit its durable volume owner explicitly for startup reaping.
        from process_runner import process_owner
        token = process_owner.set(getattr(self.jobs, 'process_owner', None))
        try:
            remaining = self._remaining_study_time(attempt)
            if remaining <= 0:
                raise asyncio.TimeoutError('deadline before grading')
            facts['outcome'] = 'grading'
            with stage('grade'):
                result = await asyncio.wait_for(
                    attempts.execute(attempt.attempt_id, step, job_id=rev.job_id), remaining)
            # A refusal (for example a cancelled lease) recorded no grade.
            facts['outcome'] = result.reason if isinstance(result, AttemptRefusal) else 'graded'
            if self.verifier is not None and not isinstance(result, AttemptRefusal):
                try:
                    with stage('reread', worker=True):
                        await asyncio.wait_for(self._verify_if_accepted(revision_id),
                                               self._remaining_study_time(attempt))
                except Exception as exc:
                    self.last_settle_error = exc
        except asyncio.TimeoutError as exc:
            before_grade = facts['outcome'] == 'not_started'
            self._stage_failed(attempt, 'deadline', exc, facts, reason='deadline')
            if before_grade:
                # Keep the durable deadline reason; distinguish admission expiry in telemetry.
                facts['outcome'] = 'deadline_before_grade'
        except asyncio.CancelledError:
            facts['outcome'] = 'cancelled'
            raise
        except Exception as exc:
            self._stage_failed(attempt, 'grade', exc, facts)
        finally:
            process_owner.reset(token)
            native_slot.release(owner)

    def _stage_failed(self, attempt, stage_name, exc, facts, *, reason='stage_failed') -> None:
        """Record a failed grading stage so settlement can finish the revision in this process.

        Without the diagnostic the original failure propagates and the revision stays running
        for startup recovery, as after a crash.
        """
        facts['outcome'] = reason
        self.last_settle_error = exc
        runtime = {'pid': os.getpid(), 'owner': getattr(self.jobs, 'process_owner', None),
                   'grader': type(self.wide_beam.grader).__name__}
        try:
            self.wide_beam.record_stage_failure(attempt.attempt_id, stage=stage_name, error=exc,
                                                runtime=runtime, reason=reason)
        except Exception as diagnostic:
            raise exc from diagnostic

    @staticmethod
    def _accounting(resources, attempt, run):
        """Seconds of the one attempt budget by kind of work; None where a kind did not run."""
        wall = {row['stage']: row.get('wall_seconds') for row in resources.stages}
        created, built = (None if stamp is None else stamp.timestamp()
                          for stamp in (getattr(run, 'created_at', None), getattr(run, 'updated_at', None)))
        return {'settings': None if created is None else created - attempt.created_at,
                'generator': None if created is None or built is None else built - created,
                'transport': wall.get('read_step'), 'score': wall.get('score'), 'audit': wall.get('audit'),
                'archive': wall.get('archive'), 'reread': wall.get('reread')}

    def _finish_resources(self, resources, rev, attempt, bundle, facts) -> None:
        """Log one resource report per admitted attempt. Instrumentation never changes the outcome."""
        report = {'state': None, 'reason': None, 'job_id': rev.job_id, 'grade_outcome': facts.get('outcome'),
                  'native_slot_busy': facts.get('native_slot_busy', False),
                  'bundle_bytes': getattr(bundle, 'stored_bytes', None), 'archive_bytes': None,
                  'job_reserved_bytes': None}
        incomplete = False

        def reserved():
            with self.store.transaction() as db:
                try:
                    row = db.execute('SELECT reserved FROM jobs WHERE id=?', (rev.job_id,)).fetchone()
                except sqlite3.OperationalError as exc:
                    if 'no such column' not in str(exc):
                        raise
                    row = None  # host stores without a reservation column
            return None if row is None else row[0]

        for name, read in (
                ('admitted_concurrency', lambda: CAPABILITY.resources.active_jobs),
                ('job_reserved_bytes', reserved),
                # The time that stops the attempt: counted from its admission, not from the start of grading.
                ('budget_remaining_seconds', lambda: self._remaining_study_time(attempt)),
                ('admission_age_seconds', lambda: self.clock() - attempt.created_at),
                ('accounting_seconds', lambda: self._accounting(resources, attempt, facts.get('run')))):
            report[name] = None
            try:
                report[name] = read()
            except Exception as exc:  # one unreadable field never drops another
                self.last_resource_error, incomplete = exc, True
        try:
            with self.store.transaction() as db:
                got = self.wide_beam.latest(db, rev.revision_id)
            latest = None if got is None or got[0].attempt_id != attempt.attempt_id else got[0]
            if latest is not None:
                report.update(state=latest.state, reason=latest.reason)
                report['archive_bytes'] = None if latest.archive is None else latest.archive.bytes
        except Exception as exc:  # never mask the grading outcome
            self.last_resource_error = exc
            incomplete = True
        if incomplete:
            report['reason'] = 'resource_report_incomplete'
        try:
            resources.finish(**report)
        except Exception as exc:
            self.last_resource_error = exc

    def _read_candidate_step(self, job_id, bundle):
        identity = bundle_step(bundle)
        if identity is None or not 0 < identity.bytes <= MAX_STEP_BYTES:
            raise ValueError('Missing or oversized candidate STEP')
        with self.publisher.lease(job_id, 'step', envelope=bundle) as download:
            data = download.file.read(identity.bytes + 1)
        if (sha256(data).hexdigest(), len(data)) != (identity.sha256, identity.bytes):
            raise ValueError('Candidate STEP identity changed')
        return data

    async def _verify_if_accepted(self, revision_id) -> None:
        """F07 D7: measure the delivered bytes of a committed accepted job, outside any transaction.

        A rejected, cancelled, unavailable, missing or unreadable job, a cancel request, a compacted or
        unreadable payload and a revision that is no longer running are never verified; settle then decides
        (a missing row fails closed through match_problem)."""
        with self.store.transaction() as db:
            got = self.revision_store.get(db, revision_id)
            if got is None or got[0].state != 'running' or got[1] or got[2] is None:
                return
            rev, _cancel, payload = got
            row = db.execute('SELECT record FROM jobs WHERE id=?', (rev.job_id,)).fetchone()
        if row is None:
            return
        try:
            run = parse_run(row['record'])
            ir = load_program_json(payload.ir_json)
        except ValueError:
            return
        if not _built_for_publication(rev, run) or getattr(run, 'bundle', None) is None:
            return
        if is_wide_beam(rev):
            with self.store.transaction() as db:
                if self.wide_beam is None or self.wide_beam.publication_problem(db, rev, run.bundle) is not None:
                    return
        await self.verifier.verify(rev, ir)

    async def wait(self, revision_id) -> None:
        """Await the owned settle task of a revision (tests, shutdown)."""
        task = self._tasks.get(revision_id)
        if task is not None:
            await asyncio.shield(task)

    # ------------------------------------------------------------------ settle

    def settle(self, revision_id, *, recovered=False, validation_problem=None) -> ProgramRevision:
        """Finish a terminal job with a single transactional head move.

        When archival is configured, save a prospective publication outside the write
        transaction. Recheck the exact record and verification evidence at promotion.
        Both normal execution and startup recovery use this path.
        """
        with self._archive_lock if self.publication_archive is not None else nullcontext():
            while True:
                with self.store.transaction() as db:
                    rev, cancel, payload, run = self._settle_inputs(db, revision_id)
                    attempt = self._attempt_row(db, rev)
                    if rev.state != 'running' or self._defer_settle(rev, cancel, run, attempt):
                        return rev
                    capture = self._prepare_archive(db, rev, cancel, payload, run, validation_problem)
                try:
                    archived = self._save_archive(capture)
                    result = self._settle(revision_id, recovered, validation_problem, archived, attempt)
                    if result is not _ATTEMPT_CHANGED:
                        self._release_reservation(result)
                        return result
                finally:
                    if capture is not None:
                        self._discard_uncommitted(capture[0])

    def _attempt_row(self, db, rev):
        if rev.state == 'running' and is_wide_beam(rev) and self.wide_beam is not None:
            return self.wide_beam.latest(db, rev.revision_id)
        return None

    def _defer_settle(self, rev, cancel, run, attempt):
        if not is_wide_beam(rev):
            return False
        if self._closing:
            return True
        if cancel or not run or not _built_for_publication(rev, run):
            return False
        if attempt is not None and (attempt[1] or attempt[0].state == 'cancelled'):
            return False
        rid = rev.revision_id
        with self._admit_lock:
            admitting = rid in self._admitting
        return ((admitting and rid not in self._tasks) or rid in self._pending_grade or rid in self._grading
                or (attempt is not None and self.wide_beam.is_working(attempt[0].attempt_id)))

    def _settle_inputs(self, db, revision_id):
        got = self.revision_store.get(db, revision_id) if type(revision_id) is str else None
        if got is None:
            raise KeyError('Unknown revision')
        rev, cancel, payload = got
        run = None
        if rev.state == 'running':
            row = db.execute('SELECT record, brief FROM jobs WHERE id=?', (rev.job_id,)).fetchone()
            if row is not None:
                try:
                    if is_wide_beam(rev) and row['brief'] != rev.brief_id:
                        raise ValueError('Private build belongs to another brief')
                    run = parse_run(row['record'])
                except (KeyError, ValueError, TypeError):
                    run = False
        return rev, cancel, payload, run

    def _start_download_window(self, db, job_id):
        """The download window runs from publication, not from the earlier moment the bundle was stored.

        Same transaction as the head move. A restore or a repeated settlement never comes here."""
        until = self.clock() + CAPABILITY.resources.bundle_retention_seconds
        db.execute('UPDATE publications SET expires=? WHERE job=?', (until, job_id))
        db.execute('UPDATE jobs SET expires=? WHERE id=?', (until, job_id))

    def _prepare_archive(self, db, rev, cancel, payload, run, validation_problem):
        if (self.publication_archive is None or cancel or payload is None or not run
                or not _built_for_publication(rev, run)):
            return None
        program = self.revision_store.program(db, rev.program_id)
        if program['head'] != rev.parent:
            return None
        problem, evidence = self._verified_publication(db, rev, run, validation_problem)
        if problem is not None:
            return None
        preview = published_revision(rev, program['head_seq'] + 1, run.bundle, max(self._now(), rev.updated_at))
        return preview, payload, evidence

    def _save_archive(self, capture):
        if capture is None:
            return None
        preview, payload, evidence = capture
        try:
            self.publication_archive.save(preview, payload, evidence, self.publisher)
        except (OSError, KeyError, ValueError) as exc:
            self.last_settle_error = exc
            return None
        return preview, evidence_sha256(evidence)

    def _discard_uncommitted(self, preview):
        try:
            with self.store.transaction() as db:
                committed = self.revision_store.get(db, preview.revision_id)
            if committed is None or committed[0].state != 'published':
                self.publication_archive.discard(preview)
        except Exception as exc:
            self.last_settle_error = exc

    def _file_versions(self, attempt):
        # Single-owner local filesystem. Bind the outside-lock digest pass to
        # the final transaction without hashing solver outputs under SQLite.
        directories = [self.wide_beam.archive.root / attempt.archive.location]
        directory = getattr(self.publisher, 'directory', None)
        if directory is not None:
            directories.append(directory(attempt.job_id))
        stamps = []
        for folder in directories:
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError('missing evidence directory')
            for path in sorted(folder.iterdir()):
                if path.is_symlink() or not path.is_file():
                    raise ValueError('invalid evidence member')
                st = path.stat()
                stamps.append((path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        return tuple(stamps)

    def _unchanged(self, attempt, stamps):
        try:
            return self._file_versions(attempt) == stamps
        except (ValueError, OSError):
            return False

    def _validated_attempt(self, revision_id):
        # Hash after prospective publication copying, without holding the SQLite write lock.
        # Returns (attempt row, validated attempt or None, settlement reason or None).
        service = self.wide_beam
        if service is None:
            return None, None, None
        with self.store.transaction() as db:
            got = self.revision_store.get(db, revision_id)
            if not got or got[0].state != 'running' or not is_wide_beam(got[0]) or got[1]:
                return None, None, None
            row = service.latest(db, revision_id)
            if not row or row[1] or row[0].state != 'complete' or not row[0].archive or service.archive is None:
                return row, None, None
            attempt = row[0]
            _, _, _, run = self._settle_inputs(db, revision_id)
            if not run or not run.bundle:
                return row, None, None
        problem = None
        try:
            stamps = self._file_versions(attempt)
            problem = service.validate_archive(attempt)
            if problem is not None:
                problem = 'wide_beam_' + problem
            else:
                self.publisher.validate(attempt.job_id, run.bundle)
                self._read_candidate_step(attempt.job_id, run.bundle)
                return row, (attempt, stamps), None
        except (ValueError, OSError, KeyError) as exc:
            self.last_settle_error = exc
            problem = self._archive_fault(attempt) or 'artifacts_invalid'
        return row, None, problem

    def _archive_fault(self, attempt) -> str | None:
        """Settlement reason for a missing or altered archive, without re-hashing its files."""
        problem = self.wide_beam.archive.check(attempt.archive)
        return None if problem is None else 'wide_beam_' + problem

    def _settle(self, revision_id, recovered, validation_problem, archived, initial_attempt):
        checked, validated, archive_problem = ((None, None, None) if self._closing
                                               else self._validated_attempt(revision_id))
        try:
            # The store commits on context exit. Keep the publication gate held through that exit.
            with ExitStack() as commit, self.store.transaction() as db:
                rev, cancel, _payload, run = self._settle_inputs(db, revision_id)
                wide = is_wide_beam(rev)
                got = self._attempt_row(db, rev)
                if rev.state != 'running' or self._defer_settle(rev, cancel, run, got):
                    return rev
                if got is not None:
                    cancel = cancel or got[1] or got[0].state == 'cancelled'
                    if not cancel and got[0].state == 'complete' and (got != checked or got != initial_attempt):
                        return _ATTEMPT_CHANGED
                    if not cancel and got[0].state == 'complete' and got[0].archive and not validated:
                        validation_problem = validation_problem or archive_problem or 'wide_beam_archive_missing'
                if run and run.lifecycle not in TERMINAL and not (cancel and wide):
                    return rev
                result = self._decide(db, rev, cancel, run, validation_problem, archived, validated)
                self._settle_attempt(db, result)
                if recovered:
                    self.revision_store.append_journal(db, result.program_id, result.revision_id,
                                                       'recovered', {'state': result.state})
                self._crash_point('before_settle_commit')
                if wide and result.state == 'published':
                    commit.enter_context(self._publication_commit)
                    if self._close_task is not None or self._closing:
                        raise _ShutdownBeforePublication
                return result
        except _ShutdownBeforePublication:
            return rev

    def _decide(self, db, rev, cancel, run, validation_problem, archived, validated) -> ProgramRevision:
        rs = self.revision_store

        def finish(state, event, reason):
            # A cancel recorded since this transaction read the flag wins over every other unpublished end.
            if rs.get(db, rev.revision_id)[1]:
                state = event = reason = 'cancelled'
            new = self._evolve(rev, state=state, reason=reason)
            if not rs.transition(db, new, expected_state='running', event=event, detail={'reason': reason}):
                raise RuntimeError('Revision left running inside its own settle transaction')
            return new

        if cancel or (run and run.lifecycle.value == 'cancelled'):
            return finish('cancelled', 'cancelled', 'cancelled')
        if run is None:
            return finish('failed', 'failed', 'job_missing')
        if run is False:
            return finish('failed', 'failed', 'job_record_invalid')
        if _built_for_publication(rev, run):
            if is_wide_beam(rev) and rs.program(db, rev.program_id)['head'] != rev.parent:
                return finish('conflict', 'conflict', 'stale_parent')
            problem, evidence = self._verified_publication(db, rev, run, validation_problem)
            if problem is not None:
                return finish('failed', 'failed', problem)
            detail = {'job_id': rev.job_id}
            if evidence is not None:
                detail['evidence_hash'] = evidence_sha256(evidence)
            now = max(self._now(), rev.updated_at)
            if self.publication_archive is not None:
                program = rs.program(db, rev.program_id)
                if program['head'] != rev.parent:
                    return finish('conflict', 'conflict', 'stale_parent')
                if archived is None:
                    return finish('failed', 'failed', 'archive_unavailable')
                preview, evidence_hash = archived
                now = preview.updated_at
                if (preview != published_revision(rev, program['head_seq'] + 1, run.bundle, now)
                        or evidence_hash != detail['evidence_hash']):
                    return finish('failed', 'failed', 'archive_unavailable')
            savepoint = False
            if is_wide_beam(rev):
                if not validated:
                    return finish('failed', 'failed', 'wide_beam_archive_missing')
                if not self._unchanged(*validated):
                    return finish('failed', 'failed',
                                  self._archive_fault(validated[0]) or 'wide_beam_evidence_changed')
                if self._remaining_study_time(validated[0]) <= 0:
                    return finish('failed', 'failed', 'wide_beam_deadline')
                # An eligibility record exists only for a revision this transaction actually publishes.
                db.execute('SAVEPOINT wide_beam_eligibility')
                savepoint = True
                try:
                    digest = self.wide_beam.record_eligibility(db, validated[0], detail.get('evidence_hash'))
                except EligibilityRefused as refused:
                    # Fail closed in this transaction: a raise here would roll back and retry every settle.
                    db.execute('ROLLBACK TO wide_beam_eligibility')
                    db.execute('RELEASE wide_beam_eligibility')
                    return finish('failed', 'failed', refused.reason)
                if digest is not None:
                    detail[ELIGIBILITY_KEY] = digest
            promoted = rs.promote(db, rev, expected_head=rev.parent, bundle=run.bundle, now=now, detail=detail)
            # Read before the rollback: promote refuses a cancelled revision as well as a moved head.
            cancelled = promoted is None and rs.get(db, rev.revision_id)[1]
            if savepoint:
                if promoted is None:
                    db.execute('ROLLBACK TO wide_beam_eligibility')
                db.execute('RELEASE wide_beam_eligibility')
            if cancelled:
                return finish('cancelled', 'cancelled', 'cancelled')
            if promoted is None:
                return finish('conflict', 'conflict', 'stale_parent')
            self._start_download_window(db, rev.job_id)
            return promoted
        if run.lifecycle.value == 'completed' and run.outcome.value == 'rejected':
            return finish('rejected', 'rejected', 'rejected_by_policy')
        return finish('failed', 'failed', 'job_unavailable')

    def _verified_publication(self, db, rev, run, validation_problem):
        if is_wide_beam(rev) and self.wide_beam is not None:
            row = self.wide_beam.latest(db, rev.revision_id)
            if row and self._remaining_study_time(row[0]) <= 0:
                return 'wide_beam_deadline', None
        problem = self._acceptance_problem(rev, run) or validation_problem
        evidence = None
        if problem is None and is_wide_beam(rev):
            problem = ('wide_beam_unavailable' if self.wide_beam is None
                       else self.wide_beam.publication_problem(db, rev, run.bundle))
        if problem is None and self.verifier is not None:
            # The verified row must still match the job, bundle and current method version. Both scopes resolve
            # the version through the same call-time binding; a wide-beam row must also carry its own check.
            problem = self.verifier.evidence.match_problem(
                db, rev.revision_id, job_id=rev.job_id, bundle=run.bundle,
                method_version=delivered.method_version(), require_wide_beam_check=is_wide_beam(rev))
            if problem is None:
                evidence = self.verifier.evidence.get(db, rev.revision_id)
        return problem, evidence

    def _acceptance_problem(self, rev, run) -> str | None:
        bundle = getattr(run, 'bundle', None)
        if bundle is None:
            return 'no_bundle'
        if (is_wide_beam(rev) and getattr(run, 'job_id', None) != rev.job_id):
            return 'job_record_invalid'
        if (run.brief_sha256 != rev.brief_sha256
                or run.fixed_requirements_sha256 != rev.fixed_requirements_sha256):
            return 'brief_mismatch'
        try:
            self.publisher.quick_check(rev.job_id, bundle)
            expires = self.publisher.expires_at(rev.job_id)
        except (KeyError, ValueError, OSError):
            return 'publication_invalid'
        if not expires > self.clock():
            return 'artifacts_expired'
        return None

    # ------------------------------------------------------------------ cancel

    def _cancel_sync(self, revision_id, *, client) -> ProgramRevision:
        rs = self.revision_store
        job_id = None
        wide_result = None
        with self.store.transaction() as db:
            rev, _cancel, _ = self._load(db, revision_id, client)
            if rev.state not in ('staged', 'running'):
                return rev
            rs.set_cancel(db, revision_id)
            rs.append_journal(db, rev.program_id, revision_id, 'cancel_requested', {})
            if is_wide_beam(rev):
                attempts = self.wide_beam or self.wide_beam_retained
                if attempts is not None:
                    attempts.cancel_revision(db, revision_id)
                wide_result = self._evolve(rev, state='cancelled', reason='cancelled')
                rs.transition(db, wide_result, expected_state=rev.state, event='cancelled',
                              detail={'reason': 'cancelled'})
                self._settle_attempt(db, wide_result)
            else:
                with self._admit_lock:
                    in_flight = self._admitting.get(revision_id, 0) > 0
                if rev.state == 'staged' and not in_flight:
                    new = self._evolve(rev, state='cancelled', reason='cancelled')
                    rs.transition(db, new, expected_state='staged', event='cancelled', detail={'reason': 'cancelled'})
                    return new
            job_id = rev.job_id
        if wide_result is not None and self.wide_beam is not None:
            self.wide_beam.reap(revision_id)
        if job_id is not None:
            try:
                self.jobs.cancel(job_id)
            except KeyError:
                pass
            if wide_result is not None:
                return wide_result
            task = self._tasks.get(revision_id)
            if task is None or task.done():
                return self.settle(revision_id)
        if wide_result is not None:
            return wide_result
        with self.store.transaction() as db:
            return self._load(db, revision_id, client)[0]

    async def cancel(self, revision_id, *, client) -> ProgramRevision:
        """D13: durable cancel flag first; the owned settle task finishes a linked run."""
        return self._cancel_sync(revision_id, client=client)

    # ------------------------------------------------------------------ snapshot views

    def _artifacts(self, db, rev: ProgramRevision) -> str:
        if rev.state != 'published':
            return 'none'
        row = db.execute('SELECT j.expires AS jexp, p.expires AS pexp FROM jobs j '
                         'LEFT JOIN publications p ON p.job=j.id WHERE j.id=?', (rev.job_id,)).fetchone()
        if row is None or row['pexp'] is None:
            return 'missing'
        now = self.clock()
        if row['pexp'] <= now or (row['jexp'] is not None and row['jexp'] <= now):
            return 'expired'
        try:
            self.publisher.quick_check(rev.job_id, rev.bundle)
        except (KeyError, ValueError, OSError):
            return 'missing'
        return 'available'

    def _view(self, db, program_row, rev) -> RevisionView:
        return revision_view(rev, artifacts=self._artifacts(db, rev), is_current=program_row['head'] == rev.revision_id)

    def current(self, program_id, *, client):
        with self.store.transaction() as db:
            program = self._owned_program(db, program_id, client)
            if program['head'] is None:
                return None
            got = self.revision_store.get(db, program['head'])
            if got is None or got[0].program_id != program_id or got[0].state != 'published':
                raise RuntimeError('Program head does not point to a published revision')
            return self._view(db, program, got[0])

    def view(self, revision_id, *, client):
        with self.store.transaction() as db:
            rev = self._load(db, revision_id, client)[0]
            return self._view(db, self.revision_store.program(db, rev.program_id), rev)

    def evidence(self, revision_id, *, client):
        """The re-validated delivered-geometry record of a revision (resolved through its
        evidence_revision_id, so a restore shows its target's), or None when there is none or the gate is off.

        Client-checked exactly like view() (KeyError for an unknown or foreign revision). A stored row that
        fails validation raises RuntimeError, like the other snapshot reads of an altered record."""
        with self.store.transaction() as db:
            rev = self._load(db, revision_id, client)[0]
            if self.verifier is None:
                return None
            try:
                return self.verifier.evidence.get(db, rev.evidence_revision_id)
            except EvidenceRowInvalid as exc:
                raise RuntimeError('Program revision evidence is altered') from exc

    def history(self, program_id, *, client):
        with self.store.transaction() as db:
            self._owned_program(db, program_id, client)
            return self.revision_store.revisions(db, program_id)

    def journal(self, program_id, *, client):
        with self.store.transaction() as db:
            self._owned_program(db, program_id, client)
            return self.revision_store.journal(db, program_id)

    def open_artifact(self, revision_id, fmt, *, client):
        """Open one served file of THIS revision's own bundle under a lease (D7), never 'whatever is
        current'. Blocking (streams the digest of the file): callers run it off the event loop
        (asyncio.to_thread). The caller closes the returned Download."""
        with self.store.transaction() as db:
            rev = self._load(db, revision_id, client)[0]
        if rev.state == 'rejected' and rev.job_id is not None and not is_wide_beam(rev):
            formats = ('generator-report', 'report', 'attempts') if rev.lock.capability_id in (
                'equipment_bay', 'editable_plate', 'thermal_bar') else (
                'report', 'attempts')
            if fmt in formats:
                return self.publisher.open_lease(rev.job_id, fmt)
        if rev.state != 'published' or rev.job_id is None or rev.bundle is None:
            raise KeyError('Revision has no published artifacts')
        return self.publisher.open_lease(rev.job_id, fmt, envelope=rev.bundle)

    def source(self, revision_id, *, client):
        """F08 D11: the stored RevisionPayload of this revision's evidence revision (source text, IR and
        lock JSON), client-checked exactly like view() (KeyError for an unknown or foreign revision).

        None when the evidence revision is missing; RevisionRefusal(('history_expired',)) when its payload
        was compacted. Reads only (retention compaction aside, as in restore and rebuild)."""
        with self.store.transaction() as db:
            self.revision_store.compact(db, now=self.clock())
            rev = self._load(db, revision_id, client)[0]
            evidence = self._evidence_row(db, rev)
        if evidence is None:
            return None
        if evidence[2] is None:
            return RevisionRefusal(('history_expired',))
        return evidence[2]

    # ------------------------------------------------------------------ restore, rebuild, compare

    def _evidence_row(self, db, rev):
        """(evidence revision, cancel, payload) or None. The evidence revision holds the IR and source
        (restore rows have no payload of their own)."""
        got = self.revision_store.get(db, rev.evidence_revision_id)
        if got is None or got[0].program_id != rev.program_id:
            return None
        return got

    def _publication_state(self, db, rev):
        """None when the publication is present and unexpired, else the refusal reason."""
        row = db.execute('SELECT expires FROM publications WHERE job=?', (rev.job_id,)).fetchone()
        if row is None:
            return 'artifacts_missing'
        if row['expires'] <= self.clock():
            return 'artifacts_expired'
        return None

    def _validate_pinned(self, job_id, bundle) -> None:
        """Full validation while a lease on the manifest keeps cleanup and discard away (blocking)."""
        with self.publisher.lease(job_id, 'manifest', envelope=bundle):
            self.publisher.validate(job_id, bundle)

    @staticmethod
    def _artifact_reason(exc: BaseException) -> str:
        if isinstance(exc, ArtifactExpired):
            return 'artifacts_expired'
        if isinstance(exc, (KeyError, OSError)):
            return 'artifacts_missing'
        if isinstance(exc, ValueError) and str(exc) == 'Incomplete package':
            return 'artifacts_missing'
        return 'artifacts_altered'

    def _restore_evidence_problem(self, db, target):
        """'record_altered' unless the target's evidence row is a valid verified record for the target's own
        job and bundle. The row's method_version is deliberately NOT compared: an older row is still the
        evidence the target was published with, and a verifier change must not make it unrestorable.
        None when the gate is off. Reads only; restore never measures or writes evidence."""
        if is_wide_beam(target):
            evidence = self._evidence_row(db, target)
            if self.wide_beam is None or evidence is None or evidence[0].state != 'published':
                return 'record_altered'
            problem = self.wide_beam.publication_problem(db, evidence[0], target.bundle, settled=True)
            if problem is not None:
                return 'artifacts_missing' if problem == 'wide_beam_archive_missing' else 'record_altered'
        if self.verifier is None:
            return None
        try:
            record = self.verifier.evidence.get(db, target.evidence_revision_id)
        except EvidenceRowInvalid:
            return 'record_altered'
        if (record is None or record.verdict != 'verified' or target.bundle is None
                or record.job_id != target.job_id or record.manifest_sha256 != target.bundle.manifest_sha256):
            return 'record_altered'
        return None

    @staticmethod
    def _restore_record_problem(target, payload):
        """'record_altered' when the stored payload or lock no longer hashes to the stored hashes."""
        try:
            ir = load_program_json(payload.ir_json)
            payload_lock = load_execution_lock_json(payload.lock_json)
            if (semantic_sha256(ir) != target.semantic_sha256
                    or execution_lock_v0_2_sha256(payload_lock) != target.lock_sha256
                    or execution_lock_v0_2_sha256(target.lock) != target.lock_sha256):
                return 'record_altered'
        except (ValueError, TypeError):
            return 'record_altered'
        return None

    async def restore(self, revision_id, *, expected_head, client):
        """D9: roll back by adding a NEW published revision that points at the target's own evidence.

        Never probes, assesses, admits, or touches publications.expires / jobs.expires. Refusals are
        returned (nothing written); an unknown or foreign revision raises KeyError."""
        rs = self.revision_store
        with self.store.transaction() as db:
            rs.compact(db, now=self.clock())
            target = self._load(db, revision_id, client)[0]
            program = rs.program(db, target.program_id)
            if target.state != 'published':
                return RevisionRefusal(('not_restorable',))
            if is_wide_beam(target) and self.wide_beam is None:
                return AttemptRefusal('wide_beam_unavailable')
            evidence = self._evidence_row(db, target)
            if evidence is None:
                return RevisionRefusal(('not_restorable',))
            if program['head'] == target.revision_id:
                return RevisionRefusal(('already_current',))
            payload = evidence[2]
            if payload is None:
                return RevisionRefusal(('history_expired',))
            if program['head'] != expected_head:
                return RevisionRefusal(('stale_parent',))
            problem = self._restore_record_problem(target, payload)
            if problem is not None:
                return RevisionRefusal((problem,))
            row = db.execute('SELECT record FROM jobs WHERE id=?', (target.job_id,)).fetchone()
            if row is None:
                return RevisionRefusal(('artifacts_missing',))
            try:
                run = parse_run(row['record'])
            except ValueError:
                return RevisionRefusal(('record_altered',))
            if not _built_for_publication(target, run) or getattr(run, 'bundle', None) != target.bundle:
                # Cleanup compacts an expired job and drops its bundle: that is expiry, not damage.
                expired = (getattr(run, 'bundle', None) is None and run.brief_sha256 == target.brief_sha256
                           and run.fixed_requirements_sha256 == target.fixed_requirements_sha256
                           and self._publication_state(db, target) == 'artifacts_expired')
                return RevisionRefusal(('artifacts_expired' if expired else 'record_altered',))
            problem = self._restore_evidence_problem(db, target)
            if problem is not None:
                return RevisionRefusal((problem,))
            state = self._publication_state(db, target)
            if state is not None:
                return RevisionRefusal((state,))
        try:
            if is_wide_beam(target):
                with self.store.transaction() as db:
                    pinned = self.wide_beam.latest(db, target.evidence_revision_id)
                if not pinned or not pinned[0].archive:
                    return RevisionRefusal(('record_altered',))
                stamps = self._file_versions(pinned[0])
            await asyncio.to_thread(self._validate_pinned, target.job_id, target.bundle)
        except Exception as exc:
            reason = self._artifact_reason(exc)
            with self.store.transaction() as db:
                if reason == 'artifacts_missing' and self._publication_state(db, target) == 'artifacts_expired':
                    reason = 'artifacts_expired'  # cleanup ran in between
            return RevisionRefusal((reason,))
        self._crash_point('restore_after_validate')
        if is_wide_beam(target):
            try:
                problem = await asyncio.to_thread(self.wide_beam.validate_archive, pinned[0])
                if problem is not None:
                    return RevisionRefusal(('artifacts_missing' if problem == 'archive_missing' else 'record_altered',))
            except (OSError, ValueError, KeyError):
                return RevisionRefusal(('record_altered',))
        with self.store.transaction() as db:
            if is_wide_beam(target) and self.wide_beam.latest(db, target.evidence_revision_id) != pinned:
                return RevisionRefusal(('record_altered',))
            rs.compact(db, now=self.clock())
            try:
                self.publisher.quick_check(target.job_id, target.bundle)
            except ValueError:
                return RevisionRefusal(('artifacts_altered',))
            except (KeyError, OSError):
                expired = self._publication_state(db, target) == 'artifacts_expired'
                return RevisionRefusal(('artifacts_expired' if expired else 'artifacts_missing',))
            problem = self._restore_evidence_problem(db, target)
            if problem is not None:
                return RevisionRefusal((problem,))
            state = self._publication_state(db, target)
            if state is not None:
                return RevisionRefusal((state,))
            now = self._now()
            restored = revision_model(target.bundle)(
                revision_id=uuid.uuid4().hex, program_id=target.program_id, parent=expected_head,
                kind='restore', derived_from=target.revision_id,
                evidence_revision_id=target.evidence_revision_id, state='published',
                source_sha256=target.source_sha256, semantic_sha256=target.semantic_sha256,
                brief_sha256=target.brief_sha256, fixed_requirements_sha256=target.fixed_requirements_sha256,
                lock_sha256=target.lock_sha256, lock=target.lock, draft_id=target.draft_id,
                draft_revision=target.draft_revision, brief_id=target.brief_id, job_id=target.job_id,
                bundle=target.bundle, published_seq=1, created_at=now, updated_at=now)
            if is_wide_beam(target) and not self._unchanged(pinned[0], stamps):
                return RevisionRefusal(('record_altered',))
            return rs.insert_restore(db, restored, expected_head=expected_head,
                                     detail={'derived_from': target.revision_id})

    async def rebuild(self, revision_id, *, expected_parent, client):
        """D10: stage a NEW 'rebuild' revision from the target's stored source.

        Recompiles with the current compiler, plans, takes a fresh-probe lock and opens a new review, through
        the same path as stage(). The caller finalizes the review and runs it as a normal new job; old
        evidence is never copied. Any revision whose evidence payload is present can be rebuilt (not only
        published ones); a compacted payload gives history_expired. ReverieError propagates like stage()."""
        rs = self.revision_store
        with self.store.transaction() as db:
            rs.compact(db, now=self.clock())
            target = self._load(db, revision_id, client)[0]
            evidence = self._evidence_row(db, target)
        if evidence is None or evidence[2] is None:
            return RevisionRefusal(('history_expired',))
        payload = evidence[2]
        return await self._stage(target.program_id, payload.source, source_id=payload.source_id,
                                 expected_parent=expected_parent, client=client, kind='rebuild',
                                 derived_from=target.revision_id)

    def compare(self, a_id, b_id, *, client) -> RevisionDiff:
        """D8: one snapshot transaction. IR from each side's evidence revision (None when compacted);
        evidence summary from each side's OWN job row (None when no job or unreadable)."""
        with self.store.transaction() as db:
            sides = []
            for revision_id in (a_id, b_id):
                rev = self._load(db, revision_id, client)[0]
                evidence_row = self._evidence_row(db, rev)
                ir = None
                if evidence_row is not None and evidence_row[2] is not None:
                    try:
                        ir = load_program_json(evidence_row[2].ir_json)
                    except ValueError as exc:
                        raise RuntimeError('Program revision payload is altered') from exc
                evidence = None
                if rev.job_id is not None:
                    row = db.execute('SELECT record FROM jobs WHERE id=?', (rev.job_id,)).fetchone()
                    if row is not None:
                        try:
                            evidence = evidence_from_run(parse_run(row['record']))
                        except ValueError:
                            evidence = None
                sides.append((rev, ir, evidence))
        (a, a_ir, a_ev), (b, b_ir, b_ev) = sides
        return diff(a, a_ir, b, b_ir, evidence_a=a_ev, evidence_b=b_ev)

    # ------------------------------------------------------------------ shutdown

    async def close(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._finish_close())
        await _await_owned(self._close_task, record=self._record_drained)

    def _mark_closing(self):
        with self._publication_commit:
            self._closing = True

    async def _finish_close(self):
        if self._publication_commit.acquire(blocking=False):
            try:
                self._closing = True
            finally:
                self._publication_commit.release()
        else:
            await asyncio.to_thread(self._mark_closing)
        tasks = self._runs | set(self._tasks.values())
        tasks.update(work for work, owner in self._grading.values() if owner not in tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._pending_grade.clear()
