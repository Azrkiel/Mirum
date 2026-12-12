"""Isolated browser acceptance replay of the historical wide-beam session (H4 §14/§14.1, Appendix A).

    python e2e/wide_beam_acceptance.py --seed-db CAPTURE.sqlite3 --seed-bundles BUNDLES_DIR \
        [--seed-archive WIDE_BEAM_ARCHIVE_DIR] --out NEW_EMPTY_DIR

What it does, all on loopback and all against a disposable copy under --out:

1. ``prepare`` copies the offline capture (SQLite backup API, read-only/immutable source), copies only the two
   published bundles, rebases only their delivery expiry cells and proves every other table is unchanged.
2. The product program and v1 handlers are served by uvicorn on 127.0.0.1 behind the fixture guard, which
   returns 405 for every non-GET request except draft staging and the stateless MEL plan. Review, run, cancel,
   restore and rebuild are therefore unreachable: nothing in this harness can approve, grade or publish.
3. The product Streamlit study page (frontend/wide_beam_session.py) is started against that API and driven by
   Chromium in a context that aborts any request leaving loopback.
4. The replay checks the 8 -> 6 -> 7.25 -> 6.56162 mm history in the browser and through the API, downloads
   the accepted head's STEP in the browser before and after a refresh, stages one catalogue draft (never
   reviewed), probes that review/run are refused, and writes ``acceptance.json`` with claims and limitations.

Exit status 0 only if every check passed. This is a replay of recorded outcomes. It runs no solver and no grader.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request

E2E = Path(__file__).resolve().parent
ROOT = E2E.parent
for _path in (ROOT / 'backend', E2E):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import wide_beam_acceptance_fixture as fx  # noqa: E402

LIMIT_MM = 0.5
UI_TIMEOUT_MS = 60_000
TITLE = 'Wide beam · engineering review'
LABELS = {'pass': None, 'fail': 'Failed displacement check', 'inconclusive': 'Inconclusive · withheld'}
# Every bit of the remaining delivery window the replay may use; past this the run stops rather than
# reporting an expiry it caused itself.
SAFETY_SECONDS = 300


class Checks:
    def __init__(self):
        self.rows = []

    def __call__(self, name, ok, detail=None):
        self.rows.append({'check': name, 'passed': bool(ok), 'detail': detail})
        return bool(ok)

    @property
    def passed(self):
        return bool(self.rows) and all(row['passed'] for row in self.rows)


# ----------------------------------------------------------------------------------------------- local HTTP

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http(method, url, *, body=None, headers=None, timeout=90):
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class ApiServer:
    """uvicorn in a background thread on an ephemeral loopback port."""

    def __init__(self, app):
        import uvicorn
        self.server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0, log_level='warning',
                                                    lifespan='off', access_log=False))
        self.thread = threading.Thread(target=self.server.run, name='wide-beam-fixture-api', daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 30
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError('Fixture API did not start')
            time.sleep(0.05)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        self.base = f'http://127.0.0.1:{self.port}{fx.API}'
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(30)


class StudyUi:
    """The product Streamlit study page, as a subprocess bound to loopback."""

    def __init__(self, api_port, log_path):
        self.port = free_port()
        self.url = f'http://127.0.0.1:{self.port}'
        env = {key: value for key, value in os.environ.items() if not key.startswith('MIRUM_')}
        env.update(MIRUM_STUDY_API=f'http://127.0.0.1:{api_port}', MIRUM_STUDY_PROGRAM=fx.PROGRAM,
                   NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost',
                   STREAMLIT_BROWSER_GATHER_USAGE_STATS='false')
        self.command = [sys.executable, '-m', 'streamlit', 'run', str(ROOT / 'frontend' / 'wide_beam_session.py'),
                        '--server.headless', 'true', '--server.address', '127.0.0.1',
                        '--server.port', str(self.port), '--browser.gatherUsageStats', 'false',
                        '--global.developmentMode', 'false', '--server.fileWatcherType', 'none']
        self.env, self.log_path = env, log_path

    def __enter__(self):
        self.log = open(self.log_path, 'wb')
        self.process = subprocess.Popen(self.command, cwd=ROOT / 'frontend', env=self.env,
                                        stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f'Streamlit exited with {self.process.returncode}; see {self.log_path.name}')
            try:
                status, _, body = http('GET', self.url + '/_stcore/health', timeout=2)
                if status == 200 and body.strip() == b'ok':
                    return self
            except OSError:
                pass
            time.sleep(0.25)
        raise RuntimeError('Streamlit did not become healthy')

    def __exit__(self, *exc):
        self.process.terminate()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(20)
        self.log.close()


# --------------------------------------------------------------------------------------------- API replay

def api_json(api, path):
    status, _, body = http('GET', api.base + path)
    if status != 200:
        raise AssertionError(f'GET {path} returned {status}')
    return json.loads(body)


def expected_verdict(low, high):
    """The v1 upper-limit rule, recomputed independently of the product: touching is inconclusive."""
    return 'pass' if high < LIMIT_MM else 'fail' if low > LIMIT_MM else 'inconclusive'


def replay_api(api, check, record):
    history = api_json(api, f'/programs/{fx.PROGRAM}/history')
    rows = {row['revision_id']: row for row in history['revisions']}
    check('history.head_is_recorded_head', history['head_revision_id'] == fx.HEAD, history['head_revision_id'])
    recorded = [rid for rid, *_ in fx.HISTORICAL]
    order = [row['revision_id'] for row in sorted(history['revisions'], key=lambda row: row['created_at'])
             if row['revision_id'] in recorded]
    check('history.order_8_6_7.25_6.56162', order == recorded, order)
    record['revisions'] = {}
    for rid, mm, verdict, step_sha in fx.HISTORICAL:
        row = rows.get(rid)
        if not check(f'{rid}.present', row is not None):
            continue
        published = step_sha is not None
        check(f'{rid}.state', (row['state'] == 'published') == published, {'state': row['state'],
                                                                           'reason': row.get('reason')})
        check(f'{rid}.is_current', row.get('is_current') is (rid == fx.HEAD), row.get('is_current'))
        report = api_json(api, f'/revisions/{rid}/evidence')['wide_beam']
        attempts = report['attempts']
        check(f'{rid}.attempt_bound', bool(attempts) and all(a['revision_id'] == rid for a in attempts),
              [a['attempt_id'] for a in attempts])
        last = attempts[-1] if attempts else {}
        low, high = (last.get('displacement_interval_mm') or (math.nan, math.nan))
        check(f'{rid}.selected_mm', last.get('selected_mm') == mm, last.get('selected_mm'))
        check(f'{rid}.audited', last.get('audited') is True, last.get('audited'))
        check(f'{rid}.verdict', last.get('verdict') == verdict, last.get('verdict'))
        check(f'{rid}.verdict_reproduced_from_interval', expected_verdict(low, high) == verdict, [low, high])
        check(f'{rid}.margin_is_limit_minus_mean', isinstance(last.get('signed_margin_mm'), float) and
              abs(last['signed_margin_mm'] - (LIMIT_MM - last['displacement_mm'])) <= 1e-12,
              last.get('signed_margin_mm'))
        status, headers, body = http('GET', api.base + f'/revisions/{rid}/artifacts/step')
        entry = {'state': row['state'], 'reason': row.get('reason'), 'verdict': last.get('verdict'),
                 'selected_mm': last.get('selected_mm'), 'measured_mm': last.get('measured_mm'),
                 'interval_mm': [low, high], 'signed_margin_mm': last.get('signed_margin_mm'),
                 'attempt_ids': [a['attempt_id'] for a in attempts],
                 'attempt_step_sha256': last.get('step_sha256'), 'receipt_sha256': last.get('receipt_sha256'),
                 'archive_manifest_sha256': last.get('archive_manifest_sha256'), 'api_step_status': status}
        if published:
            got = sha256(body).hexdigest() if status == 200 else None
            check(f'{rid}.api_step_bytes', got == step_sha == headers.get('x-content-sha256'),
                  {'status': status, 'sha256': got})
            check(f'{rid}.attempt_step_is_published_step', last.get('step_sha256') == step_sha,
                  last.get('step_sha256'))
            payloads = {p['path']: p['sha256'] for p in (row.get('bundle') or {}).get('payloads', ())}
            check(f'{rid}.bundle_record_step', payloads.get('model.step') == step_sha, payloads.get('model.step'))
            entry.update(api_step_sha256=got, api_step_bytes=len(body) if status == 200 else None)
        else:
            check(f'{rid}.no_step_served', status != 200, status)
        record['revisions'][rid] = entry
    return history


def probe_refusals(api, check, staged_rid):
    """No approval path is reachable: the guard refuses every lifecycle write, even for a staged draft."""
    out = {}
    targets = [fx.HEAD] + ([staged_rid] if staged_rid else [])
    for rid in targets:
        for action, body in (('review', b'{}'), ('run', None), ('cancel', None), ('restore', None),
                             ('rebuild', None)):
            status, _, _ = http('POST', api.base + f'/revisions/{rid}/{action}', body=body,
                                headers={'Content-Type': 'application/json'} if body else {})
            out[f'{rid}/{action}'] = status
            check(f'refused.{action}.{rid}', status == 405, status)
    status, _, _ = http('POST', api.base + '/programs', body=b'{}', headers={'Content-Type': 'application/json'})
    out['programs/create'] = status
    check('refused.program_create', status == 405, status)
    return out


def stage_catalogue_draft(api, check):
    """§14.1 revised catalogue: stage the authorized stock (7.25, 8 mm) with 0.725 cm selected. Not reviewed."""
    source = fx.catalogue_source().encode('utf-8')
    status, _, body = http('POST', api.base + f'/programs/{fx.PROGRAM}/revisions', body=source, headers={
        'Content-Type': 'application/vnd.mirum.mel', 'X-Mirum-Expected-Parent': fx.HEAD})
    value = json.loads(body) if body else {}
    out = {'status': status, 'source_sha256': sha256(source).hexdigest(),
           'response': {key: value.get(key) for key in ('revision_id', 'state', 'review_fields', 'code', 'kind')}}
    revision = value.get('revision') or {}
    staged = revision.get('revision_id') if status == 201 else None
    out['response'].update(revision_id=staged, state=revision.get('state'))
    check('catalogue.staged', isinstance(staged, str) and bool(re.fullmatch('[a-f0-9]{32}', staged))
          and revision.get('state') == 'staged', out['response'])
    if staged:
        fields = value.get('review_fields') or []
        check('catalogue.stock_requires_review', fields[-2:] == ['specification.stock_mm',
                                                                 'specification.objective'], fields)
        row = api_json(api, f'/revisions/{staged}')['revision']
        out['status_after'] = {key: row.get(key) for key in ('state', 'reason', 'is_current')}
        check('catalogue.left_unreviewed', row.get('state') == 'staged' and row.get('is_current') is not True,
              out['status_after'])
    program = api_json(api, f'/programs/{fx.PROGRAM}')
    check('catalogue.head_unchanged', program['head_revision_id'] == fx.HEAD, program['head_revision_id'])
    return staged, out


def validate_archives(app, prepared, check):
    """Re-hash every historical attempt's sealed evidence with the product validator, when it was copied."""
    if not prepared['attempt_archive_locations']:
        return None
    attempts = app.state.programs.service.wide_beam
    results = {}
    for rid, *_ in fx.HISTORICAL:
        for attempt in attempts.attempts_for(rid):
            if attempt.archive is None:
                results[attempt.attempt_id] = 'no_archive_recorded'
                check(f'archive.{attempt.attempt_id}', False, 'no_archive_recorded')
                continue
            problem = attempts.archive.validate(attempt.archive)
            results[attempt.attempt_id] = problem or 'valid'
            check(f'archive.{attempt.attempt_id}', problem is None, problem)
    return results


