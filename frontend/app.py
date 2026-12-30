"""
Text-to-CAD Streamlit Frontend.

Form-based UI with prompt input, CadQuery code viewer, and 3D model viewer.
"""

import base64
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

import requests
import streamlit as st
import streamlit.components.v1 as components
from streamlit_ace import st_ace

from chatgpt_ui import ConnectedAccount, SESSION_HEADER, account_headers, render_chatgpt_connection
from client_ip import client_ip_headers
from workspace import apply_workspace, empty_state, page_header, render_navigation, section_header

st.set_page_config(page_title="Design workspace", layout="wide", initial_sidebar_state="expanded")
apply_workspace()

BACKEND_URL = os.environ.get("BACKEND_URL", "http://backend:8000")
# Public deployments set MIRUM_ACCESS_GATE=1 and the backend MIRUM_ACCESS_TOKEN.
# The visitor types the token; it is never baked into this public frontend.
ACCESS_GATE = os.environ.get("MIRUM_ACCESS_GATE", "") == "1"
LOCAL_ACCESS_TOKEN = "" if ACCESS_GATE else os.environ.get("MIRUM_LOCAL_ACCESS_TOKEN", "")


def _auth_headers() -> dict:
    token = st.session_state.get("access_token", "") or LOCAL_ACCESS_TOKEN
    headers = {"X-Mirum-Access-Token": token} if token else {}
    headers.update(client_ip_headers())  # visitor address, for per-visitor rate limits
    return headers


@dataclass(frozen=True)
class GenerationSelection:
    account: ConnectedAccount
    references: tuple = ()  # attached files: {"reference_id", "role"}
    answers: tuple = ()  # with files only: {"question", "answer"}, kept apart because a question can hold a file's words

    def payload(self, prompt: str) -> dict:
        body = {"prompt": prompt, "provider": "chatgpt", "model": self.account.model}
        if self.references:
            body["references"] = list(self.references)
            if self.answers:
                body["answers"] = list(self.answers)
        return body

    def headers(self) -> dict:
        return {**_auth_headers(), SESSION_HEADER: self.account.handle}

    def connection_is_current(self, account: ConnectedAccount | None) -> bool:
        return account is not None and account.binding == self.account.binding

    def label(self) -> str:
        return f"ChatGPT · {self.account.model_name}"


def _generation_client() -> requests.Session:
    client = requests.Session()
    client.trust_env = False
    return client


STEP_LABELS = {
    "references": "Reading attached files",
    "planner": "Planning blueprint",
    "assembler": "Compiling assembly",
    "export": "Exporting .glb",
    "script": "CadQuery code captured",
    "complete": "Model ready",
}

# ── Session State ───────────────────────────────────────────
for key, default in [
    ("script_code", ""),
    ("glb_bytes", None),
    ("status", "Ready"),
    ("script_version", 0),
    ("generation_prompt", ""),
    ("show_plan", False),
    ("pending_plan", None),
    ("pending_prompt", ""),
    ("pending_selection", None),
    ("pending_clarifications", []),
    ("parameters", {}),
    ("last_manifest", None),   # T2-08: for refinement
    ("last_scripts", {}),      # T2-08: for refinement
    ("run_struct", False),
    ("run_aero", False),       # Phase 3: opt-in XFOIL polar
    ("aero_report", None),     # Phase 3: PolarReport dict from /generate complete event
    ("aero_plots", None),      # T2-16: cached {cl_alpha, cd_alpha, cp_dist} base64 PNGs
    ("xfoil_pdf_bytes", None),      # PDF-04: cached PDF bytes for "Download XFOIL Results"
    ("geometry_certificate", None),  # G-05: GeometryCertificate dict from /generate
    ("verification", None),    # {"degraded": bool, "parts": {part_id: CheckReport payload}}
    ("run_id", ""),            # artifact store id for CAD downloads
    ("downloads", {}),         # {"step": True, "glb": True}
    ("bom", None),             # bill of materials for assemblies
    ("assurance", None),       # U7b: checked_design | unverified_geometry
    ("struct_report", None),         # Phase 6: StructuralReport dict from /generate complete event
    ("reference_comparison", None),  # delivered model measured against the user's own 3D file
]:
    if key not in st.session_state:
        st.session_state[key] = default


# ── Helpers ─────────────────────────────────────────────────

def _step_label(step: str) -> str:
    if step in STEP_LABELS:
        return STEP_LABELS[step]
    if step.startswith("machinist:"):
        return f"Building '{step.split(':', 1)[1]}'"
    return step


def _icon(status: str) -> str:
    return {"running": "[Running]", "done": "[Done]", "error": "[Failed]"}.get(status, "[Pending]")


