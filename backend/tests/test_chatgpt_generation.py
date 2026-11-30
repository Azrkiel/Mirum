"""Stage 3 fixture provider through the private service and native CAD pipeline."""

import asyncio
import base64
import hashlib
import json
import math
import os
import socket
import threading
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from starlette.datastructures import QueryParams

import agents
import classifier
import compiler
import evaluation
import main
from chatgpt_connection.provider import ISSUER, PLAN_SCOPE, RESOURCE, Credentials, OpenAIProvider
from chatgpt_connection.server import SESSION_HEADER, private_api
from chatgpt_connection.service import ChatGPTConnection, CredentialStore
from generation_provider import ChatGPTGenerationError, ChatGPTSelection

GATE = {"X-Mirum-Access-Token": "offline-fixture-gate"}
SINGLE = "Make an 80 by 50 by 6 mm mounting plate with four 6 mm through holes."
ASSEMBLY = "Make a mounting plate with a spacer fastened on top. Check the lift target."
PLATE = (
    "import cadquery as cq\n"
    "result = (cq.Workplane('XY').box(80, 50, 6).faces('>Z').workplane()\n"
    "          .pushPoints([(-30, -15), (-30, 15), (30, -15), (30, 15)]).hole(6))"
)
SPACER = "import cadquery as cq\nresult = cq.Workplane('XY').box(10, 10, 4)"
BAD_SCRIPT = "import cadquery as cq\nresult = cq.Workplane('XY').fixture_missing_operation()"
CLASSIFICATION = {"domain": "A", "reasoning": "Prismatic geometry", "key_params": ""}


def manifest(assembly):
    parts = [{"part_id": "plate", "description": "Mounting plate with four through holes",
              "anchor_tags": [">Z"]}]
    mates = []
    if assembly:
        parts.append({"part_id": "spacer", "description": "10 mm square mounting spacer",
                      "anchor_tags": ["<Z"]})
        mates.append({"source_part_id": "plate", "source_anchor": ">Z",
                      "target_part_id": "spacer", "target_anchor": "<Z",
                      "mate_type": "FASTENED", "clearance": 0.0})
    return {"assembly_name": "mount", "parts": parts, "mating_rules": mates}


def step_for(prompt):
    for prefix, stage in (
        ("Identify missing specifications", "clarification"),
        ("Extract design requirements", "requirements"),
        ("STRUCTURED REQUIREMENTS", "planning"),
        ("Classify this part", "classification"),
        ("EXISTING ASSEMBLY", "refinement"),
    ):
        if prompt.startswith(prefix):
            return stage
    assert "Generate CadQuery code for this part" in prompt
    return "machinist"


def reply_for(stage, prompt):
    if stage == "clarification":
        return {"ambiguities": ["What is the hole spacing?"]}
    if stage == "requirements":
        reqs = {"primary_function": "Provide a mounting surface"}
        if "Check the lift target." in prompt:
            reqs["design_targets"] = {"cl_max_min": 1.5}
        return reqs
    if stage == "planning":
        return manifest(ASSEMBLY in prompt)
    if stage == "classification":
        return CLASSIFICATION
    if stage == "refinement":
        return {"modified_parts": ["spacer"],
                "updated_descriptions": {"spacer": "Wider 12 mm square mounting spacer"}}
    if "Part ID: plate" in prompt:
        return PLATE.replace("box(80, 50, 6)", "box(80, 50, 7)") if "REFINEMENT REQUIRED" in prompt else PLATE
    return SPACER.replace("box(10, 10, 4)", "box(12, 12, 4)") if "Wider" in prompt else SPACER


def sse(kind, **fields):
    return f"data: {json.dumps({'type': kind, **fields})}\n\n"


class InterruptedStream(httpx.SyncByteStream):
    def __iter__(self):
        yield sse("response.output_text.delta", delta=PLATE).encode()
        raise httpx.RemoteProtocolError("fixture details must never reach the caller")


