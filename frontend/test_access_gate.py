"""The UI authenticates its backend calls."""
import ast
from pathlib import Path
from types import SimpleNamespace

APP = Path(__file__).with_name('app.py')


def test_auth_headers_use_the_session_token():
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_auth_headers')

    class State(dict):
        get = dict.get

    class St:
        session_state = State()

    ns = {'st': St, 'client_ip_headers': lambda: {}, 'LOCAL_ACCESS_TOKEN': ''}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP), 'exec'), ns)
    assert ns['_auth_headers']() == {}
    St.session_state['access_token'] = 'secret'
    assert ns['_auth_headers']() == {'X-Mirum-Access-Token': 'secret'}
    St.session_state.clear()
    ns['LOCAL_ACCESS_TOKEN'] = 'local-compose-secret'
    assert ns['_auth_headers']() == {'X-Mirum-Access-Token': 'local-compose-secret'}


def test_every_backend_call_sends_auth_headers():
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr in {'post', 'get'}
             and isinstance(n.func.value, ast.Name) and n.func.value.id in {'requests', '_req', 'client'}]
    assert len(calls) >= 8
    for call in calls:
        keywords = {k.arg for k in call.keywords}
        assert 'headers' in keywords, ast.unparse(call)[:120]
    assert 'http://backend:8000/refine' not in APP.read_text(encoding='utf-8')


def test_ai_drafts_send_the_session_and_model_only_once_both_exist():
    source = APP.with_name('chatgpt_ui.py').read_text(encoding='utf-8')
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == 'account_headers')
    ns = {'SESSION_HEADER': 'X-Mirum-ChatGPT-Session', 'MODEL_HEADER': 'X-Mirum-ChatGPT-Model', 'ConnectedAccount': object}
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'chatgpt_ui.py', 'exec'), ns)
    account_headers = ns['account_headers']
    assert account_headers(None) == {}
    assert account_headers(SimpleNamespace(handle='session', model=None)) == {}
    assert account_headers(SimpleNamespace(handle='session', model='model')) == {
        'X-Mirum-ChatGPT-Session': 'session', 'X-Mirum-ChatGPT-Model': 'model',
    }


def test_pages_with_ai_drafts_get_the_account_headers():
    source = APP.read_text(encoding='utf-8')
    assert 'render_checked(BACKEND_URL, _ai_headers' in source
    assert 'render_cem(BACKEND_URL, _ai_headers' in source
