"""The sign-in against a stand-in for OpenAI: real loopback listener, real signed ID token, no network."""
import base64
import json
import os
import stat
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

httpx = pytest.importorskip('httpx')
import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from chatgpt_connection import provider  # noqa: E402
from mirum_terminal import signin  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class OpenAI:
    """Answers the provider's requests and plays the browser."""

    def __init__(self, scopes=provider.SCOPES, subject='user-1'):
        self.scopes, self.subject = scopes, subject
        self.asked, self.refreshes, self.revoked = [], 0, []
        self.nonce = self.url = None
        self.client = httpx.Client(transport=httpx.MockTransport(self.answer))

    def answer(self, request):
        url = str(request.url)
        form = {k: v[0] for k, v in parse_qs(request.content.decode(errors='replace')).items()}
        if url == provider.TOKEN_URL and form['grant_type'] == 'authorization_code':
            self.asked.append(form)
            claims = {'iss': provider.ISSUER, 'aud': form['client_id'], 'sub': self.subject, 'nonce': self.nonce,
                      'exp': time.time() + 600, 'email': 'maker@example.com', 'email_verified': True}
            return httpx.Response(200, json={
                'id_token': jwt.encode(claims, KEY, algorithm='RS256', headers={'kid': 'k'}), 'scope': self.scopes,
                'access_token': 'access-0', 'refresh_token': 'refresh-0', 'token_type': 'Bearer', 'expires_in': 3600})
        if url == provider.TOKEN_URL:
            assert form['refresh_token'] == f'refresh-{self.refreshes}'  # each one works once
            self.refreshes += 1
            return httpx.Response(200, json={'access_token': f'access-{self.refreshes}', 'token_type': 'Bearer',
                                             'refresh_token': f'refresh-{self.refreshes}', 'expires_in': 3600})
        if url == provider.JWKS_URL:
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            return httpx.Response(200, json={'keys': [{**jwk, 'kid': 'k', 'use': 'sig', 'alg': 'RS256'}]})
        if url == provider.DISCOVERY_URL:
            return httpx.Response(200, json={'revocation_endpoint': f'{provider.ISSUER}/revoke'})
        if url == f'{provider.ISSUER}/revoke':
            self.revoked.append(form['token'])
            return httpx.Response(200)
        if url == f'{provider.RESOURCE}/models':
            return httpx.Response(200, json={'models': [
                {'slug': 'm-1', 'display_name': 'Model One', 'visibility': 'list'}]})
        raise AssertionError(url)

    def browser(self, **change):
        """An ``open_browser`` that approves and follows the redirect."""
        def open_browser(url):
            self.url = url
            query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            self.nonce = query['nonce']
            back = {'state': query['state'], 'code': 'one-time', 'client_id': 'oaiapp_1', **change}
            back = {k: v for k, v in back.items() if v is not None}
            threading.Thread(target=visit, args=(f'{query["redirect_uri"]}?{urlencode(back)}',)).start()
            return True
        return open_browser


