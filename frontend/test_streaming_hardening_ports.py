"""Exercise the real UI streaming function without starting the Streamlit page.

Ported behaviors from Text-2-CAD: retain accepted results on errors and distinguish
terminal completion from a broken transport. HTTP responses below are fixtures.
"""
import ast
import base64
from contextlib import nullcontext
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).with_name('app.py')
sys.path.insert(0, str(APP.parent))


class State(dict):
    def __getattr__(self, key): return self[key]
    def __setattr__(self, key, value): self[key] = value


def run_stream(events):
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'stream_pipeline')
    apply = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'apply_route')
    state = State(run_aero=True, run_struct=True, status='Ready', glb_bytes=b'accepted',
        script_code='accepted source', script_version=1, parameters={'old': 1},
        geometry_certificate={'passed': True}, aero_report={'old': True}, struct_report={'old': True},
        last_manifest={'old': True}, last_scripts={'box': 'accepted source'})
    response = Mock(status_code=200)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.iter_lines.return_value = [e if isinstance(e,str) else 'data: '+json.dumps(e) for e in events]
    requests = SimpleNamespace(post=Mock(return_value=response), ConnectionError=ConnectionError, Timeout=TimeoutError, RequestException=RuntimeError)
    # expander/code: failure details render in a collapsible block.
    st = SimpleNamespace(session_state=state, error=Mock(), expander=MagicMock(), code=Mock(), rerun=Mock())
    selection = SimpleNamespace(headers=lambda: {}, payload=lambda prompt: {'prompt': prompt, 'provider': 'gemini'})
    ns = dict(st=st, requests=requests, BACKEND_URL='http://fixture', _auth_headers=lambda: {}, json=json, base64=base64,
              _progress_md=lambda steps: str(steps), _step_label=lambda step: step,
              _generation_client=lambda: nullcontext(requests), GenerationSelection=type(selection))
    exec(compile(ast.Module(body=[apply, function], type_ignores=[]), str(APP), 'exec'), ns)
    ns['stream_pipeline']('box', Mock(), selection, 'fixture-plan')
    return state, requests, st


def test_structural_opt_in_reaches_backend():
    _, requests, _ = run_stream([{'step':'complete','status':'done','glb':base64.b64encode(b'new').decode()}])
    assert requests.post.call_args.kwargs['json'] == {
        'prompt': 'box', 'provider': 'gemini', 'plan_id': 'fixture-plan', 'record_reviewed': False,
        'run_aero': True, 'run_struct': True,
    }


@pytest.mark.parametrize('events', [
    [{'step':'machinist:box','status':'error','detail':'failed'}, {'step':'complete','status':'error','message':'failed','script':'broken'}],
    [{'step':'complete','status':'error','message':'failed','script':'broken'}],
    [{'step':'planner','status':'running','detail':'planning'}],
    [{'step':'complete','status':'done','glb':''}],
    ['data: {not-json'],
    [None], [[]], [123], [{}],
    [{'step':'complete'}], [{'status':'done'}],
])
def test_failed_or_incomplete_generation_preserves_accepted_result(events):
    state, _, _ = run_stream(events)
    assert state.glb_bytes == b'accepted'
    assert state.script_code == 'accepted source'
    assert state.parameters == {'old': 1}
    assert state.geometry_certificate == {'passed': True}
    assert state.status.startswith('Error')


def test_success_replaces_accepted_result():
    state, _, _ = run_stream([{'step':'complete','status':'done','glb':base64.b64encode(b'new').decode(),
        'script':'new source','manifest':{'assembly_name':'box'},'scripts':{'box':'new source'},
        'geometry_certificate':{'passed':True}}])
    assert state.glb_bytes == b'new'
    assert state.script_code == 'new source'
    assert state.last_manifest == {'assembly_name':'box'}
    assert state.status == 'Ready'


@pytest.mark.parametrize('bad',[
    {}, {'step':'complete'}, {'status':'done'},
    {'step':'','status':'done'}, {'step':'complete','status':''},
    {'step':123,'status':'done'}, {'step':'complete','status':False},
    None, [], 42,
])
def test_malformed_event_after_completion_cannot_publish_partial_result(bad):
    state, _, _ = run_stream([
        {'step':'complete','status':'done','glb':base64.b64encode(b'new').decode(),
         'script':'new source','manifest':{'new':True},'scripts':{'new':'source'}},
        bad,
    ])
    assert state.glb_bytes == b'accepted'
    assert state.script_code == 'accepted source'
    assert state.geometry_certificate == {'passed':True}
    assert state.status.startswith('Error')


