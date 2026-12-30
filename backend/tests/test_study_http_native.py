"""Two real native STEP downloads at the HTTP ledger boundary; no LLM involved."""
import asyncio
import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient
from cad_evaluations import study_binding as b
from cad_evaluations.cases import case_by_id
from cad_evaluations.service import fixture_bytes
import pytest
from generation_provider import ChatGPTSelection
from backend.tests.test_chatgpt_generation import freeform, provider  # noqa: F401  (offline fixtures)

SESSION_HEADER = 'X-Mirum-ChatGPT-Session'
FABRICATED = 'S' * 43


@pytest.fixture
def signed_in(provider):
    """A live session on the offline connection service (real private_api, mocked upstream)."""
    _fixture, connect = provider
    return connect()


def _frozen(tmp_path, monkeypatch, model):
    root=tmp_path/'study'; pin=b.freeze(root,model,'1'*40,'sha256:'+'2'*64,300)
    monkeypatch.setenv('MIRUM_STUDY_ROOT',str(root)); monkeypatch.setenv('MIRUM_STUDY_PIN',pin)
    return root


def test_session_header_matches_the_connection_and_backend_contract():
    import main
    from chatgpt_connection import server
    assert b.SESSION_HEADER == server.SESSION_HEADER == main.SESSION_HEADER == SESSION_HEADER


def test_resolver_uses_live_status_and_models(signed_in, provider, monkeypatch):
    _fixture, connect = provider
    assert b.resolve_selection(signed_in.session, signed_in.model) == signed_in
    with pytest.raises(ValueError): b.resolve_selection(FABRICATED, signed_in.model)
    with pytest.raises(ValueError): b.resolve_selection(signed_in.session, 'fixture-other')
    # Signed in but plan usage not granted: /status is not 'connected'.
    restricted = connect('identity-only', load_models=False)
    with pytest.raises(ValueError): b.resolve_selection(restricted.session, restricted.model)
    # No connection service configured or a wrong access token fails closed.
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'wrong')
    with pytest.raises(ValueError): b.resolve_selection(signed_in.session, signed_in.model)
    monkeypatch.delenv('MIRUM_CHATGPT_URL')
    with pytest.raises(ValueError): b.resolve_selection(signed_in.session, signed_in.model)


def test_two_downloads_http_with_native_grade(tmp_path, monkeypatch, signed_in):
    FIXTURE = signed_in; SIGNED_IN = {SESSION_HEADER: signed_in.session}
    root=_frozen(tmp_path, monkeypatch, FIXTURE.model)
    app=FastAPI(); b.attach(app); client=TestClient(app)
    data=asyncio.run(fixture_bytes(case_by_id('plate-01-design'),'reference')); digest=hashlib.sha256(data).hexdigest()
    for n in (1,2):
        slot=f'plate-01-design-r{n}'; run=str(n)*32
        claim=client.post('/study/claim',json={'slot':slot,'provider':'chatgpt','model':FIXTURE.model},headers=SIGNED_IN).json(); a=claim['attempt']
        b.dispatch(a,FIXTURE,claim['prompt'],f'plan-{n}', require_preview=False)
        from cad_evaluations.study_stream import bind_stream
        import json
        async def pipeline():
            yield 'data: '+json.dumps(dict(step='complete',status='done',run_id=run,downloads={'step':True},geometry_certificate={'passed':True,'artifacts':{'step_sha256':digest}}))+'\n\n'
        async def read(): return [frame async for frame in bind_stream(pipeline(),a,b)]
        assert json.loads(asyncio.run(read())[0][6:])['run_id']==run
        assert client.post(f'/study/finish/{a}/{"9"*32}',content=data,headers=SIGNED_IN).status_code==409
        assert client.post(f'/study/finish/{a}/{run}',content=data+b'x',headers=SIGNED_IN).status_code==409
        # The attempt token alone is not enough: another or no session cannot finish the slot.
        for other in ({}, {SESSION_HEADER: FABRICATED}):
            assert client.post(f'/study/finish/{a}/{run}',content=data,headers=other).status_code==409
        grade=client.post(f'/study/finish/{a}/{run}',content=data,headers=SIGNED_IN); assert grade.json()=={'status':'scored','passed':True}
        print('FIXTURE',slot,run,digest,grade.json())
    result=b.snapshot();assert (result['planned'],result['submitted'],result['scored'],result['passed'])==(6,2,2,2)
    assert result['pass_rate_planned'] == 2/6 and result['pass_rate_scored'] == 1
    assert result['slots'][1]['attempt'] == a
    assert result['families']['tray']['pass_rate_scored'] is None
    assert result['families']['plate']['passed'] == 2
    import sqlite3
    import pytest
    with sqlite3.connect(root/'ledger.db') as db:
        saved = db.execute('select grade from slots where attempt=?', (a,)).fetchone()[0]
        for changes in ({'passed': False}, {'score': .5}, {'checks': []}, {'case_sha256': '0'*64}):
            bad = dict(json.loads(saved), **changes)
            db.execute('update slots set grade=? where attempt=?', (b.encoded(bad),a))
            db.commit()
            with pytest.raises(ValueError, match='grade'):
                b.snapshot()
        db.execute('update slots set grade=?, run_id=NULL where attempt=?', (saved,a))
        db.commit()
        with pytest.raises(ValueError, match='binding'):
            b.snapshot()