_VIEWER_TEMPLATE = """<!doctype html>
<html><head>
<meta charset="utf-8">
<style>
  html, body { margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: #0e1725; }
  #renderCanvas { width: 100%; height: 100%; display: block; outline: none; touch-action: none; }
</style>
<script src="__VIEWER_ASSETS__/babylon.js"></script>
<script src="__VIEWER_ASSETS__/babylonjs.loaders.min.js"></script>
<script src="__VIEWER_ASSETS__/babylonjs.materials.min.js"></script>
</head><body>
<canvas id="renderCanvas"></canvas>
<script>
(async () => {
  const canvas = document.getElementById("renderCanvas");
  let engine, scene, camera, ground, gridMat;
  let loadedMeshes = [];
  let modelBounds = null;

  async function initEngine() {
    try {
      if (BABYLON.WebGPUEngine && (await BABYLON.WebGPUEngine.IsSupportedAsync)) {
        const e = new BABYLON.WebGPUEngine(canvas, { antialias: true });
        await e.initAsync();
        return e;
      }
    } catch (err) {
      console.warn("WebGPU init failed, falling back to WebGL2:", err);
    }
    return new BABYLON.Engine(canvas, true, { preserveDrawingBuffer: true, stencil: true });
  }

  function createGround(s) {
    const g = BABYLON.MeshBuilder.CreateGround("ground", { width: 50, height: 50 }, s);
    const m = new BABYLON.GridMaterial("grid", s);
    m.majorUnitFrequency = 10;
    m.minorUnitVisibility = 0.45;
    m.gridRatio = 1;
    m.mainColor = new BABYLON.Color3(0.06, 0.09, 0.15);
    m.lineColor = new BABYLON.Color3(0.18, 0.26, 0.38);
    m.opacity = 0.98;
    g.material = m;
    return [g, m];
  }

  function buildScene() {
    const s = new BABYLON.Scene(engine);
    s.clearColor = BABYLON.Color4.FromHexString("#0e1725ff");
    camera = new BABYLON.ArcRotateCamera(
      "cam", -Math.PI / 3, Math.PI / 3, 10, BABYLON.Vector3.Zero(), s
    );
    camera.attachControl(canvas, true);
    camera.wheelDeltaPercentage = 0.01;
    camera.panningSensibility = 50;
    new BABYLON.HemisphericLight("hemi", new BABYLON.Vector3(0, 1, 0), s);
    [ground, gridMat] = createGround(s);
    return s;
  }

  function fitCameraToModel() {
    if (!modelBounds) return;
    const size = modelBounds.max.subtract(modelBounds.min);
    const span = Math.max(size.x, size.y, size.z, 0.001);
    const sphereRadius = Math.max(size.length() * 0.5, 0.0005);
    const aspect = Math.max(engine.getRenderWidth(), 1) / Math.max(engine.getRenderHeight(), 1);
    // Account for the limiting FOV: vertical on wide screens, horizontal on
    // narrow screens. A bounding sphere fits for every orbit orientation.
    camera.fovMode = BABYLON.Camera.FOVMODE_VERTICAL_FIXED;
    const halfVertical = camera.fov * 0.5;
    const halfHorizontal = Math.atan(Math.tan(halfVertical) * aspect);
    camera.setTarget(modelBounds.min.add(modelBounds.max).scale(0.5));
    camera.radius = sphereRadius * 1.15 / Math.sin(Math.min(halfVertical, halfHorizontal));
    camera.minZ = Math.max(span / 10000, 0.000001);
    camera.maxZ = Math.max(span * 100, camera.radius * 4, 10);
    camera.lowerRadiusLimit = span * 0.05;
    camera.upperRadiusLimit = Math.max(span * 100, camera.radius * 4);
  }

  async function updateViewer(blob) {
    for (const m of loadedMeshes) m.dispose(false, true);
    loadedMeshes = [];
    const url = URL.createObjectURL(blob);
    try {
      const before = new Set(scene.meshes);
      await BABYLON.SceneLoader.AppendAsync("", url, scene, null, ".glb");
      loadedMeshes = scene.meshes.filter(m => !before.has(m) && m !== ground);
    } finally {
      URL.revokeObjectURL(url);
    }
    for (const m of loadedMeshes) {
      const pbr = new BABYLON.PBRMaterial("pbr_" + m.name, scene);
      pbr.albedoColor = new BABYLON.Color3(0.65, 0.76, 0.96);
      // A fully metallic surface is nearly black without an environment map.
      pbr.metallic = 0.05;
      pbr.roughness = 0.55;
      m.material = pbr;
    }
    // Dispose ground before framing — getWorldExtends ignores setEnabled(false), so
    // a hidden 50x50 ground would still dominate the bounding box and push the camera out.
    ground.dispose();
    gridMat.dispose();
    // Keep the deliberately tilted CAD camera. Babylon's default-camera
    // replacement resets it to a front view, making flat plates look edge-on.
    for (const m of loadedMeshes) m.computeWorldMatrix(true);
    const bounds = scene.getWorldExtends();
    modelBounds = bounds;
    const size = bounds.max.subtract(bounds.min);
    const span = Math.max(size.x, size.y, size.z, 0.001);
    camera.alpha = -Math.PI / 3;
    camera.beta = Math.PI / 3;
    fitCameraToModel();
    [ground, gridMat] = createGround(scene);
    // Do not slice through geometry centered on the origin.
    ground.position.y = bounds.min.y - span * 0.05;
    ground.scaling.x = span * 0.04;
    ground.scaling.z = span * 0.04;
  }

  engine = await initEngine();
  scene = buildScene();
  engine.runRenderLoop(() => scene.render());
  window.addEventListener("resize", () => {
    engine.resize();
    fitCameraToModel();
  });

  const b64 = "__GLB_B64__";
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const blob = new Blob([bytes], { type: "model/gltf-binary" });
  await updateViewer(blob);
})();
</script>
</body></html>"""


def render_glb_viewer(glb_bytes: bytes, height: int = 500) -> None:
    assert isinstance(height, int) and 100 <= height <= 2000
    # Streamlit's general static handler serves JavaScript as text/plain.
    # The component handler serves this bundled library with the script MIME type.
    assets = components.declare_component(
        "babylon_assets", path=str(Path(__file__).resolve().parent / "static" / "babylon"),
    )
    b64 = base64.b64encode(glb_bytes).decode("ascii")
    html = _VIEWER_TEMPLATE.replace("__GLB_B64__", b64).replace("__VIEWER_ASSETS__", f"component/{assets.name}")
    components.html(html, height=height + 20)


def _progress_md(steps: list[dict]) -> str:
    lines = []
    for s in steps:
        if s["step"] == "complete":
            continue
        icon = _icon(s["status"])
        label = _step_label(s["step"])
        detail = s.get("detail", "")
        line = f"{icon} **{label}**"
        if detail and s["status"] != "done":
            line += f"  \n&nbsp;&nbsp;&nbsp;&nbsp;_{detail}_"
        lines.append(line)
    return "\n\n".join(lines)


def apply_route(ev: dict, prompt: str) -> bool:
    """Queue the checked-design target for a `route` event and rerun. False when it names none."""
    from route_labels import route_target
    target = route_target(ev, prompt)
    if not target:
        return False
    st.session_state.pending_workflow = target["workflow"]
    if target["capability_id"]:
        st.session_state.pending_v1 = {"capability_id": target["capability_id"],
                                       "prompt": target["prompt"]}
    st.session_state.route_notice = target["notice"]
    st.rerun()
    return True


def fetch_route(prompt: str) -> dict | str | None:
    """Ask the backend's provider-free router before any provider call.

    Returns the `route` event for a checked capability, None when the router answers that the prompt
    matches no checked capability (the labelled LLM fallback may proceed), or the string "unavailable"
    when the router could not answer (error, rate limit, timeout, malformed reply). Unavailable fails
    closed: the caller must not fall through to /clarify or /plan, which would spend provider calls on
    a prompt that may belong to a checked capability.
    """
    try:
        resp = requests.post(
            f"{BACKEND_URL}/route",
            headers=_auth_headers(),
            json={"prompt": prompt},
            timeout=15,
        )
        if resp.status_code != 200:
            return "unavailable"
        body = resp.json()
        if not isinstance(body, dict) or "route" not in body:
            return "unavailable"
        ev = body["route"]
        if ev is None:
            return None
        return ev if isinstance(ev, dict) else "unavailable"
    except Exception:
        return "unavailable"