def test_route_event_switches_workflow_and_sets_notice():
    route = {'step':'route','status':'done','workflow':'regen_chamber','capability_id':'regen_chamber',
             'assurance':'checked_design','reason':'r','detail':'d'}
    state, _, st = run_stream([route])
    assert state.pending_workflow == 'Checked design'
    assert state.pending_v1 == {'capability_id': 'regen_chamber', 'prompt': None}
    assert state.route_notice == 'Checked design: Deterministic rocket nozzle'
    st.rerun.assert_called_once()
    assert state.glb_bytes == b'accepted'


def test_legacy_dragster_route_maps_to_dragster_tab():
    route = {'step':'route','status':'done','workflow':'co2_dragster','detail':'d'}
    state, _, _ = run_stream([route])
    assert state.pending_workflow == 'CO2 dragster'


def test_complete_assurance_is_stored_and_labelled():
    from route_labels import assurance_label
    state, _, _ = run_stream([{'step':'complete','status':'done','glb':base64.b64encode(b'new').decode(),
                               'assurance':'unverified_geometry'}])
    assert state.assurance == 'unverified_geometry'
    assert assurance_label('unverified_geometry') == 'Unverified geometry'
    assert assurance_label('checked_design') == 'Checked design'
    assert assurance_label(None) is None


def test_route_with_backend_draft_hint_queues_the_prompt_for_a_rules_draft():
    route = {'step':'route','status':'done','workflow':'co2_dragster','capability_id':'co2_dragster',
             'assurance':'checked_design','reason':'r','detail':'d','draft':{'payload':{},'issues':[],'provenance':{}}}
    state, _, _ = run_stream([route])
    assert state.pending_workflow == 'Checked design'
    assert state.pending_v1 == {'capability_id': 'co2_dragster', 'prompt': 'box'}


# ---- route first: a checked-capability prompt must not reach /clarify or /plan

def load_route_helpers(post):
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    wanted = {'apply_route', 'fetch_route'}
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    assert {f.name for f in funcs} == wanted
    state = State()
    st = SimpleNamespace(session_state=state, rerun=Mock())
    requests = SimpleNamespace(post=post)
    ns = dict(st=st, requests=requests, BACKEND_URL='http://fixture', _auth_headers=lambda: {})
    exec(compile(ast.Module(body=funcs, type_ignores=[]), str(APP), 'exec'), ns)
    return ns, state, st


def reply(payload, status=200):
    return Mock(return_value=Mock(status_code=status, json=Mock(return_value=payload)))


BEAM_EVENT = {'step': 'route', 'status': 'done', 'workflow': 'rectangular_cantilever',
              'capability_id': 'rectangular_cantilever', 'assurance': 'checked_design'}


def test_fetch_route_calls_only_the_provider_free_route_endpoint():
    post = reply({'route': BEAM_EVENT})
    ns, _, _ = load_route_helpers(post)
    assert ns['fetch_route']('a beam') == BEAM_EVENT
    assert post.call_count == 1 and post.call_args.args[0] == 'http://fixture/route'


def test_fetch_route_is_none_only_when_the_router_answers_no_route():
    ns, _, _ = load_route_helpers(reply({'route': None}))
    assert ns['fetch_route']('a prompt') is None


@pytest.mark.parametrize('post', [reply({}, 500), reply({'route': None}, 429), reply({'route': 'x'}), reply({}),
                                  reply(['not', 'a', 'dict']), Mock(side_effect=RuntimeError('down'))])
def test_fetch_route_fails_closed_as_unavailable_on_any_failure(post):
    ns, _, _ = load_route_helpers(post)
    assert ns['fetch_route']('a prompt') == 'unavailable'


def test_apply_route_queues_the_checked_design_view_with_notice():
    ns, state, st = load_route_helpers(reply({}))
    assert ns['apply_route'](BEAM_EVENT, 'a beam') is True
    assert state.pending_workflow == 'Checked design'
    assert state.pending_v1 == {'capability_id': 'rectangular_cantilever', 'prompt': None}
    assert state.route_notice == 'Checked design: Checked beam'
    st.rerun.assert_called_once()


def test_apply_route_ignores_an_event_naming_no_capability():
    ns, state, st = load_route_helpers(reply({}))
    assert ns['apply_route']({'step': 'route', 'capability_id': 'nope'}, 'p') is False
    st.rerun.assert_not_called() and not state


PROMPT = 'Make a desk organizer.'
QUESTION = 'What material?'
FIXTURE_HANDLE = 'private-chatgpt-handle'