class FixtureProvider(OpenAIProvider):
    """OAuth exchange and upstream HTTP are fixtures. Responses parsing is real."""

    def __init__(self):
        super().__init__(httpx.Client(transport=httpx.MockTransport(self.respond)))
        self.calls = []
        self.failure = None
        self.repair = False
        self.barrier_stage = None
        self.barrier = threading.Barrier(2, timeout=10)

    def exchange(self, *, client_id, code, verifier, nonce, redirect_uri):
        scopes = () if client_id == "identity-only" else (PLAN_SCOPE,)
        return Credentials(client_id, ISSUER, client_id, "", client_id, None, scopes, time.time() + 600)

    def respond(self, request):
        account = request.headers["Authorization"].removeprefix("Bearer ")
        model = f"fixture-{account}"
        if request.url == f"{RESOURCE}/models":
            return httpx.Response(200, json={"models": [
                {"slug": model, "visibility": "list", "display_name": "Fixture model"},
            ]})
        assert request.url == f"{RESOURCE}/responses"
        payload = json.loads(request.content)
        assert payload["model"] == model
        assert payload["store"] is False and payload["stream"] is True
        prompt = payload["input"][0]["content"]
        stage = step_for(prompt)
        self.calls.append((account, model, stage, prompt))
        assert ("Return only a JSON object matching this schema" in payload["instructions"]) == (
            stage != "machinist"
        )
        # Pair the first two requests to prove they were dispatched concurrently.
        if stage == self.barrier_stage and sum(call[2] == stage for call in self.calls) <= 2:
            self.barrier.wait()
        if self.failure and self.failure[0] == stage:
            code = self.failure[1]
            if code == "stream_interrupted":
                return httpx.Response(200, stream=InterruptedStream(),
                                      headers={"Content-Type": "text/event-stream"})
            if code in ("stream_incomplete", "response_refused"):
                body = sse("response.output_text.delta", delta=PLATE)
                if code == "stream_incomplete":
                    body += sse("response.completed")
                else:
                    body += sse("response.refusal.done", refusal="fixture refusal")
                    body += sse("response.completed", response={"status": "completed"})
                return httpx.Response(200, text=body, headers={"Content-Type": "text/event-stream"})
            if code == "invalid_output":
                value = {"ambiguities": [123]} if stage == "clarification" else {"parts": []}
            else:
                status = {"invalid_token": 401, "model_not_found": 404}.get(code, 200)
                if status != 200:
                    return httpx.Response(status, json={"error": {"code": code}})
                return httpx.Response(200, text=sse("response.failed", response={"error": {"code": code}}),
                                      headers={"Content-Type": "text/event-stream"})
        elif self.repair and stage == "machinist" and "Part ID: plate" in prompt and "FAILED" not in prompt:
            value = BAD_SCRIPT
        else:
            value = reply_for(stage, prompt)

        # Exercise delta accumulation for scripts and final-only structured messages.
        if isinstance(value, str):
            body = sse("response.output_text.delta", delta=value[:30])
            body += sse("response.output_text.delta", delta=value[30:])
            body += sse("response.completed", response={"status": "completed"})
        else:
            output = [{"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": json.dumps(value)},
            ]}]
            body = sse("response.completed", response={"status": "completed", "output": output})
        return httpx.Response(200, text=body, headers={"Content-Type": "text/event-stream"})


