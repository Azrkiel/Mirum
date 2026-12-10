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

from fastapi import HTTPException, Request
from .cases import case_by_id, MAX_STEP_BYTES, suite_digest
from .geometry import grader_digest
from .study import encoded

CASES = ('plate-01-design', 'tray-01-design')
FAILURES = {'session_changed','preview_failed','generation_failed','download_failed','interrupted','budget_limit'}


def freeze(root, model, revision, image, budget):
    if not (model and re.fullmatch('[a-f0-9]{40}', revision) and re.fullmatch('sha256:[a-f0-9]{64}', image) and 1 <= budget <= 300):
        raise ValueError('invalid freeze metadata')
    slots = [{'id': f'{case}-r{i}', 'case': case, 'prompt': 'Build this single part and deliver STEP. ' + json.dumps(case_by_id(case).brief(), ensure_ascii=False)} for case in CASES for i in range(1, 4)]
    manifest = encoded(dict(schema='signed-ui/1', study_id=uuid.uuid4().hex, provider='chatgpt', model=model, product_revision=revision, evaluator_image=image, generation_budget_s=budget, suite=suite_digest(), grader=grader_digest(), slots=slots))
    root.mkdir(parents=True, exist_ok=False)
    (root/'manifest.json').write_bytes(manifest)
    with sqlite3.connect(root/'ledger.db') as db:
        db.execute('create table identity(pin text primary key)')
        db.execute('insert into identity values(?)',(hashlib.sha256(manifest).hexdigest(),))
        db.execute('create table slots(id text primary key, status text not null, attempt text unique, plan text unique, run_id text unique, step_sha256 text, data blob, grade text, started real)')
        db.executemany("insert into slots(id,status) values(?,'planned')", [(s['id'],) for s in slots])
    return hashlib.sha256(manifest).hexdigest()


