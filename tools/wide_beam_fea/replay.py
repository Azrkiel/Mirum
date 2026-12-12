"""Run or audit the local wide-beam solid-FEA qualification."""

import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import subprocess

from .model import (FORCE, GEOMETRY_TOL, MODULUS, PRIMARY_GRIDS, REFERENCE_GRIDS, SETTINGS,
                    InvalidGeometry, artifact, convergence, digest, document_sha256,
                    file_sha256, geometry_from_step, require, verdict)


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PROTOCOL = ROOT / "docs/cad-evaluations/wide-beam-qualification.md"
# Prospective signed-mapping and nonuniform-readout checks. Their protocol is part of the locked source identity.
AFFINE_PROTOCOL = HERE / "qualified-affine-checks.md"
MAX_BYTES = 8 * 1024 * 1024
# A changed locked source is a new identity. Schema /1 receipts are only audited by historical_replay against
# the original archived source in the original qualified image; they are never relabelled as /2.
SCHEMA = "mirum-local-wide-beam-fea-pilot/2"
SOLVER_VERSION = "mirum-wide-beam-fea-solver/2-signed-affine-mapping-nonuniform-readout"
HISTORICAL_SCHEMAS = ("mirum-local-wide-beam-fea-pilot/1",)
VERSIONS = {"cadquery": "2.6.1", "cadquery-ocp": "7.8.1.1.post1", "numpy": "2.2.6",
            "scipy": "1.15.3", "scikit-fem": "11.0.0"}
DEBIAN = {"python3-gmsh": "4.8.4+ds2-3", "libgmsh4.8": "4.8.4+ds2-3",
          "calculix-ccx": "2.20-1", "libspooles2.2": "2.2-14"}
DEBIAN_MANIFEST_SHA256 = "5d0a63712d75ddefd06f16f14863a254ff92d7ab0d7e667aa2d4e1cd7e6a8b5c"
THREADS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "CCX_NPROC_EQUATION_SOLVER",
           "CCX_NPROC_STIFFNESS", "CCX_NPROC_RESULTS")


class EvidenceError(ValueError):
    pass


def source_hashes():
    sources = [HERE / name for name in ("Dockerfile", "debian-additions.lock", "model.py", "primary.py",
                                         "reference.py", "replay.py")]
    sources.extend([PROTOCOL, AFFINE_PROTOCOL, ROOT / "backend/cad_evaluations/stiffness_geometry.py",
                    ROOT / "backend/verification/solid_set.py"])
    return {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in sources}


def runtime():
    python = platform.python_version()
    require(platform.system() == "Linux" and platform.machine() == "x86_64" and python == "3.10.22",
            "unexpected pilot platform or Python")
    packages = {name: version(name) for name in VERSIONS}
    threads = {name: os.environ.get(name) for name in THREADS}
    debian_manifest = subprocess.check_output(["dpkg-query", "-W", "-f=${Package}=${Version}\n"], text=True)
    installed = dict(line.split("=", 1) for line in debian_manifest.splitlines())
    require(packages == VERSIONS and all(installed.get(name) == value for name, value in DEBIAN.items())
            and set(threads.values()) == {"1"} and digest(debian_manifest.encode()) == DEBIAN_MANIFEST_SHA256,
            "unexpected pilot packages or thread settings")
    binary_paths = ("/usr/bin/ccx", "/usr/lib/x86_64-linux-gnu/libgmsh.so.4.8",
                    "/usr/lib/x86_64-linux-gnu/libspooles.so.2.2")
    binaries = {name: file_sha256(Path(name)) for name in binary_paths}
    return {"platform": "linux/amd64", "python": python, "python_packages": packages,
            "debian_packages": DEBIAN, "debian_manifest_sha256": DEBIAN_MANIFEST_SHA256,
            "binaries_sha256": binaries, "threads": threads}


