"""H3: durable wide-beam attempts bound to RevisionService settlement.

The wrong-delivery product regression uses native STEP inspection. Other fixture grades come from FixtureGrader, a SYNTHETIC stand-in for the score/verify entry points of
cad_evaluations.wide_beam. No solver runs here and no result below is a native solver computation; the
two-solver replay and the five native controls are a separate, pinned-image activity. The fixture values only
approximate the committed controls so that pass, fail and inconclusive are exercised through settlement.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import itertools
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from io import BytesIO
from math import nextafter
from types import SimpleNamespace

import pytest

from engineering import contracts
from engineering.admission import AdmissionBusy
from engineering.contracts import ArtifactIdentity, BundleIdentity, Lifecycle, Outcome
from engineering.program import transactions
from engineering.program import wide_beam_attempts as wba
from engineering.program.transactions import RevisionService
from engineering.store import is_private_candidate_job
from tests.test_program_revision_records import H, bundle, compiled, lock, make_rev  # noqa: F401
from tests.test_program_revisions import Clock, HostStore, evolve, hexid, payload

CLIENT = 'c'
CASE = 'c' * 64  # synthetic reviewed case digest (stands in for wide_beam.CASE_SHA256)
RANGE = {'kind': 'range', 'low_mm': 6, 'high_mm': 8}
GEOMETRY_BUILT = getattr(Outcome, 'GEOMETRY_BUILT', SimpleNamespace(value='geometry_built'))
# thickness -> (finest primary d, finest reference, last primary change, last reference change); synthetic.
CONTROLS = {
    6.0: (0.653306, 0.651, 0.001756, 0.0012),
    6.56162: (0.499951, 0.4995, 0.001314, 0.001),
    7.25: (0.371041, 0.3705, 0.0009515, 0.0005),
    8.0: (0.276495, 0.2762, 0.0006925, 0.0004),
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_doc(record) -> str:
    return sha(json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())


def step_bytes(thickness: str) -> bytes:
    return (f'ISO-10303-21;\n/* synthetic wide-beam fixture h={thickness} */\nEND-ISO-10303-21;\n').encode()


def bundle_with(base, step, *, wide=True):
    fields = base.model_dump()
    model = getattr(contracts, 'PrivateBuildBundleIdentity', None) if wide else None
    payloads = base.payloads
    if model is not None:
        fields['kind'] = 'private_build'
        payloads = tuple(p for p in payloads if p.path in contracts.WIDE_BEAM_BUILD_PAYLOADS)
    fields['payloads'] = tuple(ArtifactIdentity(path=p.path, sha256=sha(step), bytes=len(step))
                               if p.path == 'model.step' else p for p in payloads)
    fields['stored_bytes'] += len(step)
    return (model or BundleIdentity).model_validate(fields)


def settings_rows(**changes):
    """Synthetic agreeing settings rows, one per registered field. ``changes`` alter the modulus row."""
    rows = [{'field': name, 'reviewed': 1, 'effective': 1, 'unit': None, 'agrees': True}
            for name in sorted(wba.SETTINGS_ROWS)]
    next(r for r in rows if r['field'] == 'primary.material.youngs_modulus_mpa').update(changes)
    return rows


class FixtureGrader:
    """Synthetic score/verify with the CLI's call shape. Never a solver result."""

    # Declared synthetic: the settings gate and publication do not demand a native settings probe.
    synthetic = True

    def __init__(self, case=CASE):
        self.case = case
        self.calls = []
        self.on_score = None
        self.raises = None
        self.status = None
        self.step_sha = None
        self.tamper_u = False
        self.fixed_nonce = False
        self._nonce = itertools.count(1)

    def case_sha256(self):
        return self.case

    def score(self, order, step, out):
        self.calls.append(order.attempt_id)
        if self.on_score is not None:
            self.on_score(order)
        if self.raises is not None:
            raise self.raises
        out.mkdir()
        data = step.read_bytes()
        (out / 'candidate.step').write_bytes(data)
        (out / 'worker.log').write_bytes(b'synthetic fixture worker\n')
        h = float(re.search(rb'h=([0-9.]+)', data).group(1))
        d, ref, p, r = CONTROLS[h]
        cross = abs(d - ref)
        u = max(0.001, 2 * p, 2 * r, cross)
        status = 'pass' if d < 0.5 - u else 'fail' if d > 0.5 + u else 'inconclusive'
        measurement = {'status': status, 'displacement_mm': d, 'limit_mm': 0.5, 'signed_margin_mm': 0.5 - d,
                       'numerical_uncertainty_mm': 0.0005 if self.tamper_u else u,
                       'displacement_interval_mm': [d - u, d + u], 'reference_displacement_mm': ref,
                       'cross_solver_difference_mm': cross, 'last_primary_change_mm': p,
                       'last_reference_change_mm': r}
        record = {'schema': 'mirum-cad-wide-beam-score/2', 'status': self.status or status,
                  'binding': {'case_sha256': self.case, 'step_sha256': self.step_sha or sha(data)},
                  'geometry': {'dimensions_mm': [100.0, 20.0, h]}, 'measurement': measurement,
                  'fixture_nonce': 0 if self.fixed_nonce else next(self._nonce)}
        record['receipt_sha256'] = digest_doc(record)
        (out / 'receipt.json').write_text(json.dumps(record, sort_keys=True), encoding='utf-8')
        return record

    def verify(self, step, receipt, artifacts):
        record = json.loads(receipt.read_text(encoding='utf-8'))
        digest = record.pop('receipt_sha256')
        if digest_doc(record) != digest:
            raise ValueError('receipt_digest')
        if sha(step.read_bytes()) != record['binding']['step_sha256']:
            raise ValueError('stale_step')
        return {'receipt_sha256': digest, 'step_sha256': record['binding']['step_sha256'], **record['measurement']}


