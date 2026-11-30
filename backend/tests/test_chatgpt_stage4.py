"""Stage 4 HTTP contracts with fixture inference and native artifact acceptance."""

import base64
import hashlib
import json
import logging
import os
import secrets
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import agents
import main
from backend.tests.test_chatgpt_generation import (
    ASSEMBLY,
    GATE,
    SINGLE,
    freeform,
    provider,
    reply_for,
    step_for,
)
from chatgpt_connection.server import SESSION_HEADER

GENERATION_SESSION_HEADER = "X-Mirum-Generation-Session"
CHECKED = "Design a CO2 dragster with a low wedge body"


@pytest.fixture
def client(provider, monkeypatch, tmp_path):
    monkeypatch.setattr(main.limiter, "enabled", False)
    monkeypatch.setenv("MIRUM_ACCESS_TOKEN", GATE["X-Mirum-Access-Token"])
    monkeypatch.setenv("MIRUM_ENGINEERING_DATA_DIR", str(tmp_path / "engineering"))
    with TestClient(main.app, headers=GATE) as client:
        yield client


def chatgpt_request(selection, prompt=SINGLE):
    return {"prompt": prompt, "provider": "chatgpt", "model": selection.model}


def chatgpt_headers(selection):
    return {SESSION_HEADER: selection.session}