def make_fixture(path, depth, variant="prism"):
    import cadquery as cq

    solid = cq.Solid.makeBox(100, 20, depth)
    if variant == "missing-clamp":
        solid = solid.rotate((100, 0, 0), (100, 1, 0), 8)
    elif variant == "split-tip":
        # Join two tip pieces to one base without unifying the split tip.
        base = cq.Solid.makeBox(99, 20, depth)
        end = cq.Solid.makeBox(1, 10, depth, (99, 0, 0))
        solid = base.fuse(end, end.translate((0, 10, 0)))
    cq.exporters.export(solid, str(path))
    raw = path.read_bytes()
    # Only the exporter-generated timestamp is normalized so controls are byte-reproducible.
    normalized, count = re.subn(rb"(FILE_NAME\('[^']*',')[0-9T:\-]+(')", rb"\g<1>2000-01-01T00:00:00\2", raw)
    require(count == 1, "unexpected STEP fixture header")
    path.write_bytes(normalized)


def qualified_measurement(geometry, primary_levels, reference_levels, patch):
    d, primary_change = convergence(primary_levels)
    ref, reference_change = convergence(reference_levels)
    difference = abs(d - ref)
    require(difference <= min(0.002, 0.005 * ref), f"independent reference disagreement: {difference:.9g} mm")
    require(patch["relative_error"] <= 1e-5, "reference tensile patch outside tolerance")
    uncertainty = max(0.001, 2 * primary_change, 2 * reference_change, difference)
    span, width, depth = geometry["dimensions_mm"]
    inertia = width * depth**3 / 12
    beam = FORCE * span**3 / (3 * MODULUS * inertia)
    return {**verdict(d, uncertainty), "reference_displacement_mm": ref, "cross_solver_difference_mm": difference,
            "last_primary_change_mm": primary_change, "last_reference_change_mm": reference_change,
            "euler_bernoulli_mm": beam, "solid_minus_euler_bernoulli_mm": d - beam}


def calibration(step, data, out, geometry):
    from . import reference

    if abs(geometry["dimensions_mm"][2] - 8) <= GEOMETRY_TOL:
        patch_step, patch_geometry = step, geometry
    else:
        require(data is not None, "6 mm replay requires the 8 mm tensile-patch STEP")
        with data.open("rb") as source:
            patch_bytes = source.read(MAX_BYTES + 1)
        require(0 < len(patch_bytes) <= MAX_BYTES, "tensile-patch STEP size")
        patch_step = out / "patch.step"
        patch_step.write_bytes(patch_bytes)
        patch_geometry = geometry_from_step(patch_step)
        require(abs(patch_geometry["dimensions_mm"][2] - 8) <= GEOMETRY_TOL, "tensile patch requires an 8 mm STEP")
    patch = reference.solve(patch_step, patch_geometry, REFERENCE_GRIDS[0], out / "tensile-patch.inp", tensile=True)
    exact = FORCE * patch_geometry["dimensions_mm"][0] / (MODULUS * patch_geometry["boundaries"]["load"]["area_mm2"])
    error = abs(patch["mean_tip_displacement_mm"] - exact) / exact
    require(error <= 1e-5, f"reference tensile patch error: {error:.9g} relative")
    return {**patch, "step": artifact(patch_step), "geometry": patch_geometry,
            "analytic_displacement_mm": exact, "relative_error": error}