@pytest.fixture
def browser_generation(monkeypatch):
    import requests

    monkeypatch.setenv('MIRUM_CHATGPT_URL', 'http://connection')
    monkeypatch.setenv('MIRUM_ACCESS_GATE', '0')
    monkeypatch.setenv('MIRUM_LOCAL_ACCESS_TOKEN', 'local-fixture-access')
    monkeypatch.setenv('BACKEND_URL', 'http://backend')
    monkeypatch.delenv('FLY_APP_NAME', raising=False)
    calls = []
    fixture = SimpleNamespace(route=None, route_status=200, status='connected', questions=[],
                              clarify_error=None, single_part=False)

    def routed(url, *, headers, json, timeout):
        assert url == 'http://backend/route'
        assert headers['X-Mirum-Access-Token'] == 'local-fixture-access'
        calls.append(('/route', json, headers))
        return reply({'route': fixture.route}, status=fixture.route_status)()

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def request(self, method, url, *, headers, **kwargs):
            assert not self.trust_env
            assert headers['X-Mirum-Access-Token'] == 'local-fixture-access'
            path = url.removeprefix('http://connection')
            if path == '/registrations':
                data = {'accounts': [{'id': 'fixture', 'label': 'Saved account'}]}
            elif path in ('/sign-in', '/reconnect'):
                if path == '/reconnect':
                    fixture.status = 'pending'
                data = {'handle': FIXTURE_HANDLE, 'authorization_url': 'http://localhost/auth'}
            else:
                assert headers['X-Mirum-ChatGPT-Session'] == FIXTURE_HANDLE
                if path == '/status':
                    data = {'status': fixture.status, 'error': None}
                else:
                    assert path == '/models'
                    data = {'models': [{'slug': 'default', 'display_name': 'Default model'},
                                       {'slug': 'alternate', 'display_name': 'Alternate model'}]}
            return Mock(ok=True, json=Mock(return_value=data))

        def post(self, url, *, headers, json, allow_redirects, **kwargs):
            assert not self.trust_env and not allow_redirects
            assert headers['X-Mirum-Access-Token'] == 'local-fixture-access'
            path = url.removeprefix('http://backend')
            calls.append((path, json, headers))
            if path == '/clarify':
                if fixture.clarify_error:
                    return reply({'detail': fixture.clarify_error, 'provider_error': 'sign_in_required'}, 409)()
                return reply({'ambiguities': fixture.questions})()
            if path == '/plan':
                return reply({'status': 'ok', 'plan_id': 'fixture-preview', 'assembly_name': 'Organizer',
                              'is_single_part': fixture.single_part, 'part_count': 1 if fixture.single_part else 2,
                              'parts': [], 'mating_rules': []})()
            assert path == '/generate' and kwargs['stream']
            response = MagicMock(status_code=200)
            response.__enter__.return_value = response
            response.iter_lines.return_value = ['data: {"step":"complete","status":"done","glb":"Z2xURg=="}']
            return response

    monkeypatch.setattr(requests, 'post', routed)
    monkeypatch.setattr(requests, 'Session', Session)
    app = AppTest.from_file(str(APP), default_timeout=15).run()
    app.text_area[0].set_value(PROMPT).run()
    assert not app.exception
    return app, fixture, calls


def connect_alternate(app):
    app.button(key='chatgpt_sign_in').click().run()
    app.selectbox(key='chatgpt_test_model').select('alternate').run()


@pytest.mark.parametrize(('route', 'status'), [(dict(capability_id='unknown'), 200), (None, 503)])
def test_checked_or_unavailable_route_stops_before_preview(browser_generation, route, status):
    app, fixture, calls = browser_generation
    fixture.route, fixture.route_status = route, status
    app.button(key='generate_model').click().run()
    assert [path for path, _, _ in calls] == ['/route']
    assert app.error and not app.exception


def test_checked_route_works_without_a_provider_connection(browser_generation, monkeypatch):
    import dragster_ui

    app, fixture, calls = browser_generation
    monkeypatch.setattr(dragster_ui, 'render_dragster', Mock())
    fixture.route = {'workflow': 'co2_dragster', 'assurance': 'checked_design'}
    app.button(key='generate_model').click().run()
    assert [path for path, _, _ in calls] == ['/route']
    assert app.sidebar.radio(key='workflow').value == 'CO2 dragster'
    assert not app.exception


