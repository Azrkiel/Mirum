"""Build public fixtures and grade candidate STEP geometry using independent probes."""
from functools import lru_cache
from hashlib import sha256
import math
from pathlib import Path

from .cases import (
    Case, FIT_TOLERANCE_MM, MAX_MATERIAL_ERROR, MAX_STEP_BYTES, SIZE_TOLERANCE_MM,
    SUITE_ID, case_digest, suite_digest,
)


def _box(cq, bounds):
    x0, y0, z0, x1, y1, z1 = bounds
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0))


def _make_board(cq, case):
    if case.board_insertion is None:
        raise ValueError("This case has no board model")
    x0, y0, z0, x1, y1, _ = case.board_insertion
    board = _box(cq, (x0 + 1, y0 + 1, z0, x1 - 1, y1 - 1, z0 + 1.6))
    connector = _box(cq, (-6, y1 - 3, z0 + 1, 6, case.depth / 2 + 2, z0 + 6))
    board = board.fuse(connector)
    for x, y in case.mounts:
        hole = cq.Solid.makeCylinder(case.bore_diameter / 2 + 0.25, 1.6, cq.Vector(x, y, z0))
        board = board.cut(hole)
    return board


def make_example(case: Case, path: Path, variant: str = "reference") -> None:
    """Export one benchmark fixture. No scoring decisions depend on this builder."""
    import cadquery as cq

    if variant == "board":
        cq.exporters.export(_make_board(cq, case), str(path), exportType="STEP")
        return
    if variant == "starter":
        if case.starter_variant is None:
            raise ValueError("This design case has no starter")
        variant = case.starter_variant
    if variant not in {
        "reference", "alternate", "shifted_bore", "blind_bore", "missing_bore",
        "oversized_bore", "thin", "blocked_access", "board_collision", "missing_wall",
    }:
        raise ValueError("Unknown fixture variant")
    w, d, t = case.width, case.depth, case.thickness
    actual_t = t - 1 if variant == "thin" else t
    part = _box(cq, (-w / 2, -d / 2, 0, w / 2, d / 2, actual_t))
    if case.board_insertion is not None:
        part = part.cut(_box(cq, (-w / 2 + 4, -d / 2 + 4, case.mount_depth,
                                  w / 2 - 4, d / 2 - 4, actual_t)))
        if variant == "board_collision":
            part = part.fuse(_box(cq, (-4, -4, case.mount_depth - 1, 4, 4, case.mount_depth + 3)))
        elif variant == "missing_wall":
            part = part.cut(_box(cq, case.walls[0]))
    if case.access is not None and variant != "blocked_access":
        part = part.cut(_box(cq, case.access))
    mount_t = min(case.mount_depth, actual_t)
    if variant == "alternate":
        part = part.cut(cq.Solid.makeCylinder(4, mount_t, cq.Vector(0, 0, 0)))
    for i, (x, y) in enumerate(case.mounts):
        if i == 0 and variant == "missing_bore":
            continue
        radius = case.bore_diameter / 2
        start, height = 0, mount_t
        if i == 0:
            if variant == "shifted_bore":
                x += 1.5
            elif variant == "blind_bore":
                start, height = 1, mount_t - 1
            elif variant == "oversized_bore":
                radius += 1
        part = part.cut(cq.Solid.makeCylinder(radius, height, cq.Vector(x, y, start)))
    cq.exporters.export(part, str(path), exportType="STEP")


@lru_cache(maxsize=1)
def grader_digest():
    backend = Path(__file__).resolve().parents[1]
    paths = ("cad_evaluations/geometry.py", "verification/solid_set.py")
    entries = []
    for name in paths:
        source = (backend / name).read_bytes().replace(b"\r\n", b"\n")
        entries.append(f"{name}:{sha256(source).hexdigest()}")
    return sha256("\n".join(entries).encode("ascii")).hexdigest()


def result_record(case: Case, file_digest: str, status: str, *, checks=(), reason=None, versions=None):
    measured = status == "scored"
    return {
        "suite": SUITE_ID, "suite_sha256": suite_digest(), "grader_sha256": grader_digest(), "case_id": case.id,
        "case_sha256": case_digest(case), "track": case.track, "family": case.family,
        "step_sha256": file_digest, "status": status, "reason": reason,
        "score": sum(row["passed"] for row in checks) / len(checks) if measured else None,
        "passed": all(row["passed"] for row in checks) if measured else None,
        "checks": list(checks), "versions": versions or {},
    }