def stream_pipeline(prompt: str, progress_ph, selection: GenerationSelection, plan_id: str,
                    confirmed_dimensions: list[str] | None = None, *, study_attempt: str | None = None) -> str | None:
    """Stream SSE events from /generate, updating session state."""
    steps, idx = [], {}
    script_code, glb_bytes = "", None
    error_message = ""
    error_detail = ""
    verification = None
    run_id = ""
    downloads: dict = {}
    bom = None
    terminal_done = False
    assurance = None
    staged_manifest = staged_scripts = None
    from_files = False
    params = {}
    aero_report = None
    struct_report = None  # Phase 6: structural & flight-envelope report
    reference_comparison = None
    geometry_cert = None  # G-05: geometry certificate
    # Frozen study requests must not inherit the operator's ordinary analysis toggles.
    run_aero = study_attempt is None and bool(st.session_state.get("run_aero", False))
    run_struct = study_attempt is None and bool(st.session_state.get("run_struct", False))

    try:
        with _generation_client() as client, client.post(
            f"{BACKEND_URL}/generate",
            headers={**selection.headers(), **({"X-Mirum-Study-Attempt": study_attempt} if study_attempt else {})},
            json={**selection.payload(prompt), "plan_id": plan_id,
                  "run_aero": run_aero, "run_struct": run_struct,
                  **({"confirmed_dimensions": confirmed_dimensions} if confirmed_dimensions else {})},
            allow_redirects=False,
            stream=True,
            timeout=300,
        ) as resp:
            if resp.status_code != 200:
                try:
                    data = resp.json()
                    detail = data.get("detail") if isinstance(data, dict) else None
                except ValueError:
                    detail = None
                st.session_state.status = f"Error (HTTP {resp.status_code})"
                st.error(detail if isinstance(detail, str) else "Generation failed.")
                return

            st.session_state.status = "Generating..."

            for raw in resp.iter_lines(decode_unicode=True):
                if not raw or not raw.startswith("data: "):
                    continue
                ev = json.loads(raw[6:])
                if (not isinstance(ev, dict)
                        or not isinstance(ev.get("step"), str) or not ev["step"]
                        or not isinstance(ev.get("status"), str) or not ev["status"]):
                    raise ValueError("Invalid pipeline event envelope")
                step, status = ev["step"], ev["status"]

                if step == "route":
                    if study_attempt:
                        raise ValueError("Study generation cannot follow a route")
                    if apply_route(ev, prompt):
                        return
                    continue

                if step == "complete":
                    if status == "done":
                        try:
                            glb_bytes = base64.b64decode(ev.get("glb", ""), validate=True)
                            terminal_done = bool(glb_bytes)
                        except (ValueError, TypeError):
                            error_message = "Backend returned invalid model data."
                            glb_bytes = None
                        params = ev.get("parameters", {})
                        aero_report = ev.get("aero_report")  # Phase 3
                        struct_report = ev.get("struct_report")  # Phase 6
                        geometry_cert = ev.get("geometry_certificate")  # G-05
                        verification = ev.get("verification")
                        run_id = ev.get("run_id", "") or ""
                        downloads = ev.get("downloads", {}) or {}
                        bom = ev.get("bom")
                        assurance = ev.get("assurance")
                        reference_comparison = ev.get("reference_comparison")
                        if isinstance(geometry_cert, dict) and geometry_cert.get("scope") == "structural_solid_set_v1":
                            import hashlib
                            if (geometry_cert.get("passed") is not True
                                    or geometry_cert.get("engineering_certified") is not False
                                    or not isinstance(geometry_cert.get("artifacts"), dict)
                                    or geometry_cert["artifacts"].get("glb_sha256") != hashlib.sha256(glb_bytes or b"").hexdigest()):
                                raise ValueError("Generation evidence does not match the delivered model")
                        # T2-08: store manifest for refinement
                        if ev.get("manifest"):
                            staged_manifest = ev["manifest"]
                            from_files = isinstance(ev.get("references"), dict)
                        if ev.get("scripts"):
                            staged_scripts = ev["scripts"]
                    elif status == "error":
                        error_message = ev.get("message", "")
                        error_detail = ev.get("detail", "")
                    script_code = ev.get("script", script_code)
                    continue
                if step == "script" and status == "done":
                    script_code = ev.get("detail", "")

                if step in idx:
                    steps[idx[step]] = ev
                else:
                    idx[step] = len(steps)
                    steps.append(ev)
                progress_ph.markdown(_progress_md(steps))

    except requests.ConnectionError:
        st.session_state.status = "Connection error"
        st.error("Could not connect to backend. Is it running?")
        return
    except requests.Timeout:
        st.session_state.status = "Timeout"
        st.error("Request timed out.")
        return

    except (requests.RequestException, ValueError, TypeError):
        error_message = "The response was invalid or interrupted before completion."

    has_error = bool(error_message) or any(s["status"] == "error" for s in steps)
    if has_error or not terminal_done:
        # A failed or truncated attempt must not destroy the last accepted view.
        message = error_message or ("Generation failed." if has_error else "Generation ended without a complete model.")
        st.session_state.status = "Error: generation failed"
        # Plain sentence, no code fences: the payload used to carry generated
        # code containing ``` which terminated an outer fence early.
        st.error(message)
        if error_detail:
            with st.expander("Technical detail (for debugging)"):
                st.code(error_detail, language="text")
        if script_code:
            with st.expander("Last generated script"):
                st.code(script_code, language="python")
        progress_ph.markdown(_progress_md(steps))
        return

    if staged_manifest is not None:
        st.session_state.last_manifest = staged_manifest
        st.session_state.last_from_files = from_files
    if staged_scripts is not None:
        st.session_state.last_scripts = staged_scripts
    st.session_state.script_code = script_code
    st.session_state.glb_bytes = glb_bytes
    st.session_state.parameters = params
    st.session_state.aero_report = aero_report  # Phase 3
    st.session_state.struct_report = struct_report  # Phase 6
    st.session_state.aero_plots = None          # T2-16: reset so plots are re-fetched
    st.session_state.xfoil_pdf_bytes = None    # PDF-04: reset so PDF is re-fetched
    st.session_state.geometry_certificate = geometry_cert  # G-05
    st.session_state.verification = verification
    st.session_state.run_id = run_id
    st.session_state.downloads = downloads
    st.session_state.bom = bom
    st.session_state.assurance = assurance
    st.session_state.reference_comparison = reference_comparison
    if script_code:
        st.session_state.script_version += 1

    has_error = any(s["status"] == "error" for s in steps)
    if has_error:
        err = next(s for s in steps if s["status"] == "error")
        st.session_state.status = f"Error: {_step_label(err['step'])}"
        if error_message:
            st.error(
                f"CadQuery compilation failed:\n\n```\n{error_message}\n```"
            )
        progress_ph.markdown(_progress_md(steps))
    else:
        st.session_state.status = "Ready"
        progress_ph.empty()
        return run_id


def run_script(script: str) -> None:
    """Execute CadQuery code via the /run endpoint."""
    st.session_state.status = "Running..."
    try:
        data = requests.post(
            f"{BACKEND_URL}/run", json={"script": script}, timeout=120,
            headers=_auth_headers(),
        ).json()
        if not isinstance(data, dict):
            raise ValueError("Invalid manual-run response envelope")
        if data.get("status") == "error":
            st.session_state.status = "Run failed"
            st.error(f"Script execution failed:\n\n```\n{data.get('detail', 'Unknown error')}\n```")
            return
        if data.get("status") != "ok":
            raise ValueError("Manual run did not report terminal success")
        glb_b64 = data.get("glb")
        if not glb_b64:
            st.session_state.status = "Run failed"
            st.error(
                f"Script returned no geometry. Backend response:\n\n```\n{data.get('detail', data)}\n```"
            )
            return
        decoded = base64.b64decode(glb_b64, validate=True)
        if not decoded:
            raise ValueError("Empty manual-run model")
        # Only current, hash-bound structural evidence may follow an edit.
        certificate = data.get("geometry_certificate")
        if certificate is not None:
            import hashlib
            if (not isinstance(certificate, dict) or certificate.get("passed") is not True
                    or certificate.get("scope") != "structural_solid_set_v1"
                    or certificate.get("engineering_certified") is not False
                    or not isinstance(certificate.get("artifacts"), dict)
                    or certificate["artifacts"].get("glb_sha256") != hashlib.sha256(decoded).hexdigest()):
                raise ValueError("Manual-run evidence does not match the delivered model")
        st.session_state.glb_bytes = decoded
        st.session_state.script_code = script
        st.session_state.geometry_certificate = certificate
        st.session_state.struct_report = None
        # The edited script's geometry is not in the artifact store: the STEP
        # on offer would be the previous model's, and its report/BOM are stale.
        st.session_state.verification = None
        st.session_state.run_id = ""
        st.session_state.downloads = {}
        st.session_state.bom = None
        st.session_state.parameters = {}
        st.session_state.last_manifest = None
        st.session_state.last_scripts = {}
        st.session_state.pending_plan = None
        st.session_state.show_plan = False
        # Manual script re-run changes geometry — clear stale aero data so the
        # PerformanceCard doesn't show a polar that doesn't match the new model.
        st.session_state.aero_report = None
        st.session_state.aero_plots = None
        st.session_state.xfoil_pdf_bytes = None  # PDF-04
        st.session_state.status = "Ready"
    except requests.ConnectionError:
        st.session_state.status = "Connection error"
        st.error("Could not connect to backend.")
    except requests.Timeout:
        st.session_state.status = "Timeout"
        st.error("Script execution timed out.")
    except (requests.RequestException, ValueError, TypeError):
        st.session_state.status = "Run failed"
        st.error("The backend returned an invalid or interrupted model response.")