def _deliver_fixture(client, selection, slot, run, data, plan):
    from cad_evaluations.study_stream import bind_stream
    import json
    digest = hashlib.sha256(data).hexdigest()
    signed = {SESSION_HEADER: selection.session}
    claim = client.post('/study/claim', json={'slot': slot, 'provider': 'chatgpt', 'model': selection.model},
                        headers=signed).json()
    a = claim['attempt']
    b.dispatch(a, selection, claim['prompt'], plan, require_preview=False)
    async def pipeline():
        yield 'data: '+json.dumps(dict(step='complete', status='done', run_id=run, downloads={'step': True},
                                        geometry_certificate={'passed': True, 'artifacts': {'step_sha256': digest}}))+'\n\n'
    async def read(): return [frame async for frame in bind_stream(pipeline(), a, b)]
    asyncio.run(read())
    return a, client.post(f'/study/finish/{a}/{run}', content=data, headers=signed)


def test_three_tray_repeats_grade_natively_over_http(tmp_path, monkeypatch, signed_in):
    _frozen(tmp_path, monkeypatch, signed_in.model)
    app=FastAPI(); b.attach(app); client=TestClient(app)
    case = case_by_id('tray-01-design')
    assert case.access is not None
    data=asyncio.run(fixture_bytes(case,'reference'))
    for n in (1,2,3):
        a, grade = _deliver_fixture(client, signed_in, f'tray-01-design-r{n}', str(n)*32, data, f'tray-plan-{n}')
        assert grade.status_code == 200, grade.text
        assert grade.json()=={'status':'scored','passed':True}
    result=b.snapshot()
    ids = [c['id'] for c in result['slots'][3]['grade']['checks']]
    assert ids[0] == 'envelope' and ids[-1] == 'access'
    tray=result['families']['tray']
    assert (tray['planned'],tray['submitted'],tray['scored'],tray['passed'])==(3,3,3,3)
    assert tray['pass_rate_planned']==1 and tray['pass_rate_scored']==1 and tray['pass_rate_graded']==1
    assert result['families']['plate']['pass_rate_scored'] is None
    assert result['pass_rate_planned']==3/6


