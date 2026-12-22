import base64
import hashlib
import json
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from chatgpt_connection.provider import (
    DISCOVERY_URL, ISSUER, JWKS_URL, RESOURCE, SCOPES, TOKEN_URL, ConnectionError, OpenAIProvider,
    validate_description,
)
from chatgpt_connection.server import SESSION_HEADER, dispatch
from chatgpt_connection.service import ChatGPTConnection, CredentialStore

GATE = {"X-Mirum-Access-Token": "local-fixture"}
CALLBACK = "http://127.0.0.1:1455"
CLIENT = "oaiapp_fixture"
CODE = "code-fixture-never-returned"
ACCESS = "access-fixture-never-returned"
REFRESH = "refresh-fixture-never-returned"
ROTATED = "rotated-fixture-never-returned"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
PART = {
    "length_mm": 80, "width_mm": 50, "thickness_mm": 6, "hole_diameter_mm": 6,
    "through_holes": True, "hole_centers_mm": [[30, -15], [-30, 15], [30, 15], [-30, -15]],
}


def sse(kind, **fields):
    return f"event: {kind}\r\ndata: {json.dumps({'type': kind, **fields})}\r\n\r\n"


class FakeProvider:
    def __init__(self, key):
        self.key = key
        self.signing_key = key
        self.grant = SCOPES
        self.issue_bearer = True
        self.claims = {}
        self.calls = []
        self.auth = {}
        self.part = json.dumps(PART)
        self.end = sse("response.completed", response={"status": "completed"})
        self.model_unavailable = False
        self.access_denied = False
        self.refresh_denied = False
        self.refresh_count = 0
        self.revoke_status = 200
        self.revoked = []
        self.lifetime = 600
        self.client = CLIENT
        self.access = ACCESS
        self.refresh = REFRESH

    def respond(self, request):
        url = str(request.url)
        self.calls.append(url)
        if url == TOKEN_URL:
            params = parse_qs(request.content.decode())
            if params["grant_type"] == ["refresh_token"]:
                self.refresh_count += 1
                assert params == {
                    "grant_type": ["refresh_token"], "client_id": [self.client],
                    "refresh_token": [self.refresh], "resource": [RESOURCE],
                }
                if self.refresh_denied:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                self.access = ROTATED
                self.refresh = ROTATED
                return httpx.Response(200, json={
                    "access_token": self.access, "refresh_token": self.refresh,
                    "expires_in": 600, "token_type": "Bearer",
                })
            verifier = params.pop("code_verifier")[0]
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            assert self.auth["code_challenge"] == [challenge.decode().rstrip("=")]
            assert params == {
                "grant_type": ["authorization_code"], "client_id": [self.client], "code": [CODE],
                "redirect_uri": [f"{CALLBACK}/auth/callback"], "resource": [RESOURCE],
            }
            claims = {"iss": ISSUER, "aud": self.client, "sub": "fixture-user",
                      "exp": int(time.time() + 600), "nonce": self.auth["nonce"][0], **self.claims}
            tokens = {
                "id_token": jwt.encode(claims, self.signing_key, algorithm="RS256", headers={"kid": "fixture"}),
                "scope": self.grant,
            }
            if self.issue_bearer:
                tokens.update(access_token=self.access, refresh_token=self.refresh,
                              expires_in=self.lifetime, token_type="Bearer")
            return httpx.Response(200, json=tokens)
        if url == JWKS_URL:
            return httpx.Response(200, json={"keys": [{
                **json.loads(RSAAlgorithm.to_jwk(self.key.public_key())), "kid": "fixture",
            }]})
        if url == DISCOVERY_URL:
            return httpx.Response(200, json={"revocation_endpoint": REVOKE_URL})
        if url == REVOKE_URL:
            token = parse_qs(request.content.decode())
            assert token["client_id"] == [self.client] and token["token_type_hint"] == ["refresh_token"]
            self.revoked.append(token["token"][0])
            return httpx.Response(self.revoke_status)
        assert request.headers["Authorization"] == f"Bearer {self.access}"
        if self.access_denied:
            return httpx.Response(401, json={"error": {"code": "invalid_token"}})
        if url == f"{RESOURCE}/models":
            return httpx.Response(200, json={"models": [
                {"slug": "visible", "display_name": "Visible name", "visibility": "list"},
                {"slug": "hidden", "display_name": "Hidden name", "visibility": "hidden"},
            ]})
        assert url == f"{RESOURCE}/responses"
        if self.model_unavailable:
            return httpx.Response(404, json={"error": {"code": "model_not_found"}},
                                  headers={"x-request-id": "req_fixture"})
        payload = json.loads(request.content)
        assert payload["model"] == "visible"
        assert payload["store"] is False and payload["stream"] is True
        assert "80 mm long in X" in payload["input"][0]["content"]
        text = sse("response.output_text.delta", delta=self.part[:35])
        text += sse("response.output_text.delta", delta=self.part[35:])
        return httpx.Response(200, text=text + self.end, headers={"Content-Type": "text/event-stream"})


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def stack(tmp_path, key):
    provider = FakeProvider(key)
    with running_service(tmp_path / "credentials", provider) as stack:
        yield stack


