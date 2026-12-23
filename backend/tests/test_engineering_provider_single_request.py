"""One ledger call equals one request to the ChatGPT connection service.

The proposer's AiCallBudget and the audit ledger count one call per ChatGPTProposalProvider.generate(). That
count is only what the person's plan is charged if generate() sends exactly one request and nothing retries it
on the way. This points the real provider at a local stub of the connection service and counts what arrives,
and checks what each request carries. Nothing here leaves 127.0.0.1.
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.tests.signed_in import MODEL, SELECTION, SESSION
from generation_provider import ChatGPTGenerationError, use_selection

pytest.importorskip('httpx')
TOKEN = 'offline-fixture-gate'


class _Stub:
    def __init__(self, status, body):
        self.requests = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                sent = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                stub.requests.append((self.path, dict(self.headers), sent))
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def generate(monkeypatch, stub):
    from engineering import proposer
    monkeypatch.setenv('MIRUM_CHATGPT_URL', stub.url)
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', TOKEN)
    # A proxy setting must not take the sign-in handle anywhere else.
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:9')
    provider = proposer.ChatGPTProposalProvider()
    with use_selection(SELECTION):
        return asyncio.run(provider.generate('fixture prompt', proposer.provider_schema(), provider.settings()))


def test_one_generate_call_is_exactly_one_request_with_only_the_person_s_choice(monkeypatch):
    with _Stub(200, {'text': '{"state": "x"}'}) as stub:
        assert generate(monkeypatch, stub).text == '{"state": "x"}'
    ((path, headers, sent),) = stub.requests
    assert path == '/complete'
    assert headers['X-Mirum-ChatGPT-Session'] == SESSION and headers['X-Mirum-Access-Token'] == TOKEN
    assert set(sent) == {'model', 'prompt', 'instructions'}
    assert sent['model'] == MODEL and sent['prompt'] == 'fixture prompt'
    assert SESSION not in json.dumps(sent) and TOKEN not in json.dumps(sent)


@pytest.mark.parametrize('status,body,code', [
    (429, {'error': 'usage_limit'}, 'usage_limit'), (401, {'error': 'sign_in_required'}, 'sign_in_required'),
    (503, {'error': 'upstream says something private'}, 'provider_error'), (200, {'text': ''}, 'invalid_output')])
def test_a_failed_call_is_not_repeated_and_shows_a_fixed_sentence(monkeypatch, status, body, code):
    with _Stub(status, body) as stub:
        with pytest.raises(ChatGPTGenerationError) as caught:
            generate(monkeypatch, stub)
    assert caught.value.code == code and 'private' not in str(caught.value)
    assert len(stub.requests) == 1
