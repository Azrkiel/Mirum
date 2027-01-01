"""Accepted revisions of a Reverie 0.2 construction design (LANGUAGE-0.2.md section 10).

A proposal (a whole new source) is compiled, checked with the backend's ``supports()`` and built. Only a
proposal that passes all three becomes the accepted revision. Any failure returns one typed diagnostic with
its span and leaves the last accepted revision exactly as it was. Nothing here falls back to another backend.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ['ConstructRevision', 'Proposal', 'ConstructSession', 'Edit', 'EditClosed', 'EditForgotten']


@dataclass(frozen=True)
class ConstructRevision:
    number: int
    source: bytes
    source_sha256: str
    ir_sha256: str
    fixed_requirements_sha256: str
    step_sha256: str | None
    measured: dict | None
    interfaces: tuple = ()  # Reverie 0.4 (R3): (component, interface SHA-256) of every declared component
    predicates: tuple = ()  # the worker's predicate verdicts for this revision


@dataclass(frozen=True)
class Proposal:
    accepted: bool
    revision: ConstructRevision | None  # the accepted revision after this proposal (new or unchanged)
    diagnostic: dict | None = None  # code, category, message, hint, span, and field or step
    # Reverie 0.4 (R3): components whose interface hash is new, changed or gone against the accepted revision. A
    # change to a contract goes to review like a requirement change; with ``fixed_contracts`` it is refused.
    contract_changes: tuple = ()
    # Reverie 0.11, section 6: numbered faces and edges that name another line than in the accepted revision (references.Stale)
    stale_references: tuple = ()


class EditClosed(RuntimeError):
    """The edit ended already, and an edit ends once."""


class EditForgotten(RuntimeError):
    """Neither ``commit()`` nor ``rollback()`` was called. The edit was rolled back."""


class Edit:
    """One change to the accepted revision that ends exactly once (LANGUAGE-0.11.md section 7), from ``ConstructSession.edit()``."""

    def __init__(self, session: 'ConstructSession'):
        if session.current is None:
            raise ValueError('there is no accepted revision to edit; propose a whole design first')
        self._session, self.base = session, session.current
        self.source: bytes = session.current.source  # with everything that was applied; stays readable
        self.ended: str | None = None  # 'committed' | 'rolled back'

    def _open(self) -> None:
        if self.ended is not None:
            raise EditClosed(f'this edit was {self.ended} already; open another one')

    def apply(self, patch: dict) -> list:
        """Applies a ``mel_patch_v0_1`` made for ``source`` as it is now, and returns what each operation reaches. A patch that is refused
        raises (PatchError or ReverieError), and the edit stays as it was."""
        from engineering.language.patch import apply_patch_strict
        self._open()
        self.source, reaches = apply_patch_strict(self.source, patch)
        return reaches

    def commit(self) -> Proposal:
        """Proposes what was written. The edit is over either way, also when the proposal is refused."""
        self._open()
        self.ended = 'committed'
        if self._session.current is not self.base:
            return self._session._refuse({
                'code': 'stale_edit', 'category': 'review', 'field': None, 'span': None,
                'message': f'this edit was opened on revision {self.base.number}, and revision {self._session.current.number} is the accepted one now',
                'hint': 'Open another edit and apply the change to the new revision.'})
        return self._session.propose(self.source)

    def rollback(self) -> None:
        self._open()
        self.ended = 'rolled back'

    def __enter__(self) -> 'Edit':
        self._open()
        return self

    def __exit__(self, kind, exc, trace) -> None:
        if self.ended is None:
            self.rollback()
            if kind is None:
                raise EditForgotten('the edit was neither committed nor rolled back; nothing was changed')


def _warm_default() -> bool:
    from .adapters.occt import warm_worker_enabled
    return warm_worker_enabled()


def _cache_default() -> bool:
    from .adapters.occt import step_cache_enabled
    return step_cache_enabled()


def _verdict_default() -> bool:
    from .adapters.occt import verdict_cache_enabled
    return verdict_cache_enabled()


@dataclass
class ConstructSession:
    """``warm_worker`` (Reverie speed S1): keep one OCCT worker process alive for this session's builds. On by
    default on POSIX; the default follows the ``MIRUM_OCCT_WARM_WORKER`` setting (any value but ``1`` turns it
    off). A warm build returns the same STEP bytes, measurements and verdicts as a cold one. ``close()`` stops
    the worker. ``step_cache`` (Reverie speed S2, ``MIRUM_OCCT_STEP_CACHE``) also reuses unchanged steps and
    ``verdict_cache`` (S3, ``MIRUM_OCCT_VERDICT_CACHE``) carries clearance verdicts; both follow the same rule.
    When the process already holds ``MIRUM_OCCT_WARM_WORKER_MAX`` warm workers, the session builds with a
    one-shot process (same bytes, no cache) and tries again for a worker at its next build."""

    backend: str = 'occt'
    build: bool = True
    # Reverie 0.4 (R3): refuse any proposal that adds, changes or removes a component interface (the setting for an
    # AI or patch proposal, which may edit component bodies but never contracts)
    fixed_contracts: bool = False
    workdir: Path | None = None
    revisions: list = field(default_factory=list)
    warm_worker: bool = field(default_factory=_warm_default)
    # Reverie speed S2: reuse unchanged steps from the warm worker's in-process cache. On by default on POSIX
    # (follows MIRUM_OCCT_STEP_CACHE); it has an effect only with the warm worker on.
    step_cache: bool = field(default_factory=_cache_default)
    # Reverie speed S3: carry clearance verdicts from the same worker. On by default on POSIX (follows
    # MIRUM_OCCT_VERDICT_CACHE); it has an effect only with the warm worker on.
    verdict_cache: bool = field(default_factory=_verdict_default)
    answers: object = None  # Reverie 0.11: the table (language.answers.Answers) for the questions of a design
    _worker: object = field(default=None, repr=False)
    last_timing: tuple = field(default=(), repr=False)  # the last build's timing record, never compared
    last_cache: dict | None = field(default=None, repr=False)  # the last build's reused and rebuilt steps

    def close(self) -> None:
        if self._worker is not None:
            self._worker.close()
            self._worker = None

    def _adapter(self):
        from .adapters.occt import OcctConstructAdapter, WarmConstructWorker, WarmWorkerLimitReached
        if not self.warm_worker:
            return OcctConstructAdapter()
        if self._worker is None:
            try:
                self._worker = WarmConstructWorker(cwd=str(self.workdir) if self.workdir else None)
            except WarmWorkerLimitReached:
                return OcctConstructAdapter()  # the process is at its warm-worker cap: one-shot, same bytes
        return OcctConstructAdapter(worker=self._worker, step_cache=self.step_cache,
                                    verdict_cache=self.verdict_cache)

    @property
    def current(self) -> ConstructRevision | None:
        return self.revisions[-1] if self.revisions else None

    def _refuse(self, diagnostic: dict) -> Proposal:
        return Proposal(False, self.current, diagnostic)

    def edit(self) -> Edit:
        """A change to the accepted revision, for a ``with`` block."""
        return Edit(self)

    def propose(self, source: bytes | str) -> Proposal:
        from engineering.language.diagnostics import ReverieError
        from engineering.language.semantic import compile_construction
        from .adapters.occt import construct_supports
        data = source.encode('utf-8') if isinstance(source, str) else bytes(source)
        try:
            compiled = compile_construction(data, answers=self.answers)
        except ReverieError as exc:
            d = exc.diagnostic
            return self._refuse({'code': d.code, 'category': d.category, 'message': d.message, 'hint': d.hint,
                                 'field': d.field, 'span': {'line': d.span.start.line, 'column': d.span.start.column,
                                                            'end_line': d.span.end.line,
                                                            'end_column': d.span.end.column}})
        changes, stale = (), ()
        current = self.current
        if current is not None:
            from engineering.language.references import stale_references
            stale = tuple(stale_references(current.source, data))
            changes = contract_changes(dict(current.interfaces), dict(compiled.interfaces))
        if changes and self.fixed_contracts:
            names = ', '.join(f'{name} ({what})' for name, what in changes)
            return Proposal(False, current, {
                'code': 'contract_changed', 'category': 'review', 'field': None, 'span': None,
                'message': f'this proposal changes component contracts: {names}',
                'hint': 'A contract change goes to review; change the component bodies only, or ask for review.'},
                changes, stale)
        support = construct_supports(compiled.ir, self.backend)
        if not support.supported:
            return self._refuse(_from_construct(support.diagnostics[0]))
        step_sha, measured = None, None
        if self.build:
            if self.backend != 'occt':  # pragma: no cover - construct_supports refuses every other backend
                return self._refuse({'code': 'MEL-X001', 'category': 'execution', 'message': 'no construct adapter',
                                     'hint': '', 'step': None, 'span': None})
            out = Path(tempfile.mkdtemp(prefix='reverie-rev-', dir=self.workdir))
            result = self._adapter().build_sync(compiled.ir, out)
            self.last_timing = result.timing
            self.last_cache = None if result.cache is None else dict(result.cache)
            if not result.ok:
                return self._refuse(_from_construct(result.diagnostics[0]))
            step_sha, measured = result.step_sha256, dict(result.measured)
            verdicts = tuple(result.predicates)
        else:
            verdicts = ()
        revision = ConstructRevision(len(self.revisions) + 1, data, compiled.source_sha256, compiled.ir_sha256,
                                     compiled.fixed_requirements_sha256, step_sha, measured,
                                     tuple(getattr(compiled, 'interfaces', ())), verdicts)
        self.revisions.append(revision)
        return Proposal(True, revision, None, changes, stale)


def contract_changes(before: dict, after: dict) -> tuple:
    """(component, 'new' | 'changed' | 'removed') for every interface hash that differs, by name."""
    out = []
    for name in sorted(set(before) | set(after)):
        if name not in before:
            out.append((name, 'new'))
        elif name not in after:
            out.append((name, 'removed'))
        elif before[name] != after[name]:
            out.append((name, 'changed'))
    return tuple(out)


def _from_construct(d) -> dict:
    span = None if d.span is None else {'line': d.span.line, 'column': d.span.column, 'end_line': d.span.end_line,
                                        'end_column': d.span.end_column}
    return {'code': d.code, 'category': d.category, 'message': d.message, 'hint': d.hint, 'step': d.step,
            'backend': d.backend, 'span': span}