def _fetch_generation_preview(
    endpoint: str, prompt: str, selection: GenerationSelection, timeout: int, *, study: bool = False,
    study_attempt: str | None = None,
) -> dict | None:
    try:
        with _generation_client() as client:
            response = client.post(
                f"{BACKEND_URL}/{endpoint}",
                headers={**selection.headers(), **({"X-Mirum-Study-Attempt": study_attempt}
                                                    if study and study_attempt else {})},
                json=selection.payload(prompt),
                allow_redirects=False,
                timeout=timeout,
            )
        data = response.json()
    except requests.Timeout:
        st.error("The backend did not respond in time.")
        return None
    except (requests.RequestException, ValueError):
        st.error("Could not load the generation preview from the backend.")
        return None

    if not isinstance(data, dict):
        st.error("The backend returned an invalid generation preview.")
        return None
    if response.status_code != 200 or data.get("status") == "error":
        detail = data.get("detail")
        if response.status_code == 409 and selection.references and not data.get("provider_error"):
            from reference_files_ui import forget_uploads
            forget_uploads()
        st.error(detail if isinstance(detail, str) else "Could not load the generation preview.")
        return None
    if "route" in data and study:
        # A frozen study slot must not switch workflow; the caller records preview_failed.
        st.error("This study prompt matched a checked capability, so the slot cannot run.")
        return None
    if isinstance(data.get("route"), dict):
        if not apply_route(data["route"], prompt):
            st.error("This request matched a checked capability this page cannot open. Please reload.")
        return None
    return data


def fetch_clarifications(prompt: str, selection: GenerationSelection) -> list[str] | None:
    """Return zero or more clarifications, or None after an error or a route."""
    data = _fetch_generation_preview("clarify", prompt, selection, timeout=155)
    if data is None:
        return None
    questions = data.get("ambiguities")
    if not isinstance(questions, list) or any(not isinstance(q, str) for q in questions):
        st.error("The backend returned invalid clarification questions.")
        return None
    return questions


def fetch_plan(prompt: str, selection: GenerationSelection, *, study: bool = False,
               study_attempt: str | None = None) -> dict | None:
    data = _fetch_generation_preview("plan", prompt, selection, timeout=310, study=study,
                                     study_attempt=study_attempt)
    if data is None:
        return None
    if data.get("status") == "ok" and isinstance(data.get("plan_id"), str) and data["plan_id"]:
        return data
    st.error("The backend did not return a plan that can be approved.")
    return None


def _clear_generation_preview() -> None:
    st.session_state.pending_selection = None
    st.session_state.pending_prompt = ""
    st.session_state.pending_plan = None
    st.session_state.pending_clarifications = []
    st.session_state.show_plan = False


def _save_generation_prompt() -> None:
    st.session_state.generation_prompt = st.session_state._generation_prompt_input


def _preview_generation(prompt: str, selection: GenerationSelection, progress_ph) -> None:
    plan = fetch_plan(prompt, selection)
    if plan is None:
        return
    from reference_files_ui import needs_review
    if plan["is_single_part"] and not needs_review(plan):
        stream_pipeline(prompt, progress_ph, selection, plan["plan_id"])
    else:
        st.session_state.pending_selection = selection
        st.session_state.pending_prompt = prompt
        st.session_state.pending_plan = plan
        st.session_state.show_plan = True
        st.rerun()


def render_plan_review(plan: dict, *, study=False) -> bool:
    """Show the assembly plan for user review. Returns True if user approves."""
    st.subheader(f"{'Part' if plan['is_single_part'] else 'Assembly'} plan — {plan['assembly_name']}")
    st.caption(f"{plan['part_count']} part(s) · {'Single part' if plan['is_single_part'] else 'Assembly'}")

    if not plan["is_single_part"]:
        st.markdown("**Parts to generate:**")
        for p in plan["parts"]:
            st.markdown(f"- **{p['part_id']}** — _{p['description'][:120]}_")

        st.markdown("**Mating rules:**")
        for r in plan["mating_rules"]:
            if r["source_part_id"] == r["target_part_id"]:
                continue  # skip self-referencing
            mate = r.get("mate_type") or "translation"
            src = f"{r['source_part_id']}@{r['source_anchor']}"
            tgt = f"{r['target_part_id']}@{r['target_anchor']}"
            st.markdown(f"- `{src}` ↔ `{tgt}` · **{mate}**")

    if isinstance(plan.get("references"), dict):
        from reference_files_ui import render_review
        st.session_state.confirmed_dimensions = render_review(plan["references"])

    col_ok, col_cancel = st.columns([1, 1])
    with col_ok:
        _approve = "Generate part" if plan["is_single_part"] else "Generate assembly"
        if st.button(_approve, type="primary", use_container_width=True, key="study_approve" if study else "plan_approve"):
            return True
    with col_cancel:
        if st.button("Cancel", use_container_width=True, key="study_cancel" if study else "plan_cancel"):
            if study:
                st.session_state.study_cancelled = True
                return False
            _clear_generation_preview()
            st.rerun()
    return False


# ── T2-16: Aerodynamic PerformanceCard ─────────────────────

def _fetch_aero_plots(report: dict) -> dict | None:
    """POST to /analysis/plots and return {cl_alpha, cd_alpha, cp_dist} or None."""
    naca_code = report.get("naca_code", "0012")
    reynolds = float(report.get("reynolds") or 1_000_000.0)
    mach = float(report.get("mach") or 0.0)
    n_crit = float(report.get("n_crit") or 9.0)
    # Use 60% of stall alpha as the design point for the Cp plot
    stall_alpha = report.get("stall_alpha")
    design_alpha = round(stall_alpha * 0.60, 1) if stall_alpha else 4.0
    design_alpha = max(-5.0, min(design_alpha, 20.0))  # clamp
    try:
        resp = requests.post(
            f"{BACKEND_URL}/analysis/plots",
            headers=_auth_headers(),
            json={
                "naca_code": naca_code,
                "polar": report,
                "design_alpha": design_alpha,
                "reynolds": reynolds,
                "mach": mach,
                "n_crit": n_crit,
            },
            timeout=30,
        )
        data = resp.json()
        if data.get("status") == "ok":
            return data
        st.warning(f"Polar plot generation failed: {data.get('detail', '')}")
    except requests.ConnectionError:
        st.warning("Could not reach backend for polar plots.")
    except Exception as _e:
        st.warning(f"Polar plot request failed: {_e}")
    return None


