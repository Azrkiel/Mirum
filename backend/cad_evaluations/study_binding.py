"""Local single-operator signed-in product study. Configure only on a gated build."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager

from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from .cases import case_by_id, MAX_STEP_BYTES, suite_digest
from .geometry import grader_digest


def encoded(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')


CASES = ('plate-01-design', 'tray-01-design')
FAILURES = {'session_changed','preview_failed','generation_failed','download_failed','interrupted','budget_limit'}
# A failure receipt must describe something that could have happened in the slot's state:
# a never-dispatched slot is not a model failure, a dispatched one is not a preview failure.
# A dispatched slot ends only with a model-attributable outcome, recorded by its own stream.
FAILABLE_FROM = {
    'session_changed': ('claimed',), 'preview_failed': ('claimed',), 'interrupted': ('claimed',),
    'generation_failed': ('dispatched',), 'budget_limit': ('dispatched',),
    'download_failed': ('awaiting_download',),
}
# Reasons a client may post. generation_failed and budget_limit are written only by the server.
CLIENT_FAILURES = frozenset({'session_changed', 'preview_failed', 'interrupted', 'download_failed'})
if set(FAILABLE_FROM) != FAILURES or not CLIENT_FAILURES < FAILURES:
    raise RuntimeError('study failure reasons are inconsistent')
# A dispatched slot whose stream has not settled this long after its budget never had a stream.
SETTLE_GRACE_S = 60
MAX_CLAIM_WINDOW_S = 600  # Must not exceed the product preview TTL.
# Must equal chatgpt_connection.server.SESSION_HEADER and main._CHATGPT_SESSION_HEADER (tested);
# not imported, because the backend does not depend on the connection service package.
SESSION_HEADER = 'X-Mirum-ChatGPT-Session'
_SESSION = re.compile(r'[A-Za-z0-9_-]{43}')


def session_digest(session):
    """Digest of a ChatGPT session handle; the handle itself is never stored."""
    if not isinstance(session, str) or not _SESSION.fullmatch(session):
        raise ValueError('signed-in session required')
    return hashlib.sha256(f'{SESSION_HEADER}:{session}'.encode()).hexdigest()


def resolve_selection(session, model):
    """Resolve a live, signed-in ChatGPT session and an available model, or raise ValueError.

    Uses the connection service's own contract: GET /status must report 'connected' (signed in,
    plan usage granted, not pending or disconnecting) and GET /models must list the model for
    this session. Any other answer, an unreachable or unconfigured service, or an unexpected
    payload fails closed.
    """
    try:
        import httpx
        from generation_provider import ChatGPTSelection
    except ImportError as exc:
        raise ValueError('connection unavailable') from exc
    session_digest(session)
    url, token = os.environ.get('MIRUM_CHATGPT_URL'), os.environ.get('MIRUM_ACCESS_TOKEN')
    if not url or not token:
        raise ValueError('connection unavailable')
    headers = {'X-Mirum-Access-Token': token, SESSION_HEADER: session}
    try:
        with httpx.Client(timeout=httpx.Timeout(5, connect=2), trust_env=False,
                          follow_redirects=False) as client:
            status = client.get(f"{url.rstrip('/')}/status", headers=headers)
            state = status.json() if status.status_code == 200 else None
            if not isinstance(state, dict) or state.get('status') != 'connected':
                raise ValueError('session not signed in')
            listed = client.get(f"{url.rstrip('/')}/models", headers=headers)
            catalog = listed.json() if listed.status_code == 200 else None
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ValueError('connection unavailable') from exc
    models = catalog.get('models') if isinstance(catalog, dict) else None
    if not isinstance(models, list) or not all(isinstance(m, dict) and isinstance(m.get('slug'), str) for m in models):
        raise ValueError('model unavailable')
    if model not in {m['slug'] for m in models}:
        raise ValueError('model unavailable')
    return ChatGPTSelection(model=model, session=session)
# Bind the backend source and text inputs on disk, not the installed environment,
# loaded interpreter state or provider. Keep the study ledger outside this tree.
_INPUT_TYPES = {'.py', '.json', '.jsonl', '.mir', '.md', '.txt', '.yaml', '.yml', '.toml', '.jinja', '.j2'}


def product_digest():
    backend = Path(__file__).resolve().parents[1]
    h = hashlib.sha256(b'backend-text-v2\0')

    def visit(directory):
        for path in sorted(directory.iterdir(), key=lambda p: p.name):
            if path.name in {'tests', '__pycache__'} or path.name.startswith('.') or path == backend/'output':
                continue
            if path.is_symlink():
                raise ValueError('symlink in study source')
            if path.is_dir():
                visit(path)
            elif path.suffix.lower() in _INPUT_TYPES:
                if not path.is_file():
                    raise ValueError('non-regular study input')
                data = path.read_bytes().replace(b'\r\n', b'\n')
                h.update(path.relative_to(backend).as_posix().encode() + b'\0' + hashlib.sha256(data).digest())

    visit(backend)
    return h.hexdigest()


def freeze(root, model, revision, image, budget, *, claim_window_s=None, delivery_window_s=None):
    """revision/image are operator declarations; only suite, grader and product_sha256 are verified."""
    if not (model and re.fullmatch('[a-f0-9]{40}', revision) and re.fullmatch('sha256:[a-f0-9]{64}', image) and 1 <= budget <= 300):
        raise ValueError('invalid freeze metadata')
    slots = [{'id': f'{case}-r{i}', 'case': case, 'prompt': 'Build this single part and deliver STEP. ' + json.dumps(case_by_id(case).brief(), ensure_ascii=False)} for case in CASES for i in range(1, 4)]
    if (claim_window_s is None) != (delivery_window_s is None):
        raise ValueError('both study windows are required together')
    policy = {}
    if claim_window_s is not None:
        if type(claim_window_s) is not int or not 1 <= claim_window_s <= MAX_CLAIM_WINDOW_S:
            raise ValueError('invalid claim window')
        policy['claim_window_s'] = claim_window_s
    if delivery_window_s is not None:
        if type(delivery_window_s) is not int or not 1 <= delivery_window_s <= 86400:
            raise ValueError('invalid delivery window')
        policy['delivery_window_s'] = delivery_window_s
    manifest = encoded(dict(**policy, schema='signed-ui/3' if policy else 'signed-ui/2', study_id=uuid.uuid4().hex, provider='chatgpt', model=model, declared_revision=revision, declared_image=image, product_sha256=product_digest(), generation_budget_s=budget, suite=suite_digest(), grader=grader_digest(), slots=slots))
    root.mkdir(parents=True, exist_ok=False)
    (root/'manifest.json').write_bytes(manifest)
    with sqlite3.connect(root/'ledger.db') as db:
        db.execute('create table identity(pin text primary key)')
        db.execute('insert into identity values(?)',(hashlib.sha256(manifest).hexdigest(),))
        db.execute('create table slots(id text primary key, status text not null, attempt text unique, session text, plan text unique, run_id text unique, step_sha256 text, data blob, grade text, started real, claimed real, observed real, delivered real, closed real, preview_reserved real)')
        if policy:
            db.execute('create table clock_incidents(previous real not null, observed real, reason text not null)')
            db.execute('create table study_clock(id integer primary key, last_seen real not null)')
            db.execute('insert into study_clock values(1,?)', (time.time(),))
        db.executemany("insert into slots(id,status) values(?,'planned')", [(s['id'],) for s in slots])
    return hashlib.sha256(manifest).hexdigest()


@contextmanager
def transaction():
    root = os.environ.get('MIRUM_STUDY_ROOT'); pin = os.environ.get('MIRUM_STUDY_PIN')
    if not root or not pin: raise ValueError('study disabled')
    root = Path(root); raw = (root/'manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin: raise ValueError('study pin mismatch')
    m = json.loads(raw)
    windows = ('claim_window_s', 'delivery_window_s')
    if (m.get('schema') == 'signed-ui/2' and not any(key in m for key in windows)):
        pass
    elif not (m.get('schema') == 'signed-ui/3' and all(
            type(m.get(key)) is int and 1 <= m[key] <= (MAX_CLAIM_WINDOW_S if key == 'claim_window_s' else 86400)
            for key in windows)):
        raise ValueError('invalid study window policy')
    if (m['suite'],m['grader']) != (suite_digest(),grader_digest()): raise ValueError('grader drift')
    if m.get('product_sha256') != product_digest(): raise ValueError('product drift')
    db = sqlite3.connect((root/'ledger.db').resolve().as_uri()+'?mode=rw', uri=True)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if [r[0] for r in db.execute('select pin from identity')] != [pin]: raise ValueError('ledger identity mismatch')
            if {r[0] for r in db.execute('select id from slots')} != {s['id'] for s in m['slots']}: raise ValueError('slot set mismatch')
            yield db,m
    except _ClockIncident as exc:
        # The rejected transition has rolled back. Commit only clock evidence,
        # without a session, attempt, prompt, or other identifying fields.
        with db:
            db.execute('insert into clock_incidents values(?,?,?)', exc.args)
        raise ValueError('study clock regression') from None
    except sqlite3.IntegrityError as e: raise ValueError('duplicate binding') from e
    finally: db.close()


def update(db, sql, params):
    if db.execute(sql, params).rowcount != 1: raise ValueError('slot state mismatch')


class _ClockIncident(Exception):
    pass


def _event_time(db, manifest):
    """One wall-clock observation per deadline transaction, serialized by BEGIN IMMEDIATE."""
    import math
    now = time.time()
    if manifest['schema'] == 'signed-ui/3':
        if not math.isfinite(now) or db.execute(
                'update study_clock set last_seen=? where id=1 and last_seen<=?',
                (now, now)).rowcount != 1:
            previous = db.execute('select last_seen from study_clock where id=1').fetchone()
            if previous is None:
                raise ValueError('study clock regression')
            finite = math.isfinite(now)
            raise _ClockIncident(previous[0], now if finite else None, 'regression' if finite else 'nonfinite')
    return now


def claim(slot, provider, model, session):
    """Claim a slot for the session presenting it, once the connection service resolves that
    session as signed in with the frozen model available. Unavailable means refused."""
    from generation_provider import ChatGPTSelection
    digest = session_digest(session)
    if provider != 'chatgpt': raise ValueError('selection mismatch')
    selection = resolve_selection(session, model)  # network I/O outside the ledger transaction
    if type(selection) is not ChatGPTSelection or (selection.model, selection.session) != (model, session):
        raise ValueError('selection mismatch')
    with transaction() as (db,m):
        if (provider,model) != (m['provider'],m['model']): raise ValueError('selection mismatch')
        token = uuid.uuid4().hex
        update(db,"update slots set status='claimed',attempt=?,session=?,claimed=? where id=? and status='planned'",
               (token,digest,_event_time(db, m) if m['schema'] == 'signed-ui/3' else None,slot))
        return {'attempt':token,'prompt':next(s['prompt'] for s in m['slots'] if s['id']==slot)}


def reserve_preview(attempt, selection, prompt):
    """Reserve one provider preview durably before any planning call; never retry it."""
    from generation_provider import ChatGPTSelection
    if type(selection) is not ChatGPTSelection:
        raise ValueError('preview mismatch')
    digest = session_digest(selection.session)
    with transaction() as (db, m):
        row = db.execute("select id,claimed from slots where attempt=? and session=? "
                         "and status='claimed' and preview_reserved is null", (attempt, digest)).fetchone()
        if (row is None or selection.model != m['model'] or not any(
                s['id'] == row['id'] and s['prompt'] == prompt for s in m['slots'])):
            raise ValueError('preview mismatch')
        now = _event_time(db, m)
        if m['schema'] == 'signed-ui/3' and (row['claimed'] is None or row['claimed'] < now - m['claim_window_s']):
            update(db, "update slots set status='interrupted',closed=? where attempt=?", (now, attempt))
        else:
            update(db, "update slots set preview_reserved=? where attempt=? and preview_reserved is null", (now, attempt))
            return
    raise ValueError('claim expired')


def bind_preview(attempt, selection, plan_id):
    """Seal the stored plan at the last ledger check before returning a preview."""
    if not plan_id:
        raise ValueError('preview mismatch')
    _preview_check(attempt, selection, plan_id)


def preview_remaining(attempt, selection):
    return _preview_check(attempt, selection, None)


def _preview_check(attempt, selection, plan_id):
    """Remaining claim seconds for an already reserved preview. Never renew a claim."""
    from generation_provider import ChatGPTSelection
    if type(selection) is not ChatGPTSelection:
        raise ValueError('preview mismatch')
    digest = session_digest(selection.session)
    with transaction() as (db, m):
        row = db.execute("select claimed from slots where attempt=? and session=? "
                         "and status='claimed' and preview_reserved is not null", (attempt, digest)).fetchone()
        if row is None or selection.model != m['model']:
            raise ValueError('preview mismatch')
        now = _event_time(db, m)
        legacy = m['schema'] == 'signed-ui/2'
        if legacy or (row['claimed'] is not None and row['claimed'] >= now - m['claim_window_s']):
            if plan_id is not None:
                update(db, 'update slots set plan=? where attempt=? and plan is null', (plan_id, attempt))
            return None if legacy else max(0.0, row['claimed'] + m['claim_window_s'] - now)
        update(db, "update slots set status='interrupted',closed=? where attempt=?", (now, attempt))
    raise ValueError('claim expired')


def dispatch(attempt,selection,prompt,plan_id, *, require_preview=True):
    """Bind the selection object the pipeline will actually run with, not request fields:
    it must be a ChatGPT selection for the frozen model, from the session that claimed the slot."""
    from generation_provider import ChatGPTSelection
    if type(selection) is not ChatGPTSelection: raise ValueError('dispatch mismatch')
    try: digest = session_digest(selection.session)
    except ValueError as exc: raise ValueError('dispatch mismatch') from exc
    with transaction() as (db,m):
        ids = [s['id'] for s in m['slots'] if s['prompt']==prompt]
        if not plan_id or not ids or ('chatgpt',selection.model)!=(m['provider'],m['model']): raise ValueError('dispatch mismatch')
        now = _event_time(db, m)
        where = " where attempt=? and session=? and status='claimed' and id in (select value from json_each(?))"
        params = (attempt, digest, json.dumps(ids))
        if m['schema'] == 'signed-ui/3' and db.execute(
                "update slots set status='interrupted',closed=?" + where + " and (claimed is null or claimed<?)",
                (now, *params, now - m['claim_window_s'])).rowcount:
            expired = True
        else:
            expired = False
            # HTTP always requires a sealed reservation. Direct offline callers
            # without preview remain supported, but cannot bypass a reservation.
            where += " and preview_reserved is not null and plan=?" if require_preview else (
                " and (preview_reserved is null or plan=?)")
            params = (*params, plan_id)
            if db.execute("update slots set status='dispatched',plan=?,started=?" + where,
                          (plan_id, now, *params)).rowcount != 1:
                raise ValueError('dispatch mismatch')
    if expired:
        raise ValueError('claim expired')
    return m['generation_budget_s']


def observe(attempt, run_id, step_sha256):
    if not re.fullmatch('[a-f0-9]{32}', run_id) or not re.fullmatch('[a-f0-9]{64}',step_sha256): raise ValueError('invalid completion')
    with transaction() as (db,m):
        now = _event_time(db, m)
        cutoff = now - m['generation_budget_s']
        expired = db.execute("update slots set status='budget_limit',closed=? where attempt=? and status='dispatched' "
                             "and started<?", (now, attempt, cutoff)).rowcount
        if not expired:
            update(db, "update slots set status='awaiting_download',run_id=?,step_sha256=?,observed=? "
                       "where attempt=? and status='dispatched' and started>=?",
                   (run_id, step_sha256, now, attempt, cutoff))
    if expired:  # commit the terminal reason before signalling the stream
        raise TimeoutError('study generation budget exceeded')


def fail(attempt, reason):
    """Server-side receipt (the bound stream). Return the slot's terminal failure status. An
    unknown or non-failable attempt raises, as does a reason that cannot describe the slot's
    current state (see FAILABLE_FROM). An existing terminal failure is confirmed, never relabelled."""
    if reason not in FAILURES: raise ValueError('invalid failure reason')
    with transaction() as (db,m):
        row = db.execute('select status from slots where attempt=?',(attempt,)).fetchone()
        if row is not None and row[0] in FAILURES: return row[0]
        update(db,"update slots set status=?,closed=? where attempt=? and status in (select value from json_each(?))",
               (reason,_event_time(db, m) if m["schema"] == "signed-ui/3" else None,attempt,json.dumps(FAILABLE_FROM[reason])))
        return reason


def client_fail(attempt, reason, session):
    """Client receipt, authorized by the attempt token together with the claiming session.

    A dispatched slot belongs to its stream and cannot be relabelled by the client. Only once it
    is stale (budget plus SETTLE_GRACE_S elapsed with no stream receipt, e.g. the response was
    dropped before the stream started) does the server close it, as budget_limit, whatever the
    client asked for."""
    if reason not in CLIENT_FAILURES: raise ValueError('invalid failure reason')
    digest = session_digest(session)
    with transaction() as (db,m):
        row = db.execute('select status,session,started from slots where attempt=?',(attempt,)).fetchone()
        if row is None or row['session'] != digest: raise ValueError('slot state mismatch')
        if row['status'] in FAILURES: return row['status']
        if row['status'] == 'dispatched':
            now = _event_time(db, m)
            stale = now - m['generation_budget_s'] - SETTLE_GRACE_S
            update(db,"update slots set status='budget_limit',closed=? where attempt=? and session=? "
                      "and status='dispatched' and started<?",(now,attempt,digest,stale))
            return 'budget_limit'
        update(db,"update slots set status=?,closed=? where attempt=? and session=? "
                  "and status in (select value from json_each(?))",
               (reason,_event_time(db, m) if m["schema"] == "signed-ui/3" else None,attempt,digest,json.dumps(FAILABLE_FROM[reason])))
        return reason


def expire_stale():
    """Operator sweep: close every dispatched slot left without a stream receipt past its
    budget plus SETTLE_GRACE_S, as budget_limit. When explicitly frozen, also
    close abandoned claims and downloads. Returns the closed slot ids."""
    with transaction() as (db,m):
        now = _event_time(db, m)
        stale = now - m['generation_budget_s'] - SETTLE_GRACE_S
        ids = [r[0] for r in db.execute("select id from slots where status='dispatched' and started<? order by id",(stale,))]
        db.execute("update slots set status='budget_limit',closed=? where status='dispatched' and started<?",(now,stale))
        if m['schema'] == 'signed-ui/3':
            for query, terminal, window in (
                ("status='claimed' and (claimed is null or claimed<?)", 'interrupted', 'claim_window_s'),
                ("status='awaiting_download' and (observed is null or observed<?)", 'download_failed', 'delivery_window_s'),
            ):
                cutoff = now - m[window]
                ids.extend(r[0] for r in db.execute('select id from slots where ' + query, (cutoff,)))
                db.execute('update slots set status=?,closed=? where ' + query, (terminal, now, cutoff))
        return sorted(ids)


def deliver(attempt,run,data,session):
    """Store the downloaded STEP for the claiming session's bound completion."""
    digest = session_digest(session)
    if not 0<len(data)<=MAX_STEP_BYTES: raise ValueError('invalid STEP size')
    with transaction() as (db,m):
        where = (" where attempt=? and session=? and run_id=? and step_sha256=?"
                 " and status='awaiting_download'")
        args = (attempt, digest, run, hashlib.sha256(data).hexdigest())
        row = db.execute('select id,observed from slots' + where, args).fetchone()
        if row is None:
            raise ValueError('slot state mismatch')
        now = _event_time(db, m)
        if m['schema'] == 'signed-ui/3' and (row['observed'] is None or row['observed'] < now - m['delivery_window_s']):
            update(db, "update slots set status='download_failed',closed=?" + where, (now, *args))
        else:
            update(db, "update slots set status='delivered', data=?, delivered=?" + where, (data, now, *args))
            return next(s['case'] for s in m['slots'] if s['id'] == row['id'])
    raise ValueError('delivery expired')