@contextmanager
def running_service(directory, provider):
    store = CredentialStore(directory)
    with httpx.Client(transport=httpx.MockTransport(provider.respond)) as http:
        service = ChatGPTConnection(store, OpenAIProvider(http), f"{CALLBACK}/auth/callback")
        app = dispatch(service, GATE["X-Mirum-Access-Token"])
        with (
            TestClient(app, base_url="http://chatgpt:8765", follow_redirects=False) as api,
            TestClient(app, base_url=CALLBACK, follow_redirects=False) as browser,
        ):
            yield provider, store, api, browser


def start(api, existing=GATE, *, browser=None, registration=None):
    if registration:
        response = api.post("/reconnect", headers=existing, json={"registration": registration})
    else:
        response = api.post("/sign-in", headers=existing)
    assert response.status_code == 200
    body = response.json()
    auth = urlsplit(body["authorization_url"])
    if auth.netloc == urlsplit(CALLBACK).netloc:
        assert browser is not None and auth.path.startswith("/auth/continue/")
        launch = browser.get(auth.path)
        assert launch.status_code == 303 and launch.headers["Cache-Control"] == "no-store"
        auth = urlsplit(launch.headers["Location"])
    assert auth.netloc == "auth.openai.com" and auth.path == "/api/accounts/authorize"
    return {**GATE, SESSION_HEADER: body["handle"]}, parse_qs(auth.query)


def callback(browser, auth, **query):
    return browser.get("/auth/callback", params={"state": auth["state"][0], **query})


def connect(stack):
    provider, _, api, browser = stack
    headers, provider.auth = start(api)
    response = callback(browser, provider.auth, code=CODE, client_id=CLIENT, scope=SCOPES)
    assert response.headers["Location"] == "/auth/complete"
    assert CODE not in response.text and response.headers["Cache-Control"] == "no-store"
    return headers


def choose_model(api, headers):
    assert api.get("/models", headers=headers).json() == {
        "models": [{"slug": "visible", "display_name": "Visible name"}],
    }


def describe(api, headers, model="visible"):
    return api.post("/describe", headers=headers, json={"model": model})


def test_completed_description_and_protected_storage(stack):
    provider, store, api, browser = stack
    headers = connect(stack)
    assert provider.auth["client_id"] == ["dynamic_agent_client"]
    assert provider.auth["agent_name_hint"] == ["Mirum"]
    assert provider.auth["ext_agent_host_id"] == [store.host_id]
    assert provider.auth["code_challenge_method"] == ["S256"]
    assert provider.auth["scope"] == [SCOPES]
    status = api.get("/status", headers=headers).json()
    assert status == {"status": "connected", "error": None, "account": store.registrations()[0]["label"]}
    choose_model(api, headers)
    assert describe(api, headers).json() == {"part": PART}
    assert api.get("/status", headers=headers).json() == status
    assert provider.calls.count(f"{RESOURCE}/responses") == 1
    assert browser.get("/auth/complete").headers["Referrer-Policy"] == "no-referrer"
    assert stat.S_IMODE(store.directory.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in store.directory.iterdir())
    assert CredentialStore(store.directory).host_id == store.host_id
    record = json.loads(next(store.directory.glob("*.json")).read_text())
    assert (record["client_id"], record["access_token"], record["refresh_token"]) == (CLIENT, ACCESS, REFRESH)
    assert record["id_token"] and CODE not in json.dumps(record)


