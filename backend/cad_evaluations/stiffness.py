"""Independent grading and evidence for the separately versioned stiffness case."""
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import tempfile

from vendor.mirum_kernel import structural

from .service import GraderUnavailable, run_native_worker
from .stiffness_geometry import InvalidGeometry, inspect_beam

CASE_ID = "cantilever-50n"
CONTRACT = "mirum-cad-stiffness-v1"
CASE_SHA256 = "c8ae4a6cd1a9f8659ad3c663a7ba07f20470108dd43f3e7e27b3acd41fcc3870"
MAX_STEP_BYTES = 8 * 1024 * 1024
FIXTURES = ("reference", "weak", "borderline")


def brief():
    data = Path(__file__).with_name("stiffness-v1.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != CASE_SHA256:
        raise GraderUnavailable("stiffness_contract_mismatch")
    return {**json.loads(data), "case_sha256": CASE_SHA256}


@lru_cache(maxsize=1)
def grader_sha256():
    backend = Path(__file__).resolve().parents[1]
    sources = ("cad_evaluations/stiffness.py", "cad_evaluations/stiffness_geometry.py",
               "cad_evaluations/_worker.py", "cad_evaluations/service.py",
               "verification/solid_set.py")
    return structural.digest({
        name: sha256((backend / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for name in sources
    })


def _binding(step_sha256):
    return {"contract": CONTRACT, "case_id": CASE_ID, "case_sha256": CASE_SHA256,
            "grader_sha256": grader_sha256(), "step_sha256": step_sha256}


def _solver_inputs(geometry, binding, case):
    length, width, depth = (mm / 1000 for mm in geometry["dimensions_mm"])
    inputs = structural.prepare(structural.Case(
        span_m=length, width_m=width, depth_m=depth,
        youngs_modulus_pa=case["material"]["youngs_modulus_pa"], force_n=case["load"]["force_n"],
        load_region=case["load"]["region"], support_region=case["support"]["region"], units="SI",
    ))
    solver = case["solver"]
    if (inputs["solver"]["method"] != solver["method"]
            or inputs["solver"]["implementation_sha256"] != solver["implementation_sha256"]
            or [mesh["elements"] for mesh in inputs["meshes"]] != solver["mesh_elements"]):
        raise GraderUnavailable("solver_contract_mismatch")
    inputs["solver"]["kernel_revision"] = solver["kernel_revision"]
    inputs["submission"] = binding
    inputs["step_boundaries"] = geometry["boundaries"]
    return inputs


def measure_step(path):
    """Run in the native worker, which owns the private candidate file."""
    binding = _binding(sha256(path.read_bytes()).hexdigest())
    case = brief()
    versions = {name: version(name) for name in ("cadquery", "cadquery-ocp")}
    try:
        geometry = inspect_beam(path, case)
    except InvalidGeometry as exc:
        return dict(binding, invalid_reason=str(exc), boundary=exc.boundary, versions=versions)
    analysis = structural.analyze(_solver_inputs(geometry, binding, case))
    return dict(binding, geometry=geometry, analysis=analysis, versions=versions)


def _report(step_sha256, status, *, reason=None, **evidence):
    result = dict(_binding(step_sha256), schema="mirum-cad-stiffness-report-v1",
                  status=status, reason=reason, passed={"pass": True, "fail": False}.get(status),
                  displacement=None)
    result.update(evidence)
    return dict(result, evidence_sha256=structural.digest(result))


def _margin(value, limit):
    return {"measured": value, "limit": limit, "signed_margin": limit - value, "unit": "ratio"}


def _evaluate(case, geometry, analysis):
    samples = analysis["samples"]
    policy = case["solver"]
    values = [sample["tip_displacement_mm"] for sample in samples]
    finest = values[-1]
    reference = analysis["analytical_tip_displacement_mm"]
    differences = [abs(new - old) for old, new in zip(values, values[1:])]
    tolerance = policy["relative_qualification_limit"]
    checks = {
        "analytical_agreement": _margin(max(analysis["displacement_relative_errors"]), tolerance),
        "force_balance": _margin(max(analysis["reaction_relative_errors"]), tolerance),
        "equilibrium": _margin(max(sample["relative_equilibrium_residual"] for sample in samples), tolerance),
        "mesh_convergence": _margin(max(change / abs(value) for change, value in zip(differences, values[1:])),
                                    tolerance),
        "small_deflection": _margin(finest / geometry["dimensions_mm"][0], policy["max_displacement_span_ratio"]),
        "small_strain": _margin(samples[-1]["root_bending_stress_mpa"] /
                                (case["material"]["youngs_modulus_pa"] * 1e-6), policy["max_bending_strain"]),
    }
    limit = case["measurement"]["limit_mm"]
    margin = limit - finest
    uncertainty = max(case["measurement"]["minimum_uncertainty_mm"],
                      max(abs(value - reference) for value in values), max(differences))
    displacement = {"measured_mm": finest, "limit_mm": limit, "signed_margin_mm": margin,
                    "uncertainty_mm": uncertainty}
    return checks, displacement


def finish_report(step_sha256, receipt):
    """Validate the receipt against the current submission before assigning a verdict."""
    binding = _binding(step_sha256)
    if any(receipt.get(key) != expected for key, expected in binding.items()):
        return _report(step_sha256, "grader_failure", reason="stale_report")
    if "invalid_reason" in receipt:
        return _report(step_sha256, "invalid", reason=receipt["invalid_reason"],
                       boundary=receipt["boundary"], versions=receipt["versions"])

    case = brief()
    geometry, analysis = receipt["geometry"], receipt["analysis"]
    inputs = _solver_inputs(geometry, binding, case)
    state = structural.result_state(inputs, analysis)
    if state == "stale":
        return _report(step_sha256, "grader_failure", reason="stale_analysis")
    if state != analysis.get("state"):
        return _report(step_sha256, "grader_failure", reason="grader_report")

    qualification, displacement = _evaluate(case, geometry, analysis)
    evidence = {"geometry": geometry, "analysis": analysis, "qualification": qualification,
                "displacement": displacement, "versions": receipt["versions"]}
    if state != "passed" or any(check["signed_margin"] < 0 for check in qualification.values()):
        return _report(step_sha256, "grader_failure", reason="numerical_qualification", **evidence)
    measured, limit = displacement["measured_mm"], displacement["limit_mm"]
    uncertainty = displacement["uncertainty_mm"]
    if measured < limit - uncertainty:
        return _report(step_sha256, "pass", **evidence)
    if measured > limit + uncertainty:
        return _report(step_sha256, "fail", **evidence)
    return _report(step_sha256, "inconclusive", reason="limit_within_uncertainty", **evidence)


async def score_bytes(submission):
    if submission is None:
        return _report(None, "missing", reason="step_missing")
    if len(submission) > MAX_STEP_BYTES:
        return _report(None, "invalid", reason="step_size_limit")
    digest = sha256(submission).hexdigest()
    if not submission:
        return _report(digest, "missing", reason="step_empty")
    if not submission.lstrip().startswith(b"ISO-10303-21;"):
        return _report(digest, "invalid", reason="step_header")

    try:
        with tempfile.TemporaryDirectory(prefix="mirum-cad-stiffness-") as temp:
            directory = Path(temp)
            (directory / "candidate.step").write_bytes(submission)
            await run_native_worker("stiffness-score", CASE_ID, directory)
            with (directory / "result.json").open("rb") as source:
                data = source.read(64 * 1024 + 1)
            if len(data) > 64 * 1024:
                raise ValueError("Oversized worker report")
            return finish_report(digest, json.loads(data))
    except GraderUnavailable as exc:
        return _report(digest, "grader_failure", reason=str(exc))
    except (OSError, ValueError, AttributeError, KeyError, TypeError, IndexError, ArithmeticError):
        return _report(digest, "grader_failure", reason="grader_report")


async def score_path(path):
    try:
        with path.open("rb") as source:
            step = source.read(MAX_STEP_BYTES + 1)
    except FileNotFoundError:
        step = None
    except OSError:
        return _report(None, "grader_failure", reason="step_read")
    return await score_bytes(step)


def make_fixture(path, variant):
    import cadquery as cq

    case = brief()
    geometry = case["geometry"]
    depth = case["fixture_depth_mm"][variant]
    solid = cq.Solid.makeBox(geometry["length_mm"], geometry["width_mm"], depth)
    cq.exporters.export(solid, str(path), exportType="STEP")


async def fixture_bytes(variant):
    if variant not in FIXTURES:
        raise ValueError("Unknown stiffness fixture")
    with tempfile.TemporaryDirectory(prefix="mirum-cad-stiffness-fixture-") as temp:
        directory = Path(temp)
        await run_native_worker("stiffness-fixture", variant, directory)
        with (directory / "fixture.step").open("rb") as source:
            data = source.read(MAX_STEP_BYTES + 1)
        if not data or len(data) > MAX_STEP_BYTES:
            raise GraderUnavailable("fixture_unavailable")
        return data
