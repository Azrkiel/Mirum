"""Qualify the public stiffness case on independently read STEP controls."""
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import cadquery as cq
import pytest

from cad_evaluations import stiffness
from cad_evaluations.service import GraderUnavailable


def test_public_contract_is_separately_versioned_and_locked():
    brief = stiffness.brief()
    assert brief["contract"] == "mirum-cad-stiffness-v1"
    assert brief["case_id"] == "cantilever-50n"
    assert brief["case_sha256"] == "c8ae4a6cd1a9f8659ad3c663a7ba07f20470108dd43f3e7e27b3acd41fcc3870"
    assert brief["material"]["youngs_modulus_pa"] == 160e9
    assert brief["load"]["force_n"] == 50
    assert brief["measurement"]["limit_mm"] == 0.50


@pytest.mark.parametrize(("variant", "depth", "expected_mm", "status", "passed"), [
    ("reference", 8, 0.279017857, "pass", True),
    ("weak", 6, 0.661375661, "fail", False),
    ("borderline", 6.586, 0.500076886, "inconclusive", None),
])
def test_public_controls_use_three_balanced_meshes(variant, depth, expected_mm, status, passed):
    step = asyncio.run(stiffness.fixture_bytes(variant))
    report = asyncio.run(stiffness.score_bytes(step))
    assert report["status"] == status
    assert report["passed"] is passed
    assert report["step_sha256"] == hashlib.sha256(step).hexdigest()
    assert report["case_sha256"] == stiffness.brief()["case_sha256"]
    assert report["geometry"]["dimensions_mm"] == pytest.approx([100, 8.75, depth])
    assert report["geometry"]["boundaries"]["support"]["centroid_mm"] == pytest.approx([0, 4.375, depth / 2])
    assert report["geometry"]["boundaries"]["load"]["centroid_mm"] == pytest.approx([100, 4.375, depth / 2])
    analysis = report["analysis"]
    assert analysis["inputs"]["solver"]["method"] == "euler_bernoulli_beam_fem_v2"
    assert analysis["inputs"]["solver"]["implementation_sha256"] == stiffness.brief()["solver"]["implementation_sha256"]
    assert analysis["inputs"]["submission"]["step_sha256"] == report["step_sha256"]
    assert [sample["elements"] for sample in analysis["samples"]] == [4, 8, 16]
    independent_mm = 50 * 100**3 / (3 * 160_000 * (8.75 * depth**3 / 12))
    assert analysis["analytical_tip_displacement_mm"] == pytest.approx(independent_mm)
    for sample in analysis["samples"]:
        assert sample["tip_displacement_mm"] == pytest.approx(independent_mm, rel=1e-7)
        assert sample["root_reaction_force_n"] == pytest.approx(-50, rel=1e-7)
        assert sample["root_reaction_moment_n_mm"] == pytest.approx(-5000, rel=1e-7)
    assert all(check["signed_margin"] >= 0 for check in report["qualification"].values())
    measurement = report["displacement"]
    assert measurement["measured_mm"] == pytest.approx(expected_mm, abs=2e-6)
    assert measurement["signed_margin_mm"] == pytest.approx(0.50 - independent_mm)
    assert measurement["uncertainty_mm"] == 0.001


def test_solver_uses_measured_dimensions_within_public_tolerance(tmp_path):
    path = tmp_path / "within-tolerance.step"
    cq.exporters.export(cq.Solid.makeBox(100.005, 8.745, 7), str(path))
    report = asyncio.run(stiffness.score_bytes(path.read_bytes()))
    assert report["status"] == "pass"
    assert report["geometry"]["dimensions_mm"] == pytest.approx([100.005, 8.745, 7])
    expected = 50 * 100.005**3 / (3 * 160_000 * (8.745 * 7**3 / 12))
    assert report["displacement"]["measured_mm"] == pytest.approx(expected, rel=1e-7)


@pytest.mark.parametrize(("defect", "reason", "role"), [
    ("shifted_root", "boundary_missing", "support"),
    ("short_tip", "boundary_missing", "load"),
    ("split_tip", "boundary_ambiguous", "load"),
    ("wide_guide", "unsupported_dimensions", None),
    ("drilled", "unsupported_prism", None),
])
def test_boundary_and_unsupported_geometry_prevent_acceptance(tmp_path, defect, reason, role):
    part = cq.Solid.makeBox(100, 8.75, 8)
    if defect == "shifted_root":
        part = cq.Solid.makeBox(99, 8.75, 8, cq.Vector(1, 0, 0))
    elif defect == "short_tip":
        part = cq.Solid.makeBox(99, 8.75, 8)
    elif defect == "split_tip":
        part = part.cut(cq.Solid.makeBox(3, 2, 10, cq.Vector(98, 3, -1)))
    elif defect == "wide_guide":
        part = cq.Solid.makeBox(100, 20, 8)
    elif defect == "drilled":
        part = part.cut(cq.Solid.makeCylinder(1, 10, cq.Vector(50, 4, -1)))
    path = tmp_path / "candidate.step"
    cq.exporters.export(part, str(path))
    report = asyncio.run(stiffness.score_bytes(path.read_bytes()))
    assert report["status"] == "invalid"
    assert report["reason"] == reason
    assert report["passed"] is report["displacement"] is None
    if role:
        assert report["boundary"]["role"] == role
        assert report["boundary"]["face_count"] == (0 if reason == "boundary_missing" else 2)


def test_stale_analysis_cannot_pass_even_if_outer_digest_is_current(tmp_path, monkeypatch):
    step = asyncio.run(stiffness.fixture_bytes("reference"))
    path = tmp_path / "candidate.step"
    path.write_bytes(step)
    old_receipt = stiffness.measure_step(path)
    revised = step + b"\n"
    assert revised != step
    stale_receipt = dict(old_receipt, step_sha256=hashlib.sha256(revised).hexdigest())

    async def stale_worker(action, case_id, directory):
        (directory / "result.json").write_text(json.dumps(stale_receipt), encoding="utf-8")

    monkeypatch.setattr(stiffness, "run_native_worker", stale_worker)
    report = asyncio.run(stiffness.score_bytes(revised))
    assert report["status"] == "grader_failure"
    assert report["reason"] == "stale_analysis"
    assert report["passed"] is report["displacement"] is None


def test_missing_invalid_and_worker_failure_are_distinct(monkeypatch):
    async def failed_worker(action, case_id, directory):
        raise GraderUnavailable("grader_timeout")

    monkeypatch.setattr(stiffness, "run_native_worker", failed_worker)
    for step, status, reason in [
        (None, "missing", "step_missing"),
        (b"", "missing", "step_empty"),
        (b"garbage", "invalid", "step_header"),
        (b"ISO-10303-21;", "grader_failure", "grader_timeout"),
    ]:
        report = asyncio.run(stiffness.score_bytes(step))
        assert (report["status"], report["reason"]) == (status, reason)
        assert report["passed"] is report["displacement"] is None


def test_numeric_qualification_failure_cannot_accept(tmp_path, monkeypatch):
    path = tmp_path / "candidate.step"
    path.write_bytes(asyncio.run(stiffness.fixture_bytes("reference")))
    from vendor.mirum_kernel import beam_fea

    solve = beam_fea.solve_cantilever

    def unbalanced(**kwargs):
        sample = solve(**kwargs)
        if sample["elements"] == 4:
            sample["root_reaction_force_n"] += 0.01
        return sample

    monkeypatch.setattr(beam_fea, "solve_cantilever", unbalanced)
    receipt = stiffness.measure_step(path)
    report = stiffness.finish_report(receipt["step_sha256"], receipt)
    assert report["status"] == "grader_failure"
    assert report["reason"] == "numerical_qualification"
    assert report["qualification"]["force_balance"]["signed_margin"] < 0
    assert report["passed"] is None


def test_cli_missing_file_returns_a_report(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    run = subprocess.run(
        [sys.executable, "-m", "cad_evaluations", "stiffness", "score", str(tmp_path / "missing.step")],
        cwd=backend, capture_output=True, text=True, check=True,
    )
    assert json.loads(run.stdout)["status"] == "missing"
