"""The running API reaches a model only through the caller's own ChatGPT sign-in, and never through Google.

``test_no_gemini.py`` checks the source; this file imports and drives the app. No model call is made.
"""
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import generation_provider as gp
import main
from backend.tests.signed_in import MODEL, SELECTION, SESSION, SIGNED_IN

BACKEND = Path(__file__).resolve().parents[1]
MANIFEST = {'assembly_name': 'box', 'parts': [{'part_id': 'box', 'description': 'A box', 'anchor_tags': []}],
            'mating_rules': []}
FREE_FORM = {
    '/clarify': {'prompt': 'a box'},
    '/plan': {'prompt': 'a box'},
    '/generate': {'prompt': 'a box'},
    '/refine': {'original_manifest': MANIFEST, 'original_scripts': {}, 'refinement_prompt': 'taller', 'session_id': ''},
}


@pytest.fixture
def client(monkeypatch):
    async def forbidden(self, prompt, *, generation_config=None):
        pytest.fail('A model was called')
    monkeypatch.setattr(gp._ChatGPTModel, 'generate_content_async', forbidden)
    monkeypatch.setattr(main.limiter, 'enabled', False)
    monkeypatch.setattr(main.config, 'ENGINEERING_AI_DRAFTS', True)
    with TestClient(main.app) as value:
        yield value


def test_importing_the_app_loads_no_google_model_library():
    code = ("import sys, main; "
            "print([m for m in sys.modules if m.startswith(('google.genai', 'google.generativeai', 'google.ai'))])")
    done = subprocess.run([sys.executable, '-c', code], cwd=BACKEND, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.splitlines()[-1] == '[]'


@pytest.mark.parametrize('path', FREE_FORM)
@pytest.mark.parametrize('headers', [{}, {gp.SESSION_HEADER: 'too-short', gp.MODEL_HEADER: MODEL},
                                     {gp.MODEL_HEADER: MODEL}])
def test_free_form_requests_without_a_sign_in_are_refused(client, path, headers):
    response = client.post(path, json=FREE_FORM[path], headers=headers)
    assert response.status_code == 409, response.text
    assert response.json()['provider_error'] == 'sign_in_required'


@pytest.mark.parametrize('path', FREE_FORM)
def test_a_sign_in_without_a_selected_model_is_refused(client, path):
    response = client.post(path, json=FREE_FORM[path], headers={gp.SESSION_HEADER: SESSION})
    assert response.status_code == 400, response.text
    assert response.json()['detail'] == 'Select a ChatGPT model.'


@pytest.mark.parametrize('path', FREE_FORM)
def test_gemini_cannot_be_asked_for(client, path):
    response = client.post(path, json={**FREE_FORM[path], 'provider': 'gemini'}, headers=SIGNED_IN)
    assert response.status_code == 422, response.text


def test_dragster_words_without_a_sign_in_are_refused(client):
    response = client.post('/dragsters/interpret', json={'prompt': 'a wedge dragster'})
    assert response.status_code == 409, response.text
    assert response.json()['provider_error'] == 'sign_in_required'


@pytest.mark.parametrize('model', ['bad model', 'model\n', '../x\r\ny', '', 'm' * 201])
def test_a_model_name_in_the_body_is_checked_like_the_header(client, model):
    response = client.post('/plan', json={**FREE_FORM['/plan'], 'model': model}, headers=SIGNED_IN)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize('method', ['GET', 'POST', 'PUT'])
def test_the_server_model_settings_are_gone(client, method):
    assert client.request(method, '/admin/model-config').status_code == 404


def test_there_is_no_model_without_a_selection():
    with pytest.raises(gp.ChatGPTGenerationError) as refused:
        gp.generation_model(None, system_instruction='')
    assert refused.value.code == 'sign_in_required'
    with gp.use_selection(SELECTION):
        assert gp.generation_model(None, system_instruction='').selection == SELECTION
    with pytest.raises(gp.ChatGPTGenerationError):
        gp.require_selection()


@pytest.mark.parametrize(('headers', 'expected'), [
    (SIGNED_IN, SELECTION),
    ({}, None),
    ({gp.SESSION_HEADER: SESSION}, None),
    ({gp.MODEL_HEADER: MODEL}, None),
    ({gp.SESSION_HEADER: SESSION[:-1], gp.MODEL_HEADER: MODEL}, None),
    ({gp.SESSION_HEADER: SESSION + '\n', gp.MODEL_HEADER: MODEL}, None),
    ({gp.SESSION_HEADER: SESSION, gp.MODEL_HEADER: 'bad model\r\nX: y'}, None),
    ({gp.SESSION_HEADER: SESSION, gp.MODEL_HEADER: 'm' * 201}, None),
])
def test_only_a_whole_sign_in_counts(headers, expected):
    assert gp.selection_from_headers(headers) == expected


def test_a_session_never_shows_in_a_printed_selection():
    assert SESSION not in repr(SELECTION)


def test_the_api_never_takes_a_sign_in_from_the_servers_environment(client, monkeypatch):
    # Only the terminal evaluation tools read these; a server given one would share it with every visitor.
    monkeypatch.setenv('MIRUM_CHATGPT_SESSION', SESSION)
    monkeypatch.setenv('MIRUM_CHATGPT_MODEL', MODEL)
    assert client.post('/plan', json=FREE_FORM['/plan']).status_code == 409
    readers = {p.relative_to(BACKEND).as_posix() for p in BACKEND.rglob('*.py')
               if 'selection_from_env' in p.read_text(encoding='utf-8') and 'tests' not in p.parts}
    assert readers == {'generation_provider.py', 'eval_harness/runner.py', 'dragsters/eval/run_live.py'}