def run(step, out, patch_step=None):
    out.mkdir()
    record = {"schema": SCHEMA, "binding": {"solver_version": SOLVER_VERSION, "sources_sha256": source_hashes(),
                                            "settings": SETTINGS}}
    try:
        with step.open("rb") as source:
            data = source.read(MAX_BYTES + 1)
    except FileNotFoundError:
        data = b""
    if not data:
        record.update(status="missing", reason="empty_or_absent_step")
    elif len(data) > MAX_BYTES:
        record.update(status="invalid", reason="step_size_limit")
    else:
        record["binding"]["step_sha256"] = digest(data)
        snapshot = out / "candidate.step"
        snapshot.write_bytes(data)
        try:
            record["geometry"] = geometry_from_step(snapshot)
        except InvalidGeometry as exc:
            record.update(status="invalid", reason=str(exc), boundary=exc.boundary)
        except (RuntimeError, OSError) as exc:
            record.update(status="grader_failure", reason=f"STEP reader: {exc}")
        else:
            solve_candidate(snapshot, out, patch_step, record)
    record["receipt_sha256"] = document_sha256(record)
    (out / "receipt.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return record


def solve_candidate(step, out, patch_step, record):
    geometry = record["geometry"]
    try:
        from . import primary, reference

        # Also reaches receipts assembled by callers that merge this worker binding.
        record["binding"]["solver_version"] = SOLVER_VERSION
        record["binding"]["runtime"] = runtime()
        candidate_sha = record["binding"]["step_sha256"]
        record["primary"] = []
        for level, grid in enumerate(PRIMARY_GRIDS):
            sample = primary.solve(geometry, grid, out / f"primary-{level}.npz")
            record["primary"].append(dict(sample, step_sha256=candidate_sha))
        record["tensile_patch"] = calibration(step, patch_step, out, geometry)
        record["reference"] = []
        for level, grid in enumerate(REFERENCE_GRIDS):
            sample = reference.solve(step, geometry, grid, out / f"reference-{level}.inp")
            record["reference"].append(dict(sample, step_sha256=candidate_sha))
        measurement = qualified_measurement(geometry, record["primary"], record["reference"], record["tensile_patch"])
        record.update(status=measurement["status"], measurement=measurement)
    except Exception as exc:
        # Gmsh can raise a bare Exception. A failed local solve cannot emit a grade.
        record.update(status="grader_failure", reason=f"{type(exc).__name__}: {exc}")


def verify(step, receipt, *, artifacts=None):
    """Verify binding and integrity of a locally trusted receipt and optional raw artifacts."""
    record = json.loads(receipt.read_text(encoding="utf-8"))
    binding = record.get("binding", {})
    if file_sha256(step) != binding.get("step_sha256"):
        raise EvidenceError("stale_step")
    claimed_digest = record.pop("receipt_sha256", None)
    if claimed_digest != document_sha256(record):
        raise EvidenceError("receipt_digest")
    if record.get("schema") in HISTORICAL_SCHEMAS:
        # Not stale and not acceptable here: audit with tools.wide_beam_fea.historical_replay.
        raise EvidenceError("historical_schema")
    if (record.get("schema") != SCHEMA or binding.get("solver_version") != SOLVER_VERSION
            or binding.get("sources_sha256") != source_hashes()
            or document_sha256(binding.get("settings")) != document_sha256(SETTINGS)):
        raise EvidenceError("stale_protocol_or_solver")
    if record["status"] not in ("pass", "fail", "inconclusive"):
        raise EvidenceError("unqualified_receipt")
    if binding.get("runtime") != runtime():
        raise EvidenceError("stale_runtime")
    if any(level.get("step_sha256") != binding["step_sha256"] for level in [*record["primary"], *record["reference"]]):
        raise EvidenceError("stale_mesh_evidence")
    measurement = qualified_measurement(record["geometry"], record["primary"], record["reference"],
                                        record["tensile_patch"])
    if record["measurement"] != measurement or record["status"] != measurement["status"]:
        raise EvidenceError("measurement_mismatch")
    if artifacts is not None:
        entries = [{"path": "candidate.step", "sha256": binding["step_sha256"]}]
        for level in [*record["primary"], *record["reference"], record["tensile_patch"]]:
            entries.extend(value for value in level.values() if isinstance(value, dict) and "sha256" in value)
        for entry in entries:
            name = entry["path"]
            path = artifacts / name
            if Path(name).name != name or not path.is_file() or file_sha256(path) != entry["sha256"]:
                raise EvidenceError(f"artifact_digest: {name}")
    return {"receipt_sha256": claimed_digest, "step_sha256": binding["step_sha256"], **measurement}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fixture = commands.add_parser("fixture")
    fixture.add_argument("depth", type=int, choices=(6, 8))
    fixture.add_argument("output", type=Path)
    solve = commands.add_parser("replay")
    solve.add_argument("step", type=Path)
    solve.add_argument("output", type=Path)
    solve.add_argument("--patch-step", type=Path)
    audit = commands.add_parser("verify")
    audit.add_argument("step", type=Path)
    audit.add_argument("receipt", type=Path)
    audit.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if args.command == "fixture":
        make_fixture(args.output, args.depth)
        return 0
    if args.command == "verify":
        print(json.dumps(verify(args.step, args.receipt, artifacts=args.artifacts), sort_keys=True))
        return 0
    result = run(args.step, args.output, args.patch_step)
    print(json.dumps({key: result[key] for key in ("status", "reason", "measurement") if key in result}, sort_keys=True))
    return 0 if "measurement" in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
