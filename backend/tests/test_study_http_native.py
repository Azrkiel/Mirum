"""Two real native STEP downloads at the HTTP ledger boundary; no LLM involved."""
import asyncio
import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient
from cad_evaluations import study_binding as b
from cad_evaluations.cases import case_by_id
from cad_evaluations.service import fixture_bytes


def test_two_downloads_http_with_native_grade(tmp_path, monkeypatch):
    root=tmp_path/'study'; pin=b.freeze(root,'fixture-model','1'*40,'sha256:'+'2'*64,300)
    monkeypatch.setenv('MIRUM_STUDY_ROOT',str(root)); monkeypatch.setenv('MIRUM_STUDY_PIN',pin)
    app=FastAPI(); b.attach(app); client=TestClient(app)
    data=asyncio.run(fixture_bytes(case_by_id('plate-01-design'),'reference')); digest=hashlib.sha256(data).hexdigest()
    for n in (1,2):
        slot=f'plate-01-design-r{n}'; run=str(n)*32
        claim=client.post('/study/claim',json={'slot':slot,'provider':'chatgpt','model':'fixture-model'}).json(); a=claim['attempt']
        b.dispatch(a,'chatgpt','fixture-model',claim['prompt'],f'plan-{n}')
        from cad_evaluations.study_stream import bind_stream
        import json
        async def pipeline():
            yield 'data: '+json.dumps(dict(step='complete',status='done',run_id=run,downloads={'step':True},geometry_certificate={'passed':True,'artifacts':{'step_sha256':digest}}))+'\n\n'
        async def read(): return [frame async for frame in bind_stream(pipeline(),a,b)]
        assert json.loads(asyncio.run(read())[0][6:])['run_id']==run
        assert client.post(f'/study/finish/{a}/{"9"*32}',content=data).status_code==409
        assert client.post(f'/study/finish/{a}/{run}',content=data+b'x').status_code==409
        grade=client.post(f'/study/finish/{a}/{run}',content=data); assert grade.json()=={'status':'scored','passed':True}
        print('FIXTURE',slot,run,digest,grade.json())
    result=b.snapshot();assert (result['planned'],result['submitted'],result['scored'],result['passed'])==(6,2,2,2)
