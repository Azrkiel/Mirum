"""Geometry admission, model constants and numerical gates for the local pilot."""

import hashlib
import json
import math

import numpy as np

from cad_evaluations.stiffness_geometry import InvalidGeometry, inspect_beam


LIMIT = 0.50
FORCE = 50.0
MODULUS = 70_000.0
POISSON = 0.30
GEOMETRY_TOL = 1e-6
MEASURE_TOL = 1e-8
PRIMARY_GRIDS = ((5, 1, 1), (10, 2, 2), (20, 4, 4), (40, 8, 8))
REFERENCE_GRIDS = ((10, 3, 1), (20, 6, 2), (40, 12, 4))
REGIONS = ("support", "load")
SETTINGS = {
    "units": {"length": "mm", "force": "N", "stress": "MPa"},
    "modulus_mpa": MODULUS,
    "poisson_ratio": POISSON,
    "support": "zero XYZ displacement on full -X face",
    "load": {"distribution": "uniform traction on full +X face", "resultant_n": [0, 0, FORCE]},
    "readout": "area-weighted mean +Z displacement over the tip",
    "limit_mm": LIMIT,
    "primary": {"grids": PRIMARY_GRIDS, "element": "ElementHex2", "gauss_points_per_axis": 3,
                "solver": "SciPy SuperLU", "ordering": "MMD_AT_PLUS_A"},
    "reference": {"grids": REFERENCE_GRIDS, "mesh": "Gmsh transfinite recombined incomplete quadratic",
                  "element": "C3D20", "gauss_points_per_axis": 3, "solver": "CalculiX static SPOOLES",
                  "tensile_patch": {"poisson_ratio": 0.0, "resultant_n": [FORCE, 0, 0]}},
}