def _fetch_xfoil_pdf(report: dict) -> bytes | None:
    """POST to /analysis/pdf and return raw PDF bytes, or None on failure.

    Uses the same request body as _fetch_aero_plots so the server generates
    a fresh set of charts and assembles the PDF in one round-trip.
    """
    naca_code = report.get("naca_code", "0012")
    reynolds = float(report.get("reynolds") or 1_000_000.0)
    mach = float(report.get("mach") or 0.0)
    n_crit = float(report.get("n_crit") or 9.0)
    stall_alpha = report.get("stall_alpha")
    design_alpha = round(stall_alpha * 0.60, 1) if stall_alpha else 4.0
    design_alpha = max(-5.0, min(design_alpha, 20.0))
    try:
        resp = requests.post(
            f"{BACKEND_URL}/analysis/pdf",
            headers=_auth_headers(),
            json={
                "naca_code": naca_code,
                "polar": report,
                "design_alpha": design_alpha,
                "reynolds": reynolds,
                "mach": mach,
                "n_crit": n_crit,
            },
            timeout=45,
        )
        if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("application/pdf"):
            return resp.content
        st.warning(f"PDF generation failed (HTTP {resp.status_code})")
    except requests.ConnectionError:
        st.warning("Could not reach backend for PDF export.")
    except Exception as _e:
        st.warning(f"PDF request failed: {_e}")
    return None


def _fetch_artifact(run_id: str, fmt: str) -> bytes | None:
    """Pull a generated CAD file from the backend artifact store."""
    try:
        resp = requests.get(
            f"{BACKEND_URL}/download/{run_id}/{fmt}",
            headers=_auth_headers(),
            timeout=60,
        )
        if resp.status_code == 200:
            return resp.content
        st.warning(f"{fmt.upper()} unavailable (HTTP {resp.status_code}).")
    except requests.RequestException:
        st.warning(f"Could not fetch {fmt.upper()}.")
    return None


# STEP first and labelled for its use: it is the format SolidWorks / NX /
# Onshape import as real B-rep geometry. GLB is a mesh for the viewer.
_FORMAT_LABELS: dict[str, tuple[str, str]] = {
    "step": ("Download STEP", "B-rep solid - opens in SolidWorks, NX, Onshape, Fusion, CAM"),
    "glb":  ("Download GLB",  "Mesh - web viewer format"),
}


def _render_download_row(key_suffix: str) -> None:
    """One download control per format the run actually produced."""
    run_id = st.session_state.get("run_id") or ""
    downloads = st.session_state.get("downloads") or {}
    offered = [f for f in ("step", "glb") if downloads.get(f)]

    if not run_id or not offered:
        # Fall back to the in-memory GLB; say plainly that no CAD file exists
        # for this model (e.g. after a manual script re-run).
        if st.session_state.get("glb_bytes"):
            st.download_button(
                "Download .glb (mesh)",
                st.session_state.glb_bytes,
                "assembly.glb",
                "model/gltf-binary",
                key=f"glb_fallback_{key_suffix}",
            )
            st.caption(
                "No STEP is stored for this model - only mesh output is "
                "available. Mesh files import as un-editable bodies in CAD."
            )
        return

    cols = st.columns(len(offered))
    for col, fmt in zip(cols, offered):
        label, help_text = _FORMAT_LABELS[fmt]
        with col:
            if fmt == "glb" and st.session_state.get("glb_bytes"):
                st.download_button(
                    label, st.session_state.glb_bytes, "assembly.glb",
                    "model/gltf-binary", key=f"dl_{fmt}_{key_suffix}",
                    help=help_text, use_container_width=True,
                )
            elif st.button(label, key=f"fetch_{fmt}_{key_suffix}", help=help_text,
                           use_container_width=True):
                blob = _fetch_artifact(run_id, fmt)
                if blob:
                    st.download_button(
                        f"Save {fmt.upper()}", blob, f"assembly.{fmt}",
                        key=f"save_{fmt}_{key_suffix}", use_container_width=True,
                    )
    if not downloads.get("step"):
        st.caption("STEP export is unavailable for this run - the CAD-native format is missing.")


_CHECK_LABELS: dict[str, str] = {
    "compile": "Script executes",
    "export": "Exports to STEP",
    "cert": "Solid is topologically valid",
    "dimensions": "Dimensions match the request",
    "g2": "Surface continuity (G2)",
    "curvature": "Curvature (no unintended saddles)",
}


def _render_verification_card(verification: dict | None) -> None:
    """Show per-part verification failures (dimension-vs-spec, certificate).

    The payload only lists parts that compiled but failed a check; an empty or
    non-degraded payload renders nothing.
    """
    if not isinstance(verification, dict) or not verification.get("degraded"):
        return
    parts = verification.get("parts") or {}
    st.warning(
        "**Delivered with warnings.** The geometry was produced, but at least "
        "one part did not pass every verification check. Review before manufacturing."
    )
    with st.expander("Verification detail", expanded=True):
        for pid, rep in parts.items():
            st.markdown(f"**{pid}**")
            for check in (rep or {}).get("checks") or []:
                label = _CHECK_LABELS.get(check.get("name", ""), check.get("name", ""))
                if check.get("skipped"):
                    st.markdown(f"- not checked: {label}")
                elif check.get("passed"):
                    st.markdown(f"- passed: {label}")
                else:
                    st.markdown(f"- **FAILED: {label}**")
                    for msg in (check.get("failures") or [])[:4]:
                        st.code(str(msg), language="text")


def _render_bom(bom: dict | None) -> None:
    """Bill of materials - the parts list an engineer expects for an assembly."""
    if not isinstance(bom, dict) or not bom.get("lines"):
        return
    st.markdown("#### Bill of materials")
    rows = [
        {
            "Item": i + 1,
            "Part": line.get("part_id", ""),
            "Qty": line.get("quantity", 1),
            "Material": line.get("material") or "-",
            "Mass (g)": (
                f"{line['mass_g']:.1f}" if isinstance(line.get("mass_g"), (int, float))
                else "-"
            ),
            "Description": (line.get("description") or "")[:80],
        }
        for i, line in enumerate(bom["lines"])
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)
    total = bom.get("total_mass_g")
    if isinstance(total, (int, float)):
        st.caption(f"{bom.get('total_parts')} part(s), total mass {total:.1f} g")
    st.download_button("Download BOM (CSV)", bom.get("csv", ""), "bom.csv",
                       "text/csv", key="bom_csv")