def _grade(case, digest, grade):
    from .cases import MAX_MATERIAL_ERROR, SIZE_TOLERANCE_MM
    from .geometry import result_record
    import math

    def number(v):
        return type(v) in (float, int) and math.isfinite(v)

    try:
        status = grade['status']
        checks = grade['checks']
        if not isinstance(checks, list) or not isinstance(grade['versions'], dict):
            raise ValueError('grade shape')
        if status == 'scored':
            ids = ['envelope'] + [f'bore_{i}_{key}' for i in range(1, len(case.mounts) + 1)
                                  for key in ('clearance', 'seat')]
            if case.access is not None:
                ids.append('access')
            if case.board_insertion is not None:  # mirrors geometry._function_checks
                ids += ['board_insertion'] + [f'wall_{i}' for i in range(1, len(case.walls) + 1)]
            if [c['id'] for c in checks] != ids or grade['reason'] is not None:
                raise ValueError('grade probes')
            target = (-case.width/2, -case.depth/2, 0, case.width/2, case.depth/2, case.thickness)
            bounds = checks[0]['bounds_mm']
            if (not isinstance(bounds, list) or len(bounds) != 6 or not all(map(number, bounds))
                    or max(abs(a-b) for a,b in zip(bounds,target)) != checks[0]['measured']):
                raise ValueError('grade envelope')
            for i, check in enumerate(checks):
                limit, unit = (MAX_MATERIAL_ERROR, 'volume fraction') if i else (SIZE_TOLERANCE_MM, 'mm')
                v = check['measured']
                if (not number(v) or v < 0 or (i and v > 1) or check['limit'] != limit
                        or check['unit'] != unit or check['passed'] is not (v <= limit)):
                    raise ValueError('grade measurement')
        elif status not in ('invalid', 'unavailable') or checks or not grade['reason']:
            raise ValueError('grade disposition')
        expected = result_record(case, digest, status, checks=checks, reason=grade['reason'],
                                 versions=grade['versions'])
        if encoded(grade) != encoded(expected):
            raise ValueError('grade binding mismatch')
    except (KeyError, TypeError, IndexError, OverflowError, ValueError) as exc:
        raise ValueError('invalid grade binding') from exc