def test_identity_only_requires_explicit_reconsent(stack):
    provider, _, api, browser = stack
    provider.grant = "openid profile email"
    provider.issue_bearer = False
    headers = connect(stack)
    # Only the token exchange grant counts, even if the callback advertises full scope.
    assert api.get("/status", headers=headers).json()["status"] == "plan_disabled"
    assert api.get("/models", headers=headers).json()["error"] == "plan_disabled"
    assert describe(api, headers).json()["error"] == "plan_disabled"
    assert provider.calls == [TOKEN_URL, JWKS_URL]
    _, provider.auth = start(api, headers, browser=browser)
    assert provider.auth["client_id"] == [CLIENT]
    assert provider.auth["prompt"] == ["consent"]
    assert "agent_name_hint" not in provider.auth and provider.auth["id_token_hint"]
    provider.grant = SCOPES
    provider.issue_bearer = True
    callback(browser, provider.auth, code=CODE)
    assert api.get("/status", headers=headers).json()["status"] == "connected"


def test_decline_does_not_exchange_code(stack):
    provider, _, api, browser = stack
    headers, auth = start(api)
    assert callback(browser, auth, error="access_denied", code=CODE).status_code == 303
    assert api.get("/status", headers=headers).json() == {"status": "disconnected", "error": "consent_denied"}
    assert provider.calls == []


def test_mismatch_replay_and_other_session_isolation(stack):
    provider, _, api, browser = stack
    first, first_auth = start(api)
    second, second_auth = start(api)
    provider.auth = first_auth
    assert first[SESSION_HEADER] != second[SESSION_HEADER]
    assert first_auth["state"] != second_auth["state"]
    for params in ("state=unknown", "state=" + first_auth["state"][0] + "&state=unknown"):
        reply = browser.get(f"/auth/callback?{params}&code={CODE}&client_id={CLIENT}")
        assert reply.headers["Location"] == "/auth/failed" and CODE not in reply.text
    assert provider.calls == []
    assert api.get("/status", headers=first).json()["status"] == "pending"
    assert api.get("/status", headers=second).json()["status"] == "pending"
    assert describe(api, second).json()["error"] == "sign_in_required"
    assert callback(browser, first_auth, code=CODE, client_id=CLIENT).headers["Location"] == "/auth/complete"
    assert callback(browser, first_auth, code=CODE, client_id=CLIENT).headers["Location"] == "/auth/failed"
    assert api.get("/status", headers=first).json()["status"] == "connected"
    assert api.get("/status", headers=second).json()["status"] == "pending"
    assert api.get("/models", headers=second).json()["error"] == "sign_in_required"
    assert api.get("/models", headers={**GATE, SESSION_HEADER: first_auth["state"][0]}).status_code == 404
    assert provider.calls.count(TOKEN_URL) == 1


def test_callback_network_and_access_gate(stack):
    _, _, api, browser = stack
    headers, _ = start(api)
    assert api.get("/status", headers={SESSION_HEADER: headers[SESSION_HEADER]}).status_code == 401
    assert browser.get("/status", headers=headers).status_code == 404
    assert browser.get("/health", headers=GATE).status_code == 404
    assert describe(browser, headers).status_code == 404
    assert api.get("/auth/callback", headers=GATE).status_code == 404
    assert browser.get("/auth/callback", headers={"Host": "example.test"}).status_code == 400


@pytest.mark.parametrize("claims", [
    {"iss": "https://example.test"}, {"aud": "another_client"}, {"exp": 0}, {"nonce": "wrong"},
    {"aud": [CLIENT, "another_client"]},
])
def test_invalid_signed_identity(stack, claims):
    provider, store, api, _ = stack
    provider.claims = claims
    assert api.get("/status", headers=connect(stack)).json()["error"] == "sign_in_failed"
    assert not list(store.directory.glob("*.json"))


def test_invalid_signature(stack):
    provider, _, api, _ = stack
    provider.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert api.get("/status", headers=connect(stack)).json()["error"] == "sign_in_failed"