def _render_geometry_cert_card(cert: dict) -> None:
    """Render a collapsible geometry certificate card.

    Shows pass/fail status, volume, surface area, mass (if available),
    and per-check details in a Streamlit expander.
    """
    passed = cert.get("passed") is True
    label = f"Structural Geometry Checks — {'Passed' if passed else 'Failed'}"

    with st.expander(label, expanded=not passed):
        st.caption("Kernel/topology checks only — not engineering certification, GD&T, manufacturing tolerance or physical-safety verification.")
        # Key metrics row
        col1, col2, col3 = st.columns(3)
        with col1:
            vol = cert.get("volume_mm3")
            st.metric("Volume", f"{vol:,.1f} mm³" if vol is not None else "—")
        with col2:
            sa = cert.get("surface_area_mm2")
            st.metric("Surface Area", f"{sa:,.1f} mm²" if sa is not None else "—")
        with col3:
            mass_g = cert.get("mass_g")
            mat = cert.get("material", "")
            if mass_g is not None:
                st.metric("Mass", f"{mass_g:,.2f} g", delta=mat or None)
            else:
                st.metric("Mass", "—")

        # Bounding box
        bb = cert.get("bounding_box")
        if bb:
            st.caption(
                f"Bounding box: {bb.get('x_mm', 0):.1f} × "
                f"{bb.get('y_mm', 0):.1f} × "
                f"{bb.get('z_mm', 0):.1f} mm"
            )

        # Per-check table
        checks = cert.get("checks", {})
        if checks:
            check_labels = {
                "volume_positive": "Volume > 0",
                "surface_area_positive": "Surface area > 0",
                "no_degenerate_faces": "No degenerate faces",
                "bounding_box_finite": "Bounding box finite",
                "brep_valid": "BRep topology valid",
                "is_solid": "Shape is solid",
            }
            rows = []
            for key, value in checks.items():
                label_text = check_labels.get(key, key.replace("_", " ").capitalize())
                rows.append(f"- {'Passed' if value is True else 'Failed'}: {label_text}")
            st.markdown("\n".join(rows))

        # Failures
        failures = cert.get("failures", [])
        if failures:
            st.error("**Failures:**\n" + "\n".join(f"- {f}" for f in failures))

        # Multi-part note
        if cert.get("part_count", 1) > 1:
            st.caption(f"Final positioned assembly; {cert['part_count']} planned components")


def _render_structural_card(report: dict) -> None:
    """Render the Flight-Envelope (V-n) + Structural-Margins cards.

    Sources every value from the StructuralReport dict shipped on the /generate
    `complete` event (Phase 6); renders nothing extra when fields are absent.
    """
    st.markdown("### Flight envelope")
    try:
        from vn_diagram import vn_diagram_figure
        fig = vn_diagram_figure(report)
        st.pyplot(fig, use_container_width=True)
        import matplotlib.pyplot as _plt
        _plt.close(fig)
    except Exception:
        st.caption("_V-n diagram unavailable_")

    st.markdown("### Structural margins")
    passed = bool(report.get("passed"))
    st.markdown(("**PASS**" if passed else "**FAIL**")
                + f" — material **{report.get('material', '—')}**")

    bms = report.get("bending_margin_of_safety")
    sms = report.get("shear_margin_of_safety")
    c1, c2 = st.columns(2)
    c1.metric("Bending MS", f"{bms:+.3f}" if bms is not None else "—",
              delta="ok" if report.get("bending_passed") else "fail")
    c2.metric("Shear MS", f"{sms:+.3f}" if sms is not None else "—",
              delta="ok" if report.get("shear_passed") else "fail")

    rbm = report.get("root_bending_moment_nm")
    rsf = report.get("root_shear_force_n")
    c3, c4 = st.columns(2)
    c3.metric("Root bending", f"{rbm / 1e3:,.1f} kN·m" if rbm is not None else "—")
    c4.metric("Root shear", f"{rsf / 1e3:,.1f} kN" if rsf is not None else "—")

    nup = report.get("n_ultimate_pos")
    vne = report.get("v_ne_ms")
    c5, c6 = st.columns(2)
    c5.metric("n ultimate +", f"{nup:.2f}" if nup is not None else "—")
    c6.metric("V_NE", f"{vne:.0f} m/s" if vne is not None else "—")

    warnings = report.get("warnings") or []
    if warnings:
        st.caption("Warnings: " + "; ".join(str(w) for w in warnings))


def _render_performance_card(report: dict) -> None:
    """Render the aerodynamic PerformanceCard into the current Streamlit column.

    Shows four key metrics, then three matplotlib polar charts (Cl, Cd, Cp)
    fetched from /analysis/plots, and a CSV download button.
    """
    naca = report.get("naca_code", "?")
    Re = float(report.get("reynolds") or 0)
    Cl_max = report.get("Cl_max")
    stall_alpha = report.get("stall_alpha")

    st.markdown("### Aerodynamic performance")

    m1, m2 = st.columns(2)
    m1.metric("Airfoil", f"NACA {naca}")
    m2.metric("Re", f"{Re / 1e6:.2f}M" if Re else "n/a")
    m3, m4 = st.columns(2)
    m3.metric("Cl_max",
              f"{Cl_max:.3f}" if Cl_max is not None else "n/a")
    m4.metric("Stall α",
              f"{stall_alpha:.1f}°" if stall_alpha is not None else "n/a")

    st.markdown("---")

    # Fetch (or retrieve cached) plot images.
    # aero_plots is None → not yet fetched; False → fetch failed (sentinel to
    # prevent re-fetching on every Streamlit interaction); dict → success.
    plots = st.session_state.get("aero_plots")
    if plots is None:
        with st.spinner("Generating charts…"):
            plots = _fetch_aero_plots(report)
            # Store False as a failure sentinel so we don't retry on every
            # subsequent interaction (which would hang for 30 s each time).
            st.session_state.aero_plots = plots if plots is not None else False

    if plots:
        cl_b64 = plots.get("cl_alpha")
        cd_b64 = plots.get("cd_alpha")
        cp_b64 = plots.get("cp_dist")

        if cl_b64:
            st.image(base64.b64decode(cl_b64), use_container_width=True)
        if cd_b64:
            st.image(base64.b64decode(cd_b64), use_container_width=True)
        if cp_b64:
            st.image(base64.b64decode(cp_b64), use_container_width=True)
        else:
            st.caption("_Cp distribution unavailable (XFOIL not found)_")
    elif plots is False:
        st.caption("_Charts unavailable — backend returned an error_")
    else:
        st.caption("_Charts unavailable_")

    # CSV download
    import pandas as _pd
    alpha_vals = report.get("alpha", [])
    if alpha_vals:
        polar_df = _pd.DataFrame({
            "α (deg)": alpha_vals,
            "Cl": report.get("Cl", []),
            "Cd": report.get("Cd", []),
            "Cm": report.get("Cm", []),
            "L/D": report.get("L_D", []),
        }).set_index("α (deg)")
        st.download_button(
            "Download polar CSV",
            polar_df.to_csv().encode("utf-8"),
            f"polar_naca{naca}.csv",
            "text/csv",
            key="polar_csv_download",
        )

    # PDF download — click-triggered fetch, sentinel False on failure (not None)
    re_val = float(report.get("reynolds") or 0)
    pdf_cached = st.session_state.get("xfoil_pdf_bytes")  # None=unfetched, False=failed, bytes=ready

    if pdf_cached is False:
        st.caption("_PDF unavailable — backend returned an error_")
        if st.button("Retry PDF", key="xfoil_pdf_retry"):
            st.session_state.xfoil_pdf_bytes = None
            st.rerun()
    elif pdf_cached is None:
        if st.button("Generate PDF report", key="xfoil_pdf_generate"):
            with st.spinner("Building PDF report… (~10s)"):
                pdf_bytes = _fetch_xfoil_pdf(report)
                # Store False as failure sentinel so we don't retry on every rerun
                st.session_state.xfoil_pdf_bytes = pdf_bytes if pdf_bytes else False
            st.rerun()
    else:
        st.download_button(
            "Download XFOIL report",
            pdf_cached,
            f"naca{naca}_{re_val:.0e}.pdf",
            "application/pdf",
            key="xfoil_pdf_download",
        )