def _counts(rows):
    """Planned covers every slot; scored describes only measured submissions.

    The graded rate counts invalid submissions and bound but undelivered results
    as non-passes. A client cannot improve it by withholding a completed STEP.
    Grader unavailability and delivered results awaiting grading remain separate.
    """
    def n(status): return sum(1 for r in rows if r['grade'] and r['grade']['status'] == status)
    scored, invalid = n('scored'), n('invalid')
    passed = sum(1 for r in rows if r['grade'] and r['grade']['status'] == 'scored' and r['grade']['passed'] is True)
    submitted = sum(r['status']=='delivered' for r in rows)
    bound_undelivered = sum(r['status'] in ('awaiting_download', 'download_failed') for r in rows)
    graded_denominator = scored + invalid + bound_undelivered
    return dict(planned=len(rows), submitted=submitted, scored=scored, invalid=invalid,
                bound_undelivered=bound_undelivered, graded_denominator=graded_denominator,
                unavailable=n('unavailable'), ungraded=sum(r['status']=='delivered' and not r['grade'] for r in rows),
                passed=passed, pass_rate_planned=passed/len(rows),
                pass_rate_scored=passed/scored if scored else None,
                pass_rate_graded=passed/graded_denominator if graded_denominator else None)


def snapshot():
    with transaction() as (db, m):
        rows = []
        for r in db.execute('select * from slots order by id'):
            row = {k:r[k] for k in ('id','status','attempt','run_id','step_sha256')}
            if m['schema'] == 'signed-ui/3':
                row['timeline'] = {k:r[k] for k in ('claimed', 'started', 'observed', 'delivered', 'closed')}
            status = r['status']
            delivered = status == 'delivered'
            if status not in FAILURES | {'planned','claimed','dispatched','awaiting_download','delivered'}:
                raise ValueError('unknown slot state')
            if (status != 'planned') != bool(re.fullmatch('[0-9a-f]{32}', r['attempt'] or '')):
                raise ValueError('attempt binding')
            if (status != 'planned') != bool(re.fullmatch('[0-9a-f]{64}', r['session'] or '')):
                raise ValueError('session binding')
            if (status in ('dispatched','awaiting_download','delivered') and not r['plan']):
                raise ValueError('plan binding')
            if status in ('awaiting_download','delivered') and not re.fullmatch('[0-9a-f]{32}',r['run_id'] or ''):
                raise ValueError('run binding')
            if delivered != (r['data'] is not None) or (not delivered and r['grade'] is not None):
                raise ValueError('delivery binding')
            if delivered and hashlib.sha256(r['data']).hexdigest()!=r['step_sha256']:
                raise ValueError('stored artifact changed')
            grade = None
            if r['grade'] is not None:
                grade = json.loads(r['grade'])
                if encoded(grade) != r['grade']:
                    raise ValueError('noncanonical grade')
                _grade(case_by_id(r['id'].rsplit('-r',1)[0]),r['step_sha256'],grade)
            row['grade']=grade
            row['reason'] = {'planned':'not attempted','claimed':'claimed; review or preview incomplete',
                             'dispatched':'no bound completion','awaiting_download':'no verified download',
                             'delivered':grade['reason'] if grade else 'grade not recorded'}.get(status,status)
            rows.append(row)
        families = {k:_counts([r for r in rows if r['id'].startswith(k+'-')]) for k in ('plate','tray')}
        return {**m, 'slots':rows, **_counts(rows), 'families':families}