def test_study_bodies_are_strict_and_failure_receipts_confirm_a_transition(tmp_path, monkeypatch, provider):
    _fixture, connect = provider
    selection = connect()
    SIGNED_IN = {SESSION_HEADER: selection.session}
    _frozen(tmp_path, monkeypatch, selection.model)
    app=FastAPI(); b.attach(app); client=TestClient(app, raise_server_exceptions=False)
    good={'slot':'plate-01-design-r1','provider':'chatgpt','model':selection.model}
    for bad in ([], 'x', 1, None, {**good,'extra':1}, {**good,'slot':1}, {'slot':'x'*65,'provider':'chatgpt','model':'m'}):
        assert client.post('/study/claim', json=bad).status_code == 422, bad
    assert client.post('/study/claim', content=b'{"slot":"'+b'x'*70000+b'"}',
                       headers={'content-type':'application/json'}).status_code in (413, 422)
    # A claim needs a live signed-in session: none, a malformed one, or a well-formed but
    # fabricated, still-pending or plan-less handle is refused without consuming the slot.
    import os
    import httpx
    restricted = connect('identity-only', load_models=False)
    with httpx.Client(base_url=os.environ['MIRUM_CHATGPT_URL'], trust_env=False) as private:
        started = private.post('/sign-in', headers={'X-Mirum-Access-Token': os.environ['MIRUM_ACCESS_TOKEN']})
    assert started.status_code == 200
    pending = started.json()['handle']
    for headers in ({}, {SESSION_HEADER: 'x'}, {SESSION_HEADER: 'S'*44}, {SESSION_HEADER: FABRICATED},
                    {SESSION_HEADER: restricted.session}, {SESSION_HEADER: pending}):
        assert client.post('/study/claim', json=good, headers=headers).status_code == 409, headers
    # The frozen model must be one the live session lists, and the provider must be ChatGPT.
    assert client.post('/study/claim', json={**good,'model':'fixture-other'}, headers=SIGNED_IN).status_code == 409
    assert client.post('/study/claim', json={**good,'provider':'gemini'}, headers=SIGNED_IN).status_code == 409
    assert b.snapshot()['slots'][0]['status'] == 'planned'
    with monkeypatch.context() as config:
        config.setenv('MIRUM_CHATGPT_URL', 'http://localhost:bad-port')
        refused = client.post('/study/claim', json=good, headers=SIGNED_IN)
    assert refused.status_code == 409
    assert refused.headers['cache-control'] == 'no-store'
    claimed = client.post('/study/claim', json=good, headers=SIGNED_IN)
    assert claimed.status_code == 200
    assert claimed.headers.get('cache-control') == 'no-store'
    a = claimed.json()['attempt']
    for bad in ([], {'reason':'interrupted','x':1}, {'reason':'other'}, {'reason':'generation_failed'},
                {'reason':'budget_limit'}):
        assert client.post(f'/study/fail/{a}', json=bad, headers=SIGNED_IN).status_code == 422, bad
    assert client.post(f'/study/fail/{"f"*32}', json={'reason':'interrupted'}, headers=SIGNED_IN).status_code == 409
    # The attempt token alone does not authorize a receipt.
    for other in ({}, {SESSION_HEADER: FABRICATED}):
        assert client.post(f'/study/fail/{a}', json={'reason':'preview_failed'}, headers=other).status_code == 409
    assert client.post(f'/study/fail/{a}', json={'reason':'preview_failed'}, headers=SIGNED_IN).json() == {'status':'preview_failed'}
    assert client.post(f'/study/fail/{a}', json={'reason':'interrupted'}, headers=SIGNED_IN).json() == {'status':'preview_failed'}
    assert client.post(f'/study/finish/{a}/{"1"*32}', content=b'x', headers=SIGNED_IN).status_code == 409
    # A dispatched slot belongs to its stream: the client cannot pre-empt its receipt.
    second_response = client.post('/study/claim', json={**good,'slot':'plate-01-design-r2'}, headers=SIGNED_IN)
    assert second_response.status_code == 200, second_response.status_code
    claim = second_response.json()
    b.dispatch(claim['attempt'], selection, claim['prompt'], 'plan-2', require_preview=False)
    rejected = client.post(f'/study/fail/{claim["attempt"]}', json={'reason':'interrupted'}, headers=SIGNED_IN)
    assert rejected.status_code == 409 and rejected.headers['cache-control'] == 'no-store'
    assert b.snapshot()['slots'][1]['status'] == 'dispatched'