@pytest.mark.parametrize(("terminal", "error"), [
    (sse("response.failed", response={"error": {"code": "subscription_sharing_usage_limit_exceeded"}}),
     "usage_limit"),
    ("", "stream_incomplete"),
    (sse("response.completed", response={"status": "completed"}).rstrip(), "stream_incomplete"),
    (sse("response.incomplete", response={"status": "incomplete"}), "stream_incomplete"),
    (sse("response.failed", response={"error": {"code": "server_error"}}), "stream_failed"),
])
def test_stream_failures_discard_valid_partial_text(stack, terminal, error):
    provider, _, api, _ = stack
    provider.end = terminal
    headers = connect(stack)
    choose_model(api, headers)
    data = describe(api, headers).json()
    assert data["error"] == error and "part" not in data
    assert provider.calls.count(f"{RESOURCE}/responses") == 1


def test_model_unavailability_before_and_after_provider_call(stack):
    provider, _, api, _ = stack
    headers = connect(stack)
    choose_model(api, headers)
    assert describe(api, headers, "hidden").json() == {"error": "model_unavailable"}
    assert f"{RESOURCE}/responses" not in provider.calls
    provider.model_unavailable = True
    assert describe(api, headers).json() == {
        "error": "model_unavailable", "provider_status": 404, "request_id": "req_fixture",
    }


def test_completed_invalid_description_is_rejected(stack):
    provider, _, api, _ = stack
    provider.part = json.dumps({**PART, "width_mm": 49})
    headers = connect(stack)
    choose_model(api, headers)
    assert describe(api, headers).json() == {"error": "invalid_description", "provider_status": 200}


@pytest.mark.parametrize("change", [
    {"length_mm": "80"}, {"thickness_mm": float("nan")}, {"hole_diameter_mm": float("inf")},
    {"through_holes": 1}, {"through_holes": False}, {"hole_centers_mm": [[30, -15]] * 4},
    {"hole_centers_mm": [[30, -15], [-30, 15], [30, 15]]},
    {"hole_centers_mm": [[30, -15], [-30, 15], [30, 15], [-30, 0]]},
])
def test_exact_part_validation(change):
    with pytest.raises(ConnectionError, match="invalid_description"):
        validate_description(json.dumps({**PART, **change}))


@pytest.mark.parametrize("headers", [{"content-type": "text/event-stream"}, {}],
                         ids=["event-stream", "missing-content-type"])
def test_completion_can_supply_text_without_deltas(headers):
    output = [{"type": "message", "role": "assistant",
               "content": [{"type": "output_text", "text": json.dumps(PART)}]}]
    events = sse("response.completed", response={"status": None, "output": output})
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, content=events.encode(), headers=headers,
    ))) as http:
        assert OpenAIProvider(http).describe(ACCESS, "visible") == PART


@pytest.mark.parametrize(("media_type", "body", "expected"), [
    ("application/json", '{"output":[]}', "stream_format"),
    ("application/json", '{"error":{"code":"model_not_found"}}', "model_unavailable"),
    ("text/event-stream", "data: invalid\n\n", "stream_format"),
    ("text/event-stream", "", "stream_incomplete"),
    ("text/plain", sse("response.completed"), "stream_format"),
    (None, "", "stream_format"),
    (None, '{"output":[]}', "stream_format"),
    (None, "<!doctype html>\n" + sse("response.completed"), "stream_format"),
    (None, sse("response.output_text.delta", delta=json.dumps(PART)), "stream_incomplete"),
])
def test_stream_failure_keeps_redacted_provider_metadata(media_type, body, expected):
    headers = {"x-request-id": "req_test_stream"}
    if media_type is not None:
        headers["content-type"] = media_type
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, content=body.encode(), headers=headers,
    ))) as http, pytest.raises(ConnectionError, match=expected) as result:
        OpenAIProvider(http).describe(ACCESS, "visible")
    assert result.value.status == 200
    assert result.value.request_id == "req_test_stream"


@pytest.mark.parametrize(("failure", "expected"), [
    (httpx.ReadTimeout, "stream_timeout"),
    (httpx.RemoteProtocolError, "stream_interrupted"),
])
def test_describe_distinguishes_transport_failures(failure, expected):
    calls = []

    def interrupt(request):
        calls.append(request.method)
        raise failure("fixture private details", request=request)

    with httpx.Client(transport=httpx.MockTransport(interrupt)) as http, pytest.raises(
        ConnectionError, match=expected,
    ) as result:
        OpenAIProvider(http).describe(ACCESS, "visible")
    assert calls == ["POST"] and str(result.value) == expected