def visit(url, host=None):
    request = urllib.request.Request(url, headers={'Host': host} if host else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as page:
            return page.status, page.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


@pytest.fixture
def store(tmp_path):
    return signin.Store(tmp_path / 'mirum')


def test_first_sign_in(store):
    openai = OpenAI()
    account = signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    sent = {k: v[0] for k, v in parse_qs(urlsplit(openai.url).query).items()}
    assert openai.url.startswith(provider.AUTHORIZE_URL)
    assert sent['client_id'] == provider.REGISTRATION_CLIENT and sent['agent_name_hint'] == 'Mirum'
    assert sent['redirect_uri'].startswith('http://127.0.0.1:') and sent['redirect_uri'].endswith('/auth/callback')
    assert openai.asked[0]['client_id'] == 'oaiapp_1' and openai.asked[0]['redirect_uri'] == sent['redirect_uri']
    assert account.email == 'maker@example.com' and store.load() == account
    assert signin.Account(store, openai.client).models() == {'m-1': 'Model One'}
    if os.name != 'nt':
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
        assert stat.S_IMODE(store.folder.stat().st_mode) == 0o700


def test_signing_in_again_reuses_the_registration_and_the_host(store):
    openai = OpenAI()
    signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    host = store.host_id()
    signin.sign_in(store, openai.client, open_browser=openai.browser(client_id=None), wait_s=20)
    sent = parse_qs(urlsplit(openai.url).query)
    assert sent['client_id'] == ['oaiapp_1'] and sent['ext_agent_host_id'] == [host] and 'agent_name_hint' not in sent


def test_another_account_needs_its_own_registration(store):
    first, second = OpenAI(), OpenAI(subject='user-2')
    signin.sign_in(store, first.client, open_browser=first.browser(), wait_s=20)
    with pytest.raises(signin.SignInError, match='other-account'):
        signin.sign_in(store, second.client, open_browser=second.browser(client_id=None), wait_s=20)
    assert store.load().subject == 'user-1'
    signin.sign_in(store, second.client, other_account=True, wait_s=20,
                   open_browser=second.browser(client_id='oaiapp_2'))
    assert (store.load().subject, store.load().client_id) == ('user-2', 'oaiapp_2')
    assert second.revoked == ['refresh-0'] and not first.revoked  # the first account's sign-in, no longer kept


@pytest.mark.parametrize('change, code', [
    ({'error': 'access_denied', 'code': None}, 'consent_denied'), ({'error': 'server_error'}, 'sign_in_failed'),
    ({'client_id': None}, 'sign_in_failed'), ({'client_id': provider.REGISTRATION_CLIENT}, 'sign_in_failed'),
    ({'client_id': 'a b'}, 'sign_in_failed'), ({'code': None}, 'sign_in_failed')])
def test_a_refused_or_odd_answer_saves_nothing(store, change, code):
    openai = OpenAI()
    with pytest.raises(signin.SignInError) as caught:
        signin.sign_in(store, openai.client, open_browser=openai.browser(**change), wait_s=20)
    assert caught.value.code == code and store.load() is None and not openai.asked


def test_the_listener_ignores_everyone_but_the_redirect(store):
    openai, seen = OpenAI(), []

    def open_browser(url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        back, state = query['redirect_uri'], query['state']
        port = urlsplit(back).port

        def visits():
            seen.append(visit(f'{back}?state=wrong&code=stolen')[0])
            seen.append(visit(f'{back}?code=stolen')[0])
            seen.append(visit(f'{back}?state={state}&state={state}&code=stolen')[0])
            seen.append(visit(f'http://127.0.0.1:{port}/?state={state}&code=stolen')[0])
            seen.append(visit(f'{back}?state={state}&code=stolen', host=f'evil.example:{port}')[0])
        threading.Thread(target=visits).start()
        return True
    with pytest.raises(signin.SignInError, match='10 minutes'):
        signin.sign_in(store, openai.client, open_browser=open_browser, wait_s=3)
    assert seen == [404] * 5 and not openai.asked


def test_a_busy_port_is_no_problem(store):
    import socket
    openai = OpenAI()
    with socket.socket() as busy:
        if os.name != 'nt':  # as the sign-in itself does, so an earlier test's closed socket is not in the way
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            busy.bind(('127.0.0.1', signin.CALLBACK_PORT))
        except OSError:
            pass  # something else has it, which is the case under test
        else:
            busy.listen()
        signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    assert urlsplit(openai.asked[0]['redirect_uri']).port != signin.CALLBACK_PORT


def test_an_old_token_is_renewed_once_and_the_new_one_kept(store):
    openai = OpenAI()
    account = signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    from dataclasses import replace
    store.save(replace(account, expires_at=time.time() - 5))
    asking = [threading.Thread(target=signin.Account(store, openai.client).models) for _ in range(4)]
    [t.start() for t in asking]
    [t.join() for t in asking]
    assert openai.refreshes == 1 and store.load().refresh_token == 'refresh-1'


def test_pictures_go_beside_the_prompt_and_a_refusal_says_so(store, monkeypatch):
    openai = OpenAI()
    signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    sent, status, clock = [], 200, [0.0]
    monkeypatch.setattr(provider.time, 'monotonic', lambda: clock[0])

    def answer(request):
        if request.url.path != '/v1/responses':
            return openai.answer(request)
        sent.append(json.loads(request.content))
        clock[0] += 150  # longer than a text request may take
        if status != 200:
            return httpx.Response(status, json={'error': {'code': 'invalid_value'}})
        done = {'type': 'response.completed', 'response': {'status': 'completed', 'output': [
            {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'a plate'}]}]}}
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=f'data: {json.dumps(done)}\n\n')
    account = signin.Account(store, httpx.Client(transport=httpx.MockTransport(answer)))
    picture = 'data:image/png;base64,eA=='
    assert account.ask('m-1', 'What is it?', 'Look.', (picture,)) == 'a plate'
    assert sent[0]['input'][0]['content'] == [{'type': 'input_text', 'text': 'What is it?'},
                                              {'type': 'input_image', 'image_url': picture, 'detail': 'high'}]
    assert sent[0]['store'] is False and sent[0]['stream'] is True
    with pytest.raises(signin.SignInError, match='too long'):
        account.ask('m-1', 'What is it?', 'Look.')
    assert sent[1]['input'][0]['content'] == 'What is it?'  # text alone is sent as before
    status = 400
    with pytest.raises(signin.SignInError, match='did not accept the pictures'):
        account.ask('m-1', 'What is it?', 'Look.', (picture,))
    with pytest.raises(signin.SignInError) as caught:
        account.ask('m-1', 'What is it?', 'Look.')
    assert caught.value.code == 'provider_error'