def test_failed_record_after_delivery_is_409_and_operator_regradable(tmp_path, monkeypatch, signed_in):
    _frozen(tmp_path, monkeypatch, signed_in.model)
    app=FastAPI(); b.attach(app); client=TestClient(app, raise_server_exceptions=False)
    from cad_evaluations import service
    real = service.score_bytes
    async def broken(case, data):
        return dict(await real(case, data), passed='tampered')
    monkeypatch.setattr(service, 'score_bytes', broken)
    data=asyncio.run(fixture_bytes(case_by_id('plate-01-design'),'reference'))
    a, response = _deliver_fixture(client, signed_in, 'plate-01-design-r1', '1'*32, data, 'p1')
    assert response.status_code == 409
    row = b.snapshot()['slots'][0]
    assert row['status'] == 'delivered' and row['grade'] is None and row['reason'] == 'grade not recorded'
    assert asyncio.run(b.regrade(a, real)) == {'status':'scored','passed':True}
    assert b.snapshot()['scored'] == 1


def test_study_generate_download_and_finish_through_main(tmp_path, monkeypatch, provider):
    """Offline end to end: fixture ChatGPT provider, real /plan, /generate, /download and grader."""
    import json
    import main
    from backend.tests.test_chatgpt_generation import GATE
    from chatgpt_connection.server import SESSION_HEADER
    fixture, connect = provider
    selection = connect()
    root=tmp_path/'study'; pin=b.freeze(root,selection.model,'1'*40,'sha256:'+'2'*64,300)
    monkeypatch.setenv('MIRUM_STUDY_ROOT',str(root)); monkeypatch.setenv('MIRUM_STUDY_PIN',pin)
    monkeypatch.setattr(main.limiter, 'enabled', False)
    routes = list(main.app.router.routes)
    b.attach(main.app, main.limiter)
    try:
        with TestClient(main.app, headers=GATE) as client:
            headers = {SESSION_HEADER: selection.session}
            fabricated = client.post('/study/claim', json={'slot':'plate-01-design-r1','provider':'chatgpt',
                                                           'model':selection.model}, headers={SESSION_HEADER: FABRICATED})
            assert fabricated.status_code == 409 and fabricated.headers['cache-control'] == 'no-store'
            claim = client.post('/study/claim', json={'slot':'plate-01-design-r1','provider':'chatgpt','model':selection.model},
                                headers=headers)
            assert claim.status_code == 200, claim.text
            a, prompt = claim.json()['attempt'], claim.json()['prompt']
            body = {'prompt': prompt, 'provider': 'chatgpt', 'model': selection.model}
            study_headers = {**headers, 'X-Mirum-Study-Attempt': a}
            for invalid_body, invalid_headers in (
                (body, {**headers, 'X-Mirum-Study-Attempt': 'bad'}),
                ({**body, 'provider':'gemini', 'model':None}, study_headers),
                (body, {'X-Mirum-Study-Attempt':a}),
            ):
                refused = client.post('/plan', json=invalid_body, headers=invalid_headers)
                assert refused.status_code == 400 and refused.headers['cache-control'] == 'no-store'
            ordinary = client.post('/plan', json=body, headers=headers).json()
            assert ordinary['status'] == 'ok'
            refused = client.post('/generate', json={**body, 'plan_id':ordinary['plan_id']}, headers=study_headers)
            assert refused.status_code == 409 and refused.headers['cache-control'] == 'no-store'
            plan = client.post('/plan', json=body, headers=study_headers).json()
            duplicate = client.post('/plan', json=body, headers=study_headers)
            assert duplicate.status_code == 409 and duplicate.headers['cache-control'] == 'no-store'
            assert plan.get('status') == 'ok' and plan['plan_id'], plan
            sibling = client.post('/study/claim', json={'slot':'plate-01-design-r2', 'provider':'chatgpt',
                                                        'model':selection.model}, headers=headers)
            assert sibling.status_code == 200 and sibling.json()['prompt'] == prompt
            sibling_attempt = sibling.json()['attempt']
            for wrong in (headers, {**headers, 'X-Mirum-Study-Attempt': 'bad'},
                          {**headers, 'X-Mirum-Study-Attempt': sibling_attempt}):
                rejected = client.post('/generate', json={**body, 'plan_id':plan['plan_id']}, headers=wrong)
                assert rejected.status_code == 409 and rejected.json()['detail'].startswith('Plan is invalid')
                assert rejected.headers['cache-control'] == 'no-store'
            assert [s['status'] for s in b.snapshot()['slots'][:2]] == ['claimed', 'claimed']
            # Operator toggles cannot vary a frozen slot or consume its single dispatch.
            for flag in ('run_aero', 'run_struct'):
                rejected = client.post('/generate', json={**body, 'plan_id': plan['plan_id'], flag: True},
                                       headers={**headers, 'X-Mirum-Study-Attempt': a})
                assert rejected.status_code == 409, flag
                assert rejected.json()['detail'] == 'Study analysis flags must be disabled.'
            # A different prompt or a missing plan never dispatches the slot.
            assert client.post('/generate', json={**body, 'prompt': prompt+' Round the corners.', 'plan_id': plan['plan_id']},
                               headers={**headers, 'X-Mirum-Study-Attempt': a}).status_code == 409
            # Another signed-in session for the same model, with its own valid plan, cannot run this slot.
            other = connect()
            assert other.model == selection.model and other.session != selection.session
            other_headers = {SESSION_HEADER: other.session}
            wrong_preview = client.post('/plan', json=body, headers={**other_headers, 'X-Mirum-Study-Attempt': a})
            assert wrong_preview.status_code == 409 and wrong_preview.headers['cache-control'] == 'no-store'
            other_plan = client.post('/plan', json=body, headers=other_headers).json()
            assert other_plan.get('status') == 'ok', other_plan
            rejected = client.post('/generate', json={**body, 'plan_id': other_plan['plan_id']},
                                   headers={**other_headers, 'X-Mirum-Study-Attempt': a})
            assert rejected.status_code == 409 and rejected.json()['detail'].startswith('Plan is invalid')
            assert rejected.headers['cache-control'] == 'no-store'
            # The selection handed to the pipeline is what is bound, not the request's model field.
            real_selection = main._generation_selection
            main._generation_selection = lambda body, request: ChatGPTSelection(model='fixture-other',
                                                                                session=selection.session)
            try:
                rejected = client.post('/generate', json={**body, 'plan_id': plan['plan_id']},
                                       headers={**headers, 'X-Mirum-Study-Attempt': a})
            finally:
                main._generation_selection = real_selection
            assert rejected.status_code == 409 and rejected.json()['detail'] == 'Study dispatch rejected.'
            missing = client.post('/generate', json={**body, 'provider': 'gemini', 'model': None, 'plan_id': plan['plan_id']},
                                  headers={**headers, 'X-Mirum-Study-Attempt': a})
            assert missing.status_code == 409 and missing.headers['cache-control'] == 'no-store'
            assert b.snapshot()['slots'][0]['status'] == 'claimed'
            response = client.post('/generate', json={**body, 'plan_id': plan['plan_id']},
                                   headers={**headers, 'X-Mirum-Study-Attempt': a})
            assert response.status_code == 200, response.text
            frames = [json.loads(l[6:]) for l in response.text.splitlines() if l.startswith('data: ')]
            done = frames[-1]
            assert done['step'] == 'complete' and done['status'] == 'done', done
            run = done['run_id']
            assert b.snapshot()['slots'][0]['status'] == 'awaiting_download'
            # A replay of the same dispatch is refused.
            assert client.post('/generate', json={**body, 'plan_id': plan['plan_id']},
                               headers={**headers, 'X-Mirum-Study-Attempt': a}).status_code == 409
            data = client.get(f'/download/{run}/step').content
            assert hashlib.sha256(data).hexdigest() == done['geometry_certificate']['artifacts']['step_sha256']
            assert client.post(f'/study/finish/{a}/{run}', content=data,
                               headers={SESSION_HEADER: other.session}).status_code == 409
            grade = client.post(f'/study/finish/{a}/{run}', content=data, headers=headers)
            assert grade.status_code == 200, grade.text
            assert grade.json()['status'] in ('scored', 'invalid')
            row = b.snapshot()['slots'][0]
            assert (row['status'], row['run_id']) == ('delivered', run) and row['grade'] is not None
    finally:
        main.app.router.routes[:] = routes