def synthetic_beam_lock(base):
    """Use a beam registry and adapter, not the M3 fixture's registry with a different name."""
    from engineering.program.registry import WIDE_BEAM_REGISTRY_VERSION
    from engineering.program.wide_beam_bridge import CAPABILITY_VERSION, PLAN_ADAPTER_VERSION, RESOURCE_POLICY
    data = base.model_dump()
    data.update(capability_id=wba.WIDE_BEAM_CAPABILITY, capability_version=CAPABILITY_VERSION,
                registry_version=WIDE_BEAM_REGISTRY_VERSION, resource_policy_version=RESOURCE_POLICY,
                numerical_policy_version='mirum-cad-wide-beam-v1', exports=('step',))
    data['backend_lock'].update(adapter_version=PLAN_ADAPTER_VERSION, export_formats=('step',))
    return type(base).model_validate(data)


class World:
    def __init__(self, tmp_path, monkeypatch, lock, bundle, *, grader=None, wide=True, archive=True):
        self.tmp, self.bundle, self.lock = tmp_path, bundle, lock
        self.wlock = synthetic_beam_lock(lock)
        self.grader = grader if grader is not None else FixtureGrader()
        self.host, self.clock = HostStore(), Clock()
        self.host.db.execute('ALTER TABLE jobs ADD COLUMN key TEXT')
        self.runs, self.steps = {}, {}
        monkeypatch.setattr(transactions, 'parse_run', lambda value: self.runs[value])
        self.pub = SimpleNamespace(quick_check=lambda job, b: None, expires_at=lambda job: 1e12,
                                   validate=lambda job, b: None, lease=self.lease, open_lease=self.open_lease)
        self.archive = wba.DirectoryArchive(tmp_path / 'archive') if archive else None
        self.wide = wide
        self.start()
        self.pid = self.svc.create_program(CLIENT)

    def start(self):
        """(Re)start the service on the same database; the constructor runs recovery."""
        self.attempts = (wba.WideBeamAttempts(self.host, clock=self.clock, grader=self.grader,
                                              archive=self.archive, work_root=self.tmp / 'work')
                         if self.wide else None)
        jobs = SimpleNamespace(store=self.host, publisher=self.pub, cancel=lambda job_id: None)
        briefs = SimpleNamespace(repository=SimpleNamespace(store=self.host))
        self.svc = RevisionService(self.host, jobs, self.pub, briefs, clock=self.clock, verifier=None,
                                   wide_beam=self.attempts)
        self.rs = self.svc.revision_store

    @contextmanager
    def lease(self, job_id, fmt, *, envelope=None):
        download = self.open_lease(job_id, fmt, envelope=envelope)
        try:
            yield download
        finally:
            download.file.close()

    def open_lease(self, job_id, fmt, *, envelope=None):
        assert fmt == 'step'
        data = self.steps[job_id]
        assert next(p for p in envelope.payloads if p.path == 'model.step').sha256 == sha(data)
        return SimpleNamespace(file=BytesIO(data), sha256=sha(data), size=len(data))

    def stage(self, n, parent=None, *, rev_lock=None):
        rid = hexid(n)
        rev = make_rev(rev_lock or self.wlock, self.bundle, revision_id=rid, program_id=self.pid, parent=parent,
                       evidence_revision_id=rid, state='staged', brief_id=None, job_id=None, bundle=None,
                       published_seq=None)
        with self.host.transaction() as db:
            assert self.rs.insert_staged(db, rev, payload(), expected_parent=parent) is None
        return rev

    def select(self, rid, thickness='7.25', unit='mm', permitted=None):
        return self.attempts.select(rid, client=CLIENT, value=thickness, unit=unit,
                                    permitted=permitted or RANGE, case_sha256=CASE, reviewed_by='engineer-1')

    def admit(self, rev, request_id=None, brief_id=None):
        with self.host.transaction() as db:
            return self.attempts.admit(db, rev, request_id=request_id or 'program-revision:' + rev.revision_id,
                                       brief_id=brief_id or hexid(0x2000 + int(rev.revision_id, 16)))

    def candidate(self, n, parent=None, *, thickness='7.25', unit='mm', delivered=None, permitted=None,
                  select=True, admit=True, rev_lock=None):
        """A wide-beam revision linked to a completed accepted job whose model.step holds ``delivered``."""
        rev = self.stage(n, parent, rev_lock=rev_lock)
        rid, job, brief = rev.revision_id, hexid(0x1000 + n), hexid(0x2000 + n)
        if select:
            chosen = self.select(rid, thickness, unit, permitted)
            assert isinstance(chosen, wba.Selection), chosen
        if admit:
            attempt = self.admit(rev, brief_id=brief)
            assert isinstance(attempt, wba.Attempt), attempt
        running = evolve(rev, state='running', job_id=job, brief_id=brief)
        with self.host.transaction() as db:
            assert self.rs.transition(db, running, expected_state='staged', event='linked')
        data = step_bytes(delivered or thickness)
        self.steps[job] = data
        self.host.db.execute('INSERT INTO briefs(id, record) VALUES (?,?)', (brief, '{}'))
        self.host.db.execute('INSERT INTO jobs(id, brief, record) VALUES (?,?,?)', (job, brief, job))
        self.host.db.execute('INSERT INTO publications(job, record, expires) VALUES (?,?,?)', (job, '{}', 1e12))
        wide = wba.is_wide_beam(rev)
        self.runs[job] = SimpleNamespace(job_id=job, lifecycle=Lifecycle.COMPLETED,
                                         outcome=GEOMETRY_BUILT if wide else Outcome.ACCEPTED,
                                         bundle=bundle_with(self.bundle, data, wide=wide), brief_sha256=H,
                                         fixed_requirements_sha256=H)
        return rid

    def grade(self, rid):
        return asyncio.run(self.svc._grade_wide_beam(rid))

    def land(self, n, parent=None, thickness='8', **kw):
        rid = self.candidate(n, parent, thickness=thickness, **kw)
        self.grade(rid)
        return self.svc.settle(rid)

    def head(self):
        view = self.svc.current(self.pid, client=CLIENT)
        return None if view is None else view.revision.revision_id

    def attempt(self, rid):
        found = self.attempts.attempts_for(rid)
        assert len(found) == 1, found
        return found[0]

    def events(self, rid):
        return [e['event'] for e in self.attempts.journal(rid)]


