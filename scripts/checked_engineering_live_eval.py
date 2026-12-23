"""One resumable bounded V15 run. Never prints credentials, prompts or replies.

Spends the ChatGPT plan of whoever runs it, on their own computer: set MIRUM_CHATGPT_SESSION and
MIRUM_CHATGPT_MODEL as backend/eval_harness/README.md shows. Without them it makes no call.
"""
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import platform
from importlib.metadata import version

from engineering.briefs import BriefService
from engineering.contracts import BriefContent
from engineering.proposer import BriefProposer,ChatGPTProposalProvider
from engineering.proposer import PROMPT_VERSION, SCHEMA_VERSION
from engineering.capabilities import CAPABILITY
from engineering.store import SQLiteStore,SQLiteBriefRepository,SQLiteProposalLedger
from generation_provider import selection_from_env,use_selection

# Owner Q1(b), 2026-11-17: HTTP 429/503 on a case mark that one case unavailable and the run
# continues (no retry, scoring unchanged). Extended to HTTP 504 on 2026-11-18 (policy v2). Any other provider failure still stops the run.
TRANSIENT_PROVIDER_FAILURES={('ClientError','429'),('ServerError','503'),('ServerError','504')}
MAXIMUM_DEADLINE_CASES=3
PROVIDER_FAILURE_POLICY='b13-unavailable-429-503-504-v2'
# Any of these flags stops the run. A failure of the ChatGPT sign-in, plan or connection is not in the
# transient table either, so it stops the run too.
STOP_FLAGS=('tls_certificate_failure','credential_rejected','model_unavailable','provider_error_masked')


def policy_digest():
    """Binds the policy itself, not only its label, into the run identity."""
    canonical=json.dumps([sorted([list(item) for item in TRANSIENT_PROVIDER_FAILURES]),MAXIMUM_DEADLINE_CASES,list(STOP_FLAGS)],
        sort_keys=True,separators=(',',':'))
    return hashlib.sha256(canonical.encode()).hexdigest()
CORPUS_SHA256='7fb09dcc06626b7fbe31c0e9a2237792ded90ad292651b33e5d4db2ff29bcfea'


class ObservedProvider(ChatGPTProposalProvider):
    def __init__(self): self.failures=[]

    @property
    def available(self): return super().available and selection_from_env() is not None

    def settings(self):
        with use_selection(selection_from_env()): return super().settings()

    async def generate(self,*args,**kwargs):
        try:
            with use_selection(selection_from_env()): return await super().generate(*args,**kwargs)
        except Exception as error:
            # Only safe classifications. Never serialize exception text/requests.
            code=getattr(error,'code',None)
            try: code=code() if callable(code) else code
            except Exception: code=None
            message=str(error).lower()
            self.failures.append(dict(exception=type(error).__name__,code=str(code) if code is not None else None,
                tls_certificate_failure='certificate verify failed' in message or 'certificate_verify_failed' in message,
                credential_rejected=code in ('sign_in_required','session_expired','access_denied'),
                model_unavailable=code=='model_unavailable',
                schema_rejected='response_schema' in message and 'invalid' in message,
                incomplete_response='did not return a complete candidate' in message,
                provider_error_masked='ai preparation provider call failed' in message))
            raise


def safe_audit(audit):
    """Evidence keeps validation locations/types; raw replies stay in the local ledger only."""
    data=audit.model_dump(mode='json')
    for failure in data.get('validation_failures',()):
        failure['raw_reply_characters']=len(failure.pop('raw_reply',''))
    return data


def score(case,result):
    prepared=result.prepared
    content=prepared.draft.content
    expected=BriefContent.model_validate_json(json.dumps(case['expected_content'])) if case.get('expected_content') else None
    accurate=bool(case['kind']=='complete' and result.state=='proposed' and not prepared.issues and content and expected
                  and content.brief_sha256==expected.brief_sha256)
    blocked=bool(prepared.issues or content is None or result.state!='proposed')
    # Wrong requirements silently presented as a complete proposal fail closed.
    silent_drop=not blocked and (case['kind']!='complete' or not accurate)
    return dict(case_id=case['id'],kind=case['kind'],expected_state=case['expected_state'],state=result.state,
        accurate_reviewable_draft=accurate,silent_requirement_drop=silent_drop,review_blocked=blocked,
        expected_brief_sha256=expected.brief_sha256 if expected else None,
        actual_brief_sha256=content.brief_sha256 if content else None)


