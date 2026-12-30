"""F08 ProgramInterface: the in-process Python SDK over one RevisionService (D1, D8, D9, D10, D12).

One async method per registry operation (interface.OPERATIONS names, including ``propose``). Every
method takes the request model (and raw Reverie bytes for the source operations) plus a client key, returns
the interface response model, or raises ONE exception type, ``InterfaceFailure``, that carries an
``InterfaceError`` envelope. Nothing returned or logged carries a draft id, a brief id, a job id,
exception text or a path (D7, D8).

Single owner (D3): a ProgramInterface owns one RevisionService over one store; transports in other
processes are HTTP clients. This module may import the store, so it is never imported by the CLI.

The stateless operations (validate, format, plan) share offline.py with the CLI --offline path, run
under a non-queuing Semaphore(2) and compile off the event loop. stage, propose and rebuild share one
non-queuing slot; the per-client ProgramQuota check (K46) and the PreparationQuota draft check run
inside it. Every mutating operation first expires dead staged revisions (D10, K47). Review (D8, K48)
fills the draft from the client-checked revision; run resolves the finalized brief of the revision's own
draft read-only and never takes a brief id from the caller.

ProgramQuota environment overrides (each is clamped to at most its default, so they can only tighten;
an unparsable value fails closed to 0 = refuse):
  MIRUM_ENGINEERING_PROGRAM_MAX_PROGRAMS_PER_CLIENT      default 8
  MIRUM_ENGINEERING_PROGRAM_MAX_STAGED_PER_CLIENT        default 4 (all programs of the client)
  MIRUM_ENGINEERING_PROGRAM_MAX_STAGE_OPS_PER_CLIENT_DAY default 32 (stage and rebuild, rolling 24 h)
  MIRUM_ENGINEERING_PROGRAM_MAX_PAYLOAD_BYTES_PER_CLIENT default 2097152 (stored payload bytes)
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import ValidationError

from engineering.admission import AdmissionBusy
from engineering.briefs import RevisionConflict
from engineering.contracts import ReviewAcknowledgement
from engineering.language.diagnostics import ReverieError
from engineering.store import ArtifactExpired, parse_ai_client_cap

from . import interface as api
from . import offline
from .interface import InterfaceFailure
from .planning import PlanRefusal
from .revisions import BundleDigests, PayloadDigest, ProgramRevision, RevisionRefusal
from .wide_beam_attempts import AttemptRefusal

__all__ = ['ProgramInterface', 'ProgramQuota', 'ExportResult', 'ExportStream', 'InterfaceFailure', 'map_exception',
           'DEFAULT_SOURCE_ID', 'PROGRAM_QUOTA_DEFAULTS', 'PROGRAM_QUOTA_ENV', 'MAX_EXPORT_BYTES']

_LOG = logging.getLogger('mirum.program.interface')
DEFAULT_SOURCE_ID = 'program.mir'
MAX_EXPORT_BYTES = api.MAX_EXPORT_BYTES
_CHUNK = 1024 * 1024
_STATELESS_SLOTS = 2
_ID_KEYS = frozenset({'draft_id', 'brief_id', 'job_id'})
_REASON_RE = re.compile(r'^[a-z0-9_]{1,64}$')
# Wide-beam refusals a client can act on; any other reason is an operational service_unavailable.
_ATTEMPT_REFUSAL_CODES = {
    'settings_mismatch': 'settings_mismatch', 'case_mismatch': 'review_mismatch',
    'settings_unavailable': 'runtime_missing', 'unavailable': 'runtime_missing',
    'wide_beam_unavailable': 'runtime_missing', 'archive_capacity': 'capacity',
    'selection_missing': 'review_mismatch', 'selection_mismatch': 'review_mismatch',
    'idempotency_conflict': 'revision_conflict', 'attempt_active': 'revision_conflict',
    'attempt_unavailable': 'revision_conflict', 'cancelled': 'revision_conflict', 'not_staged': 'revision_conflict'}
_CHECK_REASON_RE = re.compile(r'^[a-z_]{1,64}$')

PROGRAM_QUOTA_DEFAULTS = {'programs': 8, 'staged': 4, 'operations': 32, 'payload_bytes': 2 * 1024 * 1024}
PROGRAM_QUOTA_ENV = {
    'programs': 'MIRUM_ENGINEERING_PROGRAM_MAX_PROGRAMS_PER_CLIENT',
    'staged': 'MIRUM_ENGINEERING_PROGRAM_MAX_STAGED_PER_CLIENT',
    'operations': 'MIRUM_ENGINEERING_PROGRAM_MAX_STAGE_OPS_PER_CLIENT_DAY',
    'payload_bytes': 'MIRUM_ENGINEERING_PROGRAM_MAX_PAYLOAD_BYTES_PER_CLIENT',
}
_WINDOW_SECONDS = 86400.0


# ------------------------------------------------------------------------------------- program quota

class ProgramQuota:
    """Per-client limits of the program runtime (D9, K46), derived from SQL on every check.

    No table of its own: programs.client owns every row. A limit above its default is clamped down to the
    default (tighten only). ``check_*`` return None when the client is under every limit, else the
    ERROR_TABLE code of the first limit reached (nothing is written either way)."""

    def __init__(self, store, *, programs=None, staged=None, operations=None, payload_bytes=None,
                 window_seconds=_WINDOW_SECONDS, clock=time.time):
        self.store = store
        given = {'programs': programs, 'staged': staged, 'operations': operations,
                 'payload_bytes': payload_bytes}
        self.limits = {name: self._clamp(name, given[name]) for name in PROGRAM_QUOTA_DEFAULTS}
        self.window = window_seconds
        self.clock = clock

    @staticmethod
    def _clamp(name, value) -> int:
        default = PROGRAM_QUOTA_DEFAULTS[name]
        if value is None:
            return default
        if type(value) is not int or value < 0:
            return 0
        return min(value, default)

    @classmethod
    def from_env(cls, store, *, environ=None, **kw):
        env = os.environ if environ is None else environ
        values = {}
        for name, var in PROGRAM_QUOTA_ENV.items():
            values[name] = parse_ai_client_cap(env.get(var))  # None unset, 0 on any bad value
        return cls(store, **values, **kw)

    def check_create(self, client) -> str | None:
        with self.store.transaction() as db:
            used = db.execute('SELECT COUNT(*) FROM programs WHERE client=?', (str(client),)).fetchone()[0]
        return 'quota_programs' if used >= self.limits['programs'] else None

    def check_stage(self, client, size) -> str | None:
        """Staged revisions, stage/rebuild operations in the rolling window, then payload bytes."""
        client = str(client)
        cutoff = self.clock() - self.window
        base = 'FROM program_revisions r JOIN programs p ON p.id=r.program_id WHERE p.client=?'
        with self.store.transaction() as db:
            staged = db.execute("SELECT COUNT(*) " + base + " AND r.state='staged'", (client,)).fetchone()[0]
            ops = db.execute("SELECT COUNT(*) " + base + " AND r.kind IN ('edit','rebuild') AND r.created>?",
                             (client, cutoff)).fetchone()[0]
            used = db.execute('SELECT COALESCE(SUM(LENGTH(CAST(r.payload AS BLOB))),0) ' + base
                              + ' AND r.payload IS NOT NULL', (client,)).fetchone()[0]
        if staged >= self.limits['staged']:
            return 'quota_staged'
        if ops >= self.limits['operations']:
            return 'quota_operations'
        if used + max(0, int(size)) > self.limits['payload_bytes']:
            return 'quota_bytes'
        return None


# ----------------------------------------------------------------------------------- error mapping

def _retry_after(exc) -> int | None:
    value = getattr(exc, 'retry_after', None)
    if type(value) is int or type(value) is float:
        return max(1, min(86400, int(value)))
    return None


def map_exception(exc: BaseException, *, source_id=None) -> api.InterfaceError:
    """The ONE exception -> envelope mapping. Subclasses are tested before their bases: AdmissionBusy is a
    RuntimeError; ReverieError, ValidationError, RevisionConflict, ArtifactExpired and BoundsError are
    ValueErrors. The text of ``exc`` is never read."""
    if isinstance(exc, InterfaceFailure):
        return exc.error
    if isinstance(exc, ValidationError):
        return api.from_validation_error(exc)
    if isinstance(exc, ReverieError):
        return api.from_reverie(exc, source_id=None if exc.diagnostic.code == 'MEL-S016' else source_id)
    if isinstance(exc, AdmissionBusy):
        return api.busy('admission_busy', retry_after=_retry_after(exc))
    if isinstance(exc, RevisionConflict):
        return api.error('revision_conflict')
    if isinstance(exc, ArtifactExpired):
        return api.error('artifacts_expired')
    if isinstance(exc, api.BoundsError):
        return api.error(exc.code)
    if isinstance(exc, KeyError):
        return api.not_found()
    if isinstance(exc, ValueError):
        return api.error('invalid_field')
    err = api.unavailable()
    _LOG.warning('program interface error code=%s', err.code)  # one fixed line: never the exception text
    return err


def _fail(err: api.InterfaceError) -> InterfaceFailure:
    return InterfaceFailure(err)


def _guarded(method):
    """Run an operation; every failure leaves as InterfaceFailure(envelope)."""
    async def wrapper(self, *args, **kwargs):
        try:
            return await method(self, *args, **kwargs)
        except InterfaceFailure:
            raise
        except Exception as exc:  # CancelledError and friends are BaseException and pass through
            raise InterfaceFailure(map_exception(exc)) from None
    wrapper.__name__ = method.__name__
    wrapper.__doc__ = method.__doc__
    return wrapper


# --------------------------------------------------------------------------------------- conversions

def _bundle_digests(bundle) -> BundleDigests | None:
    if bundle is None:
        return None
    return BundleDigests(
        manifest_sha256=bundle.manifest_sha256, zip_sha256=bundle.zip_sha256,
        payloads=tuple(PayloadDigest(path=p.path, sha256=p.sha256) for p in bundle.payloads))


def revision_status(view) -> api.RevisionStatus:
    """RevisionView -> RevisionStatus. Draft, brief and job ids are never copied."""
    rev = view.revision
    reason = rev.reason if rev.reason is not None and _REASON_RE.match(rev.reason) else None
    return api.RevisionStatus(
        revision_id=rev.revision_id, program_id=rev.program_id, parent=rev.parent, kind=rev.kind,
        derived_from=rev.derived_from, evidence_revision_id=rev.evidence_revision_id, state=rev.state,
        reason=reason, result_kind=api.result_kind(rev.state, rev.reason), source_sha256=rev.source_sha256,
        semantic_sha256=rev.semantic_sha256, brief_sha256=rev.brief_sha256,
        fixed_requirements_sha256=rev.fixed_requirements_sha256, lock_sha256=rev.lock_sha256,
        bundle=_bundle_digests(rev.bundle), published_seq=rev.published_seq,
        created_at=api.iso_utc(rev.created_at), updated_at=api.iso_utc(rev.updated_at),
        artifacts=view.artifacts, is_current=view.is_current)


def _journal_line(entry) -> api.JournalLine:
    detail = {k: v for k, v in entry.detail.items() if k not in _ID_KEYS}
    return api.JournalLine(seq=entry.seq, revision_id=entry.revision_id, event=entry.event, detail=detail,
                           created_at=api.iso_utc(entry.created_at))


def _evidence_view(record) -> api.EvidenceView:
    if record is None:
        return api.EvidenceView(status='none')
    checks = tuple(api.EvidenceCheck(
        check_id=c.check_id, category=c.category, required=c.required, state=c.state, coverage=c.coverage,
        reason=c.reason if c.reason is not None and _CHECK_REASON_RE.match(c.reason) else None)
        for c in record.checks)
    return api.EvidenceView(
        status='present', verdict=record.verdict, claim_scope=record.claim_scope,
        reasons=tuple(record.reasons), checks=checks, candidate_sha256=record.candidate_sha256,
        manifest_sha256=record.manifest_sha256, step_sha256=record.step_sha256, glb_sha256=record.glb_sha256,
        check_plan_sha256=record.check_plan_sha256, method_version=record.method_version)


@dataclass(frozen=True)
class ExportResult:
    metadata: api.ExportMetadata
    data: bytes


class ExportStream:
    """Integrity note: the stored file's digest is verified when the lease opens (before the first byte), but a
    file rewritten in place while it streams is only detected at the end, by cutting the stream short before the
    terminal message. Clients must therefore verify X-Content-SHA256 on the bytes they received; the server does
    not claim pre-send verification of what it sends.

    One export opened for streaming (M1): metadata up front, the body read block by block from the
    stored file under its lease. Peak memory is one block (_CHUNK), not the artifact. ``close`` releases the
    lease and is idempotent; the consumer must call it (the HTTP layer does so after the last byte)."""

    def __init__(self, metadata, download, limit):
        self.metadata = metadata
        self._download = download
        self._limit = limit
        self.closed = False

    def blocks(self):
        """Blocking generator of the body (run each next() off the event loop). Fail closed: more bytes than
        the byte limit or the declared size, or a final digest that is not the advertised one, raises (the
        response is then cut short and the client's own digest check refuses it)."""
        import hashlib
        meta, download = self.metadata, self._download
        hasher, total = hashlib.sha256(), 0
        while True:
            block = download.file.read(_CHUNK)
            if not block:
                break
            total += len(block)
            if total > self._limit or total > meta.size_bytes:
                raise _fail(api.too_large('response_too_large'))
            hasher.update(block)
            yield block
        if total != meta.size_bytes or hasher.hexdigest() != meta.sha256:
            raise _fail(api.error('artifacts_altered'))

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._download.close()


async def _open_shielded(service, revision_id, fmt, client):
    """open_artifact off the event loop. If this task is cancelled while the worker thread is still opening,
    the Download it later returns is closed (its lease would otherwise leak and block discard)."""
    task = asyncio.ensure_future(asyncio.to_thread(service.open_artifact, revision_id, fmt, client=client))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        def close_late(done):
            if not done.cancelled() and done.exception() is None:
                done.result().close()
        task.add_done_callback(close_late)
        raise


class _BytesDownload:
    """A small in-memory body (source formats) shaped like a Download for ExportStream."""

    def __init__(self, data: bytes):
        import io
        self.file = io.BytesIO(data)

    def close(self):
        self.file.close()


_SOURCE_EXPORTS = {
    'program-source': ('program.mir', api.LEGACY_MEDIA_TYPE, lambda p: p.source),
    'program-ir': ('program-ir.json', 'application/json', lambda p: p.ir_json),
    'execution-lock': ('execution-lock.json', 'application/json', lambda p: p.lock_json),
}


# ------------------------------------------------------------------------------------------ facade

class ProgramInterface:
    def __init__(self, service, briefs, preparation_quota, program_quota=None, *, clock=None):
        self.service = service
        self.briefs = briefs
        self.preparation_quota = preparation_quota
        self.program_quota = program_quota if program_quota is not None else ProgramQuota.from_env(service.store)
        self.clock = clock if clock is not None else service.clock
        self._stateless = asyncio.Semaphore(_STATELESS_SLOTS)
        self._slot = asyncio.Lock()

    # -------------------------------------------------------------------------------- common helpers

    def _prelude(self) -> None:
        """Run before every mutating operation: release dead drafts, fail dead staged revisions (D10)."""
        self.preparation_quota.expire()
        self.service.expire_staged(self.clock(), ttl_seconds=self.preparation_quota.ttl)
        cleanup = getattr(self.service.publisher, 'cleanup', None)
        if cleanup is not None:
            cleanup()

    def _view(self, revision_id, client):
        return self.service.view(revision_id, client=client)

    def _response(self, revision_id, client) -> api.RevisionResponse:
        return api.RevisionResponse(revision=revision_status(self._view(revision_id, client)))

    @staticmethod
    def _refusal(result):
        """Raise the envelope of a refusal; return anything else unchanged."""
        if isinstance(result, RevisionRefusal):
            raise _fail(api.from_revision_refusal(result.reasons))
        if isinstance(result, PlanRefusal):
            raise _fail(api.from_plan_refusal(result.outcome, result.reasons,
                                              diagnostic_code=result.diagnostic_code))
        if isinstance(result, AttemptRefusal):
            raise _fail(api.error(_ATTEMPT_REFUSAL_CODES.get(result.reason, 'service_unavailable')))
        return result

    def _revision_result(self, result, client) -> api.RevisionResponse:
        result = self._refusal(result)
        return self._response(result.revision_id, client)

    @staticmethod
    def _source_bytes(source) -> bytes:
        if type(source) is not bytes:
            raise _fail(api.invalid_request('invalid_field', field='source'))
        return source

    # ----------------------------------------------------------------------- stateless Reverie operations

    async def _stateless_call(self, fn, source, source_id):
        if self._stateless.locked():
            raise _fail(api.busy('slot_busy'))
        async with self._stateless:
            return await asyncio.to_thread(fn, source, source_id)

    @_guarded
    async def validate(self, source: bytes, request: api.ValidateRequest | None = None, *, client=None):
        return await self._stateless_call(offline.validate_source, source,
                                          None if request is None else request.source_id)

    @_guarded
    async def format(self, source: bytes, request: api.FormatRequest | None = None, *, client=None):
        return await self._stateless_call(offline.format_source, source,
                                          None if request is None else request.source_id)

    @_guarded
    async def plan(self, source: bytes, request: api.PlanRequest | None = None, *, client=None):
        return await self._stateless_call(offline.plan_source, source,
                                          None if request is None else request.source_id)

    @_guarded
    async def check(self, source: bytes, request: api.CheckRequest | None = None, *, client=None):
        return await self._stateless_call(offline.check_source, source,
                                          None if request is None else request.source_id)

    # ----------------------------------------------------------------------------------- programs

    @_guarded
    async def program_create(self, request: api.ProgramCreateRequest | None = None, *, client):
        self._prelude()
        code = self.program_quota.check_create(client)
        if code is not None:
            raise _fail(api.busy(code))
        return api.ProgramCreated(program_id=self.service.create_program(client))

    # ------------------------------------------------------------------------- stage, propose, rebuild

    def _requirements_guard(self, head_view, required_sha256) -> None:
        """D12: refuse unless the program has a head whose fixed requirements hash equals the guard."""
        if head_view is None or required_sha256 is None:
            raise _fail(api.error('requirements_changed'))
        if head_view.revision.fixed_requirements_sha256 != required_sha256:
            raise _fail(api.error('requirements_changed'))

    async def _staging(self, work, source_len, client):
        """The one non-queuing stage slot: expiry, then ProgramQuota, then the draft quota, then ``work``."""
        if self._slot.locked():
            raise _fail(api.busy('slot_busy'))
        async with self._slot:
            self._prelude()
            code = self.program_quota.check_stage(client, source_len)
            if code is not None:
                raise _fail(api.busy(code))
            try:
                self.preparation_quota.admit_draft(client, size=source_len)
            except AdmissionBusy:
                raise _fail(api.busy('quota_drafts')) from None
            result = await work()
            result = self._refusal(result)
            if isinstance(result, ProgramRevision):
                self.preparation_quota.record_draft(result.draft_id, client, source_len)
            return result

    async def _stage_common(self, source, program_id, source_id, expected_parent, guard, require_guard, client):
        source = self._source_bytes(source)
        head = self.service.current(program_id, client=client)  # unknown or foreign -> KeyError -> not_found
        if require_guard or guard is not None:
            self._requirements_guard(head, guard)

        async def work():
            if guard is not None:
                from engineering.language.semantic import compile_source
                compiled = await asyncio.to_thread(compile_source, source, source_id=source_id or DEFAULT_SOURCE_ID)
                if compiled.brief_content.fixed_requirements_sha256 != guard:
                    raise _fail(api.error('requirements_changed'))
            return await self.service.stage(program_id, source, source_id=source_id or DEFAULT_SOURCE_ID,
                                            expected_parent=expected_parent, client=client)

        revision = await self._staging(work, len(source), client)
        view = self._view(revision.revision_id, client)
        content = self.briefs.repository.read(revision.draft_id).draft.content
        return api.StageResponse(revision=revision_status(view), review_fields=content.review_fields)

    @_guarded
    async def stage(self, source: bytes, request: api.StageRequest, *, client):
        return await self._stage_common(source, request.program_id, request.source_id,
                                        request.expected_parent, request.require_requirements_sha256, False,
                                        client)

    @_guarded
    async def propose(self, source: bytes, request: api.ProposeRequest, *, client,
                      require_requirements_sha256: str | None = None):
        """MCP propose (D12): stage with the requirements guard. The guard hash comes from the transport
        (X-Mirum-Require-Requirements); a program without a head, or without a guard, is refused."""
        return await self._stage_common(source, request.program_id, request.source_id,
                                        request.expected_parent, require_requirements_sha256, True, client)

    # ------------------------------------------------------------------- structured patches (Reverie M4)

    def _head_source(self, program_id, client):
        """(head view, head source bytes); a program with no head has nothing to patch (MEL-E002)."""
        from . import patching
        head = self.service.current(program_id, client=client)  # unknown or foreign -> KeyError -> not_found
        if head is None:
            raise patching.no_head()
        payload = self._refusal(self.service.source(head.revision.revision_id, client=client))
        if payload is None:
            raise _fail(api.not_found())
        return head, payload.source.encode('utf-8')

    async def _patch_common(self, request, guard, require_guard, client):
        from . import patching
        _, head_source = self._head_source(request.program_id, client)
        source = await asyncio.to_thread(patching.patched_source, head_source, request.patch, request.source_id)
        if len(source) > api.MAX_REVERIE_BODY_BYTES:
            raise _fail(api.too_large('body_too_large'))
        return await self._stage_common(source, request.program_id, request.source_id, request.expected_parent,
                                        guard, require_guard, client)

    @_guarded
    async def patch(self, request: api.PatchRequest, *, client):
        """Apply a mel_patch_v0_1 record to the head and stage the result exactly as ``stage`` would."""
        return await self._patch_common(request, request.require_requirements_sha256, False, client)

    @_guarded
    async def propose_patch(self, request: api.ProposePatchRequest, *, client,
                            require_requirements_sha256: str | None = None):
        """MCP patch: stage the patched head with the requirements guard, exactly as ``propose`` does."""
        return await self._patch_common(request, require_requirements_sha256, True, client)

    @_guarded
    async def patch_preview(self, request: api.PatchPreviewRequest, *, client):
        from . import patching
        head, head_source = self._head_source(request.program_id, client)
        if self._stateless.locked():
            raise _fail(api.busy('slot_busy'))
        async with self._stateless:
            return await asyncio.to_thread(patching.preview, request.program_id, head.revision.revision_id,
                                           head_source, request.patch, request.source_id)

    @_guarded
    async def view_edit(self, request: api.ViewEditRequest, *, client):
        """Reverie M5: the patch a dragged dimension amounts to; nothing is staged."""
        from . import patching
        head, head_source = self._head_source(request.program_id, client)
        if self._stateless.locked():
            raise _fail(api.busy('slot_busy'))
        async with self._stateless:
            return await asyncio.to_thread(patching.view_edit, request.program_id, head.revision.revision_id,
                                           head_source, request.target, request.value, request.source_id)

    @_guarded
    async def patch_derive(self, source: bytes, request: api.PatchDeriveRequest, *, client):
        from . import patching
        source = self._source_bytes(source)
        if len(source) > api.MAX_REVERIE_BODY_BYTES:
            raise _fail(api.too_large('body_too_large'))
        head, head_source = self._head_source(request.program_id, client)
        if self._stateless.locked():
            raise _fail(api.busy('slot_busy'))
        async with self._stateless:
            return await asyncio.to_thread(patching.derive, request.program_id, head.revision.revision_id,
                                           head_source, source)

    @_guarded
    async def rebuild(self, request: api.RebuildRequest, *, client):
        payload = self._refusal(self.service.source(request.revision_id, client=client))
        if payload is None:
            raise _fail(api.not_found())
        size = len(payload.source.encode('utf-8'))

        async def work():
            return await self.service.rebuild(request.revision_id, expected_parent=request.expected_parent,
                                              client=client)

        revision = await self._staging(work, size, client)
        return api.RevisionResponse(revision=revision_status(self._view(revision.revision_id, client)))

    # --------------------------------------------------------------------------------- review and run

    @_guarded
    async def review(self, request: api.ReviewRequest, *, client):
        """D8: the server reads the client-checked revision and fills draft_id and draft_revision itself;
        the caller supplies only the brief hash, the acknowledged fields and the reviewer name."""
        self._prelude()
        view = self._view(request.revision_id, client)
        rev = view.revision
        if rev.state == 'failed' and rev.reason == 'review_expired':
            raise _fail(api.error('review_expired'))
        if rev.state != 'staged':
            raise _fail(api.error('review_mismatch'))
        if request.brief_sha256 != rev.brief_sha256:
            raise _fail(api.error('review_mismatch'))
        try:
            ack = ReviewAcknowledgement(
                draft_id=rev.draft_id, draft_revision=rev.draft_revision, brief_sha256=rev.brief_sha256,
                acknowledged_fields=tuple(request.acknowledged_fields),
                reviewed_at=datetime.now(timezone.utc), reviewed_by=request.reviewed_by)
        except ValidationError:
            raise _fail(api.invalid_request('invalid_field', field='acknowledged_fields')) from None
        try:
            if not self.briefs.is_finalized(rev.draft_id, rev.draft_revision):  # a second review is a no-op
                try:
                    self.preparation_quota.admit_brief(rev.draft_id)
                except AdmissionBusy:
                    raise _fail(api.busy('capacity')) from None
                self.briefs.finalize(ack)
        except (ArtifactExpired, KeyError):
            raise _fail(api.error('review_expired')) from None
        except RevisionConflict:
            raise _fail(api.error('review_mismatch')) from None
        except ValidationError:
            raise _fail(api.invalid_request('invalid_field', field='acknowledged_fields')) from None
        return self._response(rev.revision_id, client)

    def _brief_for(self, rev) -> str | None:
        """The finalized brief of this revision's own draft and draft revision, read-only."""
        with self.service.store.transaction() as db:
            row = db.execute('SELECT id FROM briefs WHERE draft=? AND revision=?',
                             (rev.draft_id, rev.draft_revision)).fetchone()
        return None if row is None else row[0]

    @_guarded
    async def run(self, request: api.RunRequest, *, client):
        """No brief id from the caller (D8). A revision that already left staged returns its record
        unchanged, so running the same revision twice admits one job (D14)."""
        self._prelude()
        rev = self._view(request.revision_id, client).revision
        if rev.state != 'staged':
            return self._response(rev.revision_id, client)
        brief_id = self._brief_for(rev)
        if brief_id is None:
            raise _fail(api.from_plan_refusal('refused', ('not_finalized',)))
        if rev.lock.capability_id == 'wide_beam':
            from .wide_beam_bridge import study_enabled, WideBeamBriefContent
            from .wide_beam_attempts import Selection
            attempts = getattr(self.service, 'wide_beam', None)
            if not study_enabled() or attempts is None:
                raise _fail(api.from_plan_refusal('unavailable', ('runtime_missing',)))
            brief = self.briefs.read_brief(brief_id)
            if not isinstance(brief.content, WideBeamBriefContent) or brief.brief_sha256 != rev.brief_sha256:
                raise _fail(api.error('review_mismatch'))
            spec = brief.content.specification
            permitted = {'kind':'range', 'low_mm':spec.thickness_min_mm, 'high_mm':spec.thickness_max_mm}
            from .wide_beam_bridge import StockSpecification
            if isinstance(spec, StockSpecification):
                permitted = {'kind': 'catalogue', 'values_mm': spec.values_mm}
            # Preserve the authored numeral and unit separately from the normalized brief.
            # Read only this client's revision; never infer the unit from canonical IR.
            from engineering.language.parser import parse
            from engineering.language.syntax import Quantity
            from .hashing import source_sha256
            from .wide_beam_attempts import SelectionError, to_mm
            payload = self._refusal(self.service.source(rev.revision_id, client=client))
            if payload is None:
                raise _fail(api.error('history_expired'))
            if source_sha256(payload.source) != rev.source_sha256:
                raise _fail(api.error('record_altered'))
            try:
                program = await asyncio.to_thread(parse, payload.source)
                field, = [a for a in program.assignments if a.name == 'thickness']
                raw = field.value
                if not isinstance(raw, Quantity) or to_mm(raw.number, raw.unit) != spec.thickness_mm:
                    raise _fail(api.error('record_altered'))
            except (ReverieError, SelectionError, ValueError, ArithmeticError):
                raise _fail(api.error('record_altered')) from None
            choice = attempts.select(rev.revision_id, client=client, value=raw.number, unit=raw.unit,
                permitted=permitted,
                case_sha256=spec.case_sha256, reviewed_by=brief.review.reviewed_by)
            if isinstance(choice, AttemptRefusal):
                if choice.reason == 'selection_conflict':
                    # A pre-retention selection can be numerically identical but has a
                    # different reviewed representation. Never rewrite a frozen choice.
                    raise _fail(api.error('selection_conflict'))
                if choice.reason == 'not_staged':
                    # Another caller may have admitted the job since the initial view.
                    # A pending cancellation on a still-staged revision is not success.
                    latest = self._view(rev.revision_id, client).revision
                    if latest.state != 'staged':
                        return self._response(rev.revision_id, client)
            if not isinstance(choice, Selection):
                raise _fail(api.error('review_mismatch'))
        result = await self.service.run(rev.revision_id, brief_id, client=client)
        return self._revision_result(result, client)

    @_guarded
    async def cancel(self, request: api.CancelRequest, *, client):
        self._prelude()
        result = await self.service.cancel(request.revision_id, client=client)
        return self._revision_result(result, client)

    @_guarded
    async def restore(self, request: api.RestoreRequest, *, client):
        self._prelude()
        result = await self.service.restore(request.revision_id, expected_head=request.expected_head,
                                            client=client)
        return self._revision_result(result, client)

    # ------------------------------------------------------------------------------------- read-only

    @_guarded
    async def status(self, request: api.StatusRequest, *, client):
        return self._response(request.revision_id, client)

    @_guarded
    async def inspect(self, request: api.InspectRequest, *, client):
        view = self._view(request.revision_id, client)
        evidence = self.service.evidence(request.revision_id, client=client)
        journal = self.service.journal(view.revision.program_id, client=client)
        lines = tuple(_journal_line(e) for e in journal)[-1024:]
        if view.revision.lock.capability_id == 'wide_beam':
            # Disabling the study stops admission; retained evidence stays readable.
            attempts = self.service.wide_beam or self.service.wide_beam_retained
            if attempts is not None:
                # A restored revision shows the evidence of the revision it names.
                report = attempts.report(view.revision.evidence_revision_id or request.revision_id, client=client)
                return api.WideBeamInspectBundle(revision=revision_status(view), evidence=_evidence_view(evidence),
                                                 journal=lines, wide_beam=report)
        return api.InspectBundle(revision=revision_status(view), evidence=_evidence_view(evidence),
                                 journal=lines)

    @_guarded
    async def journal(self, request: api.HistoryRequest, *, client):
        """GET /programs/{pid}/journal: the program journal lines (ids of bearer routes stripped)."""
        entries = self.service.journal(request.program_id, client=client)
        return tuple(_journal_line(e) for e in entries)[-1024:]

    def _program_row(self, program_id, client):
        with self.service.store.transaction() as db:
            row = self.service.revision_store.program(db, program_id) if type(program_id) is str else None
            if row is None or row['client'] != client:
                raise KeyError('Unknown program')
            return dict(row)

    @_guarded
    async def program(self, request: api.HistoryRequest, *, client):
        """GET /programs/{pid}: the program record with its current revision."""
        row = self._program_row(request.program_id, client)
        head = self.service.current(request.program_id, client=client)
        return api.ProgramView(
            program_id=row['id'], head_revision_id=row['head'], head_seq=int(row['head_seq']),
            created_at=api.iso_utc(datetime.fromtimestamp(row['created'], tz=timezone.utc)),
            updated_at=api.iso_utc(datetime.fromtimestamp(row['updated'], tz=timezone.utc)),
            current=None if head is None else revision_status(head))

    @_guarded
    async def history(self, request: api.HistoryRequest, *, client):
        revisions = self.service.history(request.program_id, client=client)
        head = self.service.current(request.program_id, client=client)
        head_id = None if head is None else head.revision.revision_id
        statuses = tuple(revision_status(self.service.view(r.revision_id, client=client)) for r in revisions)
        return api.HistoryView(program_id=request.program_id, head_revision_id=head_id, revisions=statuses)

    @_guarded
    async def diff(self, request: api.DiffRequest, *, client):
        return api.DiffResponse(diff=self.service.compare(request.revision_id, request.other_revision_id,
                                                          client=client))

    @_guarded
    async def export(self, request: api.ExportRequest, *, client) -> ExportResult:
        """Allowlisted formats only. Source formats come from the stored payload (None or a foreign
        revision -> not_found, compacted -> expired); bundle formats from this revision's own bundle."""
        fmt = request.fmt
        if not api.is_export_format(fmt):
            raise _fail(api.not_found())
        if fmt in _SOURCE_EXPORTS:
            filename, media, pick = _SOURCE_EXPORTS[fmt]
            payload = self._refusal(self.service.source(request.revision_id, client=client))
            if payload is None:
                raise _fail(api.not_found())
            data = pick(payload).encode('utf-8')
            return self._export(request.revision_id, fmt, filename, media, data)
        download = await asyncio.to_thread(self.service.open_artifact, request.revision_id, fmt, client=client)
        try:
            limit = api.export_byte_limit(fmt)
            if download.size > limit:
                raise _fail(api.too_large('response_too_large'))
            data = await asyncio.to_thread(self._read_all, download, limit)
            return self._export(request.revision_id, fmt, download.filename, download.mime_type, data,
                                sha256=download.sha256 or None)
        finally:
            download.close()

    @_guarded
    async def export_stream(self, request: api.ExportRequest, *, client) -> ExportStream:
        """Same checks and metadata as ``export`` but the body is not buffered: the lease stays open and the
        caller streams ``blocks()`` then calls ``close()``. open_artifact has already streamed the stored file's
        digest against the recorded one, so the advertised sha256 is verified before a byte is sent; the
        blocks are hashed again as they go out."""
        fmt = request.fmt
        if not api.is_export_format(fmt):
            raise _fail(api.not_found())
        if fmt in _SOURCE_EXPORTS:
            result = await self.export(request, client=client)
            return ExportStream(result.metadata, _BytesDownload(result.data), len(result.data))
        download = await _open_shielded(self.service, request.revision_id, fmt, client)
        try:
            limit = api.export_byte_limit(fmt)
            if download.size > limit:
                raise _fail(api.too_large('response_too_large'))
            digest = download.sha256 or await asyncio.to_thread(self._digest, download, limit)
            meta = api.ExportMetadata(revision_id=request.revision_id, fmt=fmt, filename=download.filename,
                                      content_type=download.mime_type, size_bytes=download.size, sha256=digest)
            return ExportStream(meta, download, limit)
        except BaseException:
            download.close()
            raise

    @staticmethod
    def _digest(download, limit) -> str:
        import hashlib
        hasher, total = hashlib.sha256(), 0
        for block in iter(lambda: download.file.read(_CHUNK), b''):
            total += len(block)
            if total > limit:
                raise _fail(api.too_large('response_too_large'))
            hasher.update(block)
        download.file.seek(0)
        return hasher.hexdigest()

    @staticmethod
    def _read_all(download, limit) -> bytes:
        parts, total = [], 0
        while True:
            block = download.file.read(_CHUNK)
            if not block:
                break
            total += len(block)
            if total > limit:
                raise _fail(api.too_large('response_too_large'))
            parts.append(block)
        return b''.join(parts)

    @staticmethod
    def _export(revision_id, fmt, filename, media, data, *, sha256=None) -> ExportResult:
        import hashlib
        digest = hashlib.sha256(data).hexdigest()
        if sha256 is not None and sha256 != digest:
            raise _fail(api.error('artifacts_altered'))
        meta = api.ExportMetadata(revision_id=revision_id, fmt=fmt, filename=filename, content_type=media,
                                  size_bytes=len(data), sha256=digest)
        return ExportResult(metadata=meta, data=data)