class NumericalError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise NumericalError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_sha256(path):
    with path.open("rb") as source:
        sha = hashlib.sha256()
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def document_sha256(document):
    return digest(json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def artifact(path):
    return {"path": path.name, "sha256": file_sha256(path)}


def geometry_from_step(path):
    # Reuse OCCT's all-root and topology checks with a pilot-specific geometry policy.
    case = {
        "geometry": {"datum_tolerance_mm": GEOMETRY_TOL, "normal_tolerance": 1e-9,
                     "topology_tolerance_mm": GEOMETRY_TOL, "dimension_tolerance_mm": GEOMETRY_TOL,
                     "length_mm": 100, "width_mm": 20, "depth_range_mm": [6 - GEOMETRY_TOL, 8 + GEOMETRY_TOL],
                     "max_section_to_span": 1.0, "prism_relative_tolerance": MEASURE_TOL},
        "support": {"region": "clamp", "x_mm": 0, "normal": [-1, 0, 0]},
        "load": {"region": "tip", "x_mm": 100, "normal": [1, 0, 0]},
    }
    geometry = inspect_beam(path, case)
    depth = geometry["dimensions_mm"][2]
    if min(abs(depth - nominal) for nominal in (6, 8)) > GEOMETRY_TOL:
        raise InvalidGeometry("unsupported_thickness")
    return geometry


def boundary_measure(geometry, role, xyz, areas, centers):
    witness = geometry["boundaries"][role]
    centroid = np.asarray(witness["centroid_mm"])
    bounds = np.asarray(geometry["bounds_mm"]).reshape(2, 3)
    require(len(xyz) and len(areas) and np.all(areas > 0), f"empty or degenerate {role} mesh face")
    require(np.all(np.abs(xyz[:, 0] - centroid[0]) <= GEOMETRY_TOL)
            and np.all(xyz >= bounds[0] - GEOMETRY_TOL)
            and np.all(xyz <= bounds[1] + GEOMETRY_TOL), f"{role} mesh nodes outside CAD face")
    area = float(sum(areas))
    center = areas @ centers / area
    require(math.isclose(area, witness["area_mm2"], rel_tol=MEASURE_TOL)
            and np.all(np.abs(center - centroid) <= GEOMETRY_TOL), f"incomplete {role} mesh coverage")
    return {"area_mm2": area, "centroid_mm": center.tolist(), "facet_count": len(areas), "node_count": len(xyz)}


def oriented_measures(samples, expected_sign, scale, element_count, cell_volume):
    """Validate signed mapping in the adapter's own reference convention."""
    require(isinstance(element_count, (int, np.integer)) and not isinstance(element_count, bool)
            and element_count > 0, "invalid Jacobian element count")
    try:
        values = np.asarray(samples)
    except (TypeError, ValueError) as exc:
        raise NumericalError("invalid Jacobian samples") from exc
    require(values.shape in ((27 * element_count,), (element_count, 27))
            and values.dtype.kind in "fiu" and np.isfinite(values).all(), "invalid Jacobian samples")
    cells = values.reshape(element_count, 27)
    tol = 1e-12 * cell_volume / scale
    require(not np.any((cells.min(axis=1) < -tol) & (cells.max(axis=1) > tol)), 'folded solid mapping')
    require(np.all(np.abs(cells) > tol), 'degenerate solid mapping')
    require(np.all(cells * expected_sign > 0), 'wrong solid orientation')
    return values * (scale * expected_sign)


def mesh_measure(geometry, grid, determinants, element_count):
    sizes = np.asarray(geometry["dimensions_mm"]) / grid
    aspect = float(max(sizes) / min(sizes))
    cell_volume = float(np.prod(sizes))
    require(element_count == math.prod(grid) and aspect <= 3.5, "mesh element count or aspect ratio")
    require(np.allclose(determinants, cell_volume, rtol=MEASURE_TOL, atol=0), "nonaffine solid Jacobian")
    volume = float(np.mean(determinants) * element_count)
    require(math.isclose(volume, geometry["volume_mm3"], rel_tol=MEASURE_TOL), "mesh volume mismatch")
    return {"grid_xyz": list(grid), "elements": element_count, "max_aspect_ratio": aspect,
            "min_unit_cell_jacobian_mm3": float(np.min(determinants)), "volume_mm3": volume}


def equilibrium(geometry, clamp_xyz, reactions, tip_xyz, loads, axis, reaction_tol):
    span = geometry["dimensions_mm"][0]
    root = np.asarray(geometry["boundaries"]["support"]["centroid_mm"])
    tip = np.asarray(geometry["boundaries"]["load"]["centroid_mm"])
    target = np.zeros(3)
    target[axis] = FORCE
    force = np.sum(loads, axis=0)
    couple = np.sum(np.cross(tip_xyz - tip, loads), axis=0)
    reaction = np.sum(reactions, axis=0)
    reaction_moment = np.sum(np.cross(clamp_xyz - root, reactions), axis=0)
    applied_moment = np.sum(np.cross(tip_xyz - root, loads), axis=0)
    applied_force_error = float(np.linalg.norm(force - target) / FORCE)
    applied_couple_error = float(np.linalg.norm(couple) / (FORCE * span))
    force_error = float(np.linalg.norm(reaction + force) / FORCE)
    moment_error = float(np.linalg.norm(reaction_moment + applied_moment) / (FORCE * span))
    require(max(applied_force_error, applied_couple_error) <= MEASURE_TOL, "incorrect applied force or couple")
    require(max(force_error, moment_error) <= reaction_tol, "clamp force or moment imbalance")
    return {"applied_force_n": force.tolist(), "applied_tip_couple_n_mm": couple.tolist(),
            "applied_clamp_moment_n_mm": applied_moment.tolist(), "clamp_force_n": reaction.tolist(),
            "clamp_moment_n_mm": reaction_moment.tolist(), "relative_applied_force_error": applied_force_error,
            "relative_applied_couple_error": applied_couple_error, "relative_force_residual": force_error,
            "relative_moment_residual": moment_error}


def convergence(levels):
    displacements = [level["mean_tip_displacement_mm"] for level in levels]
    increments = np.diff(displacements)
    slack = 1e-7
    change = abs(float(increments[-1]))
    finest = displacements[-1]
    require(np.all(increments >= -slack) and change <= 0.75 * abs(increments[-2]) + slack,
            f"mesh convergence trend failed: {displacements}")
    require(change <= min(0.002, 0.005 * finest), f"mesh convergence tolerance failed: {displacements}")
    return finest, change


def verdict(displacement, uncertainty):
    margin = LIMIT - displacement
    status = "inconclusive"
    if displacement < LIMIT - uncertainty:
        status = "pass"
    elif displacement > LIMIT + uncertainty:
        status = "fail"
    return {"status": status, "displacement_mm": displacement, "limit_mm": LIMIT,
            "signed_margin_mm": margin, "numerical_uncertainty_mm": uncertainty,
            "displacement_interval_mm": [displacement - uncertainty, displacement + uncertainty]}
