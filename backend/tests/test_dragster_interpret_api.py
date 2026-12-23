"""Strict HTTP and early routing, with every provider path mocked."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from backend.tests.signed_in import SELECTION, SIGNED_IN
from dragsters import extraction
from dragsters.styles import load_preset


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main.limiter, 'enabled', False)
    async def forbidden(*args, **kwargs):
        pytest.fail('unmocked model call')
    monkeypatch.setattr('generation_provider._ChatGPTModel.generate_content_async', forbidden)
    monkeypatch.setattr(main.config, 'ENGINEERING_AI_DRAFTS', True)
    with TestClient(main.app) as client:
        yield client


def test_interpret_resolved_without_worker(client, monkeypatch):
    from dragsters import service
    monkeypatch.setattr(service, 'generate', AsyncMock(side_effect=AssertionError('CAD invoked')))
    resolved = dict(status='resolved', spec=load_preset('teardrop').model_dump(), changed_fields={}, provenance={})
    interpreter = AsyncMock(return_value=resolved)
    monkeypatch.setattr(extraction, 'interpret', interpreter)
    response = client.post('/dragsters/interpret', json=dict(prompt='CO₂ teardrop', base_spec=None))
    assert response.status_code == 200 and response.json() == resolved
    interpreter.assert_awaited_once_with('CO₂ teardrop', None)
    service.generate.assert_not_awaited()


@pytest.mark.parametrize('payload', [dict(prompt=''), dict(prompt='x'*2001), dict(prompt=True),
                                   dict(prompt='wedge', extra=1), dict(prompt='wedge',base_spec={'schema_version':1}),
                                   dict(prompt='wedge',base_spec=load_preset('wedge').model_dump()|{'style':'../kernel'})])
def test_strict_http_validation(client, payload):
    assert client.post('/dragsters/interpret', json=payload).status_code == 422


@pytest.mark.parametrize('error', [extraction.ExtractionUnavailable('internal'), extraction.ExtractionUnavailable('secret-session /tmp/private')])
def test_unavailable_safe_503(client, monkeypatch, error):
    monkeypatch.setattr(extraction, 'interpret', AsyncMock(side_effect=error))
    response = client.post('/dragsters/interpret', json={'prompt':'wedge'})
    assert response.status_code == 503
    assert response.json() == {'message': 'Text interpretation is unavailable right now; the parameter form still works.'}


def test_flag_off_makes_no_provider_call_and_returns_unavailable(client, monkeypatch):
    monkeypatch.setattr(main.config, 'ENGINEERING_AI_DRAFTS', False)
    interpreter = AsyncMock(side_effect=AssertionError('provider called with AI drafts off'))
    monkeypatch.setattr(extraction, 'interpret', interpreter)
    response = client.post('/dragsters/interpret', json={'prompt': 'CO2 wedge'}, headers=SIGNED_IN)
    assert response.status_code == 503
    assert response.json() == {'message': 'Text interpretation is unavailable right now; the parameter form still works.'}
    interpreter.assert_not_awaited()


def test_invalid_base_spec_is_clean_422(client, monkeypatch):
    monkeypatch.setattr(extraction, 'interpret', AsyncMock(side_effect=extraction.InvalidBaseSpec('x')))
    response = client.post('/dragsters/interpret', json={'prompt': 'wedge'})
    assert response.status_code == 422
    assert response.json()['detail'][0]['loc'] == ['body', 'base_spec']


def test_cap_reached_is_the_same_safe_503_without_provider(client, monkeypatch):
    monkeypatch.setattr(extraction, '_daily_cap', lambda: 0)
    response = client.post('/dragsters/interpret', json={'prompt': 'CO2 wedge'}, headers=SIGNED_IN)
    assert response.status_code == 503
    assert response.json() == {'message': 'Text interpretation is unavailable right now; the parameter form still works.'}


def test_without_a_sign_in_it_asks_for_one(client):
    response = client.post('/dragsters/interpret', json={'prompt':'wedge'})
    assert response.status_code == 409 and response.json()['provider_error'] == 'sign_in_required'


def test_early_pipeline_route_without_provider(client, monkeypatch):
    rea = AsyncMock(side_effect=AssertionError('provider invoked'))
    monkeypatch.setattr(main, 'run_rea', rea)
    response = client.post('/generate', json={'prompt':'design a CO2 dragster'})
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    assert len(events) == 1 and events[0]['step'] == 'route'
    assert events[0]['workflow'] == 'co2_dragster'
    rea.assert_not_awaited()
    rea = AsyncMock(side_effect=RuntimeError('stop after routing check'))
    monkeypatch.setattr(main, 'run_rea', rea)
    response = client.post('/generate', json={'prompt':'design a pinewood derby car'}, headers=SIGNED_IN)
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    assert not any(event['step'] == 'route' for event in events)
    rea.assert_awaited_once()


def test_the_interpreter_uses_the_account_and_model_of_the_request(client, monkeypatch):
    import generation_provider
    seen = []

    class Model:
        async def generate_content_async(self, prompt, *, generation_config=None):
            seen.append((prompt, generation_config['response_schema'] is extraction.RESPONSE_SCHEMA))
            return SimpleNamespace(text='{"changes":[],"unsupported":[],"questions":[]}')

    def factory(selection, *, system_instruction):
        seen.append(selection)
        return Model()

    monkeypatch.setattr(generation_provider, 'generation_model', factory)
    monkeypatch.setattr(extraction, '_daily_cap', lambda: 5)
    extraction._provider_calls.clear()
    response = client.post('/dragsters/interpret', json={'prompt': 'CO2 wedge'}, headers=SIGNED_IN)
    assert response.status_code == 200 and response.json()['status'] == 'resolved', response.text
    assert seen == [SELECTION, ('CO2 wedge', True)]
    # The next request is someone else's: nothing of the first sign-in is left.
    assert client.post('/dragsters/interpret', json={'prompt': 'CO2 wedge'}).status_code == 409
    assert len(seen) == 2