@pytest.fixture
def world(tmp_path, monkeypatch, lock, bundle):
    return lambda **kw: World(tmp_path, monkeypatch, lock, bundle, **kw)


# ---------------------------------------------------------------- first regression (section 5.1 / 16.1)

def test_selected_7_25_delivered_8mm_genuine_pass_is_a_delivery_mismatch_and_keeps_the_head(world):
    w = world()
    assert w.land(1, None, '8').state == 'published'
    rid = w.candidate(2, hexid(1), thickness='7.25', delivered='8')
    w.grade(rid)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'wide_beam_delivery_mismatch')
    assert w.head() == hexid(1)
    attempt = w.attempt(rid)
    # The genuine 8 mm grade and its audit are retained under THIS attempt; nothing publishes.
    assert attempt.state == 'withheld' and attempt.reason == 'wide_beam_delivery_mismatch'
    assert attempt.grade.status == 'pass' and attempt.audit.ok and attempt.archive is not None
    assert (attempt.selected_mm, attempt.grade.measured_mm) == (7.25, 8.0)
    assert attempt.summary()['thickness_difference_mm'] == 0.75


def test_product_retains_wrong_delivery_without_solving(world, monkeypatch):
    import sys, json
    from pathlib import Path
    from engineering.program import wide_beam_product as product
    from .test_wide_beam_worker import _PINNED
    if _PINNED is not None:
        pytest.skip(_PINNED)
    w = world()
    assert w.land(1, None, '8').state == 'published'
    data = (Path(__file__).resolve().parents[2] / 'docs/cad-evaluations/wide-beam-evidence/8mm.step').read_bytes()
    grader = product.ProductGrader()
    monkeypatch.setattr(sys.modules[__name__], 'CASE', grader.case_sha256())
    monkeypatch.setattr(sys.modules[__name__], 'step_bytes', lambda _: data)
    w.attempts.grader = grader
    rid = w.candidate(2, hexid(1), thickness='7.25', delivered='8')
    w.grade(rid)
    out = w.svc.settle(rid)
    a = w.attempt(rid)
    assert out.reason == 'wide_beam_delivery_mismatch', a.grade
    assert a.state == 'withheld' and w.head() == hexid(1)
    assert a.grade.status == 'delivery_mismatch' and a.audit is None
    assert a.grade.measured_mm == pytest.approx(8, abs=1e-6)
    assert a.grade.step_sha256 == sha(data) and a.grade.case_sha256 == grader.case_sha256()
    assert a.archive and w.archive.validate(a.archive) is None
    folder = w.archive.root / a.attempt_id
    assert (folder / 'sealed-input.step').read_bytes() == data
    record = json.loads((folder / 'native-outcome.json').read_bytes())
    assert record['attempt_id'] == a.attempt_id and record['step_sha256'] == sha(data)
    assert record['dimension_check']['difference_mm'] == pytest.approx(.75, abs=1e-6)
    assert not record['publishable'] and not (folder / 'receipt.json').exists()
    assert all(s['stage'] != 'score' for s in record['stages'])


# ---------------------------------------------------------------- verdicts through settlement (D1, D2)

def test_reviewed_8mm_pass_publishes_and_the_download_is_the_graded_bytes(world):
    w = world()
    out = w.land(1, None, '8')
    assert out.state == 'published' and w.head() == hexid(1)
    attempt = w.attempt(hexid(1))
    assert attempt.state == 'published'
    step = next(p for p in out.bundle.payloads if p.path == 'model.step')
    assert step.sha256 == attempt.step_sha256 == attempt.grade.step_sha256 == attempt.audit.step_sha256
    assert step.sha256 == sha(w.steps[hexid(0x1001)])
    with w.svc.open_artifact(out.revision_id, 'step', client=CLIENT).file as snapshot:
        assert sha(snapshot.read()) == attempt.step_sha256
    assert w.events(hexid(1)) == ['selected', 'admitted', 'dispatched', 'graded', 'completed', 'published']
    summary = attempt.summary()
    assert summary['verdict'] == 'pass' and summary['signed_margin_mm'] > 0
    assert summary['displacement_interval_mm'][1] < 0.5


@pytest.mark.parametrize(('thickness', 'reason'), [('6', 'wide_beam_fail'),
                                                   ('6.56162', 'wide_beam_inconclusive')])
def test_fail_and_inconclusive_withhold_and_keep_the_accepted_head(world, thickness, reason):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness=thickness)
    w.grade(rid)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', reason)
    assert w.head() == hexid(1)
    attempt = w.attempt(rid)
    assert attempt.state == 'withheld' and attempt.audit.ok and attempt.archive is not None
    summary = attempt.summary()
    assert summary['reference_displacement_mm'] == attempt.grade.measurement['reference_displacement_mm']
    low, high = summary['displacement_interval_mm']
    if thickness == '6':
        assert attempt.summary()['signed_margin_mm'] < 0 and low > 0.5
    else:
        assert low < 0.5 < high and attempt.grade.measurement['displacement_mm'] < 0.5


def test_equivalent_unit_selection_normalizes_and_still_needs_every_gate(world):
    w = world()
    rid = w.candidate(1, None, thickness='0.725', unit='cm', delivered='7.25')
    selection = w.attempts.selection_for(rid)
    assert (selection.value, selection.unit, selection.selected_mm) == ('0.725', 'cm', 7.25)
    w.grade(rid)
    assert w.svc.settle(rid).state == 'published'


# ---------------------------------------------------------------- numerical decision units

def test_comparator_contact_is_inconclusive_and_neighbours_decide():
    assert wba.decide(0.375, 0.125) == 'inconclusive'
    assert wba.decide(nextafter(0.375, 0.0), 0.125) == 'pass'
    assert wba.decide(0.625, 0.125) == 'inconclusive'
    assert wba.decide(nextafter(0.625, 1.0), 0.125) == 'fail'
    assert wba.allowance(0.0001, 0.0002, 0.0003) == 0.001
    assert wba.allowance(0.0009515, 0.0005, 0.000541) == 2 * 0.0009515


def test_thickness_agreement_is_inclusive_and_just_outside_mismatches():
    assert wba.thickness_agrees(7.0, 7.0 + 2 ** -20, tolerance_mm=2 ** -20)
    assert not wba.thickness_agrees(7.0, 7.0 + 2 ** -19, tolerance_mm=2 ** -20)
    assert wba.thickness_agrees(7.25, 7.25)
    assert not wba.thickness_agrees(7.25, 7.2500011)
    assert wba.to_mm('0.725', 'cm') == 7.25 and wba.to_mm('0.008', 'm') == 8.0


# ---------------------------------------------------------------- review handoff

def test_selection_refusals_and_idempotent_repeat(world):
    w = world()
    rid = w.stage(1).revision_id
    assert w.select(rid, '8.5').reason == 'outside_qualified_range'
    assert w.select(rid, '7', permitted={'kind': 'catalogue', 'values_mm': [7.25, 8]}).reason == 'outside_permitted'
    assert w.select(rid, '7', unit='furlong').reason == 'unit_unsupported'
    assert w.select(rid, 'seven').reason == 'value_invalid'
    assert w.select(rid, '7', permitted={'kind': 'range', 'low_mm': 5, 'high_mm': 8}).reason == 'permitted_invalid'
    first = w.select(rid, '7.25', permitted={'kind': 'catalogue', 'values_mm': [7.25, 8]})
    assert isinstance(first, wba.Selection)
    again = w.select(rid, '7.25', permitted={'kind': 'catalogue', 'values_mm': [7.25, 8]})
    assert again.sha256 == first.sha256
    assert w.select(rid, '8', permitted={'kind': 'catalogue', 'values_mm': [7.25, 8]}).reason == 'selection_conflict'
    with pytest.raises(KeyError):
        w.attempts.select(rid, client='other', value='8', unit='mm', permitted=RANGE, case_sha256=CASE,
                          reviewed_by='x')
    plain = w.stage(2, rev_lock=w.lock).revision_id
    assert w.select(plain, '8').reason == 'not_wide_beam'


# ---------------------------------------------------------------- R1: duplicate and conflicting identities

def test_duplicate_admit_returns_one_attempt_and_conflicting_identity_is_refused(world):
    w = world()
    rev = w.stage(1)
    assert w.admit(rev).reason == 'selection_missing'
    w.select(rev.revision_id, '8')
    first = w.admit(rev)
    assert isinstance(first, wba.Attempt)
    assert w.admit(rev).attempt_id == first.attempt_id
    assert w.admit(rev, brief_id=hexid(0xEEE)).reason == 'idempotency_conflict'
    assert w.admit(rev, request_id='another-request').reason == 'attempt_active'
    assert len(w.attempts.attempts_for(rev.revision_id)) == 1
    assert w.events(rev.revision_id).count('duplicate') == 1


def test_refused_admission_releases_the_attempt_and_a_retry_is_a_new_attempt(world):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    first = w.admit(rev)
    with w.host.transaction() as db:
        w.attempts.release_admission(db, rev.revision_id)
    retry = w.admit(rev)
    assert isinstance(retry, wba.Attempt) and retry.attempt_id != first.attempt_id
    states = sorted(a.state for a in w.attempts.attempts_for(rev.revision_id))
    assert states == ['admitted', 'failed']


def test_execute_never_enters_store_under_worker_lock(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    attempt = w.attempt(rid)
    original = w.host.transaction
    def checked_transaction():
        assert not w.attempts._worker_lock.locked(), 'worker lock held entering store'
        return original()
    monkeypatch.setattr(w.host, 'transaction', checked_transaction)
    result = asyncio.run(w.attempts.execute(attempt.attempt_id, w.steps[hexid(0x1001)]))
    assert result.state == 'complete'


def test_cancelling_probe_task_releases_admission(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief, _ = configure_run(w, monkeypatch, rev)
    async def probe():
        raise asyncio.CancelledError
    w.grader.probe_settings = probe
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
    assert w.attempt(rev.revision_id).state == 'failed'
    assert w.attempt(rev.revision_id).job_id is None


def test_claim_commit_failure_releases_registration(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    aid = w.attempt(rid).attempt_id
    original = w.host.transaction
    @contextmanager
    def broken():
        with original() as db:
            db.execute('SAVEPOINT injected')
            yield db
            db.execute('ROLLBACK TO injected')
            db.execute('RELEASE injected')
            raise sqlite3.OperationalError('injected commit failure')
    with monkeypatch.context() as m:
        m.setattr(w.host, 'transaction', broken)
        with pytest.raises(sqlite3.OperationalError, match='injected commit'):
            asyncio.run(w.attempts.execute(aid, w.steps[hexid(0x1001)]))
    assert aid not in w.attempts._workers
    assert w.attempt(rid).state == 'admitted'
    assert asyncio.run(w.attempts.execute(aid, w.steps[hexid(0x1001)])).state == 'complete'


def test_submission_failure_releases_worker(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    aid = w.attempt(rid).attempt_id
    async def run():
        def reject(*args):
            raise RuntimeError('executor stopped')
        monkeypatch.setattr(asyncio.get_running_loop(), 'run_in_executor', reject)
        with pytest.raises(RuntimeError, match='executor stopped'):
            await w.attempts.execute(aid, w.steps[hexid(0x1001)])
    asyncio.run(run())
    assert aid not in w.attempts._workers
    assert w.attempt(rid).state == 'interrupted'


@pytest.mark.parametrize('name', ['MANIFEST.JSON', 'Manifest.json.', 'manifest.json '])
def test_reserved_manifest_alias(tmp_path, name):
    archive = wba.DirectoryArchive(tmp_path / 'archive')
    source = tmp_path / 'input'
    source.mkdir()
    (source / name).write_bytes(b'payload')
    with pytest.raises(ValueError, match='archive_files'):
        archive.seal(hexid(5), source)
    assert not archive.root.exists()


def test_cancelled_queued_future_releases_registration(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    aid = w.attempt(rid).attempt_id
    async def run():
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        future.cancel()
        monkeypatch.setattr(loop, 'run_in_executor', lambda *args: future)
        with pytest.raises(asyncio.CancelledError):
            await w.attempts.execute(aid, w.steps[hexid(0x1001)])
    asyncio.run(run())
    assert aid not in w.attempts._workers
    assert w.attempt(rid).state == 'interrupted'


def test_manifest_hidden_until_flush(tmp_path, monkeypatch):
    archive = wba.DirectoryArchive(tmp_path / 'archive')
    source = tmp_path / 'input'
    source.mkdir()
    (source / 'sample').write_bytes(b'abc')
    aid = hexid(5)
    manifest = archive.root / aid / 'manifest.json'
    sync = wba.os.fsync
    def check(fd):
        assert not manifest.exists()
        sync(fd)
    monkeypatch.setattr(wba.os, 'fsync', check)
    assert archive.validate(archive.seal(aid, source)) is None


def test_double_task_cancel_preserves_native_admission(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief, job = configure_run(w, monkeypatch, rev)
    entered, unblock = threading.Event(), threading.Event()
    original = w.svc.jobs.admit
    def block(*args, **kwargs):
        result = original(*args, **kwargs)
        entered.set()
        assert unblock.wait(10)
        return result
    w.svc.jobs.admit = block
    async def run():
        task = asyncio.create_task(w.svc.run(rev.revision_id, brief, client=CLIENT))
        try:
            assert await asyncio.to_thread(entered.wait, 10)
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
        finally:
            unblock.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    with w.host.transaction() as db:
        assert w.attempts.revisions.get(db, rev.revision_id)[0].job_id == job


def test_second_executor_is_refused_and_one_grade_runs(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    attempt = w.attempt(rid)

    async def both():
        step = w.steps[hexid(0x1001)]
        return await asyncio.gather(w.attempts.execute(attempt.attempt_id, step),
                                    w.attempts.execute(attempt.attempt_id, step))

    results = asyncio.run(both())
    assert sorted(type(r).__name__ for r in results) == ['Attempt', 'AttemptRefusal']
    assert w.grader.calls == [attempt.attempt_id]
    assert w.svc.settle(rid).state == 'published'


def test_stale_lease_duplicate_and_conflicting_grades(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    attempt = w.attempt(rid)
    step = w.steps[hexid(0x1001)]
    order = w.attempts.claim(attempt.attempt_id, step_sha256=sha(step), step_bytes=len(step))
    assert isinstance(order, wba.WorkOrder)
    again = w.attempts.claim(attempt.attempt_id, step_sha256=order.step_sha256, step_bytes=len(step))
    assert again.reason == 'not_admitted'
    forged = dataclasses.replace(order, lease='0' * 32)
    failure = wba.Grade.failure('injected_operational_failure')
    assert w.attempts.record_grade(forged, failure).reason == 'stale_lease'
    assert w.attempts.record_grade(order, failure).state == 'graded'
    assert w.attempts.record_grade(order, failure).state == 'graded'  # identical repeat is idempotent
    assert w.attempts.record_grade(order, wba.Grade.failure('other')).reason == 'grade_conflict'
    assert w.attempts.record_completion(order, None, None).state == 'complete'
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'wide_beam_grader_failure')
    assert w.attempt(rid).state == 'failed' and w.head() is None


# ---------------------------------------------------------------- R2: cancellation precedence

def test_cancel_after_an_audited_pass_wins_over_publication(world):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    assert w.attempt(rid).state == 'complete'
    out = asyncio.run(w.svc.cancel(rid, client=CLIENT))
    assert out.state == 'cancelled' and w.head() == hexid(1)
    attempt = w.attempt(rid)
    assert attempt.state == 'cancelled' and attempt.grade.status == 'pass'
    assert w.svc.settle(rid).state == 'cancelled'


def test_cancel_during_solve_refuses_the_late_output(world):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='8')
    w.grader.on_score = lambda order: w.svc._cancel_sync(rid, client=CLIENT)
    w.grade(rid)
    assert w.svc.view(rid, client=CLIENT).revision.state == 'cancelled'
    attempt = w.attempt(rid)
    assert attempt.state == 'cancelled' and attempt.grade is None
    assert 'late_output_refused' in w.events(rid)
    assert w.head() == hexid(1)
    assert not list((w.tmp / 'work').glob('*/*'))  # the owned scratch is removed


def test_cancel_before_dispatch_never_grades(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    assert asyncio.run(w.svc.cancel(rid, client=CLIENT)).state == 'cancelled'
    w.grade(rid)
    assert w.grader.calls == [] and w.attempt(rid).state == 'cancelled' and w.head() is None


# ---------------------------------------------------------------- R4: siblings complete in reverse order

def test_two_candidates_on_one_parent_settle_in_reverse_order(world):
    w = world()
    w.land(1, None, '8')
    a = w.candidate(2, hexid(1), thickness='8')
    b = w.candidate(3, hexid(1), thickness='7.25')
    w.grade(a)
    w.grade(b)
    assert w.svc.settle(b).state == 'published'
    out = w.svc.settle(a)
    assert (out.state, out.reason) == ('conflict', 'stale_parent')
    assert w.head() == b
    loser = w.attempt(a)
    assert loser.state == 'stale' and loser.grade.status == 'pass' and loser.audit.ok


def test_restore_uses_the_pinned_wide_beam_bundle_without_grading_again(world, monkeypatch):
    w = world()
    baseline = w.land(1, None, '8')
    later = w.land(2, baseline.revision_id, '7.25')
    before = list(w.grader.calls)
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    restored = asyncio.run(w.svc.restore(baseline.revision_id, expected_head=later.revision_id, client=CLIENT))
    assert restored.state == 'published' and restored.evidence_revision_id == baseline.revision_id
    assert restored.bundle == baseline.bundle
    w.start()
    assert w.head() == restored.revision_id
    assert w.svc.current(w.pid, client=CLIENT).revision.bundle == baseline.bundle
    assert w.grader.calls == before


# ---------------------------------------------------------------- R3: crash and recovery

def test_crash_between_grade_and_audit_recovers_as_interrupted_without_a_new_grade(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')

    def crash(*args, **kwargs):
        raise RuntimeError('injected crash before completion')

    monkeypatch.setattr(w.attempts, 'record_completion', crash)
    # A process crash never reaches the in-process stage diagnostic.
    monkeypatch.setattr(w.attempts, 'record_stage_failure', crash)
    with pytest.raises(RuntimeError):
        w.grade(rid)
    assert w.attempt(rid).state == 'graded'
    w.start()
    calls = list(w.grader.calls)
    assert w.attempt(rid).state == 'interrupted'
    view = w.svc.view(rid, client=CLIENT).revision
    assert (view.state, view.reason) == ('failed', 'wide_beam_interrupted')
    assert w.head() == hexid(1) and w.grader.calls == calls


def test_complete_audited_attempt_settles_once_on_recovery(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    w.start()
    assert w.head() == rid and w.attempt(rid).state == 'published'
    published = w.events(rid).count('published')
    w.start()
    assert w.events(rid).count('published') == published == 1
    assert [e.event for e in w.svc.journal(w.pid, client=CLIENT)].count('published') == 1


def test_settlement_crash_rolls_back_attempt_revision_and_head_together(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)

    def crash(point):
        if point == 'before_settle_commit':
            raise RuntimeError('crash before commit')

    monkeypatch.setattr(w.svc, '_crash_point', crash)
    with pytest.raises(RuntimeError, match='crash before commit'):
        w.svc.settle(rid)
    assert w.head() is None
    assert w.svc.view(rid, client=CLIENT).revision.state == 'running'
    assert w.attempt(rid).state == 'complete'
    w.start()
    assert w.head() == rid and w.attempt(rid).state == 'published'


def test_recovery_with_an_altered_archive_fails_closed(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    archived = w.tmp / 'archive' / w.attempt(rid).archive.location / 'receipt.json'
    archived.write_bytes(archived.read_bytes().replace(b'pass', b'PASS'))
    w.start()
    view = w.svc.view(rid, client=CLIENT).revision
    assert (view.state, view.reason) == ('failed', 'wide_beam_archive_altered')
    assert w.head() is None and w.attempt(rid).state == 'failed'


# ---------------------------------------------------------------- D5 / R5: wrong file, tampering, archive

def test_missing_archive_manifest_at_settlement_fails_closed(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    (w.tmp / 'archive' / w.attempt(rid).archive.location / 'manifest.json').unlink()
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'wide_beam_archive_missing') and w.head() is None


def test_unconfigured_archive_fails_closed(world):
    w = world(archive=False)
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.svc.settle(rid).reason == 'wide_beam_archive_missing'


def test_receipt_for_other_bytes_is_a_step_mismatch(world):
    w = world()
    w.grader.step_sha = 'e' * 64
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.svc.settle(rid).reason == 'wide_beam_step_mismatch' and w.head() is None


def test_recorded_allowance_that_does_not_recompute_is_refused(world):
    w = world()
    w.grader.tamper_u = True
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.svc.settle(rid).reason == 'wide_beam_measurement_inconsistent'


def test_historical_receipt_reuse_is_refused(world):
    w = world()
    w.grader.fixed_nonce = True
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='8')
    w.grade(rid)
    attempt = w.attempt(rid)
    assert (attempt.grade.status, attempt.grade.reason) == ('grader_failure', 'receipt_reused')
    assert w.svc.settle(rid).reason == 'wide_beam_receipt_reused' and w.head() == hexid(1)


# ---------------------------------------------------------------- D4: operational failures and admission

@pytest.mark.parametrize('mode', ['timeout', 'unknown_status'])
def test_operational_failures_never_publish(world, mode):
    w = world()
    if mode == 'timeout':
        w.grader.raises = TimeoutError('solver_wall_timeout')
    else:
        w.grader.status = 'excellent'
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'wide_beam_grader_failure') and w.head() is None
    assert w.attempt(rid).state == 'failed'


def test_effective_case_mismatch_refuses_before_any_grade(world):
    w = world(grader=FixtureGrader(case='d' * 64))
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.grader.calls == []
    assert w.svc.settle(rid).reason == 'wide_beam_case_mismatch'


def test_missing_selection_or_attempt_or_service_fails_closed(world):
    w = world()
    assert w.svc.settle(w.candidate(1, None, select=False, admit=False)).reason == 'wide_beam_selection_missing'
    assert w.svc.settle(w.candidate(2, None, admit=False)).reason == 'wide_beam_unevaluated'
    other = world(wide=False)
    rid = other.candidate(3, None, select=False, admit=False)
    assert other.svc.settle(rid).reason == 'wide_beam_unavailable' and other.head() is None


def test_non_wide_beam_revisions_keep_their_existing_settlement(world):
    w = world()
    rid = w.candidate(1, None, select=False, admit=False, rev_lock=w.lock)
    assert w.svc.settle(rid).state == 'published'
    assert w.attempts.attempts_for(rid) == ()


def configure_run(w, monkeypatch, rev, *, step=None):
    """Stub planning and the build job, leaving admission/link/grade/settle real."""
    job_id, brief_id = hexid(0x1001), hexid(0x2001)
    data = step_bytes('8') if step is None else step
    w.svc.briefs.repository.read = lambda draft_id: None
    w.svc.briefs.read_brief = lambda bid: None
    monkeypatch.setattr(transactions, 'compile_source', lambda *a, **kw: SimpleNamespace(
        source_sha256=rev.source_sha256, semantic_sha256=rev.semantic_sha256))
    monkeypatch.setattr(transactions, 'adapter_for_program', lambda *a: None)

    async def authorize(*a, **kw):
        return object()

    def admit(bid, key, client):
        assert (bid, client) == (brief_id, CLIENT)
        attempt = w.attempt(rev.revision_id)
        assert attempt.state == 'admitted' and attempt.brief_id == bid
        # One job key per attempt: a reused key would replay an earlier (possibly cancelled) job.
        assert key == 'program-revision:wide-beam:' + rev.revision_id + ':' + attempt.attempt_id
        with w.host.transaction() as db:
            db.execute('INSERT INTO briefs(id, record) VALUES (?,?)', (bid, '{}'))
            db.execute('INSERT INTO jobs(id, brief, record, key) VALUES (?,?,?,?)',
                       (job_id, bid, job_id, client + '\x00' + key))
            assert is_private_candidate_job(db, job_id)
            assert not is_private_candidate_job(db, hexid(0xEEEE))
        return SimpleNamespace(job=SimpleNamespace(job_id=job_id), owner=object())

    def start(admitted):
        assert admitted.job.job_id == job_id
        w.steps[job_id] = data
        w.runs[job_id] = SimpleNamespace(job_id=job_id, lifecycle=Lifecycle.COMPLETED, outcome=GEOMETRY_BUILT,
                                         bundle=bundle_with(w.bundle, data), brief_sha256=H,
                                         fixed_requirements_sha256=H)

    async def wait(jid):
        assert jid == job_id

    monkeypatch.setattr(transactions, 'authorize_run', authorize)
    w.svc.jobs.admit, w.svc.jobs.start, w.svc.jobs.wait = admit, start, wait
    return brief_id, job_id


def test_run_persists_intent_before_admission_and_owns_grading_and_settlement(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    brief_id, job_id = configure_run(w, monkeypatch, rev)

    async def run():
        refused = await w.svc.run(rev.revision_id, brief_id, client=CLIENT)
        assert refused.reason == 'selection_missing'
        w.select(rev.revision_id, '8')
        linked = await w.svc.run(rev.revision_id, brief_id, client=CLIENT)
        assert (linked.state, linked.job_id) == ('running', job_id)
        with pytest.raises(KeyError):
            w.svc.open_artifact(rev.revision_id, 'step', client=CLIENT)
        await w.svc.wait(rev.revision_id)
        conflicting = await w.svc.run(rev.revision_id, hexid(0xEEEE), client=CLIENT)
        assert conflicting.reason == 'idempotency_conflict'

    asyncio.run(run())
    attempt = w.attempt(rev.revision_id)
    assert attempt.state == 'published' and attempt.job_id == job_id
    assert w.head() == rev.revision_id


def test_settings_mismatch_is_recorded_before_native_job_admission(world, monkeypatch):
    from engineering.program import wide_beam_product as product

    w = world()
    assert w.land(1, None, '8').state == 'published'
    rev = w.stage(2, hexid(1))
    case = product.native.load_reviewed_case()
    case_digest = product.native.case_sha256(case)
    selection = w.attempts.select(rev.revision_id, client=CLIENT, value='0.725', unit='cm',
                                  permitted=RANGE, case_sha256=case_digest, reviewed_by='engineer-1')
    assert selection.selected_mm == 7.25
    brief_id, _ = configure_run(w, monkeypatch, rev)
    w.attempts.grader = product.ProductGrader()
    mismatch = {'field': 'primary.load.resultant_n', 'reviewed': [0, 0, 50], 'effective': [0, 0, 0.05],
                'unit': 'N', 'agrees': False}

    async def probe(reviewed_case):
        assert reviewed_case == case
        assert w.attempt(rev.revision_id).state == 'admitted'
        return {'outcome': 'settings_mismatch', 'reason': mismatch['field'], 'reviewed_case_sha256': case_digest,
                'settings_check': {'passed': False, 'mismatches': [mismatch]}, 'stages': [{'stage': 'settings'}]}

    def refuse_native(*args, **kwargs):
        pytest.fail('settings mismatch reached native job admission')

    monkeypatch.setattr(product.native, 'probe_wide_beam_settings', probe)
    w.svc.jobs.admit = refuse_native
    result = asyncio.run(w.svc.run(rev.revision_id, brief_id, client=CLIENT))
    assert result == wba.AttemptRefusal('settings_mismatch', mismatch['field'])
    attempt = w.attempt(rev.revision_id)
    assert (attempt.state, attempt.reason) == ('failed', 'settings_mismatch')
    assert attempt.job_id is None and attempt.grade is None and attempt.step_sha256 is None
    assert w.head() == hexid(1)
    settings, failed = w.attempts.journal(rev.revision_id)[-2:]
    assert (settings['event'], failed['event']) == ('settings_refused', 'failed')
    assert settings['attempt_id'] == attempt.attempt_id
    assert settings['detail']['settings_check']['mismatches'] == [mismatch]


@pytest.mark.parametrize('problem', ['case_mismatch', 'settings_mismatch', 'unavailable'])
def test_product_preflight_binds_selection_and_recovers_before_dispatch(world, monkeypatch, problem):
    from engineering.program import wide_beam_product as product
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief, _ = configure_run(w, monkeypatch, rev)
    w.attempts.grader = product.ProductGrader()
    w.attempts.grader.reviewed_settings = None  # synthetic rows and case: no reviewed values to compare
    ids = []

    async def probe():
        ids.append(w.attempts.attempts_for(rev.revision_id)[-1].attempt_id)
        bad = problem if len(ids) == 1 else None
        return {'outcome': 'unavailable' if bad == 'unavailable' else 'ok',
                'reviewed_case_sha256': 'd' * 64 if bad == 'case_mismatch' else CASE,
                'settings_check': {'passed': bad != 'settings_mismatch', 'mismatches': [],
                                   'fields': settings_rows()}}

    class ReachedAdmission(Exception):
        pass

    def admit(*args, **kwargs):
        raise ReachedAdmission

    w.attempts.grader.probe_settings = probe
    w.svc.jobs.admit = admit
    refused = asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
    assert refused.reason == problem
    assert w.attempt(rev.revision_id).job_id is None and w.head() is None
    if problem == 'unavailable':
        with pytest.raises(ReachedAdmission):
            asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
        assert len(set(ids)) == 2
    else:
        assert asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT)).reason == problem
        assert len(ids) == 1


def test_product_capacity_tracks_workers_until_release(world, tmp_path):
    from engineering.program.wide_beam_product import open_attempts
    w = world()
    w.host.root = tmp_path
    archive = open_attempts(w.host).archive
    reserve = 32 * 1024 * 1024
    assert archive.reservation_bytes == archive.attempt_limit == reserve
    w.attempts.archive = archive
    archive.max_bytes = 2 * reserve
    source = tmp_path / 'source'
    source.mkdir()
    with (source / 'sealed-input.step').open('wb') as stream:
        stream.truncate(reserve + 1)
    with pytest.raises(ValueError, match='archive_capacity'):
        archive.seal(hexid(9), source)
    assert archive.used_bytes() == 0
    a, b, c = [w.stage(n) for n in (1, 2, 3)]
    for rev in (a, b, c):
        w.select(rev.revision_id, '8')
    first = w.admit(a)
    w.attempts._workers.add(first.attempt_id)
    assert w.admit(b).state == 'admitted'  # no double counting
    assert w.admit(c).reason == 'archive_capacity'
    with w.host.transaction() as db:
        w.attempts.release_admission(db, a.revision_id)
    assert w.admit(c).reason == 'archive_capacity'
    w.attempts._release_worker(first.attempt_id)
    assert w.admit(c).state == 'admitted'
    # A worker with a sealed archive must not consume both space and a new full reservation.
    with w.host.transaction() as db:
        w.attempts.release_admission(db, c.revision_id)
        w.attempts.release_admission(db, b.revision_id)
    (source / 'sealed-input.step').write_bytes(b'small')
    archive.seal(first.attempt_id, source)
    w.attempts._workers.add(first.attempt_id)
    assert w.admit(c).state == 'admitted'


def test_full_archive_refuses_before_dispatch_and_retains_prior_evidence(world, monkeypatch):
    w = world()
    assert w.land(1, None, '8').state == 'published'
    old = w.attempt(hexid(1)).archive
    w.archive.max_bytes = w.archive.used_bytes()
    rev = w.stage(2, hexid(1))
    w.select(rev.revision_id, '7.25')
    brief, _ = configure_run(w, monkeypatch, rev)
    w.svc.jobs.admit = lambda *a, **kw: pytest.fail('admitted with full archive')
    result = asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
    assert result.reason == 'archive_capacity'
    assert not w.attempts.attempts_for(rev.revision_id)
    assert w.archive.validate(old) is None and w.head() == hexid(1)


def test_cancel_during_failed_probe_wins(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief, _ = configure_run(w, monkeypatch, rev)

    async def probe():
        await w.svc.cancel(rev.revision_id, client=CLIENT)
        return {'outcome': 'unavailable'}

    w.grader.probe_settings = probe
    w.svc.jobs.admit = lambda *args, **kwargs: pytest.fail('cancelled attempt dispatched')
    result = asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
    assert result.reason == 'cancelled'
    assert w.attempt(rev.revision_id).state == 'cancelled'
    assert 'settings_refused' not in w.events(rev.revision_id)


def test_duplicate_run_and_cancel_during_job_admission(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief_id, job_id = configure_run(w, monkeypatch, rev)
    admitted, unblock = threading.Event(), threading.Event()
    original_admit = w.svc.jobs.admit
    cancelled = []
    w.svc.jobs.cancel = cancelled.append

    def block_admit(*args, **kwargs):
        result = original_admit(*args, **kwargs)
        admitted.set()
        assert unblock.wait(5)
        return result

    w.svc.jobs.admit = block_admit

    async def run():
        pending = asyncio.create_task(w.svc.run(rev.revision_id, brief_id, client=CLIENT))
        try:
            assert await asyncio.to_thread(admitted.wait, 5)
            duplicate = await w.svc.run(rev.revision_id, brief_id, client=CLIENT)
            assert duplicate.state == 'staged'
            assert (await w.svc.cancel(rev.revision_id, client=CLIENT)).state == 'cancelled'
        finally:
            unblock.set()
        assert (await pending).state == 'cancelled'

    asyncio.run(run())
    assert cancelled == [job_id]
    assert w.attempt(rev.revision_id).state == 'cancelled'
    assert w.events(rev.revision_id).count('duplicate') == 1
    assert w.head() is None and w.grader.calls == []


def test_candidate_snapshot_is_hashed_before_dispatch(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    original = w.pub.open_lease

    def corrupted(*args, **kwargs):
        download = original(*args, **kwargs)
        download.file = BytesIO(download.file.getvalue().replace(b'h=8', b'h=6'))
        return download

    monkeypatch.setattr(w, 'open_lease', corrupted)
    w.grade(rid)
    assert w.svc.settle(rid).reason == 'wide_beam_step_unavailable'
    assert w.head() is None and w.grader.calls == []


def test_wide_beam_requires_private_build_outcome(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.runs[hexid(0x1001)].outcome = Outcome.ACCEPTED
    w.grade(rid)
    assert w.svc.settle(rid).reason == 'job_unavailable'
    assert w.head() is None and w.grader.calls == []


def test_refused_job_admission_does_not_poison_staged_recovery(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief_id, _ = configure_run(w, monkeypatch, rev)

    def busy(*args, **kwargs):
        raise AdmissionBusy('try again')

    w.svc.jobs.admit = busy
    with pytest.raises(AdmissionBusy):
        asyncio.run(w.svc.run(rev.revision_id, brief_id, client=CLIENT))
    assert w.attempt(rev.revision_id).reason == 'admission_refused'
    w.start()
    assert w.svc.view(rev.revision_id, client=CLIENT).revision.state == 'staged'


def test_recovery_cancel_flag_dominates_an_incomplete_attempt(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    with w.host.transaction() as db:
        w.rs.set_cancel(db, rid)
    w.start()
    assert w.svc.view(rid, client=CLIENT).revision.state == 'cancelled'
    assert w.attempt(rid).state == 'cancelled'
    assert w.head() is None and w.grader.calls == []


# ---------------------------------------------------------------- durable records

def test_attempt_journal_is_append_only_and_altered_rows_fail_closed(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    with pytest.raises(sqlite3.DatabaseError, match='append-only'):
        w.host.db.execute('UPDATE wide_beam_attempt_journal SET event=?', ('published',))
    with pytest.raises(sqlite3.DatabaseError, match='append-only'):
        w.host.db.execute('DELETE FROM wide_beam_attempt_journal')
    w.host.db.execute("UPDATE wide_beam_attempts SET state='complete' WHERE revision_id=?", (rid,))
    with pytest.raises(RuntimeError, match='altered'):
        w.attempts.attempts_for(rid)
