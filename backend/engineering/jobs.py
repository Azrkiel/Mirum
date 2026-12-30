"""Single-process durable job controller. Publication is a fail-closed seam."""
import asyncio
from datetime import datetime, timezone
import math
import time
from uuid import uuid4

from .admission import AdmissionBusy, ClientFairness, native_slot
from .briefs import RevisionConflict
from .bundles import run_budget
from .capabilities import CAPABILITY
from .contracts import (EngineeringRun, Lifecycle, Outcome, ContractModel, Text, Sha256,
                        RunCapabilityReference, WideBeamRunCapability)
from pydantic import AwareDatetime
from typing import Literal, NamedTuple
from .program.wide_beam_bridge import BACKEND as WIDE_BEAM_BACKEND, WideBeamBriefContent, study_enabled
from .search import search, _controlled, _Stopped
from .store import SQLiteBriefRepository, is_private_candidate_job

TERMINAL = {Lifecycle.COMPLETED, Lifecycle.CANCELLED, Lifecycle.UNAVAILABLE}


class ExpiredRun(ContractModel):
    schema_version: Literal['engineering_expired_run_v1']
    job_id: Text
    capability: RunCapabilityReference
    brief_sha256: Sha256
    fixed_requirements_sha256: Sha256
    lifecycle: Lifecycle
    outcome: Outcome
    created_at: AwareDatetime
    updated_at: AwareDatetime
    expired: Literal[True]


def compact_run(record):
    fields=('job_id','capability','brief_sha256','fixed_requirements_sha256','lifecycle','outcome','created_at','updated_at')
    return dict({k:record[k] for k in fields},schema_version='engineering_expired_run_v1',expired=True)


def parse_run(value):
    import json
    model=ExpiredRun if json.loads(value)['schema_version']=='engineering_expired_run_v1' else EngineeringRun
    return model.model_validate_json(value, context={'stored_job': True})


def changed(run, **updates):
    return EngineeringRun.model_validate(dict(run.model_dump(), updated_at=datetime.now(timezone.utc), **updates))


class Admitted(NamedTuple):
    job: object
    brief: object
    owner: object
    backend: str = 'occt'


# Keys under this prefix belong to revision admission (program/transactions.py); no public caller may claim them.
RESERVED_KEY_PREFIX = 'program-revision:'
JOB_BACKENDS = ('occt', 'mirum-native')  # picogk is never admitted here


class UnavailableCapability(RuntimeError):
    """A reviewed capability has no registered adapter in this runtime."""


