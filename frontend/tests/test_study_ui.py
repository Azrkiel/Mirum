from types import SimpleNamespace

import pytest
from study_ui import consume


def test_approval_consumed_before_io_and_expiry_never_switches_provider():
    account = SimpleNamespace(binding='binding', model='model')
    def claimed(): return {'study_review':{'binding':'binding','model':'model','attempt':'id'}}
    state = claimed()
    assert consume(state,'chatgpt',account)[1] == 'ok'
    assert consume(state,'chatgpt',account) == (None,'absent')
    for provider, current in [('gemini',account),('chatgpt',None),('chatgpt',SimpleNamespace(binding='new',model='model')),('chatgpt',SimpleNamespace(binding='binding', model='other'))]:
        state = claimed()
        assert consume(state,provider,current)[1] == 'session_changed'
        assert not state


class Rerun(Exception):
    pass


class FakeSt:
    def __init__(self, state=None):
        self.session_state = state if state is not None else {}
        self.warnings = []
    def warning(self, m): self.warnings.append(m)
    def caption(self, m): pass
    def write(self, m): pass
    def empty(self): return None
    def selectbox(self, label, options): return options[0]
    def button(self, *a, **k): return True
    def rerun(self): raise Rerun()


class FakeServer:
    def __init__(self, slot_status='planned', reject=(), fail_status=None):
        self.calls, self.headers = [], []
        self.slot_status, self.reject, self.fail_status = slot_status, set(reject), fail_status
    def __call__(self): return self
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def request(self, method, url, **kwargs):
        path = url.removeprefix('http://b')
        self.calls.append((method, path, kwargs.get('json')))
        self.headers.append((path, kwargs.get('headers')))
        body = {'/study/slots': {'model': 'model', 'slots': [{'id': 'plate-01-design-r1', 'status': self.slot_status}]},
                '/study/claim': {'attempt': 'a'*32, 'prompt': 'brief'}}.get(path, {'status': 'x'})
        if path.startswith('/study/fail/'):
            body = {'status': self.fail_status or kwargs['json']['reason']}
        code = 409 if any(path.startswith(p) for p in self.reject) else 200
        return SimpleNamespace(status_code=code, json=lambda: body, content=b'')


class Selection:
    def __init__(self, provider, account): self.account = account
    def headers(self): return {'gate': 'g', 'X-Mirum-ChatGPT-Session': 'handle'}


def run(st, fetch_plan, account=None, review_plan=lambda plan, study: True, generate=None, server=None):
    from study_ui import render
    server = server or FakeServer()
    account = account or SimpleNamespace(binding='binding', model='model')
    render(st, 'http://b', server, dict, 'chatgpt', account, Selection,
           fetch_plan, review_plan, generate or (lambda *a, **k: None))
    return server


def test_study_preview_never_routes_and_records_preview_failure():
    seen = []
    def fetch_plan(prompt, selection, **kwargs):
        seen.append(kwargs)
        return None
    server = run(FakeSt(), fetch_plan)
    assert seen == [{'study': True, 'study_attempt': 'a'*32}]
    assert server.calls[-1] == ('POST', '/study/fail/' + 'a'*32, {'reason': 'preview_failed'})


def test_unexpected_preview_exit_still_records_preview_failure():
    def fetch_plan(prompt, selection, **kwargs):
        raise Rerun()  # e.g. a route that tried to switch workflow
    server = None
    import pytest
    st = FakeSt()
    from study_ui import render
    server = FakeServer()
    with pytest.raises(Rerun):
        render(st, 'http://b', server, dict, 'chatgpt', SimpleNamespace(binding='binding', model='model'),
               Selection, fetch_plan, lambda plan, study: True, lambda *a, **k: None)
    assert server.calls[-1] == ('POST', '/study/fail/' + 'a'*32, {'reason': 'preview_failed'})
    assert 'study_review' not in st.session_state


SIGNED = {'X-Mirum-ChatGPT-Session': 'handle'}


def _receipts(server):
    """Every study receipt and finish must carry the gate and the claiming session."""
    return [h for path, h in server.headers if path.startswith(('/study/fail/', '/study/finish/'))]


def test_session_change_after_review_still_records_failure(monkeypatch):
    import study_ui
    review = {'attempt': 'b'*32, 'binding': 'binding', 'model': 'model', 'slot': 's', 'prompt': 'p',
              'plan': {'plan_id': 'x'}, 'session': 'handle'}
    st = FakeSt({'study_review': review})
    monkeypatch.setattr(study_ui, 'consume', lambda state, p, a: (state.pop('study_review'), 'session_changed'))
    server = run(st, None)
    assert server.calls == [('POST', '/study/fail/' + 'b'*32, {'reason': 'session_changed'})]
    assert _receipts(server) == [SIGNED]


def test_changed_selection_before_approval_records_failure_with_the_claiming_session():
    st = _reviewed()
    server = run(st, None, account=SimpleNamespace(binding='new', model='model'))
    assert server.calls == [('POST', '/study/fail/' + 'c'*32, {'reason': 'session_changed'})]
    assert _receipts(server) == [SIGNED]


def _reviewed(**changes):
    review = {'attempt': 'c'*32, 'binding': 'binding', 'model': 'model', 'slot': 'plate-01-design-r1',
              'prompt': 'p', 'plan': {'plan_id': 'x'}, 'session': 'handle'}
    return FakeSt({'study_review': dict(review, **changes)})