def test_plan_use_must_have_been_allowed(store):
    openai = OpenAI(scopes='openid profile email')
    signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    with pytest.raises(signin.SignInError) as caught:
        signin.Account(store, openai.client).models()
    assert caught.value.code == 'plan_disabled'


def test_signing_out_revokes_and_forgets_the_tokens(store):
    openai = OpenAI()
    signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    assert signin.sign_out(store, openai.client) and openai.revoked == ['refresh-0']
    text = store.path.read_text()
    assert 'access-0' not in text and 'refresh-0' not in text and 'oaiapp_1' in text
    with pytest.raises(signin.SignInError, match='mirum login'):
        signin.Account(store, openai.client).ask('m-1', 'p', 'i')


def test_signing_out_forgets_a_token_that_cannot_be_renewed(store):
    from dataclasses import replace
    openai = OpenAI()
    account = signin.sign_in(store, openai.client, open_browser=openai.browser(), wait_s=20)
    store.save(replace(account, refresh_token=None))
    assert signin.sign_out(store, openai.client) and 'access-0' not in store.path.read_text()


def test_a_setting_never_undoes_a_refresh_in_another_terminal(store):
    store.setting('model', 'm-1')
    with store.lock():
        late = threading.Thread(target=store.setting, args=('model', 'm-2'))
        late.start()
        time.sleep(0.3)
        assert store.setting('model') == 'm-1'
        store._write({**store._read(), 'account': 'new'})
    late.join()
    assert store._read()['account'] == 'new' and store.setting('model') == 'm-2'


def test_a_damaged_file_means_signed_out(store):
    store.folder.mkdir(parents=True)
    for text in ('', '[]', '{"account": {}}', '{"account": 3}', '{"account": {"scopes": 1}}'):
        store.path.write_text(text)
        assert store.load() is None


def test_nothing_secret_is_in_the_messages():
    text = json.dumps([signin.MESSAGES, signin.NOTICE])
    assert 'password' not in text.lower() and base64.b64encode(b'x').decode() not in text
    assert signin.USAGE_URL in signin.NOTICE and 'OpenAI' in signin.NOTICE