def events(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def preview(client, body, headers):
    response = client.post("/plan", json=body, headers=headers)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["status"] == "ok", plan
    assert isinstance(plan["plan_id"], str) and plan["plan_id"]
    return response, plan


def assert_downloads(client, result):
    assert result["step"] == "complete" and result["status"] == "done", result
    assert result["assurance"] == "unverified_geometry"
    certificate = result["geometry_certificate"]
    assert certificate["passed"] is True
    for fmt, magic in (("step", b"ISO-10303-21"), ("glb", b"glTF")):
        assert result["downloads"][fmt] is True
        response = client.get(f"/download/{result['run_id']}/{fmt}")
        assert response.status_code == 200
        assert response.content.startswith(magic)
        assert hashlib.sha256(response.content).hexdigest() == certificate["artifacts"][f"{fmt}_sha256"]
        if fmt == "glb":
            assert response.content == base64.b64decode(result["glb"])


def forbid_execution(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("An invalid plan reached model dispatch or CAD execution")

    for name in ("run_rea", "run_planner", "run_critic_loop", "_execute_accepted"):
        monkeypatch.setattr(main, name, forbidden)


def test_selected_chatgpt_preview_approval_repair_and_downloads(client, provider, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    fixture, connect = provider
    selection = connect()
    fixture.repair = True
    headers = chatgpt_headers(selection)
    body = chatgpt_request(selection, ASSEMBLY)

    async def pass_fixture_lift_target(step_files, requirements):
        assert step_files and all(Path(path).read_bytes().startswith(b"ISO-10303-21")
                                  for path in step_files.values())
        assert requirements.design_targets.cl_max_min == 1.5
        return {"Cl_max": 1.6}, "Fixture lift result"

    monkeypatch.setattr(main, "_run_aero_stage", pass_fixture_lift_target)
    clarified = client.post("/clarify", json=body, headers=headers)
    assert clarified.status_code == 200
    assert clarified.json()["ambiguities"] == ["What is the hole spacing?"]
    requirements = client.post("/requirements", json=body, headers=headers)
    assert requirements.status_code == 200
    assert requirements.json()["requirements"]["primary_function"] == "Provide a mounting surface"

    preview_response, plan = preview(client, body, headers)
    assert plan["part_count"] == 2
    assert [call[2] for call in fixture.calls] == ["clarification", "requirements", "requirements", "planning"]
    response = client.post("/generate", json={**body, "plan_id": plan["plan_id"]}, headers=headers)
    progress = events(response)
    result = progress[-1]
    assert result["status"] == "done", result
    assert any(event["step"] == "machinist:plate" and event["status"] == "running" for event in progress)
    assert result["manifest"]["assembly_name"] == plan["assembly_name"]
    assert result["manifest"]["parts"] == plan["parts"]
    [preview_joint] = plan["mating_rules"]
    [built_joint] = result["manifest"]["mating_rules"]
    assert all(built_joint[key] == value for key, value in preview_joint.items())
    assert result["geometry_certificate"]["assembly_joints"]["passed"] is True
    assert result["design_verdict"]["overall"] == "pass"
    assert_downloads(client, result)

    assert Counter(stage for _, _, stage, _ in fixture.calls) == {
        "clarification": 1, "requirements": 2, "planning": 1, "classification": 2, "machinist": 3,
    }
    assert {model for _, model, _, _ in fixture.calls} == {selection.model}
    [repair] = [prompt for _, _, stage, prompt in fixture.calls if stage == "machinist" and "FAILED" in prompt]
    assert "fixture_missing_operation" in repair
    for sensitive in (selection.session, GATE["X-Mirum-Access-Token"]):
        assert sensitive not in caplog.text
        for message in (clarified, requirements, preview_response, response):
            assert sensitive not in message.text
            assert sensitive not in str(message.headers)
        assert all(sensitive not in prompt for _, _, _, prompt in fixture.calls)


def test_direct_chatgpt_generation_plans_once(client, provider):
    fixture, connect = provider
    selection = connect()
    result = events(client.post("/generate", json=chatgpt_request(selection), headers=chatgpt_headers(selection)))[-1]
    assert_downloads(client, result)
    assert [stage for _, _, stage, _ in fixture.calls] == ["requirements", "planning", "classification", "machinist"]
    assert {model for _, model, _, _ in fixture.calls} == {selection.model}


def test_invalid_plan_ids_fail_before_inference_or_cad(client, provider, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    fixture, connect = provider
    selection, other_session = connect(), connect()
    body, headers = chatgpt_request(selection), chatgpt_headers(selection)
    _, plan = preview(client, body, headers)
    approval = {**body, "plan_id": plan["plan_id"]}
    expected_calls = fixture.calls.copy()
    forbid_execution(monkeypatch)

    variants = [
        (headers, {**approval, "plan_id": secrets.token_urlsafe(32)}),
        (headers, {**approval, "prompt": SINGLE + " Round the corners."}),
        (headers, {**approval, "model": "fixture-other"}),
        (headers, {"prompt": SINGLE, "provider": "gemini", "plan_id": plan["plan_id"]}),
        (chatgpt_headers(other_session), approval),
        ({}, {**approval, "chatgpt_session": selection.session}),
        (headers, {**approval, "prompt": CHECKED}),
    ]
    response_bodies = []
    for request_headers, payload in variants:
        response = client.post("/generate", json=payload, headers=request_headers)
        assert response.status_code == 409, response.text
        assert "detail" in response.json()
        response_bodies.append(response.json())
        for secret in (plan["plan_id"], selection.session, other_session.session):
            assert secret not in response.text
            assert secret not in caplog.text
    assert all(body == response_bodies[0] for body in response_bodies)
    assert fixture.calls == expected_calls


def test_expired_plan_is_rejected(client, provider, monkeypatch):
    fixture, connect = provider
    selection = connect()
    body, headers = chatgpt_request(selection), chatgpt_headers(selection)
    monkeypatch.setattr(main, "PLAN_TTL_SECONDS", 0)
    _, plan = preview(client, body, headers)
    expected_calls = fixture.calls.copy()
    forbid_execution(monkeypatch)
    result = client.post("/generate", json={**body, "plan_id": plan["plan_id"]}, headers=headers)
    assert result.status_code == 409, result.text
    assert fixture.calls == expected_calls


def test_account_switch_retires_handle_bound_to_preview(client, provider, monkeypatch):
    fixture, connect = provider
    original, other = connect(), connect("other")
    body, headers = chatgpt_request(original), chatgpt_headers(original)
    _, plan = preview(client, body, headers)
    approval = {**body, "plan_id": plan["plan_id"]}
    expected_calls = fixture.calls.copy()

    with httpx.Client(base_url=os.environ["MIRUM_CHATGPT_URL"], headers=GATE, trust_env=False) as private:
        status = private.get("/status", headers=chatgpt_headers(other))
        registrations = private.get("/registrations")
        assert status.is_success and registrations.is_success
        [registration] = [account["id"] for account in registrations.json()["accounts"]
                          if account["label"] == status.json()["account"]]
        switch = private.post("/reconnect", headers=headers, json={"registration": registration})
        assert switch.is_success
        replacement = switch.json()["handle"]
        assert replacement != original.session

    def forbidden(*args, **kwargs):
        pytest.fail("The retired session reached CAD execution")

    monkeypatch.setattr(agents, "execute_cad_script", forbidden)
    monkeypatch.setattr(main, "_execute_accepted", forbidden)
    rejection = client.post("/generate", json=approval, headers={SESSION_HEADER: replacement})
    assert rejection.status_code == 409
    retired = events(client.post("/generate", json=approval, headers=headers))[-1]
    assert retired["provider_error"] == "session_expired"
    assert "downloads" not in retired and fixture.calls == expected_calls


@pytest.mark.parametrize(("path", "stage"), [("/clarify", "clarification"), ("/requirements", "requirements"),
                                              ("/plan", "planning"), ("/generate", "machinist")])
def test_selected_provider_failure_is_surfaced(client, provider, path, stage):
    fixture, connect = provider
    selection = connect()
    fixture.failure = stage, "invalid_token"
    result = client.post(path, json=chatgpt_request(selection), headers=chatgpt_headers(selection))
    if path == "/generate":
        failure = events(result)[-1]
        assert failure["step"] == "complete" and failure["status"] == "error"
        assert "downloads" not in failure
    else:
        assert 400 <= result.status_code < 600
        failure = result.json()
        assert "plan_id" not in failure
    assert failure["provider_error"] == "sign_in_required"
    assert selection.session not in result.text
    assert [call[2] for call in fixture.calls].count(stage) == 1


def test_checked_capability_routes_before_chatgpt_binding(client, provider, monkeypatch):
    fixture, _ = provider
    forbid_execution(monkeypatch)

    def forbidden(*args, **kwargs):
        pytest.fail("A routed prompt reached the clarifier")

    monkeypatch.setattr(main, "run_clarifier", forbidden)
    body = {"prompt": CHECKED, "provider": "chatgpt", "model": "unused"}
    route = client.post("/route", json=body).json()["route"]
    assert route["capability_id"] == "co2_dragster"
    streamed = events(client.post("/generate", json=body))
    assert len(streamed) == 1 and streamed[0]["capability_id"] == route["capability_id"]
    for path in ("/clarify", "/requirements", "/plan"):
        response = client.post(path, json=body)
        assert response.status_code == 200, response.text
        routed = response.json()
        assert routed["route"]["capability_id"] == route["capability_id"]
        assert "plan_id" not in routed
    assert fixture.calls == []


@pytest.mark.parametrize("mode", ["explicit-gemini", "legacy-approved", "legacy-direct"])
def test_gemini_and_legacy_clients_keep_existing_provider(client, provider, monkeypatch, mode):
    fixture, connect = provider
    selection = connect()
    gemini_calls = []
    body = {"prompt": SINGLE}
    headers = {}
    if mode == "explicit-gemini":
        body["provider"] = "gemini"
        headers = {GENERATION_SESSION_HEADER: secrets.token_urlsafe(32), **chatgpt_headers(selection)}

    class GeminiModel:
        def __init__(self, *, model_name, system_instruction):
            self.name = model_name

        async def generate_content_async(self, prompt, *, generation_config):
            stage = step_for(prompt)
            gemini_calls.append((stage, self.name))
            value = reply_for(stage, prompt)
            return SimpleNamespace(text=value if isinstance(value, str) else json.dumps(value))

    async def score(*args, **kwargs):
        return None

    monkeypatch.setattr(agents.genai, "GenerativeModel", GeminiModel)
    monkeypatch.setattr(agents, "_score_and_log", score)
    if mode == "legacy-direct":
        assert_downloads(client, events(client.post("/generate", json=body))[-1])
        assert [stage for stage, _ in gemini_calls] == ["requirements", "planning", "classification", "machinist"]
        assert fixture.calls == []
        return

    questions = client.post("/clarify", json=body, headers=headers)
    assert questions.json()["ambiguities"] == ["What is the hole spacing?"]
    requirements = client.post("/requirements", json=body, headers=headers)
    assert requirements.json()["status"] == "ok"
    response, plan = preview(client, body, headers)
    if mode == "legacy-approved":
        assert "HttpOnly" in response.headers["set-cookie"]
    approval = {**body, "plan_id": plan["plan_id"]}
    other_headers = {GENERATION_SESSION_HEADER: secrets.token_urlsafe(32)} if headers else {}
    other = TestClient(main.app, headers=GATE).post("/generate", json=approval, headers=other_headers)
    assert other.status_code == 409, other.text
    result = events(client.post("/generate", json=approval, headers=headers))[-1]
    assert_downloads(client, result)
    assert [stage for stage, _ in gemini_calls] == [
        "clarification", "requirements", "requirements", "planning", "classification", "machinist",
    ]
    assert fixture.calls == []