def test_reconnect_after_service_restart_requires_fresh_oauth(tmp_path, key):
    directory = tmp_path / "credentials"
    provider = FakeProvider(key)
    with running_service(directory, provider) as first:
        old_headers = connect(first)
        _, store, api, _ = first
        choose_model(api, old_headers)
        assert describe(api, old_headers).json() == {"part": PART}
        original = provider.auth
        host = store.host_id
        record_path = next(directory.glob("*.json"))
        record = json.loads(record_path.read_text())
        for field in ("email", "reauth_required", "refresh_at"):
            record.pop(field)
        record_path.write_text(json.dumps(record))

    with running_service(directory, provider) as (_, store, api, browser):
        assert store.host_id == host
        assert api.get("/status", headers=old_headers).status_code == 404
        accounts = api.get("/registrations", headers=GATE).json()["accounts"]
        assert api.get("/registrations").status_code == 401
        registration = accounts[0]["id"]
        headers, provider.auth = start(api, browser=browser, registration=registration)
        assert provider.auth["ext_agent_host_id"] == [host]
        assert provider.auth["client_id"] == [CLIENT]
        assert provider.auth["id_token_hint"] == [store.load(registration).id_token]
        for field in ("state", "nonce", "code_challenge"):
            assert provider.auth[field] != original[field]
        assert describe(api, headers).json()["error"] == "sign_in_required"
        provider.claims = {"sub": "another-account"}
        callback(browser, provider.auth, code=CODE)
        assert store.load(registration).subject == "fixture-user"
        assert api.get("/status", headers=headers).json()["error"] == "sign_in_failed"
        provider.claims = {}
        headers, provider.auth = start(api, headers, browser=browser, registration=registration)
        callback(browser, provider.auth, code=CODE)
        choose_model(api, headers)
        assert describe(api, headers).json() == {"part": PART}
        assert len(store.registrations()) == 1


def test_concurrent_refresh_rotates_once_across_browser_sessions(stack):
    provider, store, api, browser = stack
    first = connect(stack)
    second, provider.auth = start(api, browser=browser, registration=store.registrations()[0]["id"])
    callback(browser, provider.auth, code=CODE)
    choose_model(api, first)
    choose_model(api, second)
    registration = store.registrations()[0]["id"]
    store.save(replace(store.load(registration), expires_at=time.time() + 5))
    barrier = Barrier(2)

    def run(headers):
        barrier.wait(timeout=5)
        return describe(api, headers).json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run, [first, second])) == [{"part": PART}, {"part": PART}]
    assert provider.refresh_count == 1
    saved = CredentialStore(store.directory).load(registration)
    assert (saved.access_token, saved.refresh_token) == (ROTATED, ROTATED)
    assert saved.expires_at > time.time() + 60

    assert api.post("/disconnect", headers=first).json() == {"revoked": True}
    assert provider.revoked == [ROTATED]
    assert api.get("/status", headers=second).json()["status"] == "disconnected"


@pytest.mark.parametrize("refresh_denied", [False, True])
def test_revoked_access_can_reconnect_and_describe(stack, refresh_denied):
    provider, store, api, browser = stack
    if refresh_denied:
        provider.lifetime = 1
        provider.refresh_denied = True
    else:
        provider.access_denied = True
    headers = connect(stack)
    assert api.get("/models", headers=headers).json()["error"] == "sign_in_required"
    assert api.get("/status", headers=headers).json()["status"] == "sign_in_required"
    calls = list(provider.calls)
    assert api.get("/models", headers=headers).json()["error"] == "sign_in_required"
    assert provider.calls == calls
    provider.access_denied = provider.refresh_denied = False
    provider.lifetime = 600
    registration = store.registrations()[0]["id"]
    headers, provider.auth = start(api, headers, browser=browser, registration=registration)
    callback(browser, provider.auth, code=CODE)
    choose_model(api, headers)
    assert describe(api, headers).json() == {"part": PART}


