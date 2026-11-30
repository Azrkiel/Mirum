import json
from urllib.parse import urlsplit

import pytest
from streamlit.testing.v1 import AppTest

from frontend import chatgpt_ui

PART = {
    "length_mm": 80, "width_mm": 50, "thickness_mm": 6, "hole_diameter_mm": 6,
    "through_holes": True, "hole_centers_mm": [[-30, -15], [-30, 15], [30, -15], [30, 15]],
}
SCRIPT = """
from frontend.chatgpt_ui import render_chatgpt_connection

render_chatgpt_connection("http://chatgpt:8765", lambda: {"X-Mirum-Access-Token": "fixture"})
"""


@pytest.fixture
def panel(monkeypatch):
    class Response:
        def __init__(self, data, ok=True):
            self.data = data
            self.ok = ok

        def json(self):
            return self.data

    class Client:
        status = "pending"
        error = None
        calls = []
        trust_env = True

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            pass

        def request(self, method, url, *, headers, timeout, allow_redirects, json=None):
            assert self.trust_env is False
            assert allow_redirects is False
            path = urlsplit(url).path
            self.calls.append((method, path))
            assert headers["X-Mirum-Access-Token"] == "fixture"
            if path == "/registrations":
                return Response({"accounts": [{"id": "fixture-registration", "label": "Saved account"}]})
            if path == "/reconnect":
                assert json == {"registration": "fixture-registration"}
                self.__class__.status = "pending"
                return Response({"handle": "opaque-fixture", "authorization_url": "http://127.0.0.1/continue"})
            if path == "/disconnect":
                return Response({"revoked": False})
            if path == "/sign-in":
                return Response({"handle": "opaque-fixture", "authorization_url": "https://auth.openai.com/"})
            assert headers["X-Mirum-ChatGPT-Session"] == "opaque-fixture"
            if path == "/status":
                return Response({"status": self.status, "error": None})
            if path == "/models":
                return Response({"models": [{"slug": "slug", "display_name": "Available model"}]})
            assert path == "/describe" and json == {"model": "slug"}
            if self.error:
                return Response({"error": self.error}, ok=False)
            return Response({"part": PART})

    monkeypatch.setattr(chatgpt_ui.requests, "Session", Client)
    app = AppTest.from_string(SCRIPT).run()
    assert app.button(key="chatgpt_sign_in").label == "Sign in with ChatGPT"
    app.button(key="chatgpt_sign_in").click().run()
    return app, Client


def test_one_inference_per_click_across_reruns_and_new_session(panel):
    app, client = panel
    client.status = "connected"
    app.button(key="chatgpt_check_sign_in").click().run()
    assert app.selectbox(key="chatgpt_test_model").options == ["Available model"]
    assert app.button(key="chatgpt_describe").disabled
    app.selectbox(key="chatgpt_test_model").select("slug").run()
    assert ("POST", "/describe") not in client.calls
    app.button(key="chatgpt_describe").click().run()
    assert not app.exception
    assert "**Part description**" in [element.value for element in app.markdown]
    assert json.loads(app.json[0].value) == PART
    app.run()
    assert json.loads(app.json[0].value) == PART
    second = AppTest.from_string(SCRIPT).run()
    assert second.button(key="chatgpt_sign_in").label == "Sign in with ChatGPT"
    assert not second.json
    assert client.calls.count(("POST", "/describe")) == 1
    assert client.calls.count(("GET", "/models")) == 1


def test_identity_only_shows_explicit_plan_action(panel):
    app, client = panel
    client.status = "plan_disabled"
    app.button(key="chatgpt_check_sign_in").click().run()
    assert app.button(key="chatgpt_sign_in").label == "Enable plan usage"
    assert ("GET", "/models") not in client.calls
    assert not app.json


@pytest.mark.parametrize("error", ["usage_limit", "stream_incomplete", "model_unavailable"])
def test_failure_replaces_prior_success_without_displaying_partial_result(panel, error):
    app, client = panel
    client.status = "connected"
    app.button(key="chatgpt_check_sign_in").click().run()
    app.selectbox(key="chatgpt_test_model").select("slug").run()
    app.button(key="chatgpt_describe").click().run()
    assert app.json
    client.error = error
    app.button(key="chatgpt_describe").click().run()
    assert not app.exception
    assert not app.json
    assert app.warning[0].value == chatgpt_ui.MESSAGES[error]



def test_saved_account_reconnect_and_disconnect_controls(panel):
    app, client = panel
    client.status = "connected"
    app.run()
    app.button(key="chatgpt_disconnect").click().run()
    assert chatgpt_ui.MESSAGES["revocation_unconfirmed"] in [line.value for line in app.warning]
    assert not app.json
    assert app.selectbox(key="chatgpt_saved_account").options == ["Saved account"]
    app.button(key="chatgpt_reconnect").click().run()
    assert app.button(key="chatgpt_check_sign_in")
    client.status = "connected"
    app.button(key="chatgpt_check_sign_in").click().run()
    app.selectbox(key="chatgpt_test_model").select("slug").run()
    app.button(key="chatgpt_describe").click().run()
    assert not app.exception
    assert json.loads(app.json[0].value) == PART