@pytest.mark.parametrize('clarify_action', [None, 'clarify_skip', 'clarify_cont'])
def test_chatgpt_preview_approval_freezes_model_and_session(browser_generation, clarify_action):
    app, fixture, calls = browser_generation
    if clarify_action:
        fixture.questions = [QUESTION]
    assert app.radio(key='generation_provider').value == 'ChatGPT'
    connect_alternate(app)
    app.button(key='generate_model').click().run()
    enriched = PROMPT
    if clarify_action:
        app.text_input[0].set_value('Aluminum').run()
        app.selectbox(key='chatgpt_test_model').select('default').run()
        app.button(key=clarify_action).click().run()
        if clarify_action == 'clarify_cont':
            enriched += f'\n\nAdditional context:\n{QUESTION}: Aluminum'
    assert any('Assembly plan' in header.value for header in app.subheader)
    app.radio(key='generation_provider').set_value('Gemini').run()
    app.button(key='plan_approve').click().run()
    assert [path for path, _, _ in calls] == ['/route', '/clarify', '/plan', '/generate']
    clarification, plan, generation = calls[1:]
    assert clarification[1] == {'prompt': PROMPT, 'provider': 'chatgpt', 'model': 'alternate'}
    assert plan[1] == {**clarification[1], 'prompt': enriched}
    # J1: approving a shown plan reviews its requirements record.
    assert generation[1] == {**plan[1], 'plan_id': 'fixture-preview', 'record_reviewed': True,
                             'run_aero': False, 'run_struct': False}
    assert clarification[2] == plan[2] == generation[2]
    assert generation[2]['X-Mirum-ChatGPT-Session'] == FIXTURE_HANDLE
    assert FIXTURE_HANDLE not in json.dumps([body for _, body, _ in calls])
    assert app.session_state['glb_bytes'] == b'glTF' and not app.exception


def test_disconnected_default_offers_account_controls_and_explicit_gemini(browser_generation):
    app, fixture, calls = browser_generation
    assert app.button(key='chatgpt_sign_in').label == 'Sign in with ChatGPT'
    assert app.button(key='chatgpt_reconnect').label == 'Reconnect'
    app.button(key='generate_model').click().run()
    assert [path for path, _, _ in calls] == ['/route']
    assert any('Sign in or reconnect' in item.value for item in app.warning)

    calls.clear()
    fixture.single_part = True
    app.radio(key='generation_provider').set_value('Gemini').run()
    app.button(key='generate_model').click().run()
    assert [path for path, _, _ in calls] == ['/route', '/clarify', '/plan', '/generate']
    assert all(body['provider'] == 'gemini' and 'model' not in body for _, body, _ in calls[1:])
    assert all('X-Mirum-ChatGPT-Session' not in headers for _, _, headers in calls)
    assert len({headers['X-Mirum-Generation-Session'] for _, _, headers in calls[1:]}) == 1
    assert calls[-1][1]['plan_id'] == 'fixture-preview'
    assert app.session_state['glb_bytes'] == b'glTF' and not app.exception


def test_chatgpt_clarification_error_stops_before_plan(browser_generation):
    app, fixture, calls = browser_generation
    fixture.clarify_error = 'Reconnect your ChatGPT account to continue.'
    connect_alternate(app)
    app.button(key='generate_model').click().run()
    assert [path for path, _, _ in calls] == ['/route', '/clarify']
    assert fixture.clarify_error in [item.value for item in app.error]


def test_reconnecting_clears_pending_chatgpt_approval(browser_generation):
    app, fixture, calls = browser_generation
    connect_alternate(app)
    app.button(key='generate_model').click().run()
    assert app.button(key='plan_approve')
    app.button(key='chatgpt_reconnect').click().run()
    assert not any(button.key == 'plan_approve' for button in app.button)
    fixture.status = 'connected'
    app.button(key='chatgpt_check_sign_in').click().run()
    assert not any(button.key == 'plan_approve' for button in app.button)
    assert [path for path, _, _ in calls] == ['/route', '/clarify', '/plan']


def test_hosted_browser_without_chatgpt_preserves_gemini_generation(browser_generation, monkeypatch):
    app, fixture, calls = browser_generation
    fixture.single_part = True
    monkeypatch.delenv('MIRUM_CHATGPT_URL')
    monkeypatch.setenv('FLY_APP_NAME', 'mirum-hosted-fixture')
    app.run()
    assert not any(radio.key == 'generation_provider' for radio in app.radio)
    app.button(key='generate_model').click().run()
    assert [path for path, _, _ in calls] == ['/route', '/clarify', '/plan', '/generate']
    assert all(body['provider'] == 'gemini' for _, body, _ in calls[1:])