# ------------------------------------------------------------------------------------------ browser replay

def drive_browser(ui_url, out, check, record):
    from playwright.sync_api import expect, sync_playwright
    from harness.guard import guarded_context

    screens = out / 'screens'
    screens.mkdir()
    external = []
    head_sha = fx.HISTORICAL[2][3]

    def shot(page, name):
        page.screenshot(path=str(screens / f'{name}.png'), full_page=True)

    def head_panel(page, stage):
        expect(page.get_by_text(TITLE)).to_be_visible(timeout=UI_TIMEOUT_MS)
        expect(page.get_by_text('Revision ' + fx.HEAD, exact=True)).to_be_visible(timeout=UI_TIMEOUT_MS)
        expect(page.get_by_text(head_sha).first).to_be_visible(timeout=UI_TIMEOUT_MS)
        expect(page.get_by_text('Current: 7.25 mm · audited pass')).to_be_visible(timeout=UI_TIMEOUT_MS)
        check(f'browser.{stage}.head_panel', True, fx.HEAD)
        button = page.get_by_test_id('stDownloadButton').get_by_role('button', name='Download verified STEP')
        with page.expect_download(timeout=UI_TIMEOUT_MS) as info:
            button.click()
        download = info.value
        target = out / f'browser-{stage}-{download.suggested_filename}'
        download.save_as(str(target))
        data = target.read_bytes()
        got = sha256(data).hexdigest()
        check(f'browser.{stage}.download_name', download.suggested_filename == f'{fx.HEAD}.step',
              download.suggested_filename)
        check(f'browser.{stage}.download_bytes', got == head_sha, got)
        record.setdefault('browser_downloads', {})[stage] = {'filename': download.suggested_filename,
                                                             'sha256': got, 'bytes': len(data)}

    def inspect(page, rid, mm, verdict, stage):
        page.get_by_test_id('stSelectbox').first.click()
        page.get_by_role('option').filter(has_text=rid[:12]).first.click()
        expect(page.get_by_text(f'Selected {mm:g} mm').first).to_be_visible(timeout=UI_TIMEOUT_MS)
        expect(page.get_by_text(re.compile(rf'^{verdict.upper()} · interval ')).first).to_be_visible(
            timeout=UI_TIMEOUT_MS)
        expect(page.get_by_text('Revision mismatch. Evidence withheld.')).to_have_count(0)
        # The accepted download stays the recorded head whatever candidate is inspected.
        expect(page.get_by_text('Revision ' + fx.HEAD, exact=True)).to_be_visible(timeout=UI_TIMEOUT_MS)
        label = LABELS[verdict]
        if label:
            expect(page.get_by_test_id('stSelectbox').first).to_contain_text(label, timeout=UI_TIMEOUT_MS)
        check(f'browser.{stage}.{rid}.{verdict}', True, f'{mm:g} mm')
        shot(page, f'{stage}-{rid[:12]}-{verdict}')

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            context = guarded_context(browser, external, viewport={'width': 1400, 'height': 1100},
                                      accept_downloads=True)
            page = context.new_page()
            page.set_default_timeout(UI_TIMEOUT_MS)
            page.goto(ui_url)
            head_panel(page, 'initial')
            shot(page, 'initial-head')
            for rid, mm, verdict, _ in fx.HISTORICAL:
                inspect(page, rid, mm, verdict, 'initial')
            page.reload()
            head_panel(page, 'refresh')
            for rid, mm, verdict, _ in (fx.HISTORICAL[1], fx.HISTORICAL[3]):
                inspect(page, rid, mm, verdict, 'refresh')
            # A second tab is a separate Streamlit session reading the same server state.
            other = context.new_page()
            other.goto(ui_url)
            head_panel(other, 'second_session')
            shot(other, 'second-session-head')
            context.close()
        finally:
            browser.close()
    check('browser.no_external_requests', not external, external)
    record['external_requests'] = external