def _overlap(part, probe):
    fraction = part.intersect(probe).Volume() / probe.Volume()
    if not math.isfinite(fraction) or fraction < -1e-7 or fraction > 1 + 1e-7:
        raise ValueError("Nonphysical overlap")
    return min(1.0, max(0.0, fraction))


def _volume_check(check_id, label, error):
    return {
        "id": check_id, "label": label, "passed": error <= MAX_MATERIAL_ERROR,
        "measured": error, "limit": MAX_MATERIAL_ERROR, "unit": "volume fraction",
    }


def _function_checks(cq, part, case: Case):
    box = part.BoundingBox()
    measured = (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax)
    target = (-case.width / 2, -case.depth / 2, 0, case.width / 2, case.depth / 2, case.thickness)
    error = max(abs(a - b) for a, b in zip(measured, target))
    if not math.isfinite(error):
        raise ValueError("Nonfinite envelope")
    checks = [{
        "id": "envelope", "label": "Outer bounds", "passed": error <= SIZE_TOLERANCE_MM,
        "measured": error, "limit": SIZE_TOLERANCE_MM, "unit": "mm",
        "bounds_mm": list(measured),
    }]
    # Shorten neither plug nor seating annulus. The brief requires material and
    # clearance at the full nominal Z span, including through both ends.
    radius = case.bore_diameter / 2
    for n, (x, y) in enumerate(case.mounts, start=1):
        origin = cq.Vector(x, y, 0)
        plug = cq.Solid.makeCylinder(radius - FIT_TOLERANCE_MM, case.mount_depth, origin)
        inner = cq.Solid.makeCylinder(radius + FIT_TOLERANCE_MM, case.mount_depth, origin)
        outer = cq.Solid.makeCylinder(radius + 2, case.mount_depth, origin)
        checks.append(_volume_check(f"bore_{n}_clearance", f"Mount {n} · through clearance",
                                    _overlap(part, plug)))
        checks.append(_volume_check(f"bore_{n}_seat", f"Mount {n} · seating material",
                                    1 - _overlap(part, outer.cut(inner))))
    if case.access is not None:
        probe = _box(cq, case.access)
        checks.append(_volume_check("access", "Connector access", _overlap(part, probe)))
    if case.board_insertion is not None:
        probe = _box(cq, case.board_insertion)
        checks.append(_volume_check("board_insertion", "Board insertion clearance", _overlap(part, probe)))
        for index, bounds in enumerate(case.walls, start=1):
            checks.append(_volume_check(f"wall_{index}", f"Required wall {index}",
                                        1 - _overlap(part, _box(cq, bounds))))
    return checks


def grade_step(case: Case, path: Path):
    """Read one submitted file. Invalid input and unavailable scoring have no number."""
    with path.open("rb") as source:
        data = source.read(MAX_STEP_BYTES + 1)
    if not data or len(data) > MAX_STEP_BYTES:
        raise ValueError("Submit a non-empty STEP file up to 8 MiB")
    file_digest = sha256(data).hexdigest()
    if not data.lstrip().startswith(b"ISO-10303-21;"):
        return result_record(case, file_digest, "invalid", reason="step_header")
    try:
        import cadquery as cq
        import OCP
        from verification.solid_set import inspect_step
    except ImportError:
        return result_record(case, file_digest, "unavailable", reason="native_runtime")
    versions = {"cadquery": cq.__version__, "ocp": OCP.__version__}
    geometry = inspect_step(str(path))
    if geometry["checks"].get("native_inspection") is False:
        return result_record(case, file_digest, "unavailable", reason="native_inspection",
                             versions=versions)
    if geometry["passed"] is not True or geometry["solid_count"] != 1:
        return result_record(case, file_digest, "invalid", reason="single_valid_solid", versions=versions)
    try:
        # Structural validation accounts for all roots. Read the single validated
        # solid again for independent fixture-volume queries.
        roots = cq.importers.importStep(str(path)).vals()
        solids = [solid for root in roots for solid in root.Solids()]
        if len(solids) != 1:
            raise ValueError("Inconsistent STEP reread")
        checks = _function_checks(cq, solids[0], case)
    except Exception:
        return result_record(case, file_digest, "unavailable", reason="measurement_failed",
                             versions=versions)
    return result_record(case, file_digest, "scored", checks=checks, versions=versions)