def _delivered(attempt, regrade=False):
    """Return (case, data) for a delivered slot whose grade may still be written."""
    with transaction() as (db,m):
        r = db.execute("select id,data,step_sha256 from slots where attempt=? and status='delivered' "
                       "and (grade is null or (? and json_extract(cast(grade as text),'$.status')='unavailable'))",
                       (attempt, regrade)).fetchone()
        if r is None or hashlib.sha256(r['data']).hexdigest() != r['step_sha256']: raise ValueError('slot state mismatch')
        return next(s['case'] for s in m['slots'] if s['id']==r['id']), bytes(r['data'])


def record(attempt, data, grade, regrade=False):
    """Bind a grade to the stored delivery. Only an absent (or, for regrade, unavailable) grade is replaced."""
    digest = hashlib.sha256(data).hexdigest()
    with transaction() as (db,m):
        r = db.execute("select id,step_sha256 from slots where attempt=? and status='delivered'",(attempt,)).fetchone()
        if r is None or r['step_sha256'] != digest: raise ValueError('slot state mismatch')
        case = next(s['case'] for s in m['slots'] if s['id']==r['id'])
        _grade(case_by_id(case), digest, grade)
        if (grade['case_id'],grade['step_sha256'],grade['grader_sha256'],grade['suite_sha256']) != (case,digest,m['grader'],m['suite']):
            raise ValueError('grade mismatch')
        update(db, "update slots set grade=? where attempt=? and status='delivered' "
                   "and (grade is null or (? and json_extract(cast(grade as text),'$.status')='unavailable'))",
               (encoded(grade), attempt, regrade))
    return {'status':grade['status'],'passed':grade['passed']}