# ── Access gate (public deployments) ────────────────────────
if ACCESS_GATE and not st.session_state.get("access_token"):
    st.markdown("**Access token**")
    entered = st.text_input("Access token", type="password", label_visibility="collapsed")
    if entered:
        try:
            # Generous timeout: a stopped backend machine cold-starts on demand.
            ok = requests.get(f"{BACKEND_URL}/auth/check",
                              headers={"X-Mirum-Access-Token": entered, **client_ip_headers()}, timeout=90).status_code == 200
        except requests.RequestException:
            ok = False
        if ok:
            st.session_state.access_token = entered
            st.rerun()
        st.error("Invalid access token, or the backend is still starting. Try again in a moment.")
    st.stop()

# ── ChatGPT connection ──────────────────────────────────────
# The only way to use AI in Mirum: each person signs in with their own ChatGPT account and uses their own plan.
chatgpt_url = os.environ.get("MIRUM_CHATGPT_URL")
chatgpt_account = render_chatgpt_connection(chatgpt_url, _auth_headers) if chatgpt_url else None
hosted = ACCESS_GATE or bool(os.environ.get("FLY_APP_NAME"))


def _ai_headers() -> dict:
    """Headers for pages whose AI drafts use the signed-in account and its selected model."""
    return {**_auth_headers(), **account_headers(chatgpt_account)}


def _sign_in_notice() -> str:
    if chatgpt_url:
        return "Sign in or reconnect in the ChatGPT connection panel."
    if hosted:
        return ("AI generation uses your own ChatGPT account, which works only when Mirum runs on your own computer. "
                "The checked designs in the menu work here without it.")
    return "Start Mirum with its ChatGPT connection to sign in. The README shows how."


# ── Workspace ───────────────────────────────────────────────
# U7b: a `route` event queues the target tab; apply it before the radio renders.
if st.session_state.get('pending_workflow'):
    st.session_state['workflow'] = st.session_state.pop('pending_workflow')
workflow = render_navigation()
page_header(workflow)
if st.session_state.get('route_notice'):
    st.info(st.session_state.pop('route_notice'))
if workflow == 'Deterministic rocket nozzle':
    from regen_ui import render_regen
    render_regen(BACKEND_URL, _auth_headers)
    st.stop()
if workflow == 'CAD Evaluations':
    from cad_evaluation_ui import render_cad_evaluations
    render_cad_evaluations(BACKEND_URL, _auth_headers)
    st.stop()
if workflow == 'Checked design':
    from engineering_ui import render_checked
    render_checked(BACKEND_URL, _ai_headers, render_glb_viewer)
    st.stop()
if workflow == 'CO2 dragster':
    from dragster_ui import render_dragster
    render_dragster(BACKEND_URL, _auth_headers)
    st.stop()
if workflow == 'Physics-based glider CEM':
    from cem_ui import render_cem
    render_cem(BACKEND_URL, _ai_headers)
    st.stop()
if workflow == 'Passive glider distance search':
    from glider_ui import render_glider
    render_glider(BACKEND_URL, _auth_headers)
    st.stop()

