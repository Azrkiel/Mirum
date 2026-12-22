"""
FastAPI Orchestration Layer for Text-to-CAD Pipeline.

Exposes the hierarchical subagent pipeline as a streaming SSE endpoint.
Each pipeline step emits a JSON progress event so the frontend can render
a live checklist.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import pathlib
import re
import secrets
import time
import uuid
from collections.abc import AsyncGenerator

from contextlib import asynccontextmanager
from typing import Annotated, Literal

import config
import google.generativeai as genai
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from client_key import client_key
from cad_evaluations.api import router as cad_evaluations_router

from agents import (
    ScriptError,
    _sanitize_part_id,
    apply_manifest_diff,
    cleanup_tmp_parts,
    extract_kinematic_metadata,
    group_parts_by_description,
    is_single_part,
    run_assembly_critic_loop,
    run_clarifier,
    run_critic_loop,
    run_planner,
    run_rea,
    run_refiner,
    run_single_part_export,
    validate_dof_ranges,
)
import artifacts
from compiler import execute_cad_script
from debug import log_error as debug_log_error
from debug import log_event as debug_log_event
from exporters import get_available_formats
from generation_plans import GenerationPlan, GenerationPlans, PlanBinding
from generation_provider import ChatGPTGenerationError, ChatGPTSelection, GenerationSelection
from reference_inputs.context import (
    MAX_REFERENCES, RECREATE_PROMPT, Answer, ReferenceContext, ReferenceUse, build_context, compare_result,
)
from reference_inputs.dimension_text import new_numbers
from reference_inputs.formats import ReferenceError
from postprocessing import parameterize_script, has_tolerance_callouts, extract_pmi_from_prompt, attach_pmi_to_step  # T3-08

logger = logging.getLogger("mirum.api")

# Writable scratch directory for .glb outputs. Must be writable by the
# caduser the backend runs as; /app is read-only, Docker's named
# volumes (/app/tmp_parts, /app/telemetry_logs) are root-owned, so we
# use the /tmp tmpfs. Override via MIRUM_WORK_DIR when a persistent
# location is available (e.g. in local dev on a host filesystem).
_WORK_DIR = pathlib.Path(os.environ.get("MIRUM_WORK_DIR", "/tmp/mirum/work"))
_WORK_DIR.mkdir(parents=True, exist_ok=True)


def _work_path(name: str) -> str:
    """Scratch path under _WORK_DIR, forward slashes only.

    These strings get embedded into generated script literals (and
    .replace'd over the assembler's 'output.glb' sentinel). On a Windows
    host a backslash path mangles when the script is parsed (\\t -> TAB),
    so Assembly.save writes somewhere os.path.exists never looks. Windows
    APIs accept forward slashes; Docker paths never contain backslashes.
    """
    return str(_WORK_DIR / name).replace("\\", "/")

_GEMINI_KEY_HEAVY = os.environ.get("GEMINI_API_KEY_HEAVY")
# Pro key is optional — falls back to the Heavy key if not set.
# Used by Planner and REA (gemini-3.1-pro-preview). If your Google Cloud
# project exposes all model tiers under one API key, leave PRO unset.
_GEMINI_KEY_PRO = os.environ.get("GEMINI_API_KEY_PRO") or _GEMINI_KEY_HEAVY

# Configure the global genai client. We use the Pro key when it differs so
# that the heavier Pro quota bucket is charged for Planner/REA calls.
# The Heavy key is still active for Machinist/Critic/Refiner via the same
# global client — both keys must belong to the same Google Cloud project.
if _GEMINI_KEY_PRO:
    genai.configure(api_key=_GEMINI_KEY_PRO)


def _safe_error(detail: str | Exception) -> str:
    """Sanitize an error message before returning it to clients.

    Redacts:
    - Source filenames in tracebacks (`File "..."`)
    - Absolute paths that leak the host filesystem layout. Covers POSIX
      (/app/, /opt/, /tmp/), Windows forward-slash (C:/), repr-escaped Windows
      (C:\\\\) that come from str(PermissionError), AND plain single-
      backslash Windows paths (C:\\) that come from Python launcher
      stderr like `python.exe: can't open file 'C:\\path\\x.py'`.
    """
    msg = str(detail)
    msg = re.sub(r'File ".*?"', 'File "<script>"', msg)
    # Match /app/, /opt/, C:/, C:\ (single bs), or C:\\ (repr'd double bs),
    # then greedily consume non-whitespace/non-quote chars.
    msg = re.sub(
        r"(/app/|/opt/|/tmp/|[A-Za-z]:(?:/|\\{1,2}))[^\s\"']+",
        "<internal>",
        msg,
    )
    return msg

def _sanitize_report_payload(payload: dict | None) -> dict | None:
    """Run every failure string in a CheckReport payload through _safe_error.

    Check failures normally carry only measured geometry data, but error
    paths inside the checkers can interpolate exceptions or absolute paths
    (e.g. "STEP file not found: '/tmp/mirum/parts/...'"); sanitize them the
    same way every other client-visible error string is. Returns a copy.
    """
    if payload is None:
        return None
    out = dict(payload)
    out["checks"] = [
        {**c, "failures": [_safe_error(f) for f in c.get("failures", [])]}
        for c in payload.get("checks", [])
    ]
    return out


def _user_error(exc: BaseException) -> str:
    """Client-facing failure text: the plain-language user_message when the
    error carries one (ScriptError), else the sanitised exception text."""
    return _safe_error(getattr(exc, "user_message", "") or exc)


def _client_cert(cert: dict | None) -> dict | None:
    """Copy of a per-part geometry certificate that is safe to return to clients."""
    if not isinstance(cert, dict):
        return cert
    out = dict(cert)
    if "failures" in out:
        out["failures"] = [_safe_error(f) for f in out.get("failures") or []]
    if isinstance(out.get("verification"), dict):
        out["verification"] = _sanitize_report_payload(out["verification"])
    return out


def _verification_warning(cert: dict | None) -> str:
    """Sanitized one-line warning when a part compiled but failed a check."""
    ver = (cert or {}).get("verification") if isinstance(cert, dict) else None
    if not isinstance(ver, dict) or not ver.get("degraded"):
        return ""
    msgs = [
        f"[{c.get('name')}] {f}"
        for c in ver.get("checks", []) if not c.get("passed") and not c.get("skipped")
        for f in c.get("failures", [])
    ]
    return _safe_error("; ".join(msgs)[:400])


@asynccontextmanager
async def _lifespan(application: FastAPI):
    from startup_checks import enforce, hide_environment
    enforce()
    if os.environ.get("MIRUM_DEPLOYMENT") == "release":
        hide_environment()
    from process_runner import ProcessRunner
    from engineering.api_v1 import create_runtime
    # Registry generators share the old endpoints' runners (and their single slot). The getter is
    # late-bound: regen_lifespan below sets app.state.regen_runner; dragster_runner is set just after.
    application.state.engineering = create_runtime(
        generators={"regen_chamber": lambda: application.state.regen_runner,
                    # glider runs through the shared cem.api.jobs singleton; no runner to hand over
                    "glider_cem": lambda: None,
                    "co2_dragster": lambda: application.state.dragster_runner})
    application.state.dragster_runner = ProcessRunner(max_processes=3, timeout=30, memory_mb=1536)
    cleanup_tmp_parts()
    logger.info("Startup: cleared stale tmp_parts")
    from engineering.regen_web import regen_lifespan
    from engineering.api_programs import create_program_runtime
    application.state.programs = create_program_runtime(application.state.engineering)
    async with regen_lifespan(application):
        try:
            yield
        finally:
            try:
                try:
                    if application.state.programs is not None:
                        await application.state.programs.service.close()
                        application.state.programs = None
                finally:
                    await application.state.engineering.jobs.close()
            finally:
                application.state.engineering.store.close()
                application.state.engineering = None
            await application.state.dragster_runner.close()
            from gliders.api import jobs as glider_jobs
            await glider_jobs.close()
            from cem.api import jobs as cem_jobs
            await cem_jobs.close()


limiter = Limiter(key_func=client_key)
app = FastAPI(title="Text-to-CAD API", version="0.1.0", lifespan=_lifespan)
app.include_router(cad_evaluations_router)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

_ALLOWED_ORIGINS = os.environ.get(
    "CORS_ORIGINS", "http://localhost:8501,http://frontend:8501"
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["POST"],
    allow_headers=["Content-Type"],
)


_ENGINEERING_ID_SEGMENT = re.compile(r"^(/engineering/v1/(?:drafts|briefs|jobs|programs|revisions|mel))/[^/?]+")
_ID_MASK = lambda m: m.group(1) + "/{id}"


def _loggable_path(request: Request) -> str:
    """Raw path, except /engineering/v1 resource ids (bearer secrets) are never logged:
    use the matched route template, or mask the id segment if no route matched."""
    path = request.url.path
    if not path.startswith("/engineering/v1"):
        return path
    template = getattr(request.scope.get("route"), "path", None)
    if isinstance(template, str) and template.startswith("/engineering/v1"):
        return template
    return _ENGINEERING_ID_SEGMENT.sub(_ID_MASK, path)


class _MaskEngineeringIds(logging.Filter):
    """uvicorn's access log prints the raw request target; mask /engineering/v1 ids there too."""
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and args[2].startswith("/engineering/v1"):
            record.args = (*args[:2], _ENGINEERING_ID_SEGMENT.sub(_ID_MASK, args[2]), *args[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(_MaskEngineeringIds())


@app.middleware("http")
async def audit_log(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    if request.url.path.startswith('/engineering/v1'):
        response.headers['Cache-Control'] = 'no-store'
    elapsed = time.time() - start
    logger.info(
        "%s %s %s %d %.3fs",
        request.client.host if request.client else "-",
        request.method,
        _loggable_path(request),
        response.status_code,
        elapsed,
    )
    return response


@app.middleware("http")
async def access_token_gate(request: Request, call_next):
    """Require X-Mirum-Access-Token on every route when MIRUM_ACCESS_TOKEN is set.

    Unset (local compose, tests) leaves the API open as before. Admin routes
    still also need their own ADMIN_API_KEY bearer token.
    """
    expected = os.environ.get("MIRUM_ACCESS_TOKEN", "")
    if expected:
        supplied = request.headers.get("X-Mirum-Access-Token", "")
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            return JSONResponse(status_code=401, content={"detail": "Access token required."},
                                headers={'Cache-Control': 'no-store'})
    return await call_next(request)


class GenerateRequest(BaseModel):
    prompt: str = Field(..., max_length=5000)
    run_aero: bool = Field(
        default=False,
        description=(
            "Phase 3 opt-in: when True and the assembly is Domain D (aerospace), "
            "run XFOIL on the multi-part STEP after export and attach a polar "
            "report. Failure is non-blocking — GLB delivery never depends on it."
        ),
    )
    run_struct: bool = Field(
        default=False,
        description=(
            "Phase 4 opt-in: when True and the assembly is Domain D, run the "
            "structural + flight-envelope analysis (ISA atmosphere, FAR-23 "
            "load factors, wing-box bending/shear margins) and attach a "
            "structural report. Pure-number computation — no subprocess, no "
            "STEP file, no LLM call. Failure is non-blocking."
        ),
    )
    references: list[ReferenceUse] = Field(
        default_factory=list, max_length=MAX_REFERENCES,
        description="Files uploaded through POST /references, each with the role it plays in this request.",
    )

    answers: list[Answer] = Field(
        default_factory=list, max_length=5,
        description="Answers to questions from /clarify. With files, send them here and not inside the prompt.",
    )

    def brief(self) -> str:
        """The prompt with any answers, or a plain request to recreate the file when only a file was sent."""
        start = self.prompt if self.prompt.strip() or not self.references else RECREATE_PROMPT
        return "\n".join([start, *(["\nAdditional context:"] if self.answers else []), *(a.full() for a in self.answers)])

    def own_words(self) -> str:
        """The same without any question that a file could have had a part in."""
        return "\n".join([self.prompt, *(a.own_words() for a in self.answers)])


class FreeformRequest(GenerateRequest):
    provider: Literal["chatgpt", "gemini"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)


class BuildRequest(FreeformRequest):
    plan_id: str | None = Field(default=None, max_length=128)
    # Ids of printed sizes that the user compared with the drawing in the plan preview.
    confirmed_dimensions: list[Annotated[str, Field(max_length=16)]] = Field(default_factory=list, max_length=200)


PLAN_TTL_SECONDS = 10 * 60
_GENERATION_COOKIE = "mirum_generation_session"
_GENERATION_SESSION_HEADER = "X-Mirum-Generation-Session"
_CHATGPT_SESSION_HEADER = "X-Mirum-ChatGPT-Session"
_SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_generation_plans = GenerationPlans()


def _session_token(value: str | None) -> str | None:
    return value if value and _SESSION_TOKEN.fullmatch(value) else None


def _generation_selection(body: FreeformRequest, request: Request) -> GenerationSelection | None:
    if body.provider == "chatgpt":
        if body.model is None:
            raise HTTPException(400, "Select a ChatGPT model.")
        handle = _session_token(request.headers.get(_CHATGPT_SESSION_HEADER))
        if not handle:
            raise ChatGPTGenerationError("sign_in_required")
        return ChatGPTSelection(model=body.model, session=handle)
    if body.model is not None:
        raise HTTPException(400, "The model field requires the ChatGPT provider.")
    return body.provider


def _selection_kwargs(selection: GenerationSelection | None) -> dict[str, GenerationSelection]:
    return {"selection": selection} if selection is not None else {}


def _plan_binding(
    body: FreeformRequest, request: Request, response: Response | None = None,
) -> PlanBinding | None:
    provider = body.provider or "gemini"
    if provider == "chatgpt":
        source = _CHATGPT_SESSION_HEADER
        session = _session_token(request.headers.get(source))
    elif _GENERATION_SESSION_HEADER in request.headers:
        source = _GENERATION_SESSION_HEADER
        session = _session_token(request.headers.get(source))
    else:
        source = _GENERATION_COOKIE
        session = _session_token(request.cookies.get(source))
        if session is None and response is not None:
            session = secrets.token_urlsafe(32)
            response.set_cookie(source, session, httponly=True, samesite="strict",
                                secure=request.url.scheme == "https")
    if session is None:
        return None
    digest = hashlib.sha256(f"{source}:{session}".encode()).digest()
    return PlanBinding(digest, provider, body.model, body.brief(),
                       tuple((r.reference_id, r.role) for r in body.references))


@app.exception_handler(ChatGPTGenerationError)
async def _chatgpt_generation_error(_request: Request, exc: ChatGPTGenerationError):
    return JSONResponse(status_code=409, content={"detail": _safe_error(exc), "provider_error": exc.code},
                        headers={"Cache-Control": "no-store"})


class RunRequest(BaseModel):
    script: str = Field(..., max_length=50000)


def _event(step: str, status: str, detail: str = "") -> str:
    """Format a server-sent event line."""
    payload = {"step": step, "status": status}
    if detail:
        payload["detail"] = detail
    return f"data: {json.dumps(payload)}\n\n"


def _sanitize_floats(obj: object) -> object:
    """Recursively replace NaN/Inf floats with None so json.dumps never raises.

    XFOIL polar data can contain NaN for unconverged alpha points.  JSON does
    not support NaN, so these must be replaced with null before the dict is
    serialised into the SSE payload.
    """
    import math  # noqa: PLC0415 — stdlib, always available
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(v) for v in obj]
    return obj


async def _run_aero_stage(
    step_files: dict[str, str],
    requirements,
) -> tuple[dict | None, str]:
    """Phase 3: XFOIL polar after export. Always returns; never raises.

    Returns (polar_dict, status_msg). polar_dict is a PolarReport.model_dump()
    on success, or None when aero is skipped (status_msg explains why).

    Aero failure must never block GLB delivery — every failure path returns
    None with a human-readable reason that the frontend can surface.
    """
    # --- Gate 1: requirements must indicate Domain D ---
    if requirements is None:
        return None, "no REA requirements available"
    domain = (getattr(requirements, "inferred_domain", "") or "").strip().upper()
    if domain != "D":
        return None, f"inferred_domain={domain!r} (not Domain D)"

    # --- Gate 2: airfoil_spec must name a wing ---
    spec = getattr(requirements, "airfoil_spec", None)
    if spec is None or not spec.naca_code or not spec.chord_mm or not spec.span_mm:
        return None, "airfoil_spec missing naca_code / chord_mm / span_mm"

    # --- Gate 3: need a STEP file (multi-part path only in v1) ---
    if not step_files:
        return None, "no STEP file (single-part path not supported in v1)"

    # Pick the wing OML STEP: prefer a part whose id contains 'wing'/'oml'/'skin',
    # else fall back to the first part (planner-ordered: base/foundation first).
    step_path = None
    for pid, path in step_files.items():
        if any(kw in pid.lower() for kw in ("wing", "oml", "skin")):
            step_path = path
            break
    if step_path is None:
        step_path = next(iter(step_files.values()))

    # --- Lazy import: analysis/ lives at repo root, may not be packaged everywhere ---
    try:
        import sys as _sys
        from pathlib import Path as _Path
        _repo_root = _Path(__file__).resolve().parent.parent
        if str(_repo_root) not in _sys.path:
            _sys.path.insert(0, str(_repo_root))
        from analysis.airfoil import analyze_wing_step  # noqa: PLC0415
        from schemas import PolarReport  # noqa: PLC0415
    except ImportError as e:
        return None, f"analysis module unavailable ({_safe_error(str(e))})"

    # --- Build FlightEnvelope dict from REA spec; absent fields fall back to defaults ---
    flight_env: dict = {}
    fe = getattr(requirements, "flight_env", None)
    if fe is not None:
        for key in ("alpha_start", "alpha_end", "alpha_step", "reynolds", "mach", "n_crit"):
            val = getattr(fe, key, None)
            if val is not None:
                flight_env[key] = float(val)

    # --- Run XFOIL off the event loop (blocking subprocess) ---
    import asyncio as _asyncio
    try:
        result = await _asyncio.to_thread(
            analyze_wing_step,
            step_path,
            spec.naca_code,
            float(spec.span_mm),
            float(spec.chord_mm),
            flight_env,
        )
    except Exception as e:
        return None, f"XFOIL failed: {type(e).__name__}: {_safe_error(str(e))}"

    try:
        polar = PolarReport(
            naca_code=result["naca_code"],
            chord_mm=result["chord_mm"],
            reynolds=result["reynolds"],
            mach=result["mach"],
            n_crit=result["n_crit"],
            alpha=result["alpha"],
            Cl=result["Cl"],
            Cd=result["Cd"],
            Cm=result["Cm"],
            L_D=result["L_D"],
            converged_count=result["converged_count"],
            stall_alpha=result["stall_alpha"],
            Cl_max=result["Cl_max"],
        )
    except Exception as e:
        return None, f"polar parse failed: {type(e).__name__}: {_safe_error(str(e))}"

    cl_max_str = f"{polar.Cl_max:.3f}" if polar.Cl_max is not None else "n/a"
    sa_str = f"{polar.stall_alpha:.1f}Â°" if polar.stall_alpha is not None else "n/a"
    msg = f"converged {polar.converged_count} Î±-points; Cl_max={cl_max_str}; stall Î±={sa_str}"
    # Sanitize NaN/Inf → null before JSON serialisation (XFOIL can emit NaN
    # for unconverged alpha points; JSON has no NaN literal).
    return _sanitize_floats(polar.model_dump()), msg


async def _run_struct_stage(
    requirements,
) -> tuple[dict | None, str]:
    """Phase 4: structural + flight-envelope analysis. Always returns; never raises.

    Pure-number computation — no subprocess, no STEP file, no LLM call, no
    user-controlled filesystem paths. Returns (struct_dict, status_msg).
    struct_dict is a ``StructuralReport.model_dump()`` on success, or None
    when skipped (status_msg explains why).

    Structural failure must never block GLB delivery — every failure path
    returns None with a human-readable, _safe_error-redacted reason.
    """
    # --- Gate 1: requirements must indicate Domain D ---
    if requirements is None:
        return None, "no REA requirements available"
    domain = (getattr(requirements, "inferred_domain", "") or "").strip().upper()
    if domain != "D":
        return None, f"inferred_domain={domain!r} (not Domain D)"

    # --- Gate 2: aircraft_spec required fields ---
    ac = getattr(requirements, "aircraft_spec", None)
    if ac is None or ac.mtow_kg is None or ac.cruise_alt_m is None or ac.cruise_speed_ms is None:
        return None, "aircraft_spec missing mtow_kg / cruise_alt_m / cruise_speed_ms"

    # --- Gate 3: wing area — from wing_spec, else derive from airfoil_spec ---
    ws = getattr(requirements, "wing_spec", None)
    af = getattr(requirements, "airfoil_spec", None)
    area_m2: float | None = None
    span_m: float | None = None
    mean_chord_m: float | None = None
    if ws is not None:
        area_m2 = ws.area_m2
        span_m = ws.span_m
        mean_chord_m = ws.mean_chord_m
    if area_m2 is None and af is not None and af.chord_mm and af.span_mm:
        chord_m = af.chord_mm / 1000.0
        span_from_af = af.span_mm / 1000.0
        area_m2 = chord_m * span_from_af   # rectangular approximation
        span_m = span_m or span_from_af
        mean_chord_m = mean_chord_m or chord_m
    if not area_m2:
        return None, "wing area unknown (set wing_spec.area_m2 or airfoil_spec.chord_mm + span_mm)"

    # --- Gate 4: wing_box_spec required fields ---
    wb = getattr(requirements, "wing_box_spec", None)
    if wb is None or not (wb.chord_root_m and wb.thickness_to_chord
                          and wb.cap_area_m2 and wb.spar_web_thickness_m):
        return None, (
            "wing_box_spec missing chord_root_m / thickness_to_chord / "
            "cap_area_m2 / spar_web_thickness_m"
        )

    # --- Lazy import: analysis/ lives at repo root, may not be packaged everywhere ---
    try:
        import sys as _sys
        from pathlib import Path as _Path
        _repo_root = _Path(__file__).resolve().parent.parent
        if str(_repo_root) not in _sys.path:
            _sys.path.insert(0, str(_repo_root))
        from analysis.structures import (  # noqa: PLC0415
            StructuralInputError,
            analyze_wing_structure,
        )
        from schemas import StructuralReport  # noqa: PLC0415
    except ImportError as e:
        return None, f"analysis module unavailable ({_safe_error(str(e))})"

    # --- Build inputs for the analysis module ---
    spec_dict: dict = {
        "mtow_kg":         float(ac.mtow_kg),
        "cruise_alt_m":    float(ac.cruise_alt_m),
        "cruise_speed_ms": float(ac.cruise_speed_ms),
    }
    if ac.category:
        spec_dict["category"] = ac.category
    for key in ("cl_max", "lift_curve_slope", "gust_velocity_ms", "vne_factor"):
        val = getattr(ac, key, None)
        if val is not None:
            spec_dict[key] = float(val)

    wing_dict: dict = {"area_m2": float(area_m2)}
    if span_m is not None:
        wing_dict["span_m"] = float(span_m)
    if mean_chord_m is not None:
        wing_dict["mean_chord_m"] = float(mean_chord_m)

    box_dict: dict = {
        "chord_root_m":         float(wb.chord_root_m),
        "thickness_to_chord":   float(wb.thickness_to_chord),
        "cap_area_m2":          float(wb.cap_area_m2),
        "spar_web_thickness_m": float(wb.spar_web_thickness_m),
    }
    if wb.n_spars is not None:
        box_dict["n_spars"] = wb.n_spars  # validated (no int() truncation)

    material = (getattr(requirements, "material_class", None) or "AL2024-T3")

    # --- Run analysis off the event loop (defensive — analysis is fast & pure-Python) ---
    import asyncio as _asyncio
    try:
        report = await _asyncio.to_thread(
            analyze_wing_structure,
            spec_dict, wing_dict, box_dict,
            material=material,
        )
    except StructuralInputError as e:
        # Invalid analysis must be "skipped", never a passed report.
        return None, f"invalid structural input: {_safe_error(str(e))}"
    except KeyError as e:
        return None, f"unknown material: {_safe_error(str(e))}"
    except Exception as e:
        return None, f"structural analysis failed: {type(e).__name__}: {_safe_error(str(e))}"

    # --- Flatten the nested TypedDict into the flat Pydantic StructuralReport ---
    try:
        cruise = report["cruise"]
        env = report["envelope"]
        bending = report["bending"]
        shear = report["shear"]
        flat = StructuralReport(
            altitude_m=cruise["altitude_m"],
            density_kgm3=cruise["density_kgm3"],
            dynamic_pressure_pa=report["dynamic_pressure_pa"],
            cl_cruise=report["cl_cruise"],
            wing_loading_pa=report["wing_loading_pa"],
            category=env["category"],
            n_maneuver_pos=env["n_maneuver_pos"],
            n_maneuver_neg=env["n_maneuver_neg"],
            n_gust_pos=env["n_gust_pos"],
            n_gust_neg=env["n_gust_neg"],
            n_limit_pos=env["n_limit_pos"],
            n_limit_neg=env["n_limit_neg"],
            n_ultimate_pos=env["n_ultimate_pos"],
            n_ultimate_neg=env["n_ultimate_neg"],
            v_stall_ms=env["v_stall_ms"],
            v_corner_ms=env["v_corner_ms"],
            v_ne_ms=env["v_ne_ms"],
            root_bending_moment_nm=report["root_bending_moment_nm"],
            root_shear_force_n=report["root_shear_force_n"],
            bending_stress_pa=bending["stress_pa"],
            bending_allowable_pa=bending["allowable_pa"],
            bending_margin_of_safety=bending["margin_of_safety"],
            bending_passed=bending["passed"],
            shear_stress_pa=shear["stress_pa"],
            shear_allowable_pa=shear["allowable_pa"],
            shear_margin_of_safety=shear["margin_of_safety"],
            shear_passed=shear["passed"],
            bending_status=bending["status"],
            shear_status=shear["status"],
            governing_load_case=report["governing_load_case"],
            method=report["method"],
            engineering_certified=report["engineering_certified"],
            material=report["material"],
            passed=report["passed"],
            warnings=report["warnings"],
        )
    except Exception as e:
        return None, f"struct report mapping failed: {type(e).__name__}: {_safe_error(str(e))}"

    msg = (
        f"n_ult={flat.n_ultimate_pos:.2f}; CL_cruise={flat.cl_cruise:.3f}; "
        f"bending MS={flat.bending_margin_of_safety:.3f}; "
        f"shear MS={flat.shear_margin_of_safety:.3f}"
    )
    # NaN/Inf → null sanitisation so JSON serialisation never raises (e.g. MS=inf
    # when stress is zero).  Mirrors the aero stage's tail.
    return _sanitize_floats(flat.model_dump()), msg


def _run_verdict_stage(
    requirements, aero_report: dict | None, struct_report: dict | None,
) -> tuple[dict | None, str]:
    """Phase 5: compare analysis reports against extracted DesignTargets.

    Pure-number judgment — no LLM, no subprocess. Returns
    (DesignVerdict.model_dump() | None, status_msg). None = not applicable.
    """
    targets = getattr(requirements, "design_targets", None) if requirements else None
    if targets is None:
        return None, "no design_targets extracted"
    try:
        from verdict import evaluate_design  # noqa: PLC0415
        v = evaluate_design(targets, aero_report, struct_report)
    except Exception as e:  # never block delivery
        return None, f"verdict failed: {type(e).__name__}: {_safe_error(str(e))}"
    if v.overall == "not_applicable":
        return None, "no criteria to evaluate"
    n_pass = sum(1 for c in v.criteria if c.passed)
    msg = f"{v.overall}: {n_pass}/{len(v.criteria)} criteria met"
    return v.model_dump(), msg


def _targets_imply_stages(
    requirements, run_aero: bool, run_struct: bool,
) -> tuple[bool, bool]:
    """Stated performance targets imply consent to the analyses that check them.

    A user stating "MS ≥ 0.5" has opted into structural analysis; without this
    the verdict is guaranteed "incomplete" (plan review finding R5).
    """
    targets = getattr(requirements, "design_targets", None) if requirements else None
    if targets is not None:
        if any(getattr(targets, f) is not None
               for f in ("cl_max_min", "l_d_min", "stall_alpha_min")):
            run_aero = True
        if any(getattr(targets, f) is not None for f in ("ms_min", "v_ne_min_ms")):
            run_struct = True
    return run_aero, run_struct


async def _apply_diff_and_export(
    diff,
    original_manifest,
    original_scripts: dict[str, str],
    prior_step_files: dict[str, str] | None = None,
    cert_sink: dict | None = None,
    requirements=None,
    *,
    selection: GenerationSelection | None = None,
    references: ReferenceContext | None = None,
    reusable: bool = True,
):
    """Apply a ManifestDiff: rebuild changed/added parts, re-export reused STEPs.

    Extracted from the /refine endpoint so the design-closure loop in
    _pipeline shares one implementation. Returns
    (updated_manifest, new_scripts, step_files, parts_to_regenerate,
    parts_to_skip). When ``cert_sink`` is given, each rebuilt part's
    geometry certificate is recorded in it. Raises on diff-application or rebuild failure — callers
    choose the error policy; ``references`` and ``reusable`` go to
    run_critic_loop as they are (/refine returns the detail to the client; the
    closure loop degrades to "no refinement").
    """
    import asyncio

    updated_manifest = apply_manifest_diff(original_manifest, diff)

    # Identify which parts need re-generation
    parts_to_regenerate = set(diff.modified_parts) | {p.part_id for p in diff.added_parts}
    parts_to_skip = {
        p.part_id for p in updated_manifest.parts
        if p.part_id not in parts_to_regenerate
        and p.part_id in original_scripts
    }

    # Re-run Machinists only for changed/new parts
    new_scripts: dict[str, str] = dict(original_scripts)
    step_files: dict[str, str] = {}
    part_map = {p.part_id: p for p in updated_manifest.parts}
    selection_kwargs = {"selection": selection} if selection is not None else {}
    if references is not None:
        selection_kwargs["references"] = references
    if not reusable:
        selection_kwargs["reusable"] = False

    async def _rebuild(part_id: str):
        part = part_map[part_id]
        code, step_path, cert = await run_critic_loop(
            part, requirements=requirements, dims_part_scoped=True, **selection_kwargs)
        return part_id, code, step_path, cert

    tasks = [_rebuild(pid) for pid in parts_to_regenerate if pid in part_map]
    if tasks:
        results = await asyncio.gather(*tasks, return_exceptions=True)
        # An opportunistic closure pass can skip local geometry failures.
        # A provider failure must still reach the caller if a sibling also failed.
        for res in results:
            if isinstance(res, ChatGPTGenerationError):
                raise res
        for res in results:
            if isinstance(res, Exception):
                raise res
            part_id, code, step_path, cert = res
            new_scripts[part_id] = code
            step_files[part_id] = step_path
            if cert_sink is not None:
                cert_sink[part_id] = cert

    # For reused parts we need their step files — reuse the prior run's file
    # when it still exists (the in-pipeline closure path), otherwise re-export
    # from the existing script (the /refine path, where only scripts arrive).
    for pid in parts_to_skip:
        prior = (prior_step_files or {}).get(pid)
        if prior and os.path.exists(prior):
            step_files[pid] = prior
            continue
        # Write a temporary .step for the reused part
        try:
            # part_id is client-supplied on /refine: keep the file name inside _WORK_DIR.
            tmp_step = _work_path(f"{_sanitize_part_id(pid)}_{uuid.uuid4().hex[:8]}.step")
            reuse_script = original_scripts[pid]
            export_script = reuse_script.rstrip() + (
                f"\n\nimport cadquery as cq\n"
                f"if isinstance(result, cq.Assembly):\n"
                f"    result.save({tmp_step!r})\n"
                f"else:\n"
                f"    cq.exporters.export(result, {tmp_step!r})\n"
            )
            result_exec = await execute_cad_script(export_script)
            if result_exec["status"] == "success":
                step_files[pid] = tmp_step
        except Exception:
            pass  # If re-export fails, assembler will report missing parts

    return updated_manifest, new_scripts, step_files, parts_to_regenerate, parts_to_skip


_ASSURANCE_UNVERIFIED = "unverified_geometry"


def _rules_draft(capability_id: str, prompt: str) -> dict | None:
    """Rules-only draft for a routed capability; None when it has no installed proposer.

    Stdlib/rules proposers only: no provider, no key, no model call. Any failure omits
    the draft and the UI opens the capability's form instead.
    """
    try:
        from engineering import proposer as _proposer
        payload, issues, provenance = _proposer.rules_proposer(capability_id).propose(prompt)
        return {
            'payload': payload,
            'issues': [i.model_dump(mode='json') if hasattr(i, 'model_dump') else i for i in issues],
            'provenance': (provenance.model_dump(mode='json')
                           if hasattr(provenance, 'model_dump') else provenance),
        }
    except Exception:
        return None


def _route_event(prompt: str) -> dict | None:
    """Deterministic capability routing: the `route` SSE event for a checked capability, else None.

    Provider-free (rules router + rules proposer). Shared by /generate and /route so the UI can
    decide the path before any /clarify or /plan call.
    """
    from engineering.router import route as _route_capability
    decision = _route_capability(prompt)
    if not decision.capability_id:
        return None
    event = {'step': 'route', 'status': 'done', 'workflow': decision.capability_id,
             'capability_id': decision.capability_id, 'assurance': decision.assurance,
             'reason': decision.reason,
             'detail': ('Routed to the deterministic CO2 dragster workflow'
                        if decision.capability_id == 'co2_dragster'
                        else f'Routed to the {decision.capability_id} checked-design workflow')}
    draft = _rules_draft(decision.capability_id, prompt)
    if draft is not None:
        event['draft'] = draft
    return event


def _request_route(body: GenerateRequest) -> dict | None:
    """The checked-capability route, except for requests with files: those workflows take typed sizes only
    and would drop the file without saying so."""
    return None if body.references else _route_event(body.prompt)


async def _read_references(body: GenerateRequest, selection) -> ReferenceContext | None:
    try:
        return await asyncio.wait_for(build_context(body.references, selection=selection), timeout=120)
    except asyncio.TimeoutError:
        raise ReferenceError("The attached file took too long to read. Try again.", status=504) from None


async def _text_requirements(body: GenerateRequest, selection_kwargs: dict):
    """REA on the user's own words only. It never sees file contents, so no size from a file can
    come back from it looking like something the user stated."""
    words = body.own_words()
    if body.references and not words.strip():
        return None
    return await run_rea(words, **selection_kwargs)


def _provider_failure(exc: ChatGPTGenerationError) -> str:
    payload = {
        "step": "complete",
        "assurance": _ASSURANCE_UNVERIFIED,
        "status": "error",
        "provider_error": exc.code,
        "message": _safe_error(exc),
    }
    return f"data: {json.dumps(payload)}\n\n"


async def _pipeline(
    prompt: str, run_aero: bool = False, run_struct: bool = False,
    *, selection: GenerationSelection | None = None, plan: GenerationPlan | None = None,
    check_route: bool = True, body: GenerateRequest | None = None, confirmed_dimensions: list[str] | None = None,
) -> AsyncGenerator[str, None]:
    """Run the full pipeline, yielding SSE progress events."""
    if check_route and (event := _route_event(prompt)) is not None:
        yield 'data: ' + json.dumps(event) + '\n\n'
        return

    selection_kwargs = _selection_kwargs(selection)
    references = plan.references if plan is not None else None
    if plan is None and body is not None and body.references:
        yield _event("references", "running", f"Reading {len(body.references)} attached file(s)")
        try:
            references = await _read_references(body, selection)
        except (ReferenceError, ChatGPTGenerationError) as exc:
            yield _event("references", "error", _safe_error(exc))
            yield (_provider_failure(exc) if isinstance(exc, ChatGPTGenerationError) else "data: " + json.dumps({
                "step": "complete", "assurance": _ASSURANCE_UNVERIFIED, "status": "error",
                "message": _safe_error(exc), "script": ""}) + "\n\n")
            return
        yield _event("references", "done", f"Read {len(references.files)} attached file(s)")
    reference_kwargs = {"references": references} if references is not None else {}
    stated_dimensions: dict | None = None

    # --- Step 1: REA feeds structured requirements to the Planner ---
    yield _event("planner", "running")
    try:
        if plan is None:
            requirements = (await _text_requirements(body, selection_kwargs) if references is not None
                            else await run_rea(prompt, **selection_kwargs))
            if references is not None:
                stated_dimensions = getattr(requirements, "key_dimensions", None)
                requirements = references.apply(requirements, confirmed_dimensions or (), purpose=prompt)
            manifest = await run_planner(prompt, requirements=requirements, **selection_kwargs, **reference_kwargs)
        else:
            requirements, manifest = plan.requirements, plan.manifest
            if references is not None:
                stated_dimensions = plan.stated_dimensions
                requirements = references.apply(
                    requirements.model_copy(update={"key_dimensions": stated_dimensions}), confirmed_dimensions or ())
    except ChatGPTGenerationError as exc:
        yield _event("planner", "error", _safe_error(exc))
        yield _provider_failure(exc)
        return
    except Exception as e:
        logger.exception("Planner failed")
        debug_log_error("planner", e, {"prompt": prompt[:500]})
        yield _event("planner", "error", _safe_error(e))
        return
    part_names = [p.part_id for p in manifest.parts]
    single = is_single_part(manifest)
    mode = "single-part" if single else f"{len(manifest.parts)}-part assembly"
    yield _event("planner", "done", f"Planned {mode}: {', '.join(part_names)}")

    # --- Step 2: Machinist + Critic Loop ---
    # Absolute path under _WORK_DIR so both the subprocess script (which
    # embeds this string via .replace/.format) and our own os.path.exists
    # / open / os.remove all resolve to the same writable tmpfs location.
    # Relative names like "output.glb" would land in whatever cwd the
    # subprocess happens to have, which is /app (read-only).
    output_filename = _work_path(uuid.uuid4().hex + ".glb")
    param_dict = {}  # T1-06: Initialize for both paths
    # Phase 3: hoisted so the post-export aero stage can see the per-part
    # STEP files. Populated only in the multi-part path; empty for single-part.
    step_files: dict[str, str] = {}
    # G-05: per-part geometry certs — populated in the multi-part path.
    _part_certs: dict[str, dict | None] = {}
    # Sanitized per-part CheckReport payloads for parts that compiled but
    # failed a verification check (dimension-vs-spec, certificate).
    _part_verification: dict[str, dict] = {}

    if single:
        # Single-part fast path: one machinist call, direct export, no assembler.
        # Single-part never uses the .step file (no deterministic assembler run),
        # so we skip _save_part_step entirely — one fewer subprocess, one fewer
        # AV-scan window.
        part = manifest.parts[0]
        label = f"machinist:{part.part_id}"
        yield _event(label, "running", "Manufacturing single part")
        try:
            code, _, _cert = await run_critic_loop(
                part, save_step=False, requirements=requirements, **selection_kwargs, **reference_kwargs)
        except ChatGPTGenerationError as exc:
            yield _event(label, "error", _safe_error(exc))
            yield _provider_failure(exc)
            return
        except ScriptError as e:
            logger.exception("Machinist failed (single-part)")
            debug_log_error(
                "machinist_single",
                e,
                {"part_id": part.part_id, "script_excerpt": (e.script or "")[:1500]},
            )
            yield _event(label, "error", _user_error(e))
            error_complete = {
                "step": "complete",
                "assurance": _ASSURANCE_UNVERIFIED,
                "status": "error",
                "message": _user_error(e),
                "detail": _safe_error(e),   # operator-grade, redacted
                "script": e.script,
            }
            yield f"data: {json.dumps(error_complete)}\n\n"
            return
        except Exception as e:
            logger.exception("Machinist failed (single-part)")
            debug_log_error(
                "machinist_single",
                e,
                {"part_id": part.part_id},
            )
            yield _event(label, "error", _safe_error(e))
            error_complete = {
                "step": "complete",
                "assurance": _ASSURANCE_UNVERIFIED,
                "status": "error",
                "message": _safe_error(e),
                "script": getattr(e, "script", ""),
            }
            yield f"data: {json.dumps(error_complete)}\n\n"
            return
        _warn = _verification_warning(_cert)
        if _warn:
            yield _event(label, "done", f"Part '{part.part_id}' delivered with warnings: {_warn}")
            _part_verification[part.part_id] = _sanitize_report_payload(_cert.get("verification"))
        else:
            yield _event(label, "done", f"Part '{part.part_id}' validated")

        # Direct export — no assembler needed
        yield _event("export", "running", "Exporting to .glb")
        final_script = await run_single_part_export(code, output_filename)
        # Parameterize the script for the UI (T1-06)
        final_script, param_dict = parameterize_script(final_script)
        yield _event("script", "done", final_script)
        try:
            result = await _execute_accepted(final_script, output_filename, "result")
        except Exception as e:
            debug_log_error("export_single", e, {"part_id": part.part_id})
            result = {"status": "error", "traceback": str(e)}
        if result["status"] == "error":
            debug_log_event(
                "export_single",
                "subprocess returned error",
                {
                    "part_id": part.part_id,
                    "output_filename": output_filename,
                    "raw_traceback": result["traceback"][:4000],
                },
            )
            safe_tb = _safe_error(result["traceback"])
            yield _event("export", "error", safe_tb)
            error_complete = {
                "step": "complete",
                "assurance": _ASSURANCE_UNVERIFIED,
                "status": "error",
                "message": safe_tb,
                "script": final_script,
            }
            yield f"data: {json.dumps(error_complete)}\n\n"
            return
    else:
        # Multi-part path: concurrent manufacturing + assembler
        # Launch all machinist jobs concurrently
        parts = manifest.parts
        labels = {p.part_id: f"machinist:{p.part_id}" for p in parts}

        # Emit "running" for all parts
        for i, part in enumerate(parts, 1):
            yield _event(labels[part.part_id], "running", f"Manufacturing part {i}/{len(parts)}")

        # Identical parts (leg_1..leg_4) are built once and fanned out to
        # every part_id sharing the description. The STEP path is shared on
        # purpose: the assembler imports it once per part_id.
        groups = group_parts_by_description(parts)

        # Run concurrently with semaphore-based rate limiting
        async def _build_part(part, part_ids):
            code, step_path, cert = await run_critic_loop(
                part, requirements=requirements, dims_part_scoped=True, **selection_kwargs, **reference_kwargs)
            return part_ids, code, step_path, cert

        tasks = [asyncio.create_task(_build_part(rep, pids)) for rep, pids in groups]
        part_scripts: dict[str, str] = {}
        _part_certs: dict[str, dict | None] = {}

        async def _drain_part_tasks():
            for task in tasks:
                if not task.done():
                    task.cancel()
            joined = asyncio.gather(*tasks, return_exceptions=True)
            interrupted = False
            while not joined.done():
                try:
                    await asyncio.shield(joined)
                except asyncio.CancelledError:
                    # Repeated disconnect cancellation must not cancel children
                    # again while they are draining subprocesses/native work.
                    interrupted = True
            joined.result()
            if interrupted:
                raise asyncio.CancelledError

        try:
            for coro in asyncio.as_completed(tasks):
                try:
                    part_ids, code, step_path, cert = await coro
                    _warn = _verification_warning(cert)
                    for part_id in part_ids:
                        part_scripts[part_id] = code
                        step_files[part_id] = step_path
                        _part_certs[part_id] = cert
                        if _warn:
                            _part_verification[part_id] = _sanitize_report_payload(
                                cert.get("verification"))
                            yield _event(
                                labels[part_id], "done",
                                f"Part '{part_id}' delivered with warnings: {_warn}",
                            )
                        else:
                            yield _event(labels[part_id], "done", f"Part '{part_id}' validated")
                except ChatGPTGenerationError as exc:
                    await _drain_part_tasks()
                    yield _event("machinist", "error", _safe_error(exc))
                    yield _provider_failure(exc)
                    return
                except ScriptError as e:
                    logger.exception("Machinist failed (multi-part)")
                    debug_log_error(
                        "machinist_multi",
                        e,
                        {"script_excerpt": (e.script or "")[:1500]},
                    )
                    await _drain_part_tasks()
                    yield _event("machinist", "error", _user_error(e))
                    error_complete = {
                        "step": "complete",
                        "assurance": _ASSURANCE_UNVERIFIED,
                        "status": "error",
                        "message": _user_error(e),
                        "detail": _safe_error(e),   # operator-grade, redacted
                        "script": e.script,
                    }
                    yield f"data: {json.dumps(error_complete)}\n\n"
                    return
                except Exception as e:
                    logger.exception("Machinist failed (multi-part)")
                    debug_log_error("machinist_multi", e, None)
                    await _drain_part_tasks()
                    yield _event("machinist", "error", _safe_error(e))
                    error_complete = {
                        "step": "complete",
                        "assurance": _ASSURANCE_UNVERIFIED,
                        "status": "error",
                        "message": _safe_error(e),
                        "script": getattr(e, "script", ""),
                    }
                    yield f"data: {json.dumps(error_complete)}\n\n"
                    return
        finally:
            # SSE disconnects and failed parts retain ownership until every
            # sibling LLM/CAD operation is cancelled and joined.
            await _drain_part_tasks()

        # Deterministic assembler (no LLM, no retries)
        assembly_joint_report: dict | None = None
        yield _event("assembler", "running", "Assembling from pre-compiled .step files")
        try:
            final_script = await run_assembly_critic_loop(manifest, step_files)
            final_script = final_script.replace("output.glb", output_filename)
        except ScriptError as e:
            logger.exception("Assembler failed")
            debug_log_error(
                "assembler",
                e,
                {"script_excerpt": (e.script or "")[:1500]},
            )
            yield _event("assembler", "error", _safe_error(e))
            error_complete = {
                "step": "complete",
                "assurance": _ASSURANCE_UNVERIFIED,
                "status": "error",
                "message": _safe_error(e),
                "script": e.script,
            }
            yield f"data: {json.dumps(error_complete)}\n\n"
            return
        except Exception as e:
            logger.exception("Assembler failed")
            debug_log_error("assembler", e, None)
            yield _event("assembler", "error", _safe_error(e))
            error_complete = {
                "step": "complete",
                "assurance": _ASSURANCE_UNVERIFIED,
                "status": "error",
                "message": _safe_error(e),
                "script": getattr(e, "script", ""),
            }
            yield f"data: {json.dumps(error_complete)}\n\n"
            return

        yield _event("script", "done", final_script)
        try:
            result = await _execute_accepted(final_script, output_filename, "assembly")
        except Exception as e:
            debug_log_error("assembler_exec", e, None)
            result = {"status": "error", "traceback": str(e)}
        if result["status"] == "error":
            debug_log_event(
                "assembler_exec",
                "subprocess returned error",
                {
                    "output_filename": output_filename,
                    "raw_traceback": result["traceback"][:4000],
                },
            )
            safe_tb = _safe_error(result["traceback"])
            yield _event("assembler", "error", safe_tb)
            error_complete = {
                "step": "complete",
                "assurance": _ASSURANCE_UNVERIFIED,
                "status": "error",
                "message": safe_tb,
                "script": final_script,
            }
            yield f"data: {json.dumps(error_complete)}\n\n"
            return
        # Joint relations are re-measured on the accepted STEP itself; a
        # placement that only "ran" is not evidence the joints hold.
        from verification.joints import verify_assembly_joints
        assembly_joint_report = await verify_assembly_joints(result["acceptance"]["step"], manifest)
        if assembly_joint_report.get("passed") is not True:
            try:
                os.remove(output_filename)
            except OSError:
                pass
            failures = "; ".join(assembly_joint_report.get("failures", [])[:5]) or "unavailable"
            msg = _safe_error(f"Assembly joint verification failed: {failures}")
            yield _event("assembler", "error", msg)
            yield f"data: {json.dumps({'step': 'complete', 'assurance': _ASSURANCE_UNVERIFIED, 'status': 'error', 'message': msg, 'script': final_script})}\n\n"
            return
        yield _event("assembler", "done")

    # --- Final: Check file and deliver ---
    if not os.path.exists(output_filename):
        # Dump directory contents so we can tell whether the subprocess wrote
        # somewhere unexpected vs didn't write at all. Best-effort only.
        try:
            work_dir_listing = sorted(p.name for p in _WORK_DIR.iterdir())
        except OSError as listing_exc:
            work_dir_listing = [f"<iterdir failed: {listing_exc}>"]
        debug_log_event(
            "deliver",
            "expected .glb not found",
            {
                "output_filename": output_filename,
                "work_dir": str(_WORK_DIR),
                "work_dir_listing": work_dir_listing[:50],
                "cwd": os.getcwd(),
            },
        )
        msg = "Script succeeded but .glb file was not created."
        yield _event("export", "error", msg)
        error_complete = {
            "step": "complete",
            "assurance": _ASSURANCE_UNVERIFIED,
            "status": "error",
            "message": msg,
            "script": final_script,
        }
        yield f"data: {json.dumps(error_complete)}\n\n"
        return

    if single:
        yield _event("export", "done")

    with open(output_filename, "rb") as f:
        glb_b64 = base64.b64encode(f.read()).decode("utf-8")
    os.remove(output_filename)

    # Get parameters for single-part flow; multi-part doesn't have them (param_dict is undefined)
    param_dict_final = param_dict if single else {}

    # T3-08: Check if prompt has tolerance callouts (inform frontend to offer /pmi/annotate)
    pmi_detected = has_tolerance_callouts(prompt)

    # Stated performance targets imply consent to the analyses that check them.
    run_aero, run_struct = _targets_imply_stages(requirements, run_aero, run_struct)

    # Phase 3 (XFOIL): optional aerodynamic polar. Gated on the opt-in flag;
    # every failure path inside _run_aero_stage returns (None, reason) so this
    # block can never prevent the "complete" event from being emitted.
    aero_report: dict | None = None
    if run_aero:
        # Use the captured final STEP, not another model-source execution.
        _aero_step_path = str(_WORK_DIR / (uuid.uuid4().hex + "_aero.step"))
        with open(_aero_step_path, "wb") as stream:
            stream.write(result["acceptance"]["step"])
        _analysis_step_files = {manifest.assembly_name: _aero_step_path}
        if not single:
            # Mid-span slicing assumes the wing's own frame. Use the wing
            # component's certified part STEP when the plan names one, not the
            # whole positioned assembly (fuselage, spars, ribs, ...).
            _wing_steps = {
                pid: path for pid, path in step_files.items()
                if any(kw in pid.lower() for kw in ("wing", "oml", "skin"))
                and os.path.isfile(path)
            }
            if _wing_steps:
                _analysis_step_files = _wing_steps

        yield _event("aero", "running", "Running XFOIL polar analysis")
        aero_report, aero_msg = await _run_aero_stage(_analysis_step_files, requirements)
        # Clean up the temporary STEP file generated for single-part aero.
        if "_aero_step_path" in locals():
            try:
                os.remove(_aero_step_path)
            except OSError:
                pass
        if aero_report is not None:
            yield _event("aero", "done", aero_msg)
        else:
            yield _event("aero", "skipped", aero_msg)

    # Phase 4: structural + flight-envelope analysis (opt-in, Domain D only).
    # Pure-number computation — no subprocess, no STEP file, no LLM call. Every
    # failure path inside _run_struct_stage returns (None, reason) so this
    # block can never prevent the "complete" event from being emitted.
    struct_report: dict | None = None
    if run_struct:
        yield _event("struct", "running", "Running structural & envelope analysis")
        struct_report, struct_msg = await _run_struct_stage(requirements)
        if struct_report is not None:
            yield _event("struct", "done", struct_msg)
        else:
            yield _event("struct", "skipped", struct_msg)

    # Phase 3 (closure): bounded design-closure loop — verdict → fix →
    # re-analyze, max 2 LLM refinements + 1 analytic wing-box re-size.
    # Replaces the Phase-5 advisory verdict. _run_verdict_stage is kept as a
    # standalone advisory helper (exercised by tests/test_verdict_stage.py);
    # the /jobs polling path on branch mirum/backend-throughput is its
    # intended production reuse point after that worktree merges.
    design_verdict: dict | None = None
    _closure_changed = False
    _final_step: dict = {}    # COMMITTED refined geometry (improved + analyzed)
    _pending_step: dict = {}  # candidate awaiting closure's improvement check
    _targets = getattr(requirements, "design_targets", None) if requirements else None
    if (run_aero or run_struct) and _targets is not None:
        from closure import run_design_closure  # noqa: PLC0415

        async def _rerun_struct(reqs):
            report, _ = await _run_struct_stage(reqs)
            return report

        async def _commit_geometry():
            # Called by closure ONLY when an iteration strictly improved the
            # verdict — best-attempt delivery, never a regressed candidate.
            _final_step.clear()
            _final_step.update(_pending_step)
            _pending_step.clear()

        if single:
            async def _refine_aero(rp: str):
                # No manifest to diff — regenerate the single part with the
                # lever instruction appended to its description, then export
                # a temp STEP for XFOIL (same pattern as the aero block above).
                # Iterations chain: build on the last COMMITTED refined part;
                # strip any earlier REFINEMENT block first so the Machinist
                # never sees stale contradictory actuals.
                base_part = _final_step.get("part", part)
                base_desc = base_part.description.split(
                    "\n\nREFINEMENT REQUIRED:\n")[0]
                refined_part = base_part.model_copy(update={
                    "description": f"{base_desc}\n\nREFINEMENT REQUIRED:\n{rp}",
                })
                new_code, _sp, _cert = await run_critic_loop(
                    refined_part, max_retries=2, save_step=False,
                    requirements=requirements, **selection_kwargs, **reference_kwargs)
                if not new_code:
                    return None
                _rs_path = _work_path(uuid.uuid4().hex + "_closure.step")
                _rs_exec = await execute_cad_script(
                    f"{new_code}\n\n"
                    f"import cadquery as cq\n"
                    f"cq.exporters.export(result, r'{_rs_path}')\n"
                )
                if _rs_exec["status"] != "success" or not os.path.exists(_rs_path):
                    try:
                        os.remove(_rs_path)
                    except OSError:
                        pass
                    return None
                report, _ = await _run_aero_stage(
                    {part.part_id: _rs_path}, requirements)
                try:
                    os.remove(_rs_path)
                except OSError:
                    pass
                if report is None:
                    return None
                # Stage the ANALYZED candidate; closure commits it only on
                # improvement (review M1 + best-attempt contract).
                _pending_step.clear()
                _pending_step["code"] = new_code
                _pending_step["part"] = refined_part
                return report
        else:
            async def _refine_aero(rp: str):
                # Diff-refine the assembly: Refiner → apply diff → rebuild
                # changed parts → fresh STEPs → XFOIL. Iteration N+1 starts
                # from iteration N's COMMITTED manifest/scripts.
                cur_manifest = _final_step.get("manifest", manifest)
                cur_scripts = _final_step.get("scripts", part_scripts)
                cur_steps = _final_step.get("steps", step_files)
                cur_certs = _final_step.get("certs", _part_certs)
                new_certs: dict = {}
                diff = await run_refiner(
                    original_manifest=cur_manifest,
                    original_scripts=cur_scripts,
                    refinement_prompt=rp,
                    **selection_kwargs)
                (new_manifest, new_scripts, new_steps,
                 _regen, _skip) = await _apply_diff_and_export(
                    diff, cur_manifest, cur_scripts, cur_steps,
                    cert_sink=new_certs, requirements=requirements, **selection_kwargs, **reference_kwargs)
                if not new_steps:
                    return None
                report, _ = await _run_aero_stage(new_steps, requirements)
                if report is None:
                    return None
                # Stage the ANALYZED candidate (see single path).
                _pending_step.clear()
                _pending_step["manifest"] = new_manifest
                _pending_step["scripts"] = new_scripts
                _pending_step["steps"] = new_steps
                # Reused parts keep their prior certificates; rebuilt parts
                # carry the certificate from their own critic loop.
                _pending_step["certs"] = {
                    p.part_id: new_certs.get(p.part_id, cur_certs.get(p.part_id))
                    for p in new_manifest.parts
                }
                return report

        yield _event("verdict", "running", "Checking design against targets")
        try:
            (design_verdict, _closure_changed,
             aero_report, struct_report) = await run_design_closure(
                requirements, aero_report, struct_report,
                refine_aero=_refine_aero, rerun_struct=_rerun_struct,
                commit_geometry=_commit_geometry)
        except ChatGPTGenerationError as exc:
            yield _event("verdict", "error", _safe_error(exc))
            yield _provider_failure(exc)
            return
        except Exception as _closure_exc:
            # Verdict logic must never cost the user the finished model —
            # the GLB is already encoded; degrade to "no verdict".
            debug_log_error("design_closure", _closure_exc, None)
            design_verdict = None
            _closure_changed = False
            yield _event("verdict", "skipped",
                         f"verdict failed: {_safe_error(str(_closure_exc))}")
        else:
            if design_verdict is not None:
                status = ("done" if design_verdict["overall"] == "pass"
                          else "warning")
                yield _event(
                    "verdict", status,
                    f"{design_verdict['overall']} after "
                    f"{design_verdict['iterations_used']} refinement(s)")
                # One telemetry record per closure run (local-only JSONL,
                # never returned to clients).
                try:
                    from telemetry import log_design_closure  # noqa: PLC0415
                    log_design_closure(
                        overall=design_verdict["overall"],
                        iterations_used=design_verdict.get("iterations_used", 0),
                        criteria=[
                            {"name": c.get("name"), "target": c.get("target"),
                             "actual": c.get("actual"), "passed": c.get("passed")}
                            for c in design_verdict.get("criteria", [])],
                        geometry_changed=_closure_changed,
                    )
                except Exception:
                    pass  # telemetry must never break delivery
            else:
                yield _event("verdict", "skipped", "no design targets to check")

    # Phase 3 (closure): the GLB was encoded *before* the closure loop ran —
    # when closure swapped the geometry, re-export so the delivered model
    # matches the verdict's final iteration (review R3). Runs BEFORE the
    # geometry certificate so the cert can describe the DELIVERED geometry.
    # Uses the exact same export paths as the original delivery
    # (run_single_part_export / deterministic assembler; Assembly.save infers
    # glTF from the .glb extension). A struct-only re-size leaves _final_step
    # empty — the CAD geometry is unchanged, so no re-export is needed.
    _closure_delivered = False  # refined geometry actually replaced the GLB
    if design_verdict is not None and _closure_changed and _final_step:
        _new_glb = _work_path(uuid.uuid4().hex + "_closure.glb")
        _re_exec: dict = {"status": "error"}
        _re_script = ""
        _re_params: dict = {}
        try:
            if single and _final_step.get("code"):
                _re_script = await run_single_part_export(
                    _final_step["code"], _new_glb)
                _re_script, _re_params = parameterize_script(_re_script)
                _re_exec = await _execute_accepted(_re_script, _new_glb, "result")
            elif (not single) and _final_step.get("steps"):
                _re_script = await run_assembly_critic_loop(
                    _final_step["manifest"], _final_step["steps"])
                _re_script = _re_script.replace("output.glb", _new_glb)
                _re_exec = await _execute_accepted(_re_script, _new_glb, "assembly")
                if _re_exec.get("status") == "success":
                    # Same joint gate as the original delivery: refined
                    # geometry that only "ran" is not delivered.
                    from verification.joints import verify_assembly_joints
                    _re_joints = await verify_assembly_joints(
                        _re_exec["acceptance"]["step"], _final_step["manifest"])
                    if _re_joints.get("passed") is not True:
                        _re_exec = {"status": "error"}
        except Exception as _re_exc:
            debug_log_error("closure_reexport", _re_exc, None)
            _re_exec = {"status": "error"}
        if _re_exec.get("status") == "success" and os.path.exists(_new_glb):
            with open(_new_glb, "rb") as f:
                glb_b64 = base64.b64encode(f.read()).decode("utf-8")
            # The delivered geometry, its captured acceptance evidence, and
            # the scripts/manifest returned to the client all move together.
            final_script = _re_script.replace(_new_glb, "output.glb")
            result = _re_exec
            if single:
                param_dict_final = _re_params
                code = _final_step["code"]
            else:
                manifest = _final_step["manifest"]
                parts = manifest.parts
                part_scripts = _final_step["scripts"]
                step_files = _final_step["steps"]
                _part_certs = _final_step["certs"]
                assembly_joint_report = _re_joints
            _closure_delivered = True
        # Always clean up the temp GLB — a failed export may still have
        # written a partial file.
        try:
            os.remove(_new_glb)
        except OSError:
            pass
        # Export failure → keep the original GLB. The verdict still reports
        # honestly: its criteria reflect the refined analysis, and the stale
        # GLB is the previous validated geometry, never a broken one.

    # Geometry certificate — aggregate across all parts.
    # Multi-part: use the certs collected during _build_part().
    # Single-part: save a temp STEP and run the required delivery check.
    geometry_certificate: dict | None = None
    try:
        from verification.geometry import certify_geometry
        from verification.material import resolve_material, mass_properties as _mass_props

        # Domain F: pass the propulsion_spec through so the cert gains the
        # throat/exit area, geometric expansion ratio, and channel-count fields.
        _prop_spec = getattr(requirements, "propulsion_spec", None) if requirements else None

        if single:
            # Evidence comes from the exact captured native revision, not a
            # separate execution of the unparameterized model source.
            geometry_certificate = dict(result["acceptance"]["geometry_certificate"])
        else:
            # Multi-part: merge per-part certs — aggregate volume + surface area,
            # overall passed = all parts passed.
            if _part_certs:
                all_passed = (
                    len(_part_certs) == len(parts)
                    and set(_part_certs) == {p.part_id for p in parts}
                    and all(
                        isinstance(c, dict) and c.get("passed") is True
                        for c in _part_certs.values()
                    )
                )
                total_vol = sum(
                    (c["volume_mm3"] or 0.0)
                    for c in _part_certs.values()
                    if c is not None and c["volume_mm3"] is not None
                )
                total_sa = sum(
                    (c["surface_area_mm2"] or 0.0)
                    for c in _part_certs.values()
                    if c is not None and c["surface_area_mm2"] is not None
                )
                all_failures: list[str] = []
                for pid, c in _part_certs.items():
                    if c:
                        for f in c.get("failures", []):
                            all_failures.append(f"{pid}: {_safe_error(f)}")
                # Component coverage remains required, but cannot replace a
                # certificate of the final positioned assembly.
                geometry_certificate = dict(result["acceptance"]["geometry_certificate"])
                geometry_certificate["passed"] = geometry_certificate["passed"] is True and all_passed
                geometry_certificate["part_count"] = len(_part_certs)
                geometry_certificate["per_part"] = {
                    pid: _client_cert(c) for pid, c in _part_certs.items()
                }
                geometry_certificate["failures"] = geometry_certificate["failures"] + all_failures
                if assembly_joint_report is not None:
                    geometry_certificate["assembly_joints"] = assembly_joint_report

        # Domain F: requested throat/exit areas and expansion ratio are spec
        # metadata, not measurements, for single- and multi-part results alike.
        if geometry_certificate is not None and _prop_spec is not None:
            from verification.geometry import _propulsion_fields
            geometry_certificate["requested_spec_metadata"] = _propulsion_fields(_prop_spec)

        # Augment cert with material mass if we have volume + requirements
        if geometry_certificate and geometry_certificate.get("volume_mm3"):
            _mat_class = getattr(requirements, "material_class", None) if requirements else None
            _mat_name, _density = resolve_material(_mat_class)
            _mass = _mass_props(geometry_certificate["volume_mm3"], _density)
            geometry_certificate["material"] = _mat_name
            geometry_certificate["mass_g"] = _mass["mass_g"]
            geometry_certificate["mass_kg"] = _mass["mass_kg"]

    except Exception as _cert_exc:
        logger.debug("geometry certificate generation failed: %s", _cert_exc)
        geometry_certificate = None

    # Port Text-2-CAD's fail-closed acceptance principle: compilation alone
    # cannot turn a missing or failed required geometry check into success.
    if geometry_certificate is None or geometry_certificate.get("passed") is not True:
        message = "Required geometry validation failed or was unavailable."
        yield _event("geometry", "error", message)
        yield f"data: {json.dumps({'step': 'complete', 'assurance': _ASSURANCE_UNVERIFIED, 'status': 'error', 'message': message, 'script': final_script})}\n\n"
        return

    # Bill of materials (assemblies): identical parts collapse into quantities;
    # per-part mass comes from each part's certified volume and the resolved
    # material. Advisory only - a BOM failure never costs the user the model.
    bom_payload: dict | None = None
    if not single:
        try:
            from verification.bom import build_bom
            from verification.material import resolve_material, mass_properties as _bom_mass
            _bom_mat_class = getattr(requirements, "material_class", None) if requirements else None
            _bom_mat, _bom_density = resolve_material(_bom_mat_class)
            _bom_certs: dict[str, dict | None] = {}
            for _pid, _c in _part_certs.items():
                if isinstance(_c, dict) and _c.get("volume_mm3"):
                    _bom_certs[_pid] = {
                        **_c, "mass_g": _bom_mass(_c["volume_mm3"], _bom_density)["mass_g"],
                    }
                else:
                    _bom_certs[_pid] = _c
            bom_payload = build_bom(manifest, _bom_certs, _bom_mat)
        except Exception as _bom_exc:
            logger.debug("BOM generation skipped: %s", _bom_exc)

    # Fastener helpers produce simplified geometry; label it so a delivered
    # bolt/nut is never read as manufacturing-thread or fit evidence.
    from verification.fasteners import fastener_evidence
    _fastener_label = fastener_evidence({manifest.parts[0].part_id: code} if single else part_scripts)
    if _fastener_label is not None:
        geometry_certificate["fastener_representation"] = _fastener_label

    # Bind evidence to the portable source returned to the editor, not the
    # server-owned transient GLB pathname used during capture.
    final_script = final_script.replace(output_filename, "output.glb")

    # Attached files: how every size in them was used, and for 3D files to be recreated, the delivered STEP
    # measured the same way the file was. Information for the reader; it never blocks or upgrades a result.
    reference_payload: dict = {}
    if references is not None:
        reference_payload = {
            "references": references.report(stated_dimensions, confirmed_dimensions or ()),
            "reference_comparison": await compare_result(references, result["acceptance"]["step"]),
        }

    # CAD-file delivery: persist the exact bytes the acceptance gate validated
    # (the same revision the viewer shows) - never a re-execution of the script.
    try:
        run_id, downloads = artifacts.publish(result["acceptance"])
    except Exception as _art_exc:  # downloads are an extra; never cost the model
        logger.warning("artifact publish failed: %s", _art_exc)
        run_id, downloads = "", {}
    complete_payload = {
        "step": "complete",
        "assurance": _ASSURANCE_UNVERIFIED,
        "status": "done",
        "run_id": run_id,
        "downloads": downloads,
        "bom": bom_payload,             # parts list + CSV (multi-part only)
        "glb": glb_b64,
        "manifest": manifest.model_dump(mode="json"),
        "scripts": {manifest.parts[0].part_id: code} if single else part_scripts,
        "script": final_script,
        "parameters": param_dict_final,  # T1-06
        "export_formats": get_available_formats(),  # T2-09
        "pmi_detected": pmi_detected,   # T3-08: hints frontend to offer PMI annotation
        "aero_report": aero_report,     # Phase 3: PolarReport dict or None
        "struct_report": struct_report, # Phase 4: StructuralReport dict or None
        "design_verdict": design_verdict,  # Phase 5: DesignVerdict dict or None
        "geometry_certificate": geometry_certificate,  # G-05: post-compile cert
        # Parts that compiled but failed a verification check (e.g. bbox vs the
        # requested key_dimensions); empty when every check passed.
        "verification": {
            "degraded": bool(_part_verification),
            "parts": _part_verification,
        },
        **reference_payload,
    }
    yield f"data: {json.dumps(complete_payload)}\n\n"


@app.post("/route")
@limiter.limit("15/minute")
async def route_prompt(body: GenerateRequest, request: Request):
    """Provider-free route decision: the checked-capability `route` event for this prompt, or null.

    The UI calls this before /clarify and /plan so a checked-capability prompt never reaches a
    provider. Same deterministic router as /generate; no key, no model call.
    """
    return {"route": _request_route(body)}


@app.post("/clarify")
@limiter.limit("15/minute")
async def clarify_prompt(body: FreeformRequest, request: Request):
    """Run the pre-Planner clarifier and return a list of ambiguities.

    Returns {"ambiguities": []} if the prompt is sufficiently detailed.
    This is a fast call — the frontend should not block generation on it.
    """
    if (event := _request_route(body)) is not None:
        return {"ambiguities": [], "route": event}
    selection = _generation_selection(body, request)
    references = await _read_references(body, selection)
    if references is None:
        return {"ambiguities": await run_clarifier(body.brief(), **_selection_kwargs(selection))}
    # Questions the file itself raises come first; they need no model beyond the one that read the drawing.
    questions = references.report()["questions"][:4]
    asked = await run_clarifier(body.brief(), references=references, **_selection_kwargs(selection))
    # The page sends each question back beside its answer, as the user's own words. A number that only the file
    # holds must not come back that way and outrank what was measured.
    asked = [q for q in asked if not new_numbers(q, body.own_words())]
    return {"ambiguities": list(dict.fromkeys(questions + asked))[:5]}


@app.post("/requirements")
@limiter.limit("15/minute")
async def extract_requirements(body: FreeformRequest, request: Request):
    """T2-12: Run the Requirements Engineering Agent on a prompt.

    Returns a DesignRequirements JSON without running the Planner.
    Useful for previewing extracted specs before planning.
    """
    if (event := _request_route(body)) is not None:
        return {"status": "routed", "route": event}
    selection = _generation_selection(body, request)
    references = await _read_references(body, selection)
    reqs = await _text_requirements(body, _selection_kwargs(selection))
    if references is not None:
        stated = getattr(reqs, "key_dimensions", None)
        reqs = references.apply(reqs, purpose=body.brief())
        return {"status": "ok", "requirements": reqs.model_dump(), "references": references.report(stated)}
    if reqs is None:
        return {"status": "error", "detail": "REA failed to extract requirements"}
    return {"status": "ok", "requirements": reqs.model_dump()}


@app.post("/plan")
@limiter.limit("10/minute")
async def plan_assembly(body: FreeformRequest, request: Request, response: Response):
    """Run the Planner agent (with REA) and return the AssemblyManifest as JSON.
    Does NOT run Machinists. Allows the frontend to show the plan before execution.
    """
    if (event := _request_route(body)) is not None:
        return {"status": "routed", "route": event}
    selection = _generation_selection(body, request)
    selection_kwargs = _selection_kwargs(selection)
    binding = _plan_binding(body, request, response)
    if binding is None:
        raise HTTPException(400, "Invalid generation session.")
    response.headers["Cache-Control"] = "no-store"
    plan_t0 = time.monotonic()
    logger.info("/plan: received prompt (%d chars, %d files)", len(body.prompt), len(body.references))
    references = await _read_references(body, selection)
    reference_kwargs = {"references": references} if references is not None else {}
    stated_dimensions: dict | None = None
    try:
        rea_t0 = time.monotonic()
        try:
            requirements = await asyncio.wait_for(_text_requirements(body, selection_kwargs), timeout=45)
            logger.info(
                "/plan: REA finished in %.1fs (requirements=%s)",
                time.monotonic() - rea_t0,
                "present" if requirements is not None else "none",
            )
        except TimeoutError:
            if isinstance(selection, ChatGPTSelection):
                raise ChatGPTGenerationError("stream_timeout") from None
            logger.warning(
                "/plan: REA timed out after %.1fs — continuing without requirements",
                time.monotonic() - rea_t0,
            )
            requirements = None
        if references is not None:
            stated_dimensions = getattr(requirements, "key_dimensions", None)
            requirements = references.apply(requirements, purpose=body.brief())

        planner_t0 = time.monotonic()
        try:
            manifest = await asyncio.wait_for(
                run_planner(body.brief(), requirements=requirements, **selection_kwargs, **reference_kwargs),
                timeout=150,
            )
        except TimeoutError:
            if isinstance(selection, ChatGPTSelection):
                raise ChatGPTGenerationError("stream_timeout") from None
            elapsed = time.monotonic() - planner_t0
            logger.error("/plan: Planner timed out after %.1fs", elapsed)
            debug_log_error(
                "planner_preview",
                TimeoutError(f"Planner timed out after {elapsed:.1f}s"),
                {"prompt": body.prompt[:500]},
            )
            return {
                "status": "error",
                "detail": f"Planner timed out after {elapsed:.1f}s (Gemini call did not return)",
            }
        logger.info(
            "/plan: Planner finished in %.1fs (%d parts, %d mates) — total %.1fs",
            time.monotonic() - planner_t0,
            len(manifest.parts),
            len(manifest.mating_rules),
            time.monotonic() - plan_t0,
        )
    except ChatGPTGenerationError:
        raise
    except Exception as e:
        logger.exception("/plan: failed after %.1fs", time.monotonic() - plan_t0)
        debug_log_error("planner_preview", e, {"prompt": body.prompt[:500]})
        return {"status": "error", "detail": _safe_error(e)}

    dof_violations = validate_dof_ranges(manifest)
    kinematic_meta = extract_kinematic_metadata(manifest)
    plan_id = _generation_plans.store(
        binding, GenerationPlan(requirements, manifest, references=references, stated_dimensions=stated_dimensions),
        ttl=PLAN_TTL_SECONDS)
    if references is not None:  # its pictures leave memory on time, not with the next plan
        asyncio.get_running_loop().call_later(PLAN_TTL_SECONDS + 1, _generation_plans.purge)

    return {
        "status": "ok",
        "plan_id": plan_id,
        "assembly_name": manifest.assembly_name,
        "parts": [
            {
                "part_id": p.part_id,
                "description": p.description[:200],
                "anchor_tags": p.anchor_tags,
            }
            for p in manifest.parts
        ],
        "mating_rules": [
            {
                "source_part_id": r.source_part_id,
                "source_anchor": r.source_anchor,
                "target_part_id": r.target_part_id,
                "target_anchor": r.target_anchor,
                "mate_type": r.mate_type.value if r.mate_type else None,
                "translation": r.translation,
                "dof_min": r.dof_min,
                "dof_max": r.dof_max,
                "dof_unit": r.dof_unit,
                "coupling_ratio": r.coupling_ratio,
            }
            for r in manifest.mating_rules
        ],
        "part_count": len(manifest.parts),
        "is_single_part": len(manifest.parts) == 1,
        "dof_violations": dof_violations,   # T2-02
        "kinematic": kinematic_meta,        # T2-03
        **({"references": references.report(stated_dimensions)} if references is not None else {}),
    }


async def _execute_accepted(script: str, output_path: str, output_variable: str = "auto") -> dict:
    """Capture one native revision and write only its accepted STEP-derived GLB."""
    from verification.acceptance import accept_script, AcceptanceError
    try:
        delivery = await accept_script(script.replace(output_path, "output.glb"),
                                       output_variable=output_variable, execute=execute_cad_script)
        with open(output_path, "wb") as stream:
            stream.write(delivery["glb"])
        return {"status": "success", "acceptance": delivery}
    except AcceptanceError as exc:
        return {"status": "error", "traceback": str(exc)}


# A dedicated fixed worker consumes only the strict spec, never Python source.
from dragsters.spec import DragsterSpec
from dragsters.spec_v2 import DragsterSpecV2
from dragsters.styles import REGISTRY as DRAGSTER_STYLES, load_preset as dragster_preset
from dragsters.api import stream as dragster_stream


from engineering.api import BodyLimitedRoute as _BodyLimitedRoute


@limiter.limit("5/minute")
async def generate_dragster(body: DragsterSpec | DragsterSpecV2, request: Request):
    request.state.dragster_attempt_id = uuid.uuid4().hex
    return StreamingResponse(dragster_stream(body, request, _safe_error, request.app.state.dragster_runner),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# Pre-parse body cap (MIRUM_ENGINEERING_MAX_BODY_BYTES, 64 KiB): the spec is parsed before the
# rate limiter runs and invalid bodies are not counted, so an unbounded body must never be buffered.
app.router.add_api_route("/dragsters/generate", generate_dragster, methods=["POST"],
                         route_class_override=_BodyLimitedRoute)


@app.get("/dragsters/presets")
@limiter.limit("30/minute")
async def dragster_presets(request: Request):
    return {"styles": [{"name": name, "label": entry.label,
                        "preset": dragster_preset(name).model_dump(mode='json')}
                       for name, entry in DRAGSTER_STYLES.items()]}


class DragsterInterpretRequest(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    prompt: str = Field(min_length=1, max_length=2000)
    base_spec: DragsterSpecV2 | None = None


@limiter.limit("10/minute")
async def interpret_dragster(body: DragsterInterpretRequest, request: Request):
    from dragsters.extraction import interpret, ExtractionUnavailable, InvalidBaseSpec, UNAVAILABLE_MESSAGE
    if not config.ENGINEERING_AI_DRAFTS:  # flag is read once at import (config); the attribute is checked per request; restart to change
        return JSONResponse(status_code=503, content={'message': _safe_error(UNAVAILABLE_MESSAGE)})
    try:
        return await interpret(body.prompt, body.base_spec)
    except InvalidBaseSpec:
        return JSONResponse(status_code=422, content={'detail': [
            {'loc': ['body', 'base_spec'], 'msg': 'base_spec failed validation', 'type': 'value_error'}]})
    except ExtractionUnavailable:
        return JSONResponse(status_code=503, content={'message': _safe_error(UNAVAILABLE_MESSAGE)})


app.router.add_api_route("/dragsters/interpret", interpret_dragster, methods=["POST"],
                         route_class_override=_BodyLimitedRoute)


@app.post("/generate")
@limiter.limit("5/minute")
async def generate(body: BuildRequest, request: Request):
    stream_headers = {"Cache-Control": "no-store"}
    plan = None
    if body.plan_id is not None:
        binding = _plan_binding(body, request)
        if binding is not None:
            plan = _generation_plans.lookup(body.plan_id, binding)
        if plan is None:
            raise HTTPException(409, "Plan is invalid or expired. Preview the design again.", headers=stream_headers)
    elif (event := _request_route(body)) is not None:
        return StreamingResponse(iter([f"data: {json.dumps(event)}\n\n"]),
                                 media_type="text/event-stream", headers=stream_headers)

    selection = _generation_selection(body, request)
    return StreamingResponse(
        _pipeline(body.brief(), run_aero=body.run_aero, run_struct=body.run_struct,
                  selection=selection, plan=plan, check_route=False,
                  **({"body": body, "confirmed_dimensions": body.confirmed_dimensions} if body.references else {})),
        media_type="text/event-stream",
        headers=stream_headers,
    )


@app.get("/download/{run_id}/{fmt}")
@limiter.limit("60/minute")
async def download_artifact(run_id: str, fmt: str, request: Request):
    """Serve a generated CAD file (the accepted STEP, or the GLB mesh).

    STEP is the format SolidWorks, NX, Onshape and Fusion import as real B-rep
    geometry. ``run_id`` is a server-generated uuid4 hex, validated with
    fullmatch and re-checked for containment before any filesystem access
    (see artifacts.run_dir / artifact_path). Authentication is enforced by the
    global MIRUM_ACCESS_TOKEN middleware.
    """
    from fastapi import HTTPException  # noqa: PLC0415
    from fastapi.responses import FileResponse  # noqa: PLC0415

    artifacts.sweep()
    if fmt not in artifacts.FORMATS:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown format. Available: {', '.join(artifacts.FORMATS)}",
        )
    path = artifacts.artifact_path(run_id, fmt)
    if path is None or not path.is_file():
        # Malformed id and missing file are indistinguishable; the id is never
        # echoed back.
        raise HTTPException(status_code=404, detail="Artifact not found or expired.")

    filename, media_type = artifacts.FORMATS[fmt]
    return FileResponse(
        str(path),
        media_type=media_type,
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/run")
@limiter.limit("10/minute")
async def run_script(body: RunRequest, request: Request):
    """Deliver only structurally accepted STEP-derived geometry, not a preview."""
    from verification.acceptance import accept_script, AcceptanceError
    try:
        delivery = await accept_script(body.script, execute=execute_cad_script)
    except AcceptanceError as exc:
        debug_log_event("run_script", "structural acceptance rejected", {"reason": str(exc)})
        return {"status": "error", "detail": _safe_error(exc)}
    return {"status": "ok", "glb": base64.b64encode(delivery["glb"]).decode("utf-8"),
            "geometry_certificate": delivery["geometry_certificate"]}


@app.get("/auth/check")
async def auth_check():
    """Cheap probe the UI uses to validate an access token (gated by middleware)."""
    return {"ok": True}


# Explicit typed, no-LLM engineering path; existing routes retain their scope.
from engineering.api import attach_engineering_routes
attach_engineering_routes(app, limiter)
from engineering.api_v1 import attach_v1_routes
attach_v1_routes(app, limiter)
from engineering.api_programs import attach_program_routes
attach_program_routes(app, limiter)
from gliders.api import attach_glider_routes
attach_glider_routes(app, limiter)
from cem.api import attach_cem_routes
attach_cem_routes(app, limiter)
from reference_inputs.api import attach_reference_routes
attach_reference_routes(app, limiter)


@app.get("/stats")
@limiter.limit("30/minute")
async def get_stats(request: Request):
    """Return failure rate statistics stratified by domain and operation type."""
    try:
        from failure_analysis import generate_failure_report
        return generate_failure_report()
    except Exception as e:
        return {"error": _safe_error(str(e))}


# ---------------------------------------------------------------------------
# T2-08: Multi-turn conversational refinement
# ---------------------------------------------------------------------------

class RefineRequest(BaseModel):
    """Request body for /refine."""
    original_manifest: dict = Field(
        ...,
        description="The AssemblyManifest JSON from the prior /generate or /plan run.",
    )
    original_scripts: dict[str, str] = Field(
        default_factory=dict,
        description="Map of part_id -> CadQuery script from the prior run.",
    )
    refinement_prompt: str = Field(
        ...,
        max_length=2000,
        description="What to change about the existing assembly.",
    )
    from_files: bool = Field(
        default=False,
        description="True when the design came from uploaded files, so its parts are never kept as examples.",
    )
    session_id: str = Field(
        default="",
        description="Optional session identifier for telemetry grouping.",
    )


@app.post("/export/parasolid")
@limiter.limit("5/minute")
async def export_to_parasolid(body: RunRequest, request: Request):
    """T2-09: Export a CadQuery script's output as Parasolid .x_t.

    Executes the script to produce a STEP file, then converts it to
    Parasolid using CAD Exchanger SDK (commercial license required).
    Falls back to STEP if CAD Exchanger is not available.

    Returns: {"format": "parasolid"|"step", "data_b64": "...", "filename": "..."}
    """
    import tempfile
    from pathlib import Path
    from exporters import export_parasolid
    from verification.acceptance import accept_script, AcceptanceError

    try:
        delivery = await accept_script(body.script, execute=execute_cad_script)
    except AcceptanceError as exc:
        return {"status": "error", "detail": _safe_error(exc)}
    with tempfile.TemporaryDirectory(prefix="export-", dir=_WORK_DIR) as temporary:
        stage = Path(temporary)
        step_path = stage / "validated-input.step"
        step_path.write_bytes(delivery["step"])
        # Different basenames prevent the legacy same-file fallback copy.
        success, actual_path = export_parasolid(str(step_path), str(stage / "converted.x_t"),
                                                fallback_to_step=True)
        if success:
            return {"status": "error", "detail": "Parasolid conversion is not yet revalidated; use the verified STEP export."}
        try:
            output = Path(actual_path)
            if output.resolve().parent != stage.resolve():
                raise ValueError("Export escaped its owned workspace")
            data = output.read_bytes()
        except (OSError, ValueError):
            return {"status": "error", "detail": "Export file could not be read."}
        if data != delivery["step"]:
            return {"status": "error", "detail": "STEP fallback changed the accepted artifact."}
        return {"status": "ok", "format": "step",
                "data_b64": base64.b64encode(data).decode("utf-8"),
                "filename": "assembly.step", "geometry_certificate": delivery["geometry_certificate"],
                "note": "Verified STEP provided; Parasolid output validation is not supported."}


@app.post("/refine")
@limiter.limit("10/minute")
async def refine_assembly(body: RefineRequest, request: Request):
    """Multi-turn refinement endpoint.

    Takes an existing AssemblyManifest + CadQuery scripts + a natural-language
    refinement request. Runs the RefinerAgent to compute a ManifestDiff, then:
    1. Applies the diff to produce an updated manifest.
    2. Re-runs the Machinist + Critic Loop ONLY for modified/added parts.
    3. Re-assembles using all scripts (reused + re-generated).
    4. Returns the new .glb, updated script, and updated manifest.

    Refinement telemetry (original_script, refinement_prompt, revised_script)
    is logged for future instruction-following fine-tuning.
    """
    # Reconstruct manifest from dict
    from schemas import AssemblyManifest, RefinementRequest as RR
    try:
        original_manifest = AssemblyManifest.model_validate(body.original_manifest)
    except Exception as e:
        return {"status": "error", "detail": f"Invalid manifest: {_safe_error(e)}"}

    # Run refiner to get diff
    try:
        diff = await run_refiner(
            original_manifest=original_manifest,
            original_scripts=body.original_scripts,
            refinement_prompt=body.refinement_prompt,
        )
    except Exception as e:
        logger.exception("RefinerAgent failed")
        return {"status": "error", "detail": _safe_error(e)}

    # Apply diff: updated manifest + rebuilt parts + reused-part STEP exports.
    # Shared with the design-closure loop in _pipeline (_apply_diff_and_export).
    try:
        (updated_manifest, new_scripts, step_files,
         parts_to_regenerate, parts_to_skip) = await _apply_diff_and_export(
            diff, original_manifest, body.original_scripts,
            **({"reusable": False} if body.from_files else {}))
    except Exception as e:
        logger.exception("ManifestDiff apply/rebuild failed")
        return {"status": "error", "detail": _safe_error(e)}

    # Assemble
    output_filename = _work_path(uuid.uuid4().hex + ".glb")
    try:
        asm_script = await run_assembly_critic_loop(updated_manifest, step_files)
        asm_script = asm_script.replace("output.glb", output_filename)
        exec_result = await _execute_accepted(asm_script, output_filename, "assembly")
    except Exception as e:
        return {"status": "error", "detail": _safe_error(e)}

    if exec_result["status"] == "error":
        return {"status": "error", "detail": _safe_error(exec_result["traceback"])}
    from verification.joints import verify_assembly_joints
    joint_report = await verify_assembly_joints(exec_result["acceptance"]["step"], updated_manifest)
    if joint_report.get("passed") is not True:
        try:
            os.remove(output_filename)
        except OSError:
            pass
        failures = "; ".join(joint_report.get("failures", [])[:5]) or "unavailable"
        return {"status": "error", "detail": _safe_error(f"Assembly joint verification failed: {failures}")}
    exec_result["acceptance"]["geometry_certificate"]["assembly_joints"] = joint_report

    if not os.path.exists(output_filename):
        return {"status": "error", "detail": "Assembly succeeded but no .glb was produced."}

    with open(output_filename, "rb") as f:
        glb_b64 = base64.b64encode(f.read()).decode("utf-8")
    os.remove(output_filename)

    # Log refinement triple for future fine-tuning
    try:
        from telemetry import log_attempt
        for pid in parts_to_regenerate:
            if pid in new_scripts and pid in body.original_scripts:
                log_attempt(
                    part_id=f"refinement:{pid}",
                    domain="refine",
                    attempt=0,
                    code=new_scripts[pid],
                    error=None,
                    success=True,
                    reusable=not body.from_files,
                )
    except Exception:
        pass

    return {
        "status": "ok",
        "glb": glb_b64,
        "script": asm_script.replace(output_filename, "output.glb"),
        "geometry_certificate": exec_result["acceptance"]["geometry_certificate"],
        "updated_manifest": updated_manifest.model_dump(),
        "updated_scripts": new_scripts,
        "regenerated_parts": list(parts_to_regenerate),
        "reused_parts": list(parts_to_skip),
        "diff_summary": {
            "modified": diff.modified_parts,
            "added": [p.part_id for p in diff.added_parts],
            "removed": diff.removed_parts,
            "mates_updated": len(diff.modified_mates),
        },
    }


# ---------------------------------------------------------------------------
# T3-08: PMI extraction and STEP annotation endpoint
# ---------------------------------------------------------------------------

class PMIRequest(BaseModel):
    """Request body for /pmi/extract."""
    prompt: str = Field(..., max_length=5000)   # same limit as GenerateRequest
    part_id: str
    script: str = ""


class PMIAnnotateRequest(BaseModel):
    """Request body for /pmi/annotate: the STEP is named by run id, never by path."""
    model_config = ConfigDict(extra="forbid")   # legacy `step_path` clients fail loudly (422)
    prompt: str = Field(..., max_length=5000)
    part_id: str = Field(..., max_length=128)
    run_id: str = Field(..., max_length=64)     # opaque id from the pipeline "complete" event


@app.post("/pmi/extract")
@limiter.limit("30/minute")
async def extract_pmi(body: PMIRequest, request: Request):
    """T3-08: Extract PMI annotations from a design prompt.

    Uses regex-based extraction (fast) with optional LLM refinement.
    Returns the extracted PMIAnnotation list in JSON format.

    Use before /pmi/annotate to preview what PMI will be attached.
    """
    # Fast regex extraction
    pmi = extract_pmi_from_prompt(body.prompt, body.part_id)
    if pmi is None:
        return {
            "status": "ok",
            "has_pmi": False,
            "message": "No tolerance callouts detected in prompt.",
            "annotations": [],
        }

    return {
        "status": "ok",
        "has_pmi": True,
        "part_id": pmi.part_id,
        "general_tolerance": pmi.general_tolerance,
        "material_spec": pmi.material_spec,
        "annotations": [
            {
                "face_selector": a.face_selector,
                "tolerance_type": a.tolerance_type,
                "value": a.value,
                "reference_dimension": a.reference_dimension,
                "datum_labels": a.datum_labels,
            }
            for a in pmi.annotations
        ],
    }


# ---------------------------------------------------------------------------
# T2-16: Aerodynamic polar plot generation
# ---------------------------------------------------------------------------

class PlotsRequest(BaseModel):
    """Request body for /analysis/plots (T2-16)."""
    naca_code: str = Field(
        ...,
        description="4-digit NACA code, e.g. '0012'.",
        min_length=4, max_length=6,
    )
    polar: dict = Field(
        ...,
        description="PolarReport.model_dump() dict from the /generate complete event.",
    )
    design_alpha: float = Field(
        default=4.0,
        description="Angle of attack (degrees) at which to render the Cp distribution.",
        ge=-20.0, le=30.0,
    )
    reynolds: float = Field(default=1_000_000.0, gt=0)
    mach: float = Field(default=0.0, ge=0.0, le=1.0)
    n_crit: float = Field(default=9.0, ge=0.0, le=20.0)
    session_id: str = Field(
        default="",
        description="Optional session identifier for telemetry grouping.",
        max_length=64,
    )


@app.post("/analysis/plots")
@limiter.limit("10/minute")
async def generate_analysis_plots(body: PlotsRequest, request: Request):
    """T2-16: Generate aerodynamic polar plots as base64 PNGs.

    Generates three server-side matplotlib charts:
      - cl_alpha : Cl vs Î± with stall_alpha marker and Cl_max annotation
      - cd_alpha : Cd vs Î± on a log-scale Y-axis
      - cp_dist  : Cp distribution at *design_alpha* (upper/lower surfaces,
                   filled between).  Requires XFOIL; null on failure.

    The Cl and Cd charts are pure Python (fast, no subprocess).
    The Cp chart spawns XFOIL — it returns null rather than an error if
    XFOIL is unavailable, so the endpoint never blocks the frontend.

    Returns
    -------
    JSON with keys: status, cl_alpha, cd_alpha, cp_dist
    cl_alpha and cd_alpha are always populated on success.
    cp_dist may be null if XFOIL is not available.
    """
    import asyncio as _asyncio
    import sys
    from pathlib import Path as _Path

    # Ensure analysis/ is importable (repo root is parent of backend/)
    _repo_root = _Path(__file__).resolve().parent.parent
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))

    try:
        from analysis.plots import plot_cl_alpha, plot_cd_alpha, plot_cp_dist  # noqa: PLC0415
    except ImportError as imp_err:
        logger.error("/analysis/plots: import failed: %s", imp_err)
        return {"status": "error", "detail": f"plots module unavailable: {imp_err}"}

    polar = body.polar

    # Cl and Cd charts: pure matplotlib, run in thread pool to stay async-safe
    try:
        cl_b64 = await _asyncio.to_thread(plot_cl_alpha, polar)
        cd_b64 = await _asyncio.to_thread(plot_cd_alpha, polar)
    except Exception as chart_err:
        logger.exception("/analysis/plots: chart generation failed")
        return {"status": "error", "detail": _safe_error(chart_err)}

    # Cp distribution: XFOIL subprocess — best-effort, never blocks the response
    cp_b64: str | None = None
    try:
        cp_b64 = await _asyncio.to_thread(
            plot_cp_dist,
            body.naca_code,
            body.design_alpha,
            body.reynolds,
            body.mach,
            body.n_crit,
        )
    except Exception as cp_err:
        logger.warning("/analysis/plots: Cp plot failed: %s", cp_err)
        # cp_b64 stays None — frontend shows placeholder

    return {
        "status": "ok",
        "cl_alpha": cl_b64,
        "cd_alpha": cd_b64,
        "cp_dist": cp_b64,
    }


@app.post("/analysis/pdf")
@limiter.limit("5/minute")
async def generate_xfoil_pdf_report(body: PlotsRequest, request: Request):
    """PDF-03: Generate and stream an XFOIL aerodynamic report as a PDF.

    Accepts the same request body as /analysis/plots.  Generates all three
    matplotlib charts server-side, then calls analysis/pdf_report.py to
    assemble a multi-page branded PDF and streams the raw bytes back to the
    client with Content-Disposition: attachment.

    Rate-limited to 5/min (heavier than /analysis/plots) because PDF
    generation invokes matplotlib twice plus an optional XFOIL Cp run.

    Returns
    -------
    application/pdf stream with filename mirum_naca{code}_re{re:.0e}.pdf
    """
    import asyncio as _asyncio
    import sys
    from fastapi.responses import Response as _Response
    from pathlib import Path as _Path

    # Ensure analysis/ is importable (repo root is parent of backend/)
    _repo_root = _Path(__file__).resolve().parent.parent
    if str(_repo_root) not in sys.path:
        sys.path.insert(0, str(_repo_root))

    try:
        from analysis.plots import plot_cl_alpha, plot_cd_alpha, plot_cp_dist  # noqa: PLC0415
        from analysis.pdf_report import generate_xfoil_pdf  # noqa: PLC0415
    except ImportError as imp_err:
        logger.error("/analysis/pdf: import failed: %s", imp_err)
        return {"status": "error", "detail": f"pdf module unavailable: {imp_err}"}

    polar = body.polar

    # Generate Cl and Cd charts in a thread (blocking matplotlib)
    try:
        cl_b64 = await _asyncio.to_thread(plot_cl_alpha, polar)
        cd_b64 = await _asyncio.to_thread(plot_cd_alpha, polar)
    except Exception as chart_err:
        logger.exception("/analysis/pdf: chart generation failed")
        return {"status": "error", "detail": _safe_error(chart_err)}

    # Cp distribution — best-effort, XFOIL may be absent
    cp_b64: str | None = None
    try:
        cp_b64 = await _asyncio.to_thread(
            plot_cp_dist,
            body.naca_code,
            body.design_alpha,
            body.reynolds,
            body.mach,
            body.n_crit,
        )
    except Exception as cp_err:
        logger.warning("/analysis/pdf: Cp plot failed (skipped): %s", cp_err)

    # Assemble PDF in a thread (fpdf2 is CPU-bound)
    try:
        pdf_bytes = await _asyncio.to_thread(
            generate_xfoil_pdf, polar, cl_b64, cd_b64, cp_b64
        )
    except Exception as pdf_err:
        logger.exception("/analysis/pdf: PDF generation failed")
        return {"status": "error", "detail": _safe_error(pdf_err)}

    naca = body.naca_code
    re = body.reynolds
    filename = f"mirum_naca{naca}_re{re:.0e}.pdf"

    return _Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/pmi/annotate")
@limiter.limit("10/minute")
async def annotate_step_with_pmi(body: PMIAnnotateRequest, request: Request):
    """T3-08: Attach PMI annotations to a generated run's STEP file.

    Takes the opaque ``run_id`` from the pipeline's "complete" event (the same
    id used by GET /download/{run_id}/step) and a design prompt, extracts PMI
    from the prompt, attaches it to a copy of the run's STEP using XCAF, and
    returns the annotated STEP as base64. The stored artifact is never
    modified. No client-supplied filesystem path is accepted.

    Falls back to writing a .pmi.json sidecar if XCAF is unavailable.
    """
    # Pure regex, run first so a no-PMI prompt does not reveal whether the run
    # id exists. (A prompt with PMI still does; acceptable for a uuid4 id.)
    pmi = extract_pmi_from_prompt(body.prompt, body.part_id)
    if pmi is None:
        return {
            "status": "ok",
            "has_pmi": False,
            "message": "No PMI annotations found in prompt — STEP file unchanged.",
        }

    artifacts.sweep()
    step_resolved = artifacts.artifact_path(body.run_id, "step")
    if step_resolved is None or not step_resolved.is_file():
        # Malformed, unknown and expired ids are indistinguishable; the id is
        # never echoed back.
        return {"status": "error", "detail": "Artifact not found or expired."}

    output_path = _work_path(uuid.uuid4().hex + "_pmi.step")
    try:
        success, result_path = attach_pmi_to_step(str(step_resolved), [pmi], output_path)
        if not success:
            logger.warning("PMI attach failed: %s", _safe_error(result_path))
            return {"status": "error", "detail": "PMI annotation failed"}
        if result_path != output_path:
            # Fail closed: only the fresh work file is ever read or removed, so
            # a stray result path (e.g. the stored artifact) cannot be returned
            # or deleted.
            logger.warning("PMI attach returned an unexpected output path")
            return {"status": "error", "detail": "PMI annotation failed"}
        try:
            with open(output_path, "rb") as f:
                data_b64 = base64.b64encode(f.read()).decode("utf-8")
        except Exception as e:
            logger.warning("PMI output unreadable: %s", _safe_error(e))
            return {"status": "error", "detail": "Could not read annotated output"}
    finally:
        # Remove only our own output copy and its fallback sidecar
        # (_attach_pmi_fallback), on success and failure alike.
        for leftover in (output_path, output_path.replace(".step", ".pmi.json")):
            try:
                os.remove(leftover)
            except OSError:
                pass

    return {
        "status": "ok",
        "has_pmi": True,
        "n_annotations": len(pmi.annotations),
        "data_b64": data_b64,
        "filename": f"{_sanitize_part_id(body.part_id)}_pmi.step",
        "format": "step_ap242",
        "annotations_summary": [
            {"face": a.face_selector, "type": a.tolerance_type, "value": a.value}
            for a in pmi.annotations
        ],
    }


# ---------------------------------------------------------------------------
# T4-10: Admin — model registry hot-swap
# ---------------------------------------------------------------------------

class ModelConfigRequest(BaseModel):
    """Request body for POST /admin/model-config."""
    agent_type: str = Field(..., description="Subagent type key (e.g. 'planner', 'critic')")
    model_id: str | None = Field(None, description="New Gemini model id, or null to leave unchanged")
    temperature: float | None = Field(None, ge=0.0, le=2.0, description="Sampling temperature")
    max_tokens: int | None = Field(None, ge=1, le=65536, description="Max output tokens")
    lite_fallback: str | None = Field(None, description="Lite fallback model id ('' to clear)")


def _require_admin(request: Request) -> None:
    """Validate ADMIN_API_KEY bearer token.  Raises HTTPException on failure."""
    from fastapi import HTTPException  # noqa: PLC0415
    admin_key = os.environ.get("ADMIN_API_KEY", "")
    if not admin_key:
        raise HTTPException(
            status_code=503,
            detail="Admin API is disabled — set ADMIN_API_KEY env var to enable.",
        )
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token.")
    token = auth_header.removeprefix("Bearer ").strip()
    if token != admin_key:
        raise HTTPException(status_code=403, detail="Invalid admin API key.")


@app.post("/admin/model-config")
@limiter.limit("20/minute")
async def admin_model_config(body: ModelConfigRequest, request: Request):
    """Hot-swap the model configuration for a subagent without restarting.

    Requires ``Authorization: Bearer <ADMIN_API_KEY>`` header.

    Returns the updated ModelConfig for the given agent_type, plus a snapshot
    of the full registry so the caller can verify the change.
    """
    _require_admin(request)

    try:
        from subagents.model_registry import ModelRegistry  # noqa: PLC0415
    except ImportError:
        from fastapi import HTTPException  # noqa: PLC0415
        raise HTTPException(status_code=503, detail="ModelRegistry not available.")

    registry = ModelRegistry.instance()

    try:
        new_cfg = registry.update(
            body.agent_type,
            model_id=body.model_id,
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            lite_fallback=body.lite_fallback,
        )
    except Exception as e:
        from fastapi import HTTPException  # noqa: PLC0415
        raise HTTPException(status_code=400, detail=f"Registry update failed: {e}")

    return {
        "status": "ok",
        "agent_type": body.agent_type,
        "updated": {
            "model_id": new_cfg.model_id,
            "temperature": new_cfg.temperature,
            "max_tokens": new_cfg.max_tokens,
            "lite_fallback": new_cfg.lite_fallback,
        },
        "registry_snapshot": registry.snapshot(),
    }


@app.get("/admin/model-config")
@limiter.limit("30/minute")
async def admin_model_config_get(request: Request):
    """Return a read-only snapshot of the current ModelRegistry.

    Requires ``Authorization: Bearer <ADMIN_API_KEY>`` header.
    """
    _require_admin(request)

    try:
        from subagents.model_registry import ModelRegistry  # noqa: PLC0415
        return {"status": "ok", "registry": ModelRegistry.instance().snapshot()}
    except ImportError:
        from fastapi import HTTPException  # noqa: PLC0415
        raise HTTPException(status_code=503, detail="ModelRegistry not available.")