class JobController:
    """Publisher: reserve/cleanup, async publish(job, brief, search_result), validate.

    B10 supplies durable publication. No publisher means no accepted terminal
    commit. Polling/read never starts work; only submit creates an owned task.
    """
    def __init__(self, store, *, publisher=None, adapter=None, overall_seconds=420, fairness=None, generators=None):
        if isinstance(overall_seconds, bool) or not math.isfinite(overall_seconds) or not 0 < overall_seconds <= 420:
            raise ValueError('Overall deadline must be positive and at most 420 seconds')
        if getattr(store, '_controller_created', False):
            raise RuntimeError('Engineering store already has a controller owner')
        store._controller_created = True
        self.store, self.publisher, self.adapter = store, publisher, adapter
        # ``{capability id: adapter}`` for registry generators; the beam keeps ``adapter``.
        self.generators = dict(generators or {})
        # Direct (non-API) use is unrestricted; the API runtime supplies configured fairness.
        self.fairness = fairness or ClientFairness.unlimited()
        self.seconds, self.tasks = overall_seconds, {}
        self.closed = False
        store.recover()
        self._recover_workers()
        with store.transaction() as db:
            for row in db.execute('SELECT id,record,cancel,reserved FROM jobs').fetchall():
                run = parse_run(row['record'])
                if run.outcome == Outcome.GEOMETRY_BUILT and getattr(run, 'bundle', None) is not None:
                    # No solve survives a restart, so a budget held for one is over.
                    db.execute('UPDATE jobs SET reserved=? WHERE id=? AND reserved>?',
                               (run.bundle.stored_bytes, row['id'], run.bundle.stored_bytes))
                if run.lifecycle not in TERMINAL:
                    run = changed(run, lifecycle=Lifecycle.CANCELLED if row['cancel'] else Lifecycle.UNAVAILABLE,
                                  outcome=Outcome.NOT_EVALUATED, bundle=None,
                                  failures=('Process interrupted; evidence was not committed',))
                    db.execute('UPDATE jobs SET record=?,reserved=0 WHERE id=?', (run.model_dump_json(), row['id']))
        if publisher:
            publisher.recover()

    def _recover_workers(self):
        from process_runner import UNVERIFIABLE, recover_process_owner
        with self.store.transaction() as db:
            # Do not lose the prior owner when process enumeration is unavailable.
            owners = db.execute("SELECT DISTINCT value FROM metadata WHERE key='process_owner' "
                                "OR key GLOB 'unverified_owner:*'").fetchall()
            for row in owners:
                owner = row[0]
                key = 'unverified_owner:' + owner
                if recover_process_owner(owner) == UNVERIFIABLE:
                    db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)', (key, owner))
                else:
                    db.execute('DELETE FROM metadata WHERE key=?', (key,))
            self.process_owner = uuid4().hex
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('process_owner',?)", (self.process_owner,))

    def read(self, job_id):
        if self.publisher:
            self.publisher.cleanup()
        with self.store.transaction() as db:
            row = db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            return parse_run(row[0])

    def submit(self, brief_id, key, client='anonymous'):
        """Admit and start in one step (event-loop thread). The API admits in a worker
        thread and starts on the loop; see ``admit`` and ``start``."""
        return self.start(self.admit(brief_id, key, client))

    def admit(self, brief_id, key, client='anonymous', backend='occt'):
        """Blocking part of submit (cleanup, quota/storage checks, slot claim, insert).

        Safe to run in a worker thread; it never touches the event loop. The caller
        must pass the result to ``start`` (on the loop) so the claimed slot runs a task.
        """
        if self.closed:
            raise RuntimeError('Engineering controller is closed')
        if type(backend) is not str or backend not in JOB_BACKENDS:
            raise ValueError('Unsupported job backend')
        if type(key) is not str or not key.strip() or len(key) > 128:
            raise ValueError('Idempotency key must contain 1-128 characters')
        if self.publisher:
            self.publisher.cleanup()
        # Idempotency keys are scoped to the client: another client's identical key is a different key.
        key = client + '\x00' + key
        with self.store.transaction() as db:
            previous=db.execute('SELECT brief,record,backend FROM jobs WHERE key=?',(key,)).fetchone()
            if previous:
                return self._replay(previous, brief_id, backend)
        brief = SQLiteBriefRepository(self.store).read_brief(brief_id)
        capability = brief.content.capability
        if isinstance(brief.content, WideBeamBriefContent):
            if not study_enabled() or backend != WIDE_BEAM_BACKEND:
                raise UnavailableCapability('Wide-beam private build requires the enabled OCCT study')
            capability = WideBeamRunCapability.model_validate(capability.model_dump())
        owner = object()
        with self.store.transaction() as db:
            row = db.execute('SELECT brief,record,backend FROM jobs WHERE key=?', (key,)).fetchone()
            if row:
                return self._replay(row, brief_id, backend)
            reserved = db.execute('SELECT COALESCE(SUM(reserved),0), COUNT(*) FROM jobs WHERE reserved>0').fetchone()
            self.fairness.check(client)
            usage=max(reserved[0],self.store.storage_bytes())
            budget=run_budget(brief)     # the brief's own capability budget, not the beam's
            if usage + budget > CAPABILITY.resources.storage_bytes or reserved[1] >= 50:
                raise AdmissionBusy('Engineering storage capacity exhausted; retry after expiry')
            try:
                native_slot.claim(owner)
            except AdmissionBusy:
                self.fairness.refused(client)
                raise
            try:
                now = datetime.now(timezone.utc)
                job = EngineeringRun(schema_version='engineering_run_v1', job_id=uuid4().hex,
                    capability=capability, brief_sha256=brief.brief_sha256,
                    fixed_requirements_sha256=brief.fixed_requirements_sha256,
                    lifecycle=Lifecycle.ADMITTED, outcome=Outcome.NOT_EVALUATED, attempts=(), created_at=now, updated_at=now)
                db.execute('INSERT INTO jobs(id,brief,key,record,deadline,reserved,backend) VALUES (?,?,?,?,?,?,?)',
                           (job.job_id, brief_id, key, job.model_dump_json(), time.time()+self.seconds, budget, backend))
            except BaseException:
                native_slot.release(owner)
                raise
        self.fairness.admitted(client)
        return Admitted(job, brief, owner, backend)

    @staticmethod
    def _replay(row, brief_id, backend):
        """An idempotent replay of an existing job: same brief and same persisted backend, or a conflict.

        Rows from before the backend was persisted (NULL) were all built by OCCT."""
        if row['brief'] != brief_id:
            raise RevisionConflict('Idempotency key belongs to a different finalized brief')
        stored = row['backend'] or 'occt'
        if stored != backend:
            raise RevisionConflict('Idempotency key belongs to a job on a different backend')
        return Admitted(parse_run(row['record']), None, None, stored)

    def start(self, admitted):
        """Create the execution task for an admitted job. Must run on the event loop."""
        job, brief, owner, backend = admitted.job, admitted.brief, admitted.owner, admitted.backend
        if owner is None:      # idempotent replay: nothing new to run
            return job
        self.tasks = {key: task for key, task in self.tasks.items() if not task.done()}
        try:
            if self.closed:
                raise RuntimeError('Engineering controller is closed')
            self.tasks[job.job_id] = asyncio.create_task(self._run(job, brief, owner, time.monotonic()+self.seconds, backend))
        except BaseException:
            native_slot.release(owner)
            self._terminal(job.job_id, Lifecycle.UNAVAILABLE, failures=('Unable to start execution',))
            raise
        return job

    def _cancelled(self, job_id):
        with self.store.transaction() as db:
            return bool(db.execute('SELECT cancel FROM jobs WHERE id=?', (job_id,)).fetchone()[0])

    def cancel(self, job_id):
        with self.store.transaction() as db:
            row = db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            run = parse_run(row[0])
            if run.lifecycle not in TERMINAL:
                db.execute('UPDATE jobs SET cancel=1 WHERE id=?', (job_id,))
            return run

    def _update(self, job_id, **updates):
        with self.store.transaction() as db:
            row = db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
            run = parse_run(row[0])
            if run.lifecycle in TERMINAL:
                return run
            run = changed(run, **updates)
            db.execute('UPDATE jobs SET record=? WHERE id=?', (run.model_dump_json(), job_id))
            return run

    def _terminal(self, job_id, lifecycle, *, outcome=Outcome.NOT_EVALUATED, failures=(), bundle=None):
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            run = parse_run(row['record'])
            if run.lifecycle in TERMINAL:
                return run
            if row['cancel']:
                lifecycle, outcome, failures, bundle = Lifecycle.CANCELLED, Outcome.NOT_EVALUATED, ('Cancellation requested before terminal commit',), None
            elif time.time() >= row['deadline']:
                lifecycle, outcome, failures, bundle = Lifecycle.UNAVAILABLE, Outcome.NOT_EVALUATED, ('Overall engineering deadline exceeded',), None
            if outcome in (Outcome.ACCEPTED, Outcome.GEOMETRY_BUILT):
                if self.publisher is None or bundle is None:
                    raise ValueError('Durable complete publication is required')
                # publish() already validated every byte once; re-check cheaply (no byte reads).
                self.publisher.quick_check(job_id, bundle)
            run = changed(run, lifecycle=lifecycle, outcome=outcome, failures=tuple(failures), bundle=bundle)
            held = bundle.stored_bytes if bundle else 0
            if outcome == Outcome.GEOMETRY_BUILT and is_private_candidate_job(db, job_id):
                held = max(held, row['reserved'])  # the solve still runs: release_reservation ends this
            db.execute('UPDATE jobs SET record=?,reserved=?,expires=? WHERE id=?',
                       (run.model_dump_json(), held if bundle else self.publisher.stored_bytes(job_id) if self.publisher else 0,
                        time.time()+CAPABILITY.resources.bundle_retention_seconds, job_id))
            return run

    def release_reservation(self, job_id):
        """The check of a private build is over: reserve only what the job stores."""
        with self.store.transaction() as db:
            row = db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
            bundle = None if row is None else getattr(parse_run(row['record']), 'bundle', None)
            if bundle is not None:
                db.execute('UPDATE jobs SET reserved=? WHERE id=? AND reserved>?',
                           (bundle.stored_bytes, job_id, bundle.stored_bytes))

    def _adapter_for(self, brief, backend='occt'):
        """The beam keeps ``self.adapter``; a generator without a registered adapter is unavailable.

        mirum-native routes by (capability, backend) only. A missing native generator is unavailable: it
        never reaches the capability-keyed generators, which build with OCCT."""
        capability_id = brief.content.capability.id
        if backend == 'mirum-native':
            adapter = self.generators.get((capability_id, backend))
            if adapter is None:
                raise UnavailableCapability('No native adapter registered for this capability')
            return adapter
        if capability_id in self.generators:
            return self.generators[capability_id]
        if capability_id == CAPABILITY.id:
            return self.adapter
        raise UnavailableCapability('No adapter registered for this capability')

    async def _run(self, job, brief, owner, deadline, backend='occt'):
        from process_runner import process_owner
        token = process_owner.set(self.process_owner)
        try:
            self._update(job.job_id, lifecycle=Lifecycle.RUNNING)
            if isinstance(brief.content, WideBeamBriefContent):
                await self._run_wide_beam(job, brief, deadline, backend)
                return
            async def progress(event):
                if event.attempt:
                    current = self.read(job.job_id)
                    self._update(job.job_id, attempts=(*current.attempts, event.attempt))
            result = await search(brief, adapter=self._adapter_for(brief, backend), cancelled=lambda: self._cancelled(job.job_id),
                                  deadline=deadline-min(1, self.seconds*.1), on_progress=progress)
            self._update(job.job_id, attempts=result.attempts)
            if result.state == 'selected':
                self._update(job.job_id, lifecycle=Lifecycle.PACKAGING,
                             selected_candidate_sha256=result.selected['candidate'].candidate_sha256)
                if self.publisher is None:
                    raise ValueError('Publisher unavailable')
                bundle = await _controlled(self.publisher.publish(job.job_id, brief, result),
                    cancelled=lambda: self._cancelled(job.job_id), deadline=deadline-0.5)
                self._terminal(job.job_id, Lifecycle.COMPLETED, outcome=Outcome.ACCEPTED, bundle=bundle)
            elif result.state == 'rejected':
                if self.publisher:
                    await _controlled(self.publisher.publish_diagnostics(job.job_id,brief,result),
                        cancelled=lambda:self._cancelled(job.job_id),deadline=deadline-.5)
                self._terminal(job.job_id, Lifecycle.COMPLETED, outcome=Outcome.REJECTED, failures=result.reasons)
            else:
                self._terminal(job.job_id, Lifecycle.CANCELLED if result.state == 'cancelled' else Lifecycle.UNAVAILABLE,
                               failures=result.reasons)
        except asyncio.CancelledError:
            self.cancel(job.job_id)
            self._terminal(job.job_id, Lifecycle.CANCELLED, failures=('Execution stopped and owned workers cleaned up',))
        except _Stopped as stop:
            self._terminal(job.job_id, Lifecycle.CANCELLED if stop.state == 'cancelled' else Lifecycle.UNAVAILABLE, failures=(stop.reason,))
        except Exception:
            self._terminal(job.job_id, Lifecycle.UNAVAILABLE, failures=('Required execution or publication unavailable',))
        finally:
            try:
                terminal=self.read(job.job_id)
                if self.publisher and terminal.lifecycle != Lifecycle.COMPLETED:
                    self.publisher.discard(job.job_id)
            finally:
                process_owner.reset(token)
                native_slot.release(owner)

    async def _run_wide_beam(self, job, brief, deadline, backend):
        from .wide_beam_build import build_wide_beam

        if backend != WIDE_BEAM_BACKEND or self.publisher is None:
            raise UnavailableCapability('Wide-beam private build requires OCCT and a durable publisher')

        def cancelled():
            return self._cancelled(job.job_id)

        build = await _controlled(build_wide_beam(brief), cancelled=cancelled,
                                  deadline=deadline-min(1, self.seconds*.1))
        self._update(job.job_id, lifecycle=Lifecycle.PACKAGING, attempts=(build.attempt,),
                     selected_candidate_sha256=build.attempt.candidate.candidate_sha256)
        bundle = await _controlled(self.publisher.publish_private_build(job.job_id, brief, build),
                                   cancelled=cancelled, deadline=deadline-.5)
        self._terminal(job.job_id, Lifecycle.COMPLETED, outcome=Outcome.GEOMETRY_BUILT, bundle=bundle)

    async def wait(self, job_id):
        task = self.tasks.get(job_id)
        if task:
            await asyncio.shield(task)

    async def close(self):
        self.closed = True
        # Durable cancellation also handles tasks cancelled before first entry.
        for job_id, task in self.tasks.items():
            if not task.done():
                self.cancel(job_id)
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
