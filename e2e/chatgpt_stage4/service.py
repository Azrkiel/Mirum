"""Start fixture services or inspect a native artifact in the fixture container."""

import hashlib
import json
import os
import socket
import sys
import time
from pathlib import Path

EVIDENCE = Path("/tmp/stage4-evidence.jsonl")
PROMPT = "Make a mounting plate with a spacer fastened on top."
QUESTION = "What is the hole spacing?"
ANSWER = "Hole centers at X ±30 mm and Y ±15 mm."
MODEL = "fixture-alternate"
PLATE = """import cadquery as cq
result = (cq.Workplane('XY').box(80, 50, 6).faces('>Z').workplane()
          .pushPoints([(-30, -15), (-30, 15), (30, -15), (30, 15)]).hole(6))
"""
SPACER = "import cadquery as cq\nresult = cq.Workplane('XY').box(10, 10, 4)"
BAD_SCRIPT = "import cadquery as cq\nresult = cq.Workplane('XY').fixture_missing_operation()"
MANIFEST = {
    "assembly_name": "fixture mount",
    "parts": [
        {"part_id": "plate", "description": "Mounting plate with four through holes", "anchor_tags": [">Z"]},
        {"part_id": "spacer", "description": "10 mm square mounting spacer", "anchor_tags": ["<Z"]},
    ],
    "mating_rules": [{
        "source_part_id": "plate", "source_anchor": ">Z",
        "target_part_id": "spacer", "target_anchor": "<Z",
        "mate_type": "FASTENED", "clearance": 0.0,
    }],
}


def record(**fields):
    with EVIDENCE.open("a", encoding="utf-8") as file:
        file.write(json.dumps(fields) + "\n")


def fixture_reply(prompt):
    if prompt.startswith("Identify missing specifications"):
        return "clarification", {"ambiguities": [QUESTION]}
    if prompt.startswith("Extract design requirements"):
        return "requirements", {"primary_function": "Provide a mounting surface"}
    if prompt.startswith("STRUCTURED REQUIREMENTS"):
        return "planning", MANIFEST
    if prompt.startswith("Classify this part"):
        return "classification", {"domain": "A", "reasoning": "Prismatic geometry", "key_params": ""}
    assert "Generate CadQuery code for this part" in prompt
    if "Part ID: plate" in prompt:
        if "FAILED" in prompt:
            assert "fixture_missing_operation" in prompt
            return "repair", PLATE
        return "machinist", BAD_SCRIPT
    assert "Part ID: spacer" in prompt
    return "machinist", SPACER


def connection():
    import httpx
    import uvicorn
    from chatgpt_connection.provider import ISSUER, PLAN_SCOPE, RESOURCE, Credentials, OpenAIProvider
    from chatgpt_connection.server import API_PORT, CALLBACK_PORT, dispatch
    from chatgpt_connection.service import ChatGPTConnection, CredentialStore

    def respond(request):
        if request.url == f"{RESOURCE}/models":
            return httpx.Response(200, json={"models": [
                {"slug": "fixture-default", "visibility": "list", "display_name": "Fixture default model"},
                {"slug": MODEL, "visibility": "list", "display_name": "Fixture alternate model"},
            ]})
        assert request.url == f"{RESOURCE}/responses"
        body = json.loads(request.content)
        assert body["stream"] is True and body["store"] is False
        prompt = body["input"][0]["content"]
        stage, value = fixture_reply(prompt)
        record(stage=stage, model=body["model"], answer_used=ANSWER in prompt)
        text = value if isinstance(value, str) else json.dumps(value)
        output_delta = {"type": "response.output_text.delta", "delta": text}
        completed = {"type": "response.completed", "response": {"status": "completed"}}
        return httpx.Response(
            200, text=f"data: {json.dumps(output_delta)}\n\ndata: {json.dumps(completed)}\n\n",
            headers={"Content-Type": "text/event-stream"},
        )

    class FixtureProvider(OpenAIProvider):
        def exchange(self, *, client_id, code, verifier, nonce, redirect_uri):
            assert client_id == "fixture-account" and code == "fixture-code"
            return Credentials(
                client_id, ISSUER, "fixture-account", "", "fixture-token", None, (PLAN_SCOPE,),
                time.time() + 3600,
            )

    callback_port = os.environ.get("MIRUM_FIXTURE_CALLBACK_PORT", str(CALLBACK_PORT))
    redirect = f"http://127.0.0.1:{callback_port}/auth/callback"
    store = CredentialStore(Path("/tmp/stage4-chatgpt"))
    with httpx.Client(transport=httpx.MockTransport(respond)) as client, socket.socket() as api, socket.socket() as callback:
        service = ChatGPTConnection(store, FixtureProvider(client), redirect)
        for listener, port in ((api, API_PORT), (callback, CALLBACK_PORT)):
            listener.bind(("0.0.0.0", port))
        app = dispatch(service, os.environ["MIRUM_ACCESS_TOKEN"])
        uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False)).run(sockets=[api, callback])


def backend():
    assert "GEMINI_API_KEY_HEAVY" not in os.environ
    assert "GEMINI_API_KEY_PRO" not in os.environ
    import google.generativeai
    import google.genai
    import uvicorn

    def forbid_google(*args, **kwargs):
        record(google_call=True)
        raise AssertionError("Fixture smoke reached a Google model client")

    google.generativeai.GenerativeModel = forbid_google
    google.genai.Client = forbid_google
    from main import app
    record(gemini_keys_unset=True)

    async def observe(scope, receive, send):
        path = scope.get("path")
        if path not in {"/plan", "/generate"}:
            await app(scope, receive, send)
            return

        async def observe_body(message):
            if message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                if path == "/plan" and chunk:
                    data = json.loads(chunk)
                    record(preview={key: data.get(key) for key in ("assembly_name", "parts", "mating_rules")})
                if path == "/generate":
                    for line in chunk.splitlines():
                        if line.startswith(b"data: "):
                            event = json.loads(line[6:])
                            if event.get("step") == "complete":
                                keys = ("status", "run_id", "downloads", "manifest", "geometry_certificate", "assurance")
                                record(complete={key: event.get(key) for key in keys})
            await send(message)

        await app(scope, receive, observe_body)

    uvicorn.run(observe, host="0.0.0.0", port=8000)


def inspect_step(run_id):
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from artifacts import artifact_path

    path = artifact_path(run_id, "step")
    shape = cq.importers.importStep(str(path)).val()
    bbox = shape.BoundingBox()
    holes = [
        BRepAdaptor_Surface(face.wrapped).Cylinder()
        for face in shape.Faces()
        if face.geomType() == "CYLINDER"
    ]
    print(json.dumps({
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "solid_count": len(shape.Solids()),
        "bounds": [bbox.xlen, bbox.ylen, bbox.zlen],
        "hole_radii": [hole.Radius() for hole in holes],
        "hole_centers": [[hole.Location().X(), hole.Location().Y()] for hole in holes],
    }))


if __name__ == "__main__":
    if sys.argv[1] == "backend":
        backend()
    elif sys.argv[1] == "connection":
        connection()
    elif sys.argv[1] == "inspect-step":
        inspect_step(sys.argv[2])
    else:
        raise SystemExit("Use backend, connection or inspect-step")