def test_claim_is_sent_with_the_gate_and_the_signed_in_session():
    st = FakeSt()
    server = run(st, lambda prompt, selection, **k: None,
                 server=FakeServer())
    claim = [h for path, h in server.headers if path == '/study/claim']
    assert claim == [{'gate': 'g', 'X-Mirum-ChatGPT-Session': 'handle'}]
    # The preview failure receipt is bound to the same session.
    assert _receipts(server) == [SIGNED]


def test_claim_keeps_default_gate_headers_when_the_selection_omits_them():
    from study_ui import render

    class Bare(Selection):
        def headers(self): return dict(SIGNED)
    server = FakeServer()
    render(FakeSt(), 'http://b', server, lambda: {'X-Mirum-Access-Token': 't'}, 'chatgpt',
           SimpleNamespace(binding='binding', model='model'), Bare, lambda *a, **k: None,
           lambda plan, study: True, lambda *a, **k: None)
    claim = [h for path, h in server.headers if path == '/study/claim']
    assert claim == [{'X-Mirum-Access-Token': 't', **SIGNED}]
    assert [h for path, h in server.headers if path.startswith('/study/fail/')] == [{'X-Mirum-Access-Token': 't', **SIGNED}]


@pytest.mark.parametrize('status, receipt, shown', [
    ('claimed', 'interrupted', 'interrupted'),            # never dispatched: the client may say so
    ('awaiting_download', 'download_failed', 'download_failed'),  # bound but not retrieved
    ('dispatched', None, 'stream'),                       # the stream owns the receipt
    ('generation_failed', None, 'generation_failed'),     # already recorded by the stream
    ('budget_limit', None, 'budget_limit'),
])
def test_generation_without_a_run_never_relabels_the_server_outcome(status, receipt, shown):
    st = _reviewed()
    server = run(st, None, generate=lambda *a, **k: None, server=FakeServer(slot_status=status))
    assert server.calls[0][:2] == ('GET', '/study/slots')
    posted = [c for c in server.calls if c[1].startswith('/study/fail/')]
    assert posted == ([('POST', '/study/fail/' + 'c'*32, {'reason': receipt})] if receipt else [])
    assert _receipts(server) == ([SIGNED] if receipt else [])
    assert any(shown in w for w in st.warnings)


def test_generation_without_a_run_and_no_slot_status_posts_nothing():
    st = _reviewed()
    server = run(st, None, generate=lambda *a, **k: None, server=FakeServer(reject=('/study/slots',)))
    assert not [c for c in server.calls if c[1].startswith('/study/fail/')]
    assert st.warnings


def test_finish_rejected_after_delivery_is_not_reported_as_a_download_failure():
    st = _reviewed()
    server = run(st, None, generate=lambda *a, **k: '1'*32,
                 server=FakeServer(slot_status='delivered', reject=('/study/finish/',)))
    assert not [c for c in server.calls if c[1].startswith('/study/fail/')]
    assert any('regrade' in w for w in st.warnings)
    assert not any('failure receipt' in w for w in st.warnings)
    assert _receipts(server) == [SIGNED]


def test_download_failure_before_delivery_is_recorded():
    st = _reviewed()
    server = run(st, None, generate=lambda *a, **k: '1'*32,
                 server=FakeServer(slot_status='awaiting_download', reject=('/download/',)))
    assert server.calls[-1] == ('POST', '/study/fail/' + 'c'*32, {'reason': 'download_failed'})
    assert _receipts(server) == [SIGNED]


def test_successful_finish_is_sent_with_the_claiming_session():
    st = _reviewed()
    server = run(st, None, generate=lambda *a, **k: '1'*32, server=FakeServer(slot_status='awaiting_download'))
    assert _receipts(server) == [SIGNED]
    download = [h for path, h in server.headers if path.startswith('/download/')]
    assert download == [{}]


def test_app_study_preview_treats_route_as_failure_without_apply_route():
    """Execute the real app.py preview functions against stubs; a route must never call apply_route."""
    import ast
    import pathlib
    source = (pathlib.Path(__file__).resolve().parents[1] / 'app.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    wanted = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ('_fetch_generation_preview', 'fetch_plan')]
    assert len(wanted) == 2
    errors, routed = [], []
    responses = {}
    class Client:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, **kwargs):
            responses['sent'] = kwargs['headers']
            return responses['next']
    import requests
    ns = {'requests': requests, 'BACKEND_URL': 'http://b', 'GenerationSelection': object,
          '_generation_client': Client, 'apply_route': lambda ev, p: routed.append(ev) or True,
          'st': SimpleNamespace(error=errors.append)}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), 'app.py', 'exec'), ns)
    selection = SimpleNamespace(headers=dict, payload=lambda p: {'prompt': p})
    for body in ({'route': {'step': 'route', 'capability_id': 'c'}}, {'status': 'other'}):
        responses['next'] = SimpleNamespace(status_code=200, json=lambda b=body: b)
        assert ns['fetch_plan']('brief', selection, study=True) is None
    assert routed == [] and len(errors) == 2
    responses['next'] = SimpleNamespace(status_code=200, json=lambda: {'route': {'step': 'route'}})
    ns['fetch_plan']('brief', selection)
    assert len(routed) == 1
    plan = {'status': 'ok', 'plan_id': 'p'}
    responses['next'] = SimpleNamespace(status_code=200, json=lambda: plan)
    assert ns['fetch_plan']('brief', selection, study=True, study_attempt='a'*32) == plan
    assert responses['sent'] == {'X-Mirum-Study-Attempt': 'a'*32}
    assert ns['fetch_plan']('brief', selection, study=False, study_attempt='a'*32) == plan
    assert responses['sent'] == {}
    assert ns['fetch_plan']('brief', selection) == plan
    assert responses['sent'] == {}
