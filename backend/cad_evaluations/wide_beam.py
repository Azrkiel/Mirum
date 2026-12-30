"""Offline grading for the separately versioned wide solid cantilever."""

import argparse
import json
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from tools.wide_beam_fea import replay

from .stiffness_geometry import InvalidGeometry, inspect_beam


CONTRACT_PATH = Path(__file__).with_name("wide-beam-v1.json")
CASE = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
CASE_SHA256 = replay.document_sha256(CASE)
PROTOCOL = replay.ROOT / "docs/cad-evaluations/wide-beam-cli-protocol.md"
PATCH_STEP = PROTOCOL.parent / "wide-beam-evidence/8mm.step"
VERDICTS = ("pass", "fail", "inconclusive")


def brief():
    return {**CASE, "case_sha256": CASE_SHA256, "solver_settings": replay.SETTINGS,
            "protocol": PROTOCOL.relative_to(replay.ROOT).as_posix(),
            "protocol_sha256": replay.file_sha256(PROTOCOL)}


def source_hashes():
    paths = (Path(__file__).resolve(), CONTRACT_PATH, PROTOCOL)
    return {**replay.source_hashes(),
            **{path.relative_to(replay.ROOT).as_posix(): replay.file_sha256(path) for path in paths}}


def write_json(path, record):
    path.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def make_fixture(variant, output):
    with TemporaryDirectory() as directory:
        temporary = Path(directory) / "fixture.step"
        replay.make_fixture(temporary, CASE["fixture_depth_mm"][variant])
        with output.open("xb") as target:
            target.write(temporary.read_bytes())


def grade_snapshot(snapshot, out, step_sha256):
    """Run within the disposable worker, on the exact snapshot hashed by the CLI."""
    record = {"binding": {"step_sha256": step_sha256}}
    try:
        if replay.file_sha256(snapshot) != step_sha256:
            raise replay.EvidenceError("snapshot_digest")
        record["geometry"] = inspect_beam(snapshot, CASE)
        if replay.file_sha256(PATCH_STEP) != CASE["reference_patch_sha256"]:
            raise replay.EvidenceError("reference_patch_digest")
    except InvalidGeometry as exc:
        record.update(status="invalid", reason=str(exc), boundary=exc.boundary)
    except Exception as exc:
        record.update(status="grader_failure", reason=f"{type(exc).__name__}: {exc}")
    else:
        # The pilot supplies both solvers, tensile calibration and numerical gates.
        replay.solve_candidate(snapshot, out, PATCH_STEP, record)
    write_json(out / "worker-result.json", record)