@contextmanager
def transaction():
    root = os.environ.get('MIRUM_STUDY_ROOT'); pin = os.environ.get('MIRUM_STUDY_PIN')
    if not root or not pin: raise ValueError('study disabled')
    root = Path(root); raw = (root/'manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin: raise ValueError('study pin mismatch')
    m = json.loads(raw)
    if (m['suite'],m['grader']) != (suite_digest(),grader_digest()): raise ValueError('grader drift')
    db = sqlite3.connect((root/'ledger.db').resolve().as_uri()+'?mode=rw', uri=True)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if [r[0] for r in db.execute('select pin from identity')] != [pin]: raise ValueError('ledger identity mismatch')
            if {r[0] for r in db.execute('select id from slots')} != {s['id'] for s in m['slots']}: raise ValueError('slot set mismatch')
            yield db,m
    except sqlite3.IntegrityError as e: raise ValueError('duplicate binding') from e
    finally: db.close()


def update(db, sql, params):
    if db.execute(sql, params).rowcount != 1: raise ValueError('slot state mismatch')


def claim(slot, provider, model):
    with transaction() as (db,m):
        if (provider,model) != (m['provider'],m['model']): raise ValueError('selection mismatch')
        token = uuid.uuid4().hex
        update(db,"update slots set status='claimed',attempt=? where id=? and status='planned'",(token,slot))
        return {'attempt':token,'prompt':next(s['prompt'] for s in m['slots'] if s['id']==slot)}


def dispatch(attempt,provider,model,prompt,plan_id):
    with transaction() as (db,m):
        ids = [s['id'] for s in m['slots'] if s['prompt']==prompt]
        if not plan_id or not ids or (provider,model)!=(m['provider'],m['model']): raise ValueError('dispatch mismatch')
        update(db,"update slots set status='dispatched',plan=?,started=? where attempt=? and status='claimed' and id in (select value from json_each(?))",(plan_id,time.time(),attempt,json.dumps(ids)))
        return m['generation_budget_s']


def observe(attempt, run_id, step_sha256):
    if not re.fullmatch('[a-f0-9]{32}', run_id) or not re.fullmatch('[a-f0-9]{64}',step_sha256): raise ValueError('invalid completion')
    with transaction() as (db,m):
        update(db,"update slots set status='awaiting_download',run_id=?,step_sha256=? where attempt=? and status='dispatched' and started>=?",(run_id,step_sha256,attempt,time.time()-m['generation_budget_s']))


def fail(attempt, reason):
    if reason not in FAILURES: raise ValueError('invalid failure reason')
    with transaction() as (db,_):
        db.execute("update slots set status=? where attempt=? and status in ('claimed','dispatched','awaiting_download')",(reason,attempt))


def deliver(attempt,run,data):
    if not 0<len(data)<=MAX_STEP_BYTES: raise ValueError('invalid STEP size')
    with transaction() as (db,m):
        update(db,"update slots set status='delivered', data=? where attempt=? and run_id=? and step_sha256=? and status='awaiting_download'",(data,attempt,run,hashlib.sha256(data).hexdigest()))
        slot = db.execute('select id from slots where attempt=?',(attempt,)).fetchone()[0]
        return next(s['case'] for s in m['slots'] if s['id']==slot)


def snapshot():
    with transaction() as (db,m):
        rows = []
        for r in db.execute('select * from slots order by id'):
            row = {k:r[k] for k in ('id','status','run_id','step_sha256')}; g=json.loads(r['grade']) if r['grade'] else None
            if r['data'] is not None and hashlib.sha256(r['data']).hexdigest()!=r['step_sha256']: raise ValueError('stored artifact changed')
            if g and (r['data'] is None or g['step_sha256']!=r['step_sha256'] or g['case_id']!=r['id'].rsplit('-r',1)[0] or g['grader_sha256']!=m['grader'] or g['suite_sha256']!=m['suite']): raise ValueError('grade binding mismatch')
            row['grade']=g
            row['reason'] = {'planned':'not attempted','claimed':'claimed; review or preview incomplete','dispatched':'no bound completion','awaiting_download':'no verified download','delivered':None if g else 'grade not recorded'}.get(row['status'],row['status'])
            rows.append(row)
        scored=sum(bool(r['grade'] and r['grade']['status']=='scored') for r in rows); passed=sum(bool(r['grade'] and r['grade']['status']=='scored' and r['grade']['passed'] is True) for r in rows)
        return {**m,'slots':rows,'planned':len(rows),'submitted':sum(r['status']=='delivered' for r in rows),'scored':scored,'passed':passed,'pass_rate_planned':passed/len(rows),'pass_rate_scored':passed/scored if scored else None}


def attach(app):
    from .service import score_bytes
    def checked(f,*args):
        try: return f(*args)
        except (ValueError,OSError,sqlite3.Error) as exc: raise HTTPException(409,'Study operation unavailable or mismatched.') from exc

    @app.get('/study/slots')
    def slots():
        v=checked(snapshot); return {'model':v['model'],'slots':[{k:r[k] for k in ('id','status')} for r in v['slots']]}

    @app.post('/study/claim')
    def start(body: dict):
        return checked(claim,*(body.get(k) for k in ('slot','provider','model')))

    @app.post('/study/fail/{attempt}')
    def failed(attempt:str,body:dict):
        checked(fail,attempt,body.get('reason'));return {'ok':True}

    @app.post('/study/finish/{attempt}/{run_id}')
    async def finish(attempt:str,run_id:str,request:Request):
        buf=bytearray()
        async for chunk in request.stream():
            if len(buf)+len(chunk)>MAX_STEP_BYTES: raise HTTPException(413,'STEP exceeds limit')
            buf.extend(chunk)
        data=bytes(buf); case=checked(deliver,attempt,run_id,data)
        grade=await score_bytes(case_by_id(case),data)
        with transaction() as (db,m):
            if (grade.get('case_id'),grade.get('step_sha256'),grade.get('grader_sha256'),grade.get('suite_sha256')) != (case,hashlib.sha256(data).hexdigest(),m['grader'],m['suite']): raise HTTPException(409,'Grade mismatch')
            update(db,'update slots set grade=? where attempt=? and grade is null',(encoded(grade),attempt))
        return {'status':grade['status'],'passed':grade['passed']}


if __name__=='__main__':
    cli=argparse.ArgumentParser(); sub=cli.add_subparsers(dest='action',required=True); f=sub.add_parser('freeze'); f.add_argument('root',type=Path); f.add_argument('model');f.add_argument('revision');f.add_argument('image');f.add_argument('budget',type=int);sub.add_parser('report'); a=cli.parse_args()
    print(freeze(a.root,a.model,a.revision,a.image,a.budget) if a.action=='freeze' else json.dumps(snapshot(),allow_nan=False))
