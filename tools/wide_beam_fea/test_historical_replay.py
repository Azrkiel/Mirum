"""Host-side tests for the read-only historical replay. Standard library, git and pytest only; no docker."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

import pytest

from tools.wide_beam_fea import historical_replay as hr
from tools.wide_beam_fea import portable_worker


EVIDENCE = hr.ROOT / "docs/cad-evaluations/wide-beam-evidence"
CLI_EVIDENCE = hr.ROOT / "docs/cad-evaluations/wide-beam-cli-evidence"
PILOT = "mirum-local-wide-beam-fea-pilot/1"
CLI = "mirum-cad-wide-beam-score/1"
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is required")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def receipts(directory, schema):
    for path in sorted(directory.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(record, dict) and record.get("schema") == schema:
            yield path, record


def test_locked_identity_is_exactly_the_archived_pilot_identity():
    found = list(receipts(EVIDENCE, PILOT))
    assert {path.name for path, _ in found} == {"6mm.json", "8mm.json"}
    for path, record in found:
        assert record["binding"]["sources_sha256"] == hr.LOCKED_SOURCES, path.name
        claimed = record.pop("receipt_sha256")
        assert claimed == hr.document_sha256(record), f"archived receipt changed: {path.name}"
    contract = json.loads((hr.ROOT / "backend/cad_evaluations/wide-beam-v1.json").read_text(encoding="utf-8"))
    assert hr.IMAGE_ID == contract["runtime"]["image_id"] == portable_worker.INDEX
    assert hr.PINNED_COMMIT == "65c62e02fb3d989a387ce0545d8298aa561f8394"
    assert set(hr.VERIFIERS) == {PILOT, CLI}


def test_archived_cli_receipts_carry_the_locked_identity():
    found = list(receipts(CLI_EVIDENCE, CLI))
    assert found
    for path, record in found:
        sources = record["binding"]["sources_sha256"]
        assert {key: sources.get(key) for key in hr.LOCKED_SOURCES} == hr.LOCKED_SOURCES, path.name
        claimed = record.pop("receipt_sha256")
        assert claimed == hr.document_sha256(record), f"archived receipt changed: {path.name}"


def git(repo, *args):
    command = ["git", "-C", str(repo), "-c", "user.name=historical-test", "-c", "user.email=test@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def history(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is required")
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    git(repo, "init", "-q")
    commits = {}
    for label, body in (("old", b"VERSION = 1\n"), ("pinned", b"VERSION = 2\n"), ("later", b"VERSION = 3\n")):
        (repo / "pkg/solver.py").write_bytes(body)
        (repo / "pkg/helper.py").write_bytes(b"HELPER = 1\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", label)
        commits[label] = git(repo, "rev-parse", "HEAD")
    locked = {"pkg/solver.py": sha(b"VERSION = 1\n")}
    return repo, commits, locked


def export(history, dest, label="old", locked=None):
    repo, commits, old_locked = history
    return hr.export_source(dest, repo=repo, commit=commits[label], pinned=commits["pinned"],
                            locked=old_locked if locked is None else locked)


def test_export_writes_exact_read_only_source_for_ancestor(history, tmp_path):
    _, commits, locked = history
    dest = tmp_path / "source"
    record = export(history, dest)
    assert record["commit"] == commits["old"] and record["pinned_commit"] == commits["pinned"]
    assert record["locked_sources_sha256"] == locked and record["image_id"] == hr.IMAGE_ID
    assert (dest / "pkg/solver.py").read_bytes() == b"VERSION = 1\n"
    assert not (dest / "pkg/solver.py").stat().st_mode & stat.S_IWUSR
    assert json.loads(hr.manifest_path(dest).read_text(encoding="utf-8")) == record
    assert hr.check_source(dest, pinned=commits["pinned"], locked=locked)[0] == record


@pytest.mark.parametrize(("label", "locked", "error"), [
    ("pinned", None, "locked_source_mismatch: pkg/solver.py"),
    ("later", None, "commit_not_pinned_or_ancestor"),
    ("old", {"pkg/solver.py": "0" * 64}, "locked_source_mismatch"),
    ("old", {"pkg/absent.py": sha(b"VERSION = 1\n")}, "locked_source_mismatch: pkg/absent.py"),
])
def test_export_fails_closed_without_relaxing_digests(history, tmp_path, label, locked, error):
    with pytest.raises(hr.HistoricalError, match=error):
        export(history, tmp_path / "source", label, locked)


def test_export_rejects_unknown_commit_and_existing_target(history, tmp_path):
    repo, commits, locked = history
    with pytest.raises(hr.HistoricalError, match="unknown_commit"):
        hr.export_source(tmp_path / "a", repo=repo, commit="f" * 40, pinned=commits["pinned"], locked=locked)
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(hr.HistoricalError, match="export_target_exists"):
        export(history, existing)
    assert not any(existing.iterdir())


def _writable(path):
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    return path


@pytest.mark.parametrize("change", ["edit_unlocked", "add_file", "drop_manifest", "edit_manifest"])
def test_changed_export_is_rejected(history, tmp_path, change):
    _, commits, locked = history
    dest = tmp_path / "source"
    export(history, dest)
    manifest = hr.manifest_path(dest)
    if change == "edit_unlocked":
        _writable(dest / "pkg/helper.py").write_bytes(b"HELPER = 2\n")
    elif change == "add_file":
        (dest / "pkg/injected.py").write_bytes(b"")
    elif change == "drop_manifest":
        manifest.unlink()
    else:
        record = json.loads(manifest.read_text(encoding="utf-8"))
        record["pinned_commit"] = commits["later"]
        manifest.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(hr.HistoricalError, match="source_tree_changed|source_manifest"):
        hr.check_source(dest, pinned=commits["pinned"], locked=locked)


def signed(record):
    record = json.loads(json.dumps(record))
    record.pop("receipt_sha256", None)
    record["receipt_sha256"] = hr.document_sha256(record)
    return record


@pytest.fixture
def audited(history, tmp_path):
    _, commits, locked = history
    dest = tmp_path / "source"
    export(history, dest)
    step = tmp_path / "input.step"
    step.write_bytes(b"ISO-10303-21;\n")
    sources = {**locked, "pkg/helper.py": sha(b"HELPER = 1\n")}
    record = signed({"schema": PILOT, "status": "pass",
                     "binding": {"step_sha256": sha(step.read_bytes()), "sources_sha256": sources}})

    def check(document):
        path = tmp_path / "receipt.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return hr.check_receipt(path, step, dest, pinned=commits["pinned"], locked=locked)

    return record, check, step


def test_check_receipt_binds_archived_receipt_to_exported_source(audited, history):
    record, check, _ = audited
    result = check(record)
    assert result["verifier"] == ["python", "-m", "tools.wide_beam_fea.replay", "verify"]
    assert result["source_commit"] == history[1]["old"]
    assert result["receipt_sha256"] == record["receipt_sha256"]
    cli = check(signed({**record, "schema": CLI}))
    assert cli["verifier"] == ["python", "-m", "cad_evaluations.wide_beam", "verify"]


@pytest.mark.parametrize(("mutate", "error"), [
    (lambda r: signed({**r, "schema": "mirum-local-wide-beam-fea-pilot/2"}), "not_historical_schema"),
    (lambda r: {**r, "status": "fail"}, "receipt_digest"),
    (lambda r: signed({**r, "binding": {**r["binding"], "step_sha256": "0" * 64}}), "stale_step"),
    (lambda r: signed({**r, "binding": {**r["binding"], "sources_sha256": {"pkg/helper.py": sha(b"HELPER = 1\n")}}}),
     "receipt_not_locked_identity"),
    (lambda r: signed({**r, "binding": {**r["binding"], "sources_sha256": {
        **r["binding"]["sources_sha256"], "pkg/helper.py": "0" * 64}}}), "archived_source_mismatch: pkg/helper.py"),
    (lambda r: signed({**r, "binding": {**r["binding"], "sources_sha256": {
        **r["binding"]["sources_sha256"], "pkg/missing.py": "0" * 64}}}), "archived_source_mismatch: pkg/missing.py"),
    (lambda r: signed({**r, "binding": {**r["binding"], "sources_sha256": {
        **r["binding"]["sources_sha256"], "../outside.py": "0" * 64}}}), "unsafe_path"),
])
def test_check_receipt_fails_closed(audited, mutate, error):
    record, check, _ = audited
    with pytest.raises(hr.HistoricalError, match=error):
        check(mutate(record))


def test_docker_command_is_offline_read_only_and_pinned(tmp_path):
    for name in ("source", "artifacts"):
        (tmp_path / name).mkdir()
    for name in ("receipt.json", "input.step"):
        (tmp_path / name).write_bytes(b"")
    verifier = hr.VERIFIERS[PILOT]
    argv = hr.docker_argv(tmp_path / "source", tmp_path / "receipt.json", tmp_path / "input.step", verifier,
                          tmp_path / "artifacts")
    image = argv.index(hr.IMAGE_ID)
    options, command = argv[:image], argv[image + 1:]
    assert argv.count(hr.IMAGE_ID) == 1 and options[:2] == ["docker", "run"]
    for flag, value in (("--network", "none"), ("--pull", "never"), ("--platform", "linux/amd64")):
        assert options[options.index(flag) + 1] == value
    assert "--read-only" in options and "-v" not in options and "--volume" not in options
    mounts = [options[i + 1] for i, item in enumerate(options) if item == "--mount"]
    assert len(mounts) == 4 and all(mount.endswith(",readonly") for mount in mounts)
    assert command == [*verifier, "/evidence/input.step", "/evidence/receipt.json", "--artifacts", "/artifacts"]
    with pytest.raises(hr.HistoricalError, match="unsupported_mount_path"):
        hr.docker_argv(tmp_path / "a,b", tmp_path / "receipt.json", tmp_path / "input.step", verifier)


def _pinned_available():
    if shutil.which("git") is None:
        return False
    try:
        hr.resolve_commit(hr.ROOT)
    except hr.HistoricalError:
        return False
    return True


@needs_git
@pytest.mark.skipif(not _pinned_available(), reason="pinned commit is not in the local object store")
def test_pinned_commit_reproduces_archived_pilot_identity(tmp_path):
    """Exports the whole pinned tree from the local repository (no network) and rechecks both pilot receipts."""
    dest = tmp_path / "source"
    record = hr.export_source(dest)
    assert record["commit"] == hr.PINNED_COMMIT
    for depth in (6, 8):
        result = hr.check_receipt(EVIDENCE / f"{depth}mm.json", EVIDENCE / f"{depth}mm.step", dest)
        assert result["schema"] == PILOT and result["source_commit"] == hr.PINNED_COMMIT
    assert os.listdir(dest)