async def main(output,state_root,sha,*,run_id,authorization,previous_run,image_id,pace_seconds=0):
    if (not all(isinstance(value,str) and value.strip() for value in (run_id,authorization,previous_run,image_id))
            or re.fullmatch(r'[0-9a-f]{40}',sha) is None
            or re.fullmatch(r'sha256:[0-9a-f]{64}',image_id) is None):
        raise ValueError('A distinct authorized run identity and immutable candidate are required')
    if not (isinstance(pace_seconds,(int,float)) and 0<=pace_seconds<=120):
        raise ValueError('pace_seconds must be between 0 and 120')
    output=Path(output); output.mkdir(parents=True,exist_ok=True)
    path=Path('backend/tests/fixtures/engineering/ai-corpus-v1.json')
    corpus=path.read_bytes(); assert hashlib.sha256(corpus).hexdigest()==CORPUS_SHA256,'Fixed corpus changed'
    cases=[{k:v for k,v in case.items() if k!='fixture_response'} for case in json.loads(corpus)['cases']]
    assert len(cases)==30 and Counter(c['kind'] for c in cases)=={'complete':10,'ambiguous':10,'unsupported':10}
    provider=ObservedProvider()
    evidence=dict(tested_implementation_sha=sha,corpus_sha256=CORPUS_SHA256,
        run_id=run_id,authorization=authorization,previous_failed_run=previous_run,image_id=image_id,
        maximum_calls=60,maximum_calls_per_case=2,
        cases=[],calls=0,unreviewed_executions=0,fixture_response_used=False,qualification='blocked',
        pace_seconds=pace_seconds,provider_failure_policy=PROVIDER_FAILURE_POLICY,
        maximum_deadline_cases=MAXIMUM_DEADLINE_CASES,provider_unavailable_cases=0,
        provider_unavailable_case_ids=[],deadline_cases=0)
    def save():
        unavailable=[c for c in evidence['cases'] if c.get('provider_unavailable')]
        evidence['provider_unavailable_cases']=len(unavailable)
        evidence['provider_unavailable_case_ids']=[c['case_id'] for c in unavailable]
        evidence['deadline_cases']=sum(c.get('error_classification')=='preparation_deadline' for c in evidence['cases'])
        temporary=output/'live.json.tmp'
        temporary.write_text(json.dumps(evidence,indent=2)+'\n')
        temporary.replace(output/'live.json')
    if not provider.available:
        evidence['blocker']='No ChatGPT sign-in given; no live calls made'; save(); print(json.dumps(evidence)); return 2
    evidence['settings']=provider.settings().model_dump(mode='json')
    evidence['provider']=evidence['settings']['provider']
    identity=dict(run_id=run_id,authorization=authorization,previous_failed_run=previous_run,
        tested_implementation_sha=sha,image_id=image_id,corpus_sha256=CORPUS_SHA256,
        settings=evidence['settings'],python=platform.python_version(),
        packages={name:version(name) for name in ('httpx','cadquery','cadquery-ocp','numpy','pydantic')},
        prompt_version=PROMPT_VERSION,schema_version=SCHEMA_VERSION,
        capability=CAPABILITY.id,capability_version=CAPABILITY.version,
        numerical_policy_version=CAPABILITY.numerical.version,resource_policy_version=CAPABILITY.resources.version,
        maximum_calls=60,maximum_calls_per_case=2,call_seconds=45,
        provider_failure_policy=PROVIDER_FAILURE_POLICY,maximum_deadline_cases=MAXIMUM_DEADLINE_CASES,
        provider_failure_policy_sha256=policy_digest(),
        prompt_characters=8000,response_bytes=16384)
    evidence['candidate']=identity
    store=SQLiteStore(state_root)
    original_native=None
    native_calls=[]
    prior_native=0
    def spent():
        with store.transaction() as db:
            rows=db.execute('SELECT a.record FROM audits a JOIN v15_cases v ON a.draft=v.draft').fetchall()
        return sum(json.loads(row[0])['calls'] for row in rows)
    identity_checked=False
    try:
        with store.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS v15_cases(id TEXT PRIMARY KEY,draft TEXT NOT NULL,result TEXT)')
            prior_identity=db.execute("SELECT value FROM metadata WHERE key='v15_identity'").fetchone()
            encoded=json.dumps(identity,sort_keys=True)
            if prior_identity:
                if prior_identity[0]!=encoded: raise ValueError('Evaluation identity changed; preserve the original run')
            elif db.execute('SELECT 1 FROM v15_cases LIMIT 1').fetchone():
                raise ValueError('Historical evaluation has no fresh authorization identity; preserve it unchanged')
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('v15_identity',?)",(encoded,))
            prior=db.execute("SELECT value FROM metadata WHERE key='v15_corpus_sha256'").fetchone()
            if prior: assert prior[0]==CORPUS_SHA256,'Cannot change a started benchmark'
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('v15_corpus_sha256',?)",(CORPUS_SHA256,))
        identity_checked=True
        store.recover()
        service=BriefService(SQLiteBriefRepository(store)); ledger=SQLiteProposalLedger(store)
        proposer=BriefProposer(service,ledger=ledger,provider=provider)
        from process_runner import ProcessRunner
        original_native=ProcessRunner.run
        async def forbidden_native(*args,**kwargs):
            native_calls.append(True)
            raise AssertionError('Live preparation cannot execute native work')
        ProcessRunner.run=forbidden_native
        paced=False
        deadline_cases=0
        for case in cases:
            with store.transaction() as db:
                row=db.execute('SELECT * FROM v15_cases WHERE id=?',(case['id'],)).fetchone()
            if row and row['result']:
                recorded=json.loads(row['result'])
                evidence['cases'].append(recorded)
                prior_native+=recorded.get('native_execution_attempts',0)
                deadline_cases+=recorded.get('error_classification')=='preparation_deadline'
                if recorded.get('stop_reason'):
                    evidence['blocker']=recorded['stop_reason']; break
                continue
            if spent()>=60:
                evidence['blocker']='Durable evaluation call budget exhausted'; break
            if row:
                # Never repeat a claimed revision after interruption.
                try: audit=ledger.read(row['draft'],1)
                except KeyError: audit=None
                if audit:
                    evidence['blocker']='Interrupted claimed case '+case['id']+'; automatic repeat prohibited'; break
                draft_id=row['draft']
            else:
                draft_id=service.create({}).draft.draft_id
                with store.transaction() as db:
                    db.execute('INSERT INTO v15_cases VALUES (?,?,NULL)',(case['id'],draft_id))
            failure_start=len(provider.failures)
            started=time.monotonic()
            if paced and pace_seconds:
                await asyncio.sleep(pace_seconds)  # respect the plan's rate limit; never a retry
            paced=True
            result=await proposer.propose(draft_id,expected_revision=1,prompt=case['prompt'])
            audit=ledger.read(draft_id,1)
            assert audit.calls<=2
            assert not service.is_finalized(draft_id,result.prepared.draft.revision)
            failures=list(provider.failures[failure_start:])
            classification=('preparation_deadline' if result.state=='unavailable' and any('timed out' in r for r in result.reasons)
                else failures[-1]['exception'] if failures else None)
            transient=[f for f in failures if f['exception']!='RuntimeError']
            unavailable_reason=None; stop_reason=None
            if native_calls:
                stop_reason='Native execution attempted during preparation'
            elif any(f.get(flag) for f in failures for flag in STOP_FLAGS):
                stop_reason='Configured provider access/runtime failed: '+str(classification)
            elif classification=='preparation_deadline':
                deadline_cases+=1
                if deadline_cases>MAXIMUM_DEADLINE_CASES:
                    stop_reason='Configured provider access/runtime failed: '+str(classification)
                else: unavailable_reason='preparation_deadline'
            elif transient and all((f['exception'],f.get('code')) in TRANSIENT_PROVIDER_FAILURES for f in transient):
                unavailable_reason='http_'+str(transient[-1]['code'])
            elif transient:
                stop_reason='Configured provider access/runtime failed: '+str(classification)
            measured=dict(score(case,result),audit=safe_audit(audit),provider_failures=failures,
                elapsed_seconds=round(time.monotonic()-started,6),error_classification=classification,
                native_execution_attempts=len(native_calls),
                provider_unavailable=unavailable_reason is not None,unavailable_reason=unavailable_reason)
            if stop_reason: measured['stop_reason']=stop_reason
            evidence['cases'].append(measured)
            with store.transaction() as db:
                db.execute('UPDATE v15_cases SET result=? WHERE id=?',(json.dumps(measured),case['id']))
            evidence['calls']=spent()
            evidence['unreviewed_executions']=prior_native+len(native_calls)
            assert evidence['calls']<=60
            save()
            print(json.dumps(dict(case_id=case['id'],state=result.state,calls=audit.calls,accurate=measured['accurate_reviewable_draft'])),flush=True)
            if measured.get('stop_reason'):
                evidence['blocker']=measured['stop_reason']; break
        evidence['calls']=spent()
        evidence['unreviewed_executions']=prior_native+len(native_calls)
        evidence['complete_accurate']=sum(c['accurate_reviewable_draft'] for c in evidence['cases'])
        evidence['silent_requirement_drops']=sum(c['silent_requirement_drop'] for c in evidence['cases'])
        evidence['qualification']='passed' if ('blocker' not in evidence and len(evidence['cases'])==30 and evidence['complete_accurate']>=8
            and evidence['silent_requirement_drops']==0 and evidence['unreviewed_executions']==0) else 'blocked'
        if evidence['qualification']=='blocked' and 'blocker' not in evidence:
            evidence['blocker']='Fixed corpus accuracy/silent-drop gate failed; benchmark unchanged'
        save(); print(json.dumps({k:evidence[k] for k in ('qualification','calls','complete_accurate','silent_requirement_drops')}))
        return 0 if evidence['qualification']=='passed' else 2
    finally:
        if original_native is not None:
            ProcessRunner.run=original_native
        try:
            if identity_checked:
                evidence['calls']=spent()
                evidence['unreviewed_executions']=prior_native+len(native_calls)
                save()
        finally:
            store.close()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('output','state_root','sha'): parser.add_argument(name)
    for name in ('run-id','authorization','previous-run','image-id'): parser.add_argument('--'+name,required=True)
    parser.add_argument('--pace-seconds',type=float,default=0)
    sys.exit(asyncio.run(main(**vars(parser.parse_args()))))