def run_worker(snapshot, out, step_sha256, timeout):
    command = [
        sys.executable, "-c",
        "from pathlib import Path; from sys import argv; "
        "from cad_evaluations.wide_beam import grade_snapshot; "
        "grade_snapshot(Path(argv[1]), Path(argv[2]), argv[3])",
        str(snapshot), str(out), step_sha256,
    ]
    with (out / "worker.log").open("wb") as log:
        with subprocess.Popen(command, stdout=log, stderr=log, start_new_session=True) as worker:
            try:
                code = worker.wait(timeout=timeout)
            finally:
                if worker.poll() is None:
                    try:
                        os.killpg(worker.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            if code != 0:
                raise RuntimeError(f"solver_worker_exit_{code}")
    result_path = out / "worker-result.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    result_path.unlink()
    return result


def submit(step, out, start, record):
    try:
        descriptor = os.open(step, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        record.update(status="missing", reason="empty_or_absent_step")
        return
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            record.update(status="invalid", reason="step_not_regular_file")
            return
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(CASE["max_step_bytes"] + 1)
    finally:
        os.close(descriptor)
    if not data:
        record.update(status="missing", reason="empty_or_absent_step")
    elif len(data) > CASE["max_step_bytes"]:
        record.update(status="invalid", reason="step_size_limit")
    else:
        step_sha256 = replay.digest(data)
        record["binding"]["step_sha256"] = step_sha256
        snapshot = out / "candidate.step"
        snapshot.write_bytes(data)
        timeout = CASE["runtime"]["wall_limit_seconds"] - (time.monotonic() - start)
        worker = run_worker(snapshot, out, step_sha256, timeout)
        record["binding"].update(worker.pop("binding"))
        record.update(worker)


def measured_usage(start, before):
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    own = resource.getrusage(resource.RUSAGE_SELF)
    cpu_user = usage.ru_utime + own.ru_utime - before[0]
    cpu_system = usage.ru_stime + own.ru_stime - before[1]
    metrics = {"wall_seconds": time.monotonic() - start, "cpu_user_seconds": cpu_user,
               "cpu_system_seconds": cpu_system, "cpu_seconds": cpu_user + cpu_system,
               "peak_process_rss_kib": max(usage.ru_maxrss, own.ru_maxrss)}
    try:
        metrics["container_memory_peak_bytes"] = int(Path("/sys/fs/cgroup/memory.peak").read_text())
    except (OSError, ValueError):
        pass
    return metrics


def within_runtime(metrics):
    limits = CASE["runtime"]
    return (0 <= metrics["wall_seconds"] <= limits["wall_limit_seconds"]
            and 0 <= metrics["cpu_seconds"] <= limits["cpu_limit_seconds"]
            and 0 < metrics["peak_process_rss_kib"] <= limits["peak_process_rss_limit_kib"])


def score(step, out):
    start = time.monotonic()
    own = resource.getrusage(resource.RUSAGE_SELF)
    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    before = own.ru_utime + child.ru_utime, own.ru_stime + child.ru_stime
    out.mkdir()  # A fresh output directory prevents stale output reuse and clobbering.
    record = {"schema": CASE["receipt_schema"],
              "binding": {"solver_version": replay.SOLVER_VERSION, "contract": CASE["contract"], "case_id": CASE["case_id"], "case_sha256": CASE_SHA256,
                          "sources_sha256": source_hashes(), "settings": replay.SETTINGS}}
    try:
        submit(step, out, start, record)
    except subprocess.TimeoutExpired:
        record.update(status="grader_failure", reason="solver_wall_timeout")
    except (OSError, ValueError, RuntimeError) as exc:
        record.update(status="grader_failure", reason=f"{type(exc).__name__}: {exc}")
    log = out / "worker.log"
    if log.is_file():
        record["worker_log"] = replay.artifact(log)
    record["runtime_measurements"] = measured_usage(start, before)
    if record["status"] in VERDICTS and not within_runtime(record["runtime_measurements"]):
        record.pop("measurement")
        record.update(status="grader_failure", reason="scoring_runtime_budget")
    record["receipt_sha256"] = replay.document_sha256(record)
    write_json(out / "receipt.json", record)
    return record


def verify(step, receipt, artifacts=None):
    """Audit a locally trusted receipt against the exact current STEP and grader."""
    record = json.loads(receipt.read_text(encoding="utf-8"))
    binding = record["binding"]
    step_sha256 = replay.file_sha256(step)
    if step_sha256 != binding.get("step_sha256"):
        raise replay.EvidenceError("stale_step")
    digest = record.pop("receipt_sha256", None)
    if digest != replay.document_sha256(record):
        raise replay.EvidenceError("receipt_digest")
    if record.get("schema") == "mirum-cad-wide-beam-score/1":
        raise replay.EvidenceError("historical_schema")
    if (binding.get("solver_version") != replay.SOLVER_VERSION
            or record.get("schema") != CASE["receipt_schema"] or binding.get("contract") != CASE["contract"]
            or binding.get("case_id") != CASE["case_id"] or binding.get("case_sha256") != CASE_SHA256
            or binding.get("sources_sha256") != source_hashes()
            or replay.document_sha256(binding.get("settings")) != replay.document_sha256(replay.SETTINGS)):
        raise replay.EvidenceError("stale_case_or_solver")
    if record["status"] not in VERDICTS or not within_runtime(record["runtime_measurements"]):
        raise replay.EvidenceError("unqualified_receipt")
    if binding.get("runtime") != replay.runtime():
        raise replay.EvidenceError("stale_runtime")
    primary, reference = record["primary"], record["reference"]
    for levels, grids in ((primary, replay.PRIMARY_GRIDS), (reference, replay.REFERENCE_GRIDS)):
        if ([level["mesh"]["grid_xyz"] for level in levels] != [list(grid) for grid in grids]
                or any(level.get("step_sha256") != step_sha256 for level in levels)):
            raise replay.EvidenceError("stale_mesh_evidence")
    patch = record["tensile_patch"]
    patch_name = "candidate.step" if abs(record["geometry"]["dimensions_mm"][2] - 8) <= replay.GEOMETRY_TOL else "patch.step"
    expected_patch = step_sha256 if patch_name == "candidate.step" else CASE["reference_patch_sha256"]
    if patch["step"] != {"path": patch_name, "sha256": expected_patch}:
        raise replay.EvidenceError("stale_tensile_patch")
    measurement = replay.qualified_measurement(record["geometry"], primary, reference, patch)
    if measurement != record["measurement"] or measurement["status"] != record["status"]:
        raise replay.EvidenceError("measurement_mismatch")
    if artifacts is not None:
        entries = [{"path": "candidate.step", "sha256": step_sha256}, record["worker_log"]]
        for level in [*primary, *reference, patch]:
            entries.extend(value for value in level.values() if isinstance(value, dict) and "sha256" in value)
        for entry in entries:
            name = entry["path"]
            path = artifacts / name
            if Path(name).name != name or not path.is_file() or replay.file_sha256(path) != entry["sha256"]:
                raise replay.EvidenceError(f"artifact_digest: {name}")
    return {"receipt_sha256": digest, "step_sha256": step_sha256, **measurement}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("brief", help="Print the case contract and fingerprint")
    fixture = commands.add_parser("fixture", help="Export a named STEP fixture")
    fixture.add_argument("variant", choices=CASE["fixture_depth_mm"])
    fixture.add_argument("output", type=Path)
    scoring = commands.add_parser("score", help="Freshly solve a STEP and write a receipt and artifacts")
    scoring.add_argument("step", type=Path)
    scoring.add_argument("output", type=Path, help="New evidence directory")
    audit = commands.add_parser("verify", help="Audit a trusted receipt and optionally its artifact directory")
    audit.add_argument("step", type=Path)
    audit.add_argument("receipt", type=Path)
    audit.add_argument("--artifacts", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "fixture":
            make_fixture(args.variant, args.output)
            return 0
        if args.command == "brief":
            result = brief()
        elif args.command == "verify":
            result = verify(args.step, args.receipt, args.artifacts)
        else:
            receipt = score(args.step, args.output)
            result = {key: receipt[key] for key in ("status", "reason", "measurement", "receipt_sha256",
                                                    "runtime_measurements") if key in receipt}
            result["step_sha256"] = receipt["binding"].get("step_sha256")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        if args.command != "score":
            parser.exit(2, f"{exc}\n")
        result = {"status": "grader_failure", "reason": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return int(result.get("status") == "grader_failure")


if __name__ == "__main__":
    raise SystemExit(main())