def test_account_switch_retires_the_prior_handle_even_with_the_same_model(stack):
    provider, store, api, browser = stack
    first = connect(stack)
    choose_model(api, first)
    first_key = store.registrations()[0]["id"]

    provider.client = "other_client"
    provider.claims = {"sub": "second-account"}
    second, provider.auth = start(api)
    callback(browser, provider.auth, code=CODE, client_id=provider.client)
    choose_model(api, second)
    second_key = next(item["id"] for item in store.registrations() if item["id"] != first_key)

    replacement, provider.auth = start(api, first, browser=browser, registration=second_key)
    assert replacement[SESSION_HEADER] != first[SESSION_HEADER]
    assert api.get("/status", headers=first).status_code == 404
    callback(browser, provider.auth, code=CODE)
    choose_model(api, replacement)
    assert describe(api, replacement).json() == {"part": PART}
    assert describe(api, first).json() == {"error": "session_expired"}
    assert store.load(first_key).access_token == ACCESS


@pytest.mark.parametrize("status", [200, 503])
def test_disconnect_clears_only_bound_registration(stack, status):
    provider, store, api, browser = stack
    first = connect(stack)
    first_key = store.registrations()[0]["id"]

    provider.client = "other_client"
    provider.claims = {"sub": "second-account"}
    second, provider.auth = start(api)
    callback(browser, provider.auth, code=CODE, client_id=provider.client)
    choose_model(api, second)
    second_key = next(item["id"] for item in store.registrations() if item["id"] != first_key)
    other = store.load(second_key)

    provider.client = CLIENT
    provider.revoke_status = status
    assert api.post("/disconnect", headers=GATE).status_code == 404
    assert api.post("/disconnect", headers=first).json() == {"revoked": status == 200}
    assert provider.revoked == [REFRESH] * (1 if status == 200 else 3)
    assert api.get("/status", headers=first).json()["status"] == "disconnected"
    assert describe(api, first).json()["error"] == "sign_in_required"
    cleared = store.load(first_key)
    assert (cleared.access_token, cleared.refresh_token, cleared.id_token) == ("", None, "")
    assert len(store.registrations()) == 2 and cleared.client_id == CLIENT
    assert store.load(second_key) == other
    assert describe(api, second).json() == {"part": PART}


PIXEL = base64.b64encode(b"\x89PNG fixture").decode()


def completion_app():
    """The private API in front of a real provider whose upstream is a recorder."""
    from types import SimpleNamespace
    from chatgpt_connection.server import private_api
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, text=sse("response.output_text.delta", delta="ok") + sse(
            "response.completed", response={"status": "completed"}), headers={"Content-Type": "text/event-stream"})

    provider = OpenAIProvider(httpx.Client(transport=httpx.MockTransport(respond)))
    connection = SimpleNamespace(complete=lambda _handle, model, **fields: provider.complete("token", model, **fields))
    return TestClient(private_api(connection, GATE["X-Mirum-Access-Token"])), sent


def test_pictures_become_inline_images_and_text_requests_stay_plain():
    api, sent = completion_app()
    body = {"model": "visible", "prompt": "look", "instructions": "read"}
    assert api.post("/complete", json=body, headers=GATE).json() == {"text": "ok"}
    assert sent[0]["input"] == [{"role": "user", "content": "look"}]
    images = [{"mime_type": "image/png", "data": PIXEL}, {"mime_type": "image/jpeg", "data": PIXEL}]
    assert api.post("/complete", json={**body, "images": images}, headers=GATE).json() == {"text": "ok"}
    assert sent[1]["input"] == [{"role": "user", "content": [
        {"type": "input_text", "text": "look"},
        {"type": "input_image", "image_url": f"data:image/png;base64,{PIXEL}", "detail": "high"},
        {"type": "input_image", "image_url": f"data:image/jpeg;base64,{PIXEL}", "detail": "high"},
    ]}]


@pytest.mark.parametrize("image", [
    {"mime_type": "image/svg+xml", "data": PIXEL}, {"mime_type": "image/png", "data": "https://example.com/a.png"},
    {"mime_type": "image/png", "data": ""}, {"mime_type": "image/png"},
])
def test_only_inline_pictures_are_accepted(image):
    api, sent = completion_app()
    body = {"model": "visible", "prompt": "look", "instructions": "read", "images": [image]}
    assert api.post("/complete", json=body, headers=GATE).status_code == 422
    assert api.post("/complete", json={**body, "images": [{"mime_type": "image/png", "data": PIXEL}] * 13},
                    headers=GATE).status_code == 422
    assert not sent