@pytest.fixture
def freeform(monkeypatch, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    # Preserve native execution while isolating its scratch and accepted artifacts.
    for module in (agents, compiler, main):
        monkeypatch.setattr(module, "_WORK_DIR", work)
    monkeypatch.setattr(agents, "_TMP_PARTS_DIR", work / "parts")
    monkeypatch.setattr(main.artifacts, "_RUNS_DIR", tmp_path / "artifacts")
    monkeypatch.setattr(agents, "_MACHINIST_SEMAPHORE", asyncio.Semaphore(3))
    monkeypatch.setattr(agents.config, "CRITIC_MAX_RETRIES", 2)

    monkeypatch.delenv("GEMINI_API_KEY_HEAVY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_PRO", raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("ChatGPT generation reached Gemini or scheduled background scoring")

    monkeypatch.setattr(agents.genai, "GenerativeModel", forbidden)
    monkeypatch.setattr(classifier.genai, "GenerativeModel", forbidden)
    monkeypatch.setattr(evaluation.genai, "GenerativeModel", forbidden)
    monkeypatch.setattr(evaluation, "compute_lvm_score", forbidden)
    monkeypatch.setattr(agents, "_score_and_log", forbidden)
    return work


@pytest.fixture
def provider(freeform, monkeypatch, tmp_path):
    fixture = FixtureProvider()
    service = ChatGPTConnection(CredentialStore(tmp_path / "connection"), fixture,
                                "http://127.0.0.1:1455/auth/callback")
    monkeypatch.setenv("MIRUM_ACCESS_TOKEN", GATE["X-Mirum-Access-Token"])
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setenv("MIRUM_CHATGPT_URL", url)
        server = uvicorn.Server(uvicorn.Config(
            private_api(service, GATE["X-Mirum-Access-Token"]), lifespan="off", access_log=False, ws="none",
        ))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started

            def connect(account="primary", *, load_models=True):
                sign_in = service.start(None)
                query = parse_qs(urlsplit(sign_in["authorization_url"]).query)
                assert service.callback(QueryParams({
                    "state": query["state"][0], "code": "fixture", "client_id": account,
                }))
                handle = sign_in["handle"]
                if load_models:
                    catalog = service.models(handle)
                    assert catalog[0]["slug"] == f"fixture-{account}"
                return ChatGPTSelection(model=f"fixture-{account}", session=handle)

            yield fixture, connect
        finally:
            server.should_exit = True
            thread.join(timeout=12)
            fixture.http.close()
            assert not thread.is_alive()


async def generate(prompt, selection):
    return [json.loads(event[6:]) async for event in main._pipeline(prompt, selection=selection)]


def assert_artifacts(result):
    assert result["status"] == "done", result
    assert result["geometry_certificate"]["passed"] is True
    assert result["assurance"] == "unverified_geometry"
    assert {"step", "glb"} <= result["downloads"].keys()
    glb = main.artifacts.artifact_path(result["run_id"], "glb").read_bytes()
    step = main.artifacts.artifact_path(result["run_id"], "step").read_bytes()
    assert glb.startswith(b"glTF") and glb == base64.b64decode(result["glb"])
    assert step.startswith(b"ISO-10303-21")
    assert result["geometry_certificate"]["artifacts"]["step_sha256"] == hashlib.sha256(step).hexdigest()
    return step


@pytest.mark.asyncio
async def test_selected_model_reaches_preview_assembly_repair_and_closure(provider, monkeypatch):
    fixture, connect = provider
    selection = connect()
    fixture.repair = True
    fixture.barrier_stage = "classification"
    aero_reports = iter([{"Cl_max": 1.0}, {"Cl_max": 1.6}])

    async def aero_stage(step_files, requirements):
        # Fixture the optional polar solver only. It receives the native STEPs
        # exported by the initial and refined model builds.
        assert all(Path(path).read_bytes().startswith(b"ISO-10303-21") for path in step_files.values())
        return next(aero_reports), None

    monkeypatch.setattr(main, "_run_aero_stage", aero_stage)
    assert await main.run_clarifier(ASSEMBLY, selection=selection) == ["What is the hole spacing?"]
    result = (await generate(ASSEMBLY, selection))[-1]
    assert_artifacts(result)
    assert result["design_verdict"]["overall"] == "pass"
    assert result["design_verdict"]["iterations_used"] == 1
    assert result["geometry_certificate"]["assembly_joints"]["passed"] is True
    assert "box(12, 12, 4)" in result["scripts"]["spacer"]
    assert {model for _, model, _, _ in fixture.calls} == {selection.model}
    assert Counter(stage for _, _, stage, _ in fixture.calls) == {
        "clarification": 1, "requirements": 1, "planning": 1, "classification": 3,
        "machinist": 4, "refinement": 1,
    }
    repair = next(prompt for _, _, stage, prompt in fixture.calls
                  if stage == "machinist" and "FAILED" in prompt)
    assert "fixture_missing_operation" in repair


@pytest.mark.asyncio
async def test_simultaneous_accounts_keep_selections_and_deliver_single_parts(provider, tmp_path):
    fixture, connect = provider
    primary, other = connect(), connect("other")
    fixture.barrier_stage = "requirements"
    results = await asyncio.gather(generate(SINGLE, primary), generate(SINGLE, other))
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    for index, result in enumerate(results):
        step_path = tmp_path / f"delivered-{index}.step"
        step_path.write_bytes(assert_artifacts(result[-1]))
        shape = cq.importers.importStep(str(step_path)).val()
        bounds = shape.BoundingBox()
        assert (bounds.xlen, bounds.ylen, bounds.zlen) == pytest.approx((80, 50, 6))
        holes = [BRepAdaptor_Surface(face.wrapped).Cylinder()
                 for face in shape.Faces() if face.geomType() == "CYLINDER"]
        assert len(holes) == 4 and all(hole.Radius() == pytest.approx(3) for hole in holes)
        centers = {(round(hole.Location().X()), round(hole.Location().Y())) for hole in holes}
        assert centers == {(-30, -15), (-30, 15), (30, -15), (30, 15)}
        assert shape.Volume() == pytest.approx((80 * 50 - 4 * math.pi * 3**2) * 6)
    assert results[0][-1]["run_id"] != results[1][-1]["run_id"]
    assert Counter((account, model) for account, model, _, _ in fixture.calls) == {
        ("primary", primary.model): 4, ("other", other.model): 4,
    }


@pytest.mark.asyncio
async def test_invalid_session_or_model_and_missing_plan_fail_before_inference(provider):
    fixture, connect = provider
    primary, other = connect(), connect("other")
    identity = connect("identity-only", load_models=False)
    cases = [
        (ChatGPTSelection(model=primary.model, session="invalid"), "session_expired"),
        (ChatGPTSelection(model=other.model, session=primary.session), "model_unavailable"),
        (identity, "plan_disabled"),
    ]
    for selection, code in cases:
        result = (await generate(SINGLE, selection))[-1]
        assert result["provider_error"] == code and result["status"] == "error"
    assert fixture.calls == []


def test_private_completion_route_requires_access_gate(provider):
    fixture, connect = provider
    selection = connect()
    with httpx.Client(trust_env=False) as client:
        response = client.post(
            os.environ["MIRUM_CHATGPT_URL"] + "/complete",
            headers={SESSION_HEADER: selection.session},
            json={"model": selection.model, "prompt": "fixture prompt", "instructions": "fixture instructions"},
        )
    assert response.status_code == 401
    assert response.json() == {"error": "access_denied"}
    assert fixture.calls == []


@pytest.mark.parametrize(("upstream", "expected"), [
    ("invalid_token", "sign_in_required"),
    ("chatpass_v2_scope_not_authorized", "plan_disabled"),
    ("model_not_found", "model_unavailable"),
    ("subscription_sharing_usage_limit_exceeded", "usage_limit"),
    ("invalid_output", "invalid_output"),
])
@pytest.mark.asyncio
async def test_clarification_surfaces_provider_errors(provider, upstream, expected):
    fixture, connect = provider
    fixture.failure = "clarification", upstream
    with pytest.raises(ChatGPTGenerationError) as exc:
        await main.run_clarifier(SINGLE, selection=connect())
    assert exc.value.code == expected
    assert len(fixture.calls) == 1


@pytest.mark.parametrize("code", ["stream_interrupted", "stream_incomplete", "response_refused"])
@pytest.mark.asyncio
async def test_uncompleted_cadquery_never_reaches_script_checks_or_artifacts(
    provider, monkeypatch, tmp_path, code,
):
    fixture, connect = provider
    fixture.failure = "machinist", code

    def forbidden(*args, **kwargs):
        pytest.fail("A partial response reached CAD execution or artifact acceptance")

    monkeypatch.setattr(agents, "execute_cad_script", forbidden)
    monkeypatch.setattr(main, "_execute_accepted", forbidden)
    monkeypatch.setattr(main.artifacts, "publish", forbidden)
    events = await generate(SINGLE, connect())
    assert events[-1]["provider_error"] == code
    assert events[-1]["status"] == "error"
    assert "fixture details" not in events[-1]["message"]
    assert not any(event["step"] == "script" or "script" in event or "downloads" in event
                   for event in events)
    assert not (tmp_path / "artifacts").exists()
    assert Counter(stage for _, _, stage, _ in fixture.calls)["machinist"] == 1


@pytest.mark.parametrize(("step", "code", "expected", "calls"), [
    ("requirements", "invalid_token", "sign_in_required", ["requirements"]),
    ("planning", "invalid_output", "invalid_output", ["requirements", "planning"]),
])
@pytest.mark.asyncio
async def test_planning_stops_on_provider_failure_or_invalid_manifest(provider, step, code, expected, calls):
    fixture, connect = provider
    fixture.failure = step, code
    events = await generate(SINGLE, connect())
    assert events[-1]["provider_error"] == expected
    assert [stage for _, _, stage, _ in fixture.calls] == calls


@pytest.mark.asyncio
async def test_single_part_closure_rebuild_uses_selected_model(provider, monkeypatch):
    fixture, connect = provider
    selection = connect()
    aero_reports = iter([{"Cl_max": 1.0}, {"Cl_max": 1.6}])

    async def aero_stage(step_files, requirements):
        return next(aero_reports), None

    monkeypatch.setattr(main, "_run_aero_stage", aero_stage)
    result = (await generate(f"{SINGLE} Check the lift target.", selection))[-1]
    assert_artifacts(result)
    assert result["design_verdict"]["overall"] == "pass"
    assert result["geometry_certificate"]["bounding_box"]["z_mm"] == pytest.approx(7)
    assert {model for _, model, _, _ in fixture.calls} == {selection.model}
    assert [stage for _, _, stage, _ in fixture.calls] == [
        "requirements", "planning", "classification", "machinist", "classification", "machinist",
    ]


@pytest.mark.asyncio
async def test_refinement_provider_failure_is_not_swallowed(provider, monkeypatch):
    fixture, connect = provider
    fixture.failure = "refinement", "subscription_sharing_usage_limit_exceeded"

    async def aero_stage(step_files, requirements):
        return {"Cl_max": 1.0}, None

    monkeypatch.setattr(main, "_run_aero_stage", aero_stage)
    events = await generate(ASSEMBLY, connect())
    assert events[-2]["step"] == "verdict" and events[-2]["status"] == "error"
    assert events[-1]["provider_error"] == "usage_limit"
    assert "downloads" not in events[-1]


@pytest.mark.asyncio
async def test_deterministic_routes_and_classifier_shortcut_make_no_provider_calls(provider):
    fixture, _ = provider
    selection = ChatGPTSelection(model="unused", session="unused")
    routed = await generate("Design a CO2 dragster with a low wedge body", selection)
    assert [event["step"] for event in routed] == ["route"]
    assert (await classifier.classify_part("De Laval nozzle", selection=selection))["domain"] == "F"
    assert fixture.calls == []


@pytest.mark.asyncio
async def test_explicit_gemini_retains_generation_and_background_scoring(freeform, monkeypatch):
    model_steps = []
    scoring = []

    class GeminiModel:
        def __init__(self, *, model_name, system_instruction):
            self.model_name = model_name

        async def generate_content_async(self, prompt, *, generation_config):
            stage = step_for(prompt)
            model_steps.append((stage, self.model_name))
            value = reply_for(stage, prompt)
            return SimpleNamespace(text=value if isinstance(value, str) else json.dumps(value))

    async def score(prompt, code, part_id):
        scoring.append(part_id)

    monkeypatch.setattr(agents.genai, "GenerativeModel", GeminiModel)
    monkeypatch.setattr(classifier.genai, "GenerativeModel", GeminiModel)
    monkeypatch.setattr(agents, "_score_and_log", score)
    monkeypatch.delenv("MIRUM_CHATGPT_URL", raising=False)
    result = (await generate(SINGLE, "gemini"))[-1]
    await asyncio.sleep(0)  # drain the scoring task
    assert_artifacts(result)
    assert [stage for stage, _ in model_steps] == ["requirements", "planning", "classification", "machinist"]
    assert scoring == ["plate"]
