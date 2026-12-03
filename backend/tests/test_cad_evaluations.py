"""Grade the exported CAD, independently of the generator and candidate metadata."""
import hashlib
import json
from pathlib import Path

import pytest

from cad_evaluations.cases import SUITE_ID, all_cases, case_by_id, case_digest, suite_digest
from cad_evaluations.geometry import make_example, grade_step


EXPECTED_FAMILIES = {"plate", "rail", "tray", "enclosure"}


def test_catalog_is_versioned_and_every_design_has_a_matching_repair():
    cases = all_cases()
    assert len(cases) == 16
    assert {case.family for case in cases} == EXPECTED_FAMILIES
    assert len({case.id for case in cases}) == len(cases)
    assert all(case_by_id(case.id) == case for case in cases)
    assert all({case.track for case in cases if case.family == family} == {"design", "repair"}
               for family in EXPECTED_FAMILIES)
    assert SUITE_ID == "mirum-mechanical-v1"
    assert len(suite_digest()) == 64


@pytest.mark.parametrize("case", all_cases(), ids=lambda case: case.id)
def test_every_reference_scores_one(case, tmp_path):
    path = tmp_path / "reference.step"
    make_example(case, path, "reference")
    result = grade_step(case, path)
    assert result["status"] == "scored"
    assert result["passed"] is True
    assert result["score"] == 1.0
    assert result["step_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("family", sorted(EXPECTED_FAMILIES))
def test_different_shape_can_satisfy_the_same_brief(family, tmp_path):
    case = case_by_id(f"{family}-01-design")
    path = tmp_path / "part.step"
    make_example(case, path, "alternate")
    result = grade_step(case, path)
    assert result["passed"] is True
    assert result["score"] == 1.0


@pytest.mark.parametrize(("family", "variant", "failed_check"), [
    ("plate", "shifted_bore", "bore_1_clearance"),
    ("plate", "blind_bore", "bore_1_clearance"),
    ("rail", "missing_bore", "bore_1_clearance"),
    ("rail", "oversized_bore", "bore_1_seat"),
    ("plate", "thin", "envelope"),
    ("tray", "blocked_access", "access"),
    ("enclosure", "blocked_access", "access"),
    ("enclosure", "board_collision", "board_insertion"),
    ("enclosure", "missing_wall", "wall_1"),
])
def test_defects_reduce_the_grade(family, variant, failed_check, tmp_path):
    case = case_by_id(f"{family}-01-design")
    path = tmp_path / "mutant.step"
    make_example(case, path, variant)
    result = grade_step(case, path)
    assert result["status"] == "scored"
    assert result["passed"] is False
    assert result["score"] < 1.0
    assert failed_check in {check["id"] for check in result["checks"] if not check["passed"]}


def test_invalid_step_has_no_numeric_grade(tmp_path):
    path = tmp_path / "bad.step"
    path.write_bytes(b"this is not a STEP file")
    result = grade_step(case_by_id("plate-01-design"), path)
    assert result["status"] == "invalid"
    assert result["score"] is None
    assert result["passed"] is None


def test_enclosure_brief_includes_hardware_and_nominal_insertion_geometry():
    case = case_by_id("enclosure-01-design")
    brief = case.brief()
    assert brief["board_available"] is True
    assert brief["keepouts_mm"]["board_insertion"][2] == case.mount_depth
    assert brief["keepouts_mm"]["board_insertion"][5] == case.thickness
    assert case_by_id("plate-01-design").brief()["board_available"] is False


def test_release_manifest_locks_every_public_case():
    lock = Path(__file__).resolve().parents[1] / "cad_evaluations" / "release.json"
    expected = {"suite": SUITE_ID, "suite_sha256": suite_digest(),
                "cases": {case.id: case_digest(case) for case in all_cases()}}
    assert json.loads(lock.read_text(encoding="utf-8")) == expected


def test_unscored_native_failure_is_not_reported_as_invalid(tmp_path, monkeypatch):
    from verification import solid_set

    step = tmp_path / "valid.step"
    case = case_by_id("rail-01-design")
    make_example(case, step)
    monkeypatch.setattr(solid_set, "inspect_step", lambda _: {
        "passed": False, "solid_count": 0, "checks": {"native_inspection": False},
    })
    report = grade_step(case, step)
    assert report["status"] == "unavailable"
    assert report["score"] is None