inputs_col, result_col = st.columns([0.38, 0.62], gap="large")
with inputs_col:
    with st.container(border=True):
        # 1) Prompt
        section_header("Design brief", "Include dimensions, material and features.")
        if "_generation_prompt_input" not in st.session_state:
            st.session_state._generation_prompt_input = st.session_state.generation_prompt
        prompt = st.text_area(
            "prompt",
            placeholder="A 100 × 60 mm aluminium plate, 5 mm thick, with four 6 mm mounting holes.",
            label_visibility="collapsed",
            height=150,
            key="_generation_prompt_input",
            on_change=_save_generation_prompt,
        )

        from reference_files_ui import render_uploader
        references, references_ready = render_uploader(BACKEND_URL, _auth_headers)

        # 2) Options + Generate button
        if not chatgpt_url:
            st.caption(_sign_in_notice())
        if chatgpt_account is not None and chatgpt_account.model is not None:
            st.caption(f"Model · {chatgpt_account.model_name}")

        st.checkbox(
            "Aerodynamic analysis",
            key="run_aero",
            help=(
                "Opt-in. When the assembly is classified as Domain D (aerospace) and "
                "has a NACA airfoil + chord + span, the backend slices the wing STEP "
                "at mid-span and runs XFOIL for Cl/Cd/Cm vs angle of attack. Failure "
                "is non-blocking — the GLB is delivered either way."
            ),
        )
        st.checkbox(
            "Structural estimates",
            key="run_struct",
            help="Simplified wing-box and flight-envelope estimates, not engineering certification.",
        )
        if os.environ.get("MIRUM_STUDY_UI") == "1":
            from study_ui import render as render_study
            render_study(st, BACKEND_URL, _generation_client, _auth_headers, "chatgpt", chatgpt_account,
                         lambda _provider, account: GenerationSelection(account), fetch_plan, render_plan_review, stream_pipeline)

        generate = st.button(
            "Generate model", key="generate_model", type="primary", use_container_width=True,
            disabled=not references_ready or not (prompt.strip() or references),
        )

        # 3) Progress area (populated during streaming)
        progress_ph = st.empty()

        if generate and references_ready and (prompt.strip() or references):
            _clear_generation_preview()
            p = prompt.strip()
            # The checked workflows take typed sizes only, so a request with files stays on the free-form path.
            routed = None if references else fetch_route(p)
            if routed == "unavailable":
                st.error("Routing is temporarily unavailable. Please try again in a moment.")
            elif routed is not None:
                if not apply_route(routed, p):
                    st.error("This request matched a checked capability this page cannot open. Please reload.")
            elif chatgpt_account is None:
                st.warning(_sign_in_notice())
            elif chatgpt_account.model is None:
                st.warning("Select a model in the ChatGPT connection panel.")
            else:
                selection = GenerationSelection(chatgpt_account, references)
                questions = fetch_clarifications(p, selection)
                if questions:
                    st.session_state.pending_selection = selection
                    st.session_state.pending_prompt = p
                    st.session_state.pending_clarifications = questions
                    st.rerun()
                elif questions is not None:
                    _preview_generation(p, selection, progress_ph)

        pending = st.session_state.pending_selection
        if pending is not None and not pending.connection_is_current(chatgpt_account):
            _clear_generation_preview()
            st.warning("The ChatGPT connection changed. Start a new generation to continue.")
            pending = None

        if pending is not None and st.session_state.pending_clarifications:
            st.info("Add details or skip to continue.")
            st.caption(pending.label())
            from reference_files_ui import _md
            answers = []
            for index, question in enumerate(st.session_state.pending_clarifications):
                answer = st.text_input(_md(question), key=f"clarify_{index}_{hash(question)}", placeholder="Optional")
                if answer.strip():
                    answers.append({"question": question, "answer": answer.strip()[:1000]})

            col_skip, col_cont = st.columns([1, 2])
            with col_skip:
                skip = st.button("Skip", key="clarify_skip")
            with col_cont:
                use_answers = st.button("Continue with answers", type="primary", key="clarify_cont")
            if skip or use_answers:
                p = st.session_state.pending_prompt
                if use_answers and answers:
                    if pending.references:
                        pending = replace(pending, answers=tuple(answers))
                    else:
                        p += "\n\nAdditional context:\n" + "\n".join(f"{a['question']}: {a['answer']}" for a in answers)
                _clear_generation_preview()
                _preview_generation(p, pending, progress_ph)

        if pending is not None and st.session_state.show_plan and st.session_state.pending_plan:
            plan = st.session_state.pending_plan
            st.caption(pending.label())
            if render_plan_review(plan):
                p = st.session_state.pending_prompt
                _confirmed = st.session_state.get("confirmed_dimensions") if plan.get("references") else None
                _clear_generation_preview()
                stream_pipeline(p, progress_ph, pending, plan["plan_id"], **(
                    {"confirmed_dimensions": _confirmed} if _confirmed else {}))

    if st.session_state.parameters or (st.session_state.glb_bytes and st.session_state.get("last_manifest")):
        with st.container(border=True):
            # Parameters and refinement belong to the displayed result.
            if st.session_state.parameters:
                section_header("Parameters")
                st.caption("Apply changes to rebuild the model.")
                updated_params = {}
                for name, value in st.session_state.parameters.items():
                    updated_params[name] = st.number_input(
                        name,
                        value=float(value),
                        step=0.5,
                        format="%.1f",
                        key=f"param_{name}",
                    )
                if st.button("Apply Parameters", key="apply_params"):
                    # Substitute values back into the script
                    script = st.session_state.script_code
                    for name, value in updated_params.items():
                        # Replace "NAME = old_value" at top of script
                        import re as _re
                        script = _re.sub(
                            rf"^{name}\s*=\s*[\d.]+",
                            f"{name} = {value:.1f}",
                            script,
                            flags=_re.MULTILINE,
                        )
                    st.session_state.script_code = script
                    st.session_state.script_version += 1
                    run_script(script)
                    st.rerun()
            if st.session_state.glb_bytes and st.session_state.get("last_manifest"):
                section_header("Refine model")
                refinement_text = st.text_area(
                    "Changes",
                    placeholder=(
                        "Increase the shaft length by 20% and chamfer the top edge."
                    ),
                    height=80,
                    key="refinement_input",
                )
                refine = st.button("Apply Refinement", key="apply_refinement") and refinement_text.strip()
                if refine and (chatgpt_account is None or chatgpt_account.model is None):
                    st.warning(_sign_in_notice() if chatgpt_account is None
                               else "Select a model in the ChatGPT connection panel.")
                elif refine:
                    with st.spinner("Refining design…"):
                        try:
                            import requests as _req
                            resp = _req.post(
                                f"{BACKEND_URL}/refine",
                                headers=GenerationSelection(chatgpt_account).headers(),
                                json={
                                    "model": chatgpt_account.model,
                                    "original_manifest": st.session_state.last_manifest,
                                    "original_scripts": st.session_state.get("last_scripts", {}),
                                    "refinement_prompt": refinement_text.strip(),
                                    "session_id": "",
                                    **({"from_files": True} if st.session_state.get("last_from_files") else {}),
                                },
                                timeout=180,
                            )
                            data = resp.json()
                            if data.get("status") == "ok":
                                glb_b64 = data.get("glb")
                                if not glb_b64:
                                    raise ValueError("Refinement returned no geometry — prior result retained.")
                                import base64 as _b64
                                refined_glb = _b64.b64decode(glb_b64, validate=True)
                                if not refined_glb:
                                    raise ValueError("Refinement returned empty geometry — prior result retained.")
                                certificate = data.get("geometry_certificate")
                                if certificate is not None:
                                    import hashlib
                                    if (not isinstance(certificate, dict) or certificate.get("passed") is not True
                                            or certificate.get("scope") != "structural_solid_set_v1"
                                            or certificate.get("engineering_certified") is not False
                                            or not isinstance(certificate.get("artifacts"), dict)
                                            or certificate["artifacts"].get("glb_sha256") != hashlib.sha256(refined_glb).hexdigest()):
                                        raise ValueError("Refinement evidence does not match the delivered model")
                                st.session_state.glb_bytes = refined_glb
                                # Adopt only current structural evidence; physics remains stale.
                                st.session_state.geometry_certificate = certificate
                                st.session_state.struct_report = None
                                st.session_state.aero_report = None
                                st.session_state.aero_plots = None
                                st.session_state.xfoil_pdf_bytes = None
                                st.session_state.parameters = {}
                                st.session_state.script_code = data.get("script") or ""
                                st.session_state.last_manifest = data.get("updated_manifest", st.session_state.last_manifest)
                                st.session_state.last_scripts = data.get("updated_scripts", {})
                                regen = data.get("regenerated_parts", [])
                                reused = data.get("reused_parts", [])
                                st.success(
                                    f"Refined: regenerated {regen}, reused {reused}"
                                    if regen else "Refinement applied — no parts changed."
                                )
                                st.session_state.script_version += 1
                                st.rerun()
                            else:
                                st.error(f"Refinement failed: {data.get('detail', 'Unknown error')}")
                        except Exception as _ref_err:
                            st.error(f"Refinement request failed: {_ref_err}")

with result_col:
    with st.container(border=True):
        section_header("Design output")
        model_tab, analysis_tab, parts_tab, code_tab = st.tabs(["Model", "Analysis", "Parts", "Code"])
        with model_tab:
            if st.session_state.glb_bytes:
                render_glb_viewer(st.session_state.glb_bytes, height=430)
                st.caption("Drag to orbit · scroll to zoom")
                _render_download_row("workspace")
                from route_labels import assurance_label
                _label = assurance_label(st.session_state.get("assurance"))
                if _label:
                    st.markdown(f"**{_label}**")
                from reference_files_ui import comparison_lines
                for _line in comparison_lines(st.session_state.get("reference_comparison")):
                    st.caption(_line)
                if not st.session_state.get("geometry_certificate"):
                    st.caption("Unverified preview — no current structural acceptance evidence is attached.")
            else:
                empty_state("No model yet", "Describe a part and select Generate model.")
            st.caption(st.session_state.status)

        with analysis_tab:
            geo_cert = st.session_state.get("geometry_certificate")
            aero_report = st.session_state.get("aero_report")
            struct_report = st.session_state.get("struct_report")
            _render_verification_card(st.session_state.get("verification"))
            if geo_cert:
                _render_geometry_cert_card(geo_cert)
            if aero_report:
                _render_performance_card(aero_report)
            if struct_report:
                with st.expander("Flight envelope and structural margins", expanded=True):
                    _render_structural_card(struct_report)
            if not any((geo_cert, aero_report, struct_report, st.session_state.get("verification"))):
                empty_state("No analysis yet", "Generate a model to inspect its checks. Enable analysis for wing estimates.")

        with parts_tab:
            if st.session_state.get("bom"):
                _render_bom(st.session_state.bom)
            else:
                empty_state("No parts list yet", "Assembly parts and material quantities appear here.")

        with code_tab:
            # 5) CadQuery Code header row
            col_label, col_run = st.columns([5, 1])
            with col_label:
                section_header("CadQuery source")
            with col_run:
                run_clicked = st.button("Run code")

            # 6) Editable code editor (always visible)
            edited_code = st_ace(
                value=st.session_state.script_code or "",
                language="python",
                theme="tomorrow_night",
                height=460,
                key=f"ace_editor_{st.session_state.script_version}",
                auto_update=True,
            )
            st.session_state.script_code = edited_code

            if run_clicked and st.session_state.script_code:
                run_script(st.session_state.script_code)
                st.rerun()
