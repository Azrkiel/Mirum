"""Exercise the offline CLI using real STEP inputs in the pinned Linux runtime."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tools.wide_beam_fea import replay


COMMAND = [sys.executable, "-m", "cad_evaluations.wide_beam"]


def cli(*args, env=None):
    return subprocess.run([*COMMAND, *map(str, args)], capture_output=True, text=True, env=env)


def test_brief_identifies_separate_case():
    result = cli("brief")
    assert result.returncode == 0, result.stderr
    brief = json.loads(result.stdout)
    assert brief["contract"] == "mirum-cad-wide-beam-v1"
    assert brief["geometry"]["depth_range_mm"] == [6, 8]
    assert brief["runtime"]["image_id"].startswith("sha256:")


def test_signed_affine_receipt_identity(tmp_path):
    from cad_evaluations import wide_beam as grader
    out = tmp_path / 'out'
    step = tmp_path / 'candidate.step'
    step.write_bytes(b'not a STEP')
    record = grader.score(step, out)
    assert record['schema'] == 'mirum-cad-wide-beam-score/2'
    assert record['binding']['solver_version'] == replay.SOLVER_VERSION


@pytest.mark.parametrize('field', ['schema', 'solver_version'])
def test_wrong_identity_precedes_verdict_checks(tmp_path, field):
    from cad_evaluations import wide_beam as grader
    step = tmp_path / 'candidate.step'
    step.write_bytes(b'not a STEP')
    record = grader.score(step, tmp_path / 'out')
    if field == 'schema':
        record['schema'] = 'mirum-cad-wide-beam-score/1'
    else:
        record['binding']['solver_version'] = 'wrong-method'
    del record['receipt_sha256']
    record['receipt_sha256'] = replay.document_sha256(record)
    receipt = tmp_path / 'modified.json'
    receipt.write_text(json.dumps(record))
    with pytest.raises(replay.EvidenceError, match='stale_case_or_solver|historical_schema'):
        grader.verify(step, receipt)


def test_generated_endpoint_matches_archived_bytes(tmp_path):
    generated = tmp_path / "generated.step"
    result = cli("fixture", "reference", generated)
    assert result.returncode == 0, result.stderr
    assert generated.read_bytes() == (replay.ROOT / "docs/cad-evaluations/wide-beam-evidence/8mm.step").read_bytes()
    assert cli("fixture", "weak", generated).returncode != 0


@pytest.mark.parametrize(("variant", "depth", "status", "reason"), [
    ("absent", 8, "missing", "empty_or_absent_step"),
    ("empty", 8, "missing", "empty_or_absent_step"),
    ("missing-clamp", 8, "invalid", "boundary_missing"),
    ("split-tip", 8, "invalid", "boundary_ambiguous"),
    ("prism", 5.999, "invalid", "unsupported_dimensions"),
    ("prism", 8.001, "invalid", "unsupported_dimensions"),
    ("invalid-text", 8, "invalid", "single_valid_solid"),
    ("oversize", 8, "invalid", "step_size_limit"),
    ("directory", 8, "invalid", "step_not_regular_file"),
])
def test_score_terminal_input_states(tmp_path, variant, depth, status, reason):
    step, out = tmp_path / "candidate.step", tmp_path / "grade"
    if variant == "empty":
        step.touch()
    elif variant == "invalid-text":
        step.write_bytes(b"this is not a STEP file")
    elif variant == "oversize":
        with step.open("wb") as target:
            target.truncate(replay.MAX_BYTES + 1)
    elif variant == "directory":
        step.mkdir()
    elif variant != "absent":
        replay.make_fixture(step, depth, variant)
    result = cli("score", step, out)
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    receipt = json.loads((out / "receipt.json").read_text(encoding="utf-8"))
    assert response["status"] == receipt["status"] == status
    assert response["reason"] == receipt["reason"] == reason
    assert "measurement" not in receipt
    if step.is_file() and 0 < step.stat().st_size <= replay.MAX_BYTES:
        assert receipt["binding"]["step_sha256"] == replay.file_sha256(step)
    if reason.startswith("boundary_"):
        assert receipt["boundary"]["face_count"] == (0 if reason == "boundary_missing" else 2)


def test_score_rejects_numerical_failure(tmp_path):
    step, out = tmp_path / "input.step", tmp_path / "grade"
    replay.make_fixture(step, 8)
    # sitecustomize runs in the isolated solver Python process as well as the CLI.
    (tmp_path / "sitecustomize.py").write_text(
        "from scipy.sparse.linalg import MatrixRankWarning\n"
        "from tools.wide_beam_fea import primary\n"
        "def fail(*args, **kwargs):\n"
        "    raise MatrixRankWarning('injected factorization failure')\n"
        "primary.spsolve = fail\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": f"{tmp_path}{os.pathsep}{os.environ['PYTHONPATH']}"}
    result = cli("score", step, out, env=env)
    assert result.returncode == 1, result.stderr
    response = json.loads(result.stdout)
    receipt = json.loads((out / "receipt.json").read_text(encoding="utf-8"))
    assert response["status"] == receipt["status"] == "grader_failure"
    assert "injected factorization failure" in receipt["reason"]
    assert receipt["binding"]["step_sha256"] == replay.file_sha256(step)
    assert "measurement" not in receipt


def test_verify_rejects_stale_step(tmp_path):
    step = tmp_path / "changed.step"
    step.write_bytes(b"changed submission")
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps({"binding": {"step_sha256": replay.digest(b"original submission")}}),
                       encoding="utf-8")
    result = cli("verify", step, receipt)
    assert result.returncode == 2
    assert "stale_step" in result.stderr


def test_score_does_not_overwrite_prior_evidence(tmp_path):
    step = tmp_path / "absent.step"
    out = tmp_path / "existing"
    out.mkdir()
    receipt = out / "receipt.json"
    receipt.write_bytes(b"previous run")
    result = cli("score", step, out)
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "grader_failure"
    assert receipt.read_bytes() == b"previous run"