# ------------------------------------------------------------------------------------------------ evidence

def git_state():
    def run(*args):
        result = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None
    return {'head': run('rev-parse', 'HEAD'),
            'dirty_paths': (run('status', '--porcelain', '--untracked-files=all') or '').splitlines()}


def job_snapshot(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        return {row['id']: dict(row) for row in db.execute('SELECT * FROM jobs')}


def retention_only(before, after, published, observed_at):
    """An expired, nonpublished job may compact; all other bytes must survive."""
    if before.keys() != after.keys():
        return False
    retained = ('job_id','capability','brief_sha256','fixed_requirements_sha256','lifecycle','outcome','created_at','updated_at')
    for job, old in before.items():
        new = after[job]
        if old == new:
            continue
        if job in published or old['expires'] > observed_at or old['reserved'] <= 0 or new['reserved'] != 0:
            return False
        if any(old[k] != new[k] for k in old.keys() - {'record','reserved'}):
            return False
        row = json.loads(old['record'])
        if row.get('schema_version') != 'engineering_run_v1':
            return False
        expected = {k: row[k] for k in retained}
        if json.loads(new['record']) != dict(expected, schema_version='engineering_expired_run_v1', expired=True):
            return False
    return True


def table_digests(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        return fx.logical_digests(db)


CLAIMS = (
    'The product program/v1 handlers and the product Streamlit study page, served on loopback over a disposable '
    'copy of the offline capture, present the recorded 8 -> 6 -> 7.25 -> 6.56162 mm history with the recorded '
    'verdicts, intervals and revision bindings (see checks).',
    'Each recorded verdict is reproduced from its own recorded interval against the 0.500 mm limit; nothing was '
    'regraded.',
    'The accepted head download in the browser, before and after a refresh and in a second session, is byte-identical '
    'to the recorded 7.25 mm STEP digest; the earlier 8 mm published revision still serves its own recorded STEP '
    'through the API; the fail and inconclusive revisions serve no STEP.',
    'No review, run, cancel, restore, rebuild or program creation reached the product: the fixture guard refused '
    'each probe with 405, and no human approval was simulated.',
    'The browser made no request outside loopback.',
)
LIMITATIONS = (
    'Replay of recorded outcomes only. No solver, worker or grader ran; this is not fresh native evidence (H0/H2).',
    'Delivery availability was observed under a rebased expiry window: only publications.expires and jobs.expires '
    'of the two copied published jobs were shifted by one offset. It does not show the original deliveries are '
    'still available; see recorded_delivery_expired_at_prepare.',
    'Served in-process by uvicorn with a fixture rate limiter and a fixed client key, not the compose stack, its '
    'auth or its rate limits; the normal signed-in product session (H4 §14, H5 §21) remains open.',
    'The 6 mm -> 7.25 mm review/approval and the 6.56162 mm submission are historical records; this harness '
    'cannot and did not perform them. The catalogue draft was staged but never reviewed, run or graded (§14.1 '
    'actual selection and fresh measured grade remain open).',
    'D1-D7, R1-R7, latency, memory, concurrency and scratch measurements (H5 §16-17, §12) are not covered.',
    'Handbook text was not available to this worker; clause mapping follows .claude/plans/hermes-engineering-checker.md.',
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--seed-db', type=Path, required=True)
    parser.add_argument('--seed-bundles', type=Path, required=True)
    parser.add_argument('--seed-archive', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error('--out must be a new or empty directory')
    check, record = Checks(), {'harness': 'e2e/wide_beam_acceptance.py', 'git': git_state(),
                               'started_at': time.time()}
    limitations = list(LIMITATIONS)
    try:
        prepared = fx.prepare(args.seed_db, args.seed_bundles, out, args.seed_archive)
        record['fixture'] = prepared
        check('fixture.copy_matches_seed_outside_rebased_cells', True, sorted(prepared['seed_table_digests']))
        if not prepared['attempt_archive_locations']:
            limitations.append('Attempt evidence archives were not supplied (--seed-archive); the replay shows '
                               'recorded attempt rows, not re-hashed raw evidence.')
        database = out / 'volume' / 'engineering.sqlite3'
        before = table_digests(database)
        original_jobs = job_snapshot(database)
        deadline = prepared['prepared_at'] + prepared['delivery_window_seconds'] - SAFETY_SECONDS
        with fx.fixture_app(out) as app, ApiServer(app) as api:
            record['archive_validation'] = validate_archives(app, prepared, check)
            history = replay_api(api, check, record)
            record['history_head'] = history['head_revision_id']
            with StudyUi(api.port, out / 'streamlit.log') as ui:
                drive_browser(ui.url, out, check, record)
            staged, record['catalogue_draft'] = stage_catalogue_draft(api, check)
            record['refusals'] = probe_refusals(api, check, staged)
            replay_api(api, check, {})  # history unchanged after staging and probes
            traffic = list(app.state.fixture_traffic)
            stage_path = f'{fx.API}/programs/{fx.PROGRAM}/revisions'
            # A 405 here is the fixture guard's refusal: the request never reached a product handler.
            reached = [row for row in traffic if row[0] != 'GET' and row[2] != 405]
            check('traffic.only_reads_and_one_stage_reached_product',
                  len(reached) == 1 and tuple(reached[0][:2]) == ('POST', stage_path), reached)
            record['api_traffic_counts'] = {
                'get': sum(1 for row in traffic if row[0] == 'GET'),
                'refused_writes': sum(1 for row in traffic if row[0] != 'GET' and row[2] == 405),
                'reached_writes': len(reached)}
            check('timing.within_rebased_window', time.time() < deadline, deadline - time.time())
        after = table_digests(database)
        changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
        record['tables_changed_during_run'] = changed
        new_jobs = job_snapshot(database)
        record['jobs_observed_at'] = time.time()
        record['compacted_jobs'] = sorted(k for k in original_jobs if original_jobs[k] != new_jobs.get(k))
        check('copy.jobs_unchanged_or_exact_expired_tombstone', retention_only(original_jobs,new_jobs,
              {v['job_id'] for v in prepared['published_step_copies'].values()}, record['jobs_observed_at']),record['compacted_jobs'])
        for protected in ('publications', 'wide_beam_attempts', 'wide_beam_attempt_journal', 'programs'):
            if protected in before:
                check(f'copy.{protected}_unchanged_by_run', protected not in changed, changed)
    except Exception as error:  # noqa: BLE001 - recorded, then the run fails
        check('run.completed', False, {'type': type(error).__name__, 'message': str(error)[:2000],
                                       'trace': traceback.format_exc()[-4000:]})
    record['finished_at'] = time.time()
    record['checks'] = check.rows
    record['passed'] = check.passed
    record['claims'] = list(CLAIMS) if check.passed else []
    record['limitations'] = limitations
    (out / 'acceptance.json').write_text(json.dumps(record, indent=2, default=str) + '\n', encoding='utf-8')
    failed = [row['check'] for row in check.rows if not row['passed']]
    print(json.dumps({'passed': check.passed, 'failed': failed, 'report': str(out / 'acceptance.json')}, indent=2))
    return 0 if check.passed else 1


if __name__ == '__main__':
    sys.exit(main())
