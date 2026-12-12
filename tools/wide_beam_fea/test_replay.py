import json
from pathlib import Path

import pytest

from tools.wide_beam_fea import replay


def test_primary_mesh_roundoff_preserves_tip_only_load_and_serializes(tmp_path):
    import numpy as np
    from tools.wide_beam_fea import primary

    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8)
    path = tmp_path / "mesh.npz"
    result = primary.solve(replay.geometry_from_step(step), (20, 4, 4), path)
    assert replay.document_sha256(result)
    with np.load(path) as mesh:
        assert np.setdiff1d(np.flatnonzero(mesh["forces"]), mesh["tip_dofs"]).size == 0


def test_calculix_tensile_patch(tmp_path):
    from tools.wide_beam_fea import reference

    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8)
    result = reference.solve(step, replay.geometry_from_step(step), (10, 3, 1), tmp_path / "patch.inp", tensile=True)
    assert result["mean_tip_displacement_mm"] == pytest.approx(50 * 100 / (70_000 * 160), rel=1e-5)


@pytest.mark.parametrize(("displacement", "uncertainty", "status"), [
    (0.375, 0.125, "inconclusive"),
    (0.625, 0.125, "inconclusive"),
    (0.4995, 0.001, "inconclusive"),
    (0.499, 0.001, "inconclusive"),
    (0.501, 0.001, "inconclusive"),
    (0.3749, 0.125, "pass"),
    (0.6251, 0.125, "fail"),
])
def test_uncertainty_limit(displacement, uncertainty, status):
    grade = replay.verdict(displacement, uncertainty)
    assert grade["status"] == status
    assert grade["signed_margin_mm"] == 0.50 - displacement


def test_missing_step(tmp_path):
    result = replay.run(tmp_path / "missing.step", tmp_path / "result")
    assert result["status"] == "missing"
    assert "measurement" not in result


@pytest.mark.parametrize(("variant", "reason"), [
    ("missing-clamp", "boundary_missing"),
    ("split-tip", "boundary_ambiguous"),
])
def test_rejects_unbound_step_faces(tmp_path, variant, reason):
    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8, variant)
    result = replay.run(step, tmp_path / "result")
    assert result["status"] == "invalid"
    assert result["reason"] == reason
    assert result["binding"]["step_sha256"] == replay.file_sha256(step)
    assert "measurement" not in result


def test_solver_failure_cannot_grade(tmp_path, monkeypatch):
    from scipy.sparse.linalg import MatrixRankWarning
    from tools.wide_beam_fea import primary

    def fail_solve(*args, **kwargs):
        raise MatrixRankWarning("injected factorization failure")

    monkeypatch.setattr(primary, "spsolve", fail_solve)
    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8)
    result = replay.run(step, tmp_path / "result")
    assert result["status"] == "grader_failure"
    assert "injected factorization failure" in result["reason"]
    assert "measurement" not in result


def current_schema_copy(record):
    """Negative-test fixture only: relabel an archived receipt to the current identity so that the
    checks behind the schema gate are reachable. Never written to evidence directories."""
    record = json.loads(json.dumps(record))
    record.pop("receipt_sha256", None)
    record["schema"] = replay.SCHEMA
    record["binding"].update(solver_version=replay.SOLVER_VERSION, sources_sha256=replay.source_hashes(),
                             runtime=replay.runtime())
    record["receipt_sha256"] = replay.document_sha256(record)
    return record


def test_rejects_stale_steps_and_changed_mesh_artifacts(tmp_path):
    evidence = Path(__file__).resolve().parents[2] / "docs/cad-evaluations/wide-beam-evidence"
    archive = evidence / "8mm.json"
    current = evidence / "8mm.step"
    step = tmp_path / "changed.step"
    step.write_bytes(current.read_bytes() + b"\n")
    with pytest.raises(replay.EvidenceError, match="stale_step"):
        replay.verify(step, archive)
    # The archived schema /1 receipt is never accepted by the changed solver; it has its own audit path.
    with pytest.raises(replay.EvidenceError, match="historical_schema"):
        replay.verify(current, archive)
    archived = json.loads(archive.read_text(encoding="utf-8"))
    relabelled = tmp_path / "relabelled.json"
    relabelled.write_text(json.dumps(current_schema_copy(archived)), encoding="utf-8")
    record = current_schema_copy(archived)
    changed = tmp_path / "receipt.json"
    record["binding"]["step_sha256"] = replay.file_sha256(step)
    record.pop("receipt_sha256")
    record["receipt_sha256"] = replay.document_sha256(record)
    changed.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(replay.EvidenceError, match="stale_mesh_evidence"):
        replay.verify(step, changed)

    record = json.loads(archive.read_text(encoding="utf-8"))
    record["measurement"]["status"] = "fail"
    changed.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(replay.EvidenceError, match="receipt_digest"):
        replay.verify(current, changed)
    artifact = archived["primary"][0]["artifact"]["path"]
    (tmp_path / "candidate.step").write_bytes(current.read_bytes())
    (tmp_path / artifact).write_bytes(b"changed")
    with pytest.raises(replay.EvidenceError, match=f"artifact_digest: {artifact}"):
        replay.verify(current, relabelled, artifacts=tmp_path)