async def regrade(attempt, score):
    """Operator-only: grade a delivered slot whose grade is missing or unavailable, from stored bytes."""
    import asyncio
    case, data = await asyncio.to_thread(_delivered, attempt, True)
    grade = await score(case_by_id(case), data)
    return await asyncio.to_thread(record, attempt, data, grade, True)


class ClaimBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    slot: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=200)


class FailBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    reason: Literal['session_changed','preview_failed','download_failed','interrupted']  # CLIENT_FAILURES


def attach(app, limiter=None):
    from fastapi import APIRouter
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool
    from engineering.api import BodyLimitedRoute
    from . import service

    def limit(rate):
        return limiter.limit(rate) if limiter is not None else (lambda f: f)

    no_store = {'Cache-Control': 'no-store'}

    def rejected():
        return HTTPException(409,'Study operation unavailable or mismatched.',headers=no_store)

    def checked(f,*args):
        try: return f(*args)
        except (ValueError,OSError,sqlite3.Error) as exc: raise rejected() from exc

    async def threaded(f,*args):
        return await run_in_threadpool(checked,f,*args)

    token = re.compile('[0-9a-f]{32}')
    router = APIRouter(route_class=BodyLimitedRoute)

    @router.get('/study/slots')
    @limit('60/minute')
    async def slots(request: Request):
        v=await threaded(snapshot); return {'model':v['model'],'slots':[{k:r[k] for k in ('id','status')} for r in v['slots']]}

    @router.post('/study/claim')
    @limit('10/minute')
    async def start(body: ClaimBody, request: Request):
        # claim() resolves the session live through the connection service before binding it.
        result = await threaded(claim, body.slot, body.provider, body.model, request.headers.get(SESSION_HEADER))
        return JSONResponse(result, headers=no_store)

    @router.post('/study/fail/{attempt}')
    @limit('30/minute')
    async def failed(attempt: str, body: FailBody, request: Request):
        if not token.fullmatch(attempt): raise rejected()
        return {'status': await threaded(client_fail,attempt,body.reason,request.headers.get(SESSION_HEADER))}

    app.include_router(router)

    # STEP uploads exceed the generic body cap; this route streams with its own MAX_STEP_BYTES cap.
    @app.post('/study/finish/{attempt}/{run_id}')
    @limit('10/minute')
    async def finish(attempt: str, run_id: str, request: Request):
        session=request.headers.get(SESSION_HEADER)
        if not (token.fullmatch(attempt) and token.fullmatch(run_id)): raise rejected()
        try: session_digest(session)
        except ValueError as exc: raise rejected() from exc
        buf=bytearray()
        async for chunk in request.stream():
            if len(buf)+len(chunk)>MAX_STEP_BYTES: raise HTTPException(413,'STEP exceeds limit',headers=no_store)
            buf.extend(chunk)
        data=bytes(buf); case=await threaded(deliver,attempt,run_id,data,session)
        grade=await service.score_bytes(case_by_id(case),data)
        # A rejected grade leaves the slot delivered and ungraded; `regrade` recovers it.
        return await threaded(record,attempt,data,grade)


if __name__=='__main__':
    cli=argparse.ArgumentParser(); sub=cli.add_subparsers(dest='action',required=True); f=sub.add_parser('freeze'); f.add_argument('root',type=Path); f.add_argument('model');f.add_argument('revision');f.add_argument('image');f.add_argument('budget',type=int)
    f.add_argument('--claim-window-s', type=int, help='Claim through dispatch (1-600 seconds, including planning)')
    f.add_argument('--delivery-window-s', type=int, help='Frozen download window in seconds, counted from server observation through upload')
    sub.add_parser('report'); sub.add_parser('expire'); g=sub.add_parser('regrade'); g.add_argument('attempt'); a=cli.parse_args()
    if a.action=='freeze': print(freeze(a.root,a.model,a.revision,a.image,a.budget,
                                       claim_window_s=a.claim_window_s, delivery_window_s=a.delivery_window_s))
    elif a.action=='expire': print(json.dumps(expire_stale()))
    elif a.action=='regrade':
        import asyncio
        from .service import score_bytes
        print(json.dumps(asyncio.run(regrade(a.attempt,score_bytes))))
    else: print(json.dumps(snapshot(),allow_nan=False))