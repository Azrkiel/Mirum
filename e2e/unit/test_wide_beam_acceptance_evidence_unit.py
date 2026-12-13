"""F8 regressions (review of 035cd07, lane H4): archived acceptance evidence must be tied to its receipts.

These tests exercise ``e2e/wide_beam_acceptance.py`` without a browser, a capture or a solver:

* ``validate_archives`` must not stop at re-hashing each manifest. When the archive is present, every attempt's
  archived ``receipt.json`` must agree with the attempt record (``receipt_sha256``, ``measurement``, ``status``)
  and its ``binding.step_sha256`` must equal the attempt's ``step_sha256`` and the published ``model.step``
  digest. Each mutation below is one the current validator accepts because the manifest is untouched.
* Without ``--seed-archive`` a run must not pass while still reporting audited evidence: either the run fails,
  or no passing check or claim asserts that the evidence was audited.

No threshold is introduced: the receipt fields are compared for equality with the attempt record.
"""
from __future__ import annotations

from contextlib import contextmanager
import dataclasses
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

E2E = Path(__file__).resolve().parents[1]
if str(E2E) not in sys.path:
    sys.path.insert(0, str(E2E))

import wide_beam_acceptance as wba  # noqa: E402  (also puts backend/ on sys.path)
from engineering.program.wide_beam_attempts import (  # noqa: E402
    Attempt, Audit, DirectoryArchive, LIMIT_MM, allowance, decide, grade_from_receipt,
)

fx = wba.fx
RID = '0123456789abcdef0123456789abcdef'
ATTEMPT = 'fedcba9876543210fedcba9876543210'
JOB = 'e' * 32
CASE = 'd' * 64
SELECTED_MM = 7.25
DELIVERED = b'ISO-10303-21; delivered 7.25 mm candidate'
OTHER = b'ISO-10303-21; some other STEP'
DELIVERED_SHA = sha256(DELIVERED).hexdigest()
OTHER_SHA = sha256(OTHER).hexdigest()


def document_sha256(document):
    """Same canonical form as tools.wide_beam_fea.model.document_sha256 (the CLI receipt digest)."""
    return sha256(json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def measurement(d, ref=None, dp=0.0002, dr=0.0002):
    ref = d + 0.0003 if ref is None else ref
    diff = abs(d - ref)
    u = allowance(dp, dr, diff)
    return {'displacement_mm': d, 'limit_mm': LIMIT_MM, 'signed_margin_mm': LIMIT_MM - d,
            'numerical_uncertainty_mm': u, 'reference_displacement_mm': ref, 'cross_solver_difference_mm': diff,
            'last_primary_change_mm': dp, 'last_reference_change_mm': dr,
            'displacement_interval_mm': [d - u, d + u], 'status': decide(d, u)}


def receipt(step_sha=DELIVERED_SHA, d=0.31, thickness=SELECTED_MM):
    m = measurement(d)
    record = {'schema': 'mirum-cad-wide-beam-score/1', 'status': m['status'],
              'binding': {'step_sha256': step_sha, 'case_sha256': CASE},
              'geometry': {'dimensions_mm': [300.0, 60.0, thickness]}, 'measurement': m}
    record['receipt_sha256'] = document_sha256(record)
    return record


def seal(tmp_path, record):
    """Seal an attempt evidence directory with the product archive, as ``_seal`` does after scoring."""
    score = tmp_path / 'scratch' / 'score'
    score.mkdir(parents=True)
    (score / 'receipt.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    (score / 'worker.log').write_text('worker finished\n', encoding='utf-8')
    archive = DirectoryArchive(tmp_path / 'volume' / 'wide-beam-study' / 'archive')
    return archive, archive.seal(ATTEMPT, score)


def attempt_from(record, identity, *, step_sha=None, grade=None):
    grade = grade_from_receipt(record) if grade is None else grade
    step_sha = grade.step_sha256 if step_sha is None else step_sha
    return Attempt(
        attempt_id=ATTEMPT, request_id='wide_beam:' + RID, program_id=fx.PROGRAM, revision_id=RID,
        expected_parent=None, brief_id='b' * 32, selection_sha256='c' * 64, case_sha256=CASE,
        selected_mm=SELECTED_MM, state='published', reason=None, lease=None, step_sha256=step_sha,
        step_bytes=len(DELIVERED), grade=grade,
        audit=Audit(ok=True, receipt_sha256=grade.receipt_sha256, step_sha256=grade.step_sha256,
                    status=grade.status),
        archive=identity, created_at=1.0, updated_at=2.0, job_id=JOB)


class _Attempts:
    """The two members of WideBeamAttempts that the acceptance runner reads."""

    def __init__(self, archive, attempts):
        self.archive = archive
        self._attempts = tuple(attempts)

    def attempts_for(self, revision_id):
        return tuple(a for a in self._attempts if a.revision_id == revision_id)


def run_validate(monkeypatch, archive, attempt, published_sha=DELIVERED_SHA):
    # The single recorded revision is a published pass whose model.step digest is ``published_sha`` in both
    # places the runner may read it from: the historical table and the prepared bundle copies.
    monkeypatch.setattr(fx, 'HISTORICAL', ((RID, SELECTED_MM, 'pass', published_sha),))
    monkeypatch.setattr(fx, 'HEAD', RID)
    app = SimpleNamespace(state=SimpleNamespace(programs=SimpleNamespace(service=SimpleNamespace(
        wide_beam=_Attempts(archive, [attempt])))))
    prepared = {'attempt_archive_locations': [ATTEMPT],
                'published_step_copies': {RID: {'job_id': JOB, 'sha256': published_sha,
                                                'bytes': len(DELIVERED)}}}
    check = wba.Checks()
    wba.validate_archives(app, prepared, check)
    return check


def test_postscore_refusal_binds_receipt_without_claiming_its_verdict():
    record = receipt(thickness=8.0)
    item = attempt_from(record, None)
    grade = dataclasses.replace(item.grade, status='delivery_mismatch', measurement=None,
                                reason='graded_thickness_differs_from_selection')
    item = dataclasses.replace(item, grade=grade, state='withheld', audit=None,
                               reason='wide_beam_delivery_mismatch')
    assert not wba.receipt_mismatches(item, record, None)
    assert wba.receipt_mismatches(dataclasses.replace(item, state='published'), record, DELIVERED_SHA)
    assert wba.receipt_mismatches(dataclasses.replace(item, selected_mm=8.0), record, None)
    assert wba.receipt_mismatches(dataclasses.replace(item, step_sha256=OTHER_SHA), record, None)


def test_changed_attempt_case_is_refused():
    record = receipt()
    changed = dataclasses.replace(attempt_from(record, None), case_sha256=OTHER_SHA)
    assert 'attempt_case_sha256' in wba.receipt_mismatches(changed, record, DELIVERED_SHA)


def test_publication_without_receipt_is_counted_and_refused(tmp_path, monkeypatch):
    archive, identity = seal(tmp_path, receipt())
    item = dataclasses.replace(attempt_from(receipt(), identity), grade=None, audit=None)
    monkeypatch.setattr(wba, 'archived_receipt', lambda *_: (None, 'receipt_not_archived'))
    check = run_validate(monkeypatch, archive, item, published_sha=None)
    failures = {row['check']: row['detail'] for row in check.rows if not row['passed']}
    assert failures[f'archive.{RID}.no_published_attempt'] == [ATTEMPT]
    assert failures[f'archive.{ATTEMPT}.receipt_bound'] == 'receipt_not_archived'


def test_consistent_archive_and_attempt_pass(tmp_path, monkeypatch):
    """Control: an untouched record whose archived receipt and published STEP agree stays green."""
    record = receipt()
    archive, identity = seal(tmp_path, record)
    check = run_validate(monkeypatch, archive, attempt_from(record, identity))
    assert check.rows and check.passed, check.rows


def test_record_edited_consistently_is_refused(tmp_path, monkeypatch):
    """The review's counterexample: displacement and interval edited consistently in wide_beam_attempts.record.

    The edited measurement still recomputes (same verdict), the archive and manifest are untouched, so the
    current re-hash and the API's interval-based verdict check both pass."""
    record = receipt(d=0.31)
    archive, identity = seal(tmp_path, record)
    honest = grade_from_receipt(record)
    edited = dataclasses.replace(honest, measurement=measurement(0.29))
    assert edited.measurement['status'] == honest.status == 'pass'
    check = run_validate(monkeypatch, archive, attempt_from(record, identity, grade=edited))
    assert not check.passed, check.rows


def test_record_verdict_differs_from_archived_receipt_is_refused(tmp_path, monkeypatch):
    """The archived receipt is inconclusive; the attempt record claims a recomputable pass."""
    record = receipt(d=0.5)
    assert record['status'] == 'inconclusive'
    archive, identity = seal(tmp_path, record)
    edited = dataclasses.replace(grade_from_receipt(record), status='pass', measurement=measurement(0.31))
    check = run_validate(monkeypatch, archive, attempt_from(record, identity, grade=edited))
    assert not check.passed, check.rows


def test_record_receipt_digest_differs_from_archived_receipt_is_refused(tmp_path, monkeypatch):
    record = receipt()
    archive, identity = seal(tmp_path, record)
    edited = dataclasses.replace(grade_from_receipt(record), receipt_sha256='f' * 64)
    check = run_validate(monkeypatch, archive, attempt_from(record, identity, grade=edited))
    assert not check.passed, check.rows


def test_archived_receipt_bound_to_another_step_is_refused(tmp_path, monkeypatch):
    """The archived receipt graded OTHER; the attempt record and the published bundle both name DELIVERED."""
    record = receipt(step_sha=OTHER_SHA)
    archive, identity = seal(tmp_path, record)
    edited = dataclasses.replace(grade_from_receipt(record), step_sha256=DELIVERED_SHA)
    attempt = attempt_from(record, identity, grade=edited, step_sha=DELIVERED_SHA)
    check = run_validate(monkeypatch, archive, attempt, published_sha=DELIVERED_SHA)
    assert not check.passed, check.rows


def test_published_step_differs_from_receipt_and_attempt_is_refused(tmp_path, monkeypatch):
    """Receipt and attempt agree on DELIVERED, but the published model.step is OTHER."""
    record = receipt(step_sha=DELIVERED_SHA)
    archive, identity = seal(tmp_path, record)
    check = run_validate(monkeypatch, archive, attempt_from(record, identity), published_sha=OTHER_SHA)
    assert not check.passed, check.rows


# ----------------------------------------------------------------------------- archive absent from the run

def _synthetic_history():
    steps = {'8': b'ISO-10303-21; 8 mm', '7.25': b'ISO-10303-21; 7.25 mm'}
    history = (('11111111111111111111111111111111', 8, 'pass', sha256(steps['8']).hexdigest()),
               ('22222222222222222222222222222222', 6, 'fail', None),
               ('33333333333333333333333333333333', 7.25, 'pass', sha256(steps['7.25']).hexdigest()),
               ('44444444444444444444444444444444', 6.56162, 'inconclusive', None))
    bodies = {rid: steps['8' if mm == 8 else '7.25'] for rid, mm, _, sha in history if sha}
    return history, bodies


def test_run_without_archive_does_not_pass_as_audited(tmp_path, monkeypatch):
    """Without --seed-archive no receipt is checked, so a passing run may not report audited evidence.

    Every other stage is stubbed to its recorded, passing behaviour (the real ``replay_api`` runs over a
    stubbed API). Accepts either remedy from the review: the run fails because the archive is missing, or it
    passes with no passing ``audited`` check and no claim of audited evidence."""
    history, bodies = _synthetic_history()
    head = history[2][0]
    monkeypatch.setattr(fx, 'HISTORICAL', history)
    monkeypatch.setattr(fx, 'HEAD', head)
    displacement = {'pass': 0.31, 'fail': 0.8, 'inconclusive': 0.5}

    def summary(rid, mm, verdict, sha):
        m = measurement(displacement[verdict])
        assert m['status'] == verdict
        return {'attempt_id': rid[::-1], 'revision_id': rid, 'state': 'published' if sha else 'withheld',
                'verdict': verdict, 'selected_mm': mm, 'measured_mm': mm, 'step_sha256': sha,
                'receipt_sha256': 'a' * 64, 'audited': True, 'archive_manifest_sha256': 'b' * 64,
                'displacement_mm': m['displacement_mm'], 'limit_mm': LIMIT_MM,
                'signed_margin_mm': m['signed_margin_mm'],
                'numerical_uncertainty_mm': m['numerical_uncertainty_mm'],
                'displacement_interval_mm': m['displacement_interval_mm']}

    rows = [{'revision_id': rid, 'created_at': float(n), 'state': 'published' if sha else 'withheld',
             'reason': None if sha else 'wide_beam_' + verdict, 'is_current': rid == head,
             'bundle': {'payloads': [{'path': 'model.step', 'sha256': sha}]} if sha else None}
            for n, (rid, mm, verdict, sha) in enumerate(history)]
    evidence = {rid: {'wide_beam': {'attempts': [summary(rid, mm, verdict, sha)]}}
                for rid, mm, verdict, sha in history}

    def api_json(_api, path):
        if path == f'/programs/{fx.PROGRAM}/history':
            return {'head_revision_id': head, 'revisions': rows}
        if path == f'/programs/{fx.PROGRAM}':
            return {'head_revision_id': head}
        if path.startswith('/revisions/') and path.endswith('/evidence'):
            return evidence[path.split('/')[2]]
        raise AssertionError(f'unexpected GET {path}')

    def http(method, url, *, body=None, headers=None, timeout=90):
        assert method == 'GET' and url.endswith('/artifacts/step'), (method, url)
        rid = url.split('/revisions/')[1].split('/')[0]
        if rid in bodies:
            return 200, {'x-content-sha256': sha256(bodies[rid]).hexdigest()}, bodies[rid]
        return 404, {}, b''

    stage_path = f'{fx.API}/programs/{fx.PROGRAM}/revisions'
    app = SimpleNamespace(state=SimpleNamespace(fixture_traffic=[('GET', '/x', 200), ('POST', stage_path, 201)]))

    @contextmanager
    def fixture_app(_out):
        yield app

    class Server:
        def __init__(self, _app):
            self.port, self.base = 1, 'http://127.0.0.1:1' + fx.API

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Ui(Server):
        def __init__(self, _port, _log):
            self.url = 'http://127.0.0.1:2'

    def drive_browser(_url, _out, check, record):
        check('browser.stubbed_replay', True)
        record['external_requests'] = []

    def prepare(_db, _bundles, _out, seed_archive=None):
        assert seed_archive is None
        return {'seed_table_digests': {}, 'attempt_archive_locations': [], 'prepared_at': time.time(),
                'delivery_window_seconds': fx.DELIVERY_WINDOW_SECONDS,
                'published_step_copies': {rid: {'job_id': JOB, 'sha256': sha, 'bytes': len(bodies[rid])}
                                          for rid, _, _, sha in history if sha}}

    monkeypatch.setattr(fx, 'prepare', prepare)
    monkeypatch.setattr(fx, 'fixture_app', fixture_app)
    monkeypatch.setattr(wba, 'ApiServer', Server)
    monkeypatch.setattr(wba, 'StudyUi', Ui)
    monkeypatch.setattr(wba, 'drive_browser', drive_browser)
    monkeypatch.setattr(wba, 'api_json', api_json)
    monkeypatch.setattr(wba, 'http', http)
    monkeypatch.setattr(wba, 'stage_catalogue_draft', lambda _api, check: (None, {}))
    monkeypatch.setattr(wba, 'probe_refusals', lambda _api, check, _staged: {})
    monkeypatch.setattr(wba, 'table_digests', lambda _path: {})
    monkeypatch.setattr(wba, 'job_snapshot', lambda _path: {})
    monkeypatch.setattr(wba, 'git_state', lambda: {'head': None, 'dirty_paths': []})

    out = tmp_path / 'run'
    try:
        code = wba.main(['--seed-db', str(tmp_path / 'seed.sqlite3'), '--seed-bundles', str(tmp_path / 'bundles'),
                         '--out', str(out)])
    except SystemExit as stop:  # remedy: the archive is a required argument
        assert stop.code not in (0, None)
        return
    report = json.loads((out / 'acceptance.json').read_text(encoding='utf-8'))
    assert (code == 0) == report['passed']
    if report['passed']:
        audited = [row['check'] for row in report['checks'] if 'audited' in row['check'] and row['passed']]
        claimed = [claim for claim in report['claims'] if 'audit' in claim.lower()]
        assert not audited and not claimed, {'passing_audited_checks': audited, 'audit_claims': claimed}
    else:
        failed = [row for row in report['checks'] if not row['passed']]
        # The run must fail because the archive is missing, not because a stub above is wrong.
        assert failed and all('archive' in json.dumps(row, default=str).lower() for row in failed), failed