def test_windowed_routes_refuse_clock_and_late_actions(tmp_path, monkeypatch, provider):
    from types import SimpleNamespace
    import main
    from backend.tests.test_chatgpt_generation import GATE
    assert b.MAX_CLAIM_WINDOW_S <= main.PLAN_TTL_SECONDS
    _, connect = provider
    selection = connect()
    headers = {SESSION_HEADER: selection.session}
    clock = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: clock[0]))
    root = tmp_path/'windowed'
    pin = b.freeze(root, selection.model, '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    monkeypatch.setattr(main.limiter, 'enabled', False)
    routes = list(main.app.router.routes)
    b.attach(main.app, main.limiter)
    try:
        with TestClient(main.app, headers=GATE) as client:
            def claim(index):
                res = client.post('/study/claim', headers=headers, json={
                    'slot':f'plate-01-design-r{index}', 'provider':'chatgpt','model':selection.model})
                assert res.status_code == 200, res.text
                return res.json()
            first, second = claim(1), claim(2)
            a = first['attempt']
            h = {**headers, 'X-Mirum-Study-Attempt': a}
            body = {'prompt':first['prompt'], 'model':selection.model, 'provider':'chatgpt'}
            plan = client.post('/plan', headers=h, json=body)
            assert plan.status_code == 200, plan.text
            body['plan_id'] = plan.json()['plan_id']
            before = b.snapshot()
            wrong_attempt = {**headers, 'X-Mirum-Study-Attempt': second['attempt']}
            crossed = client.post('/generate', headers=wrong_attempt, json=body)
            assert crossed.status_code == 409 and b.snapshot() == before
            clock[0] = 999
            rejected = client.post('/generate', headers=h, json=body)
            assert rejected.status_code == 409 and rejected.headers['cache-control'] == 'no-store'
            assert rejected.json()['detail'] == 'Study dispatch rejected.' and b.snapshot() == before
            clock[0] = 1001
            other = second['attempt']
            b.dispatch(other, ChatGPTSelection(model=selection.model, session=selection.session),
                       second['prompt'], 'offline-plan', require_preview=False)
            data = b'not for grading'
            run = '8'*32
            b.observe(other, run, hashlib.sha256(data).hexdigest())
            clock[0] = 1601
            refused = client.post('/generate', headers=h, json=body)
            assert refused.status_code == 409 and refused.headers['cache-control'] == 'no-store'
            assert refused.json()['detail'] == 'Study dispatch rejected.'
            refused = client.post(f'/study/finish/{other}/{run}', headers=headers, content=data)
            assert refused.status_code == 409 and refused.headers['cache-control'] == 'no-store'
            rows = b.snapshot()['slots'][:2]
            assert [r['status'] for r in rows] == ['interrupted','download_failed']
            assert all(r['timeline']['closed'] == 1601 and r['grade'] is None for r in rows)
    finally:
        main.app.router.routes[:] = routes


@pytest.mark.parametrize('phase', ['rea', 'store', 'equality'])
def test_planning_overrun_never_returns_a_preview(tmp_path, monkeypatch, provider, phase):
    from types import SimpleNamespace
    import main
    from backend.tests.test_chatgpt_generation import GATE
    assert b.MAX_CLAIM_WINDOW_S <= main.PLAN_TTL_SECONDS
    _, connect = provider
    selection = connect()
    headers = {SESSION_HEADER: selection.session}
    clock = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: clock[0]))
    root = tmp_path/'windowed'
    pin = b.freeze(root, selection.model, '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    monkeypatch.setattr(main.limiter, 'enabled', False)
    routes = list(main.app.router.routes)
    b.attach(main.app, main.limiter)
    try:
        with TestClient(main.app, headers=GATE) as client:
            def claim(index):
                res = client.post('/study/claim', headers=headers, json={
                    'slot':f'plate-01-design-r{index}', 'provider':'chatgpt','model':selection.model})
                assert res.status_code == 200, res.text
                return res.json()
            claimed = claim(1)
            headers = {**headers, 'X-Mirum-Study-Attempt': claimed['attempt']}
            clock[0] = {'rea': 1599, 'store': 1001, 'equality': 1600}[phase]
            calls = []
            async def slow_rea(*args, **kwargs):
                calls.append('rea')
                clock[0] = 1600.01
            async def forbidden(*args, **kwargs):
                calls.append('planner')
                raise AssertionError('late planner call')
            # Measure the requested timeout, not how quickly this CI host schedules tasks.
            budgets = []
            async def untimed(coro, *, timeout):
                budgets.append(timeout)
                return await coro
            monkeypatch.setattr(main, 'asyncio', SimpleNamespace(wait_for=untimed))
            stored = []
            if phase != 'store':
                monkeypatch.setattr(main, 'run_rea', slow_rea)
                monkeypatch.setattr(main, 'run_planner', forbidden)
            else:
                from schemas import AssemblyManifest
                from backend.tests.test_chatgpt_generation import manifest
                async def requirements(*args, **kwargs):
                    return None
                async def planned(*args, **kwargs):
                    return AssemblyManifest.model_validate(manifest(False))
                monkeypatch.setattr(main, 'run_rea', requirements)
                monkeypatch.setattr(main, 'run_planner', planned)
                store = main._generation_plans.store
                def late_store(binding, plan, *, ttl):
                    key = store(binding, plan, ttl=ttl)
                    stored.append((key, binding))
                    clock[0] = 1600.01
                    return key
                monkeypatch.setattr(main._generation_plans, 'store', late_store)
            body = {'prompt':claimed['prompt'], 'model':selection.model, 'provider':'chatgpt'}
            res = client.post('/plan', headers=headers, json=body)
            assert res.status_code == 409 and res.headers['cache-control'] == 'no-store'
            assert 'plan_id' not in res.json()
            assert budgets == {'rea': [1.0], 'store': [45, 150], 'equality': []}[phase]
            if phase == 'equality':
                assert calls == []
                assert client.post('/plan', headers=headers, json=body).status_code == 409
                assert client.post('/generate', headers=headers, json={**body, 'plan_id':'unissued'}).status_code == 409
                assert calls == [] and b.snapshot()['slots'][0]['timeline']['started'] is None
                return
            if phase == 'store':
                assert len(stored) == 1 and main._generation_plans.lookup(*stored[0]) is None
            else:
                assert calls == ['rea']
            row = b.snapshot()['slots'][0]
            assert row['timeline']['closed'] == 1600.01 and row['status'] == 'interrupted'
            assert client.post('/plan', headers=headers, json=body).status_code == 409
            assert calls == (['rea'] if phase == 'rea' else []) and b.snapshot()['slots'][0] == row
    finally:
        main.app.router.routes[:] = routes