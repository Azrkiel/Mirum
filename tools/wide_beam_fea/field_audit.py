"""Product raw-field gate. Q2 face integration adapted from Mirum 015526be."""

import argparse
from zipfile import ZipFile
from . import interval_campaign as ref
from pathlib import Path
from hashlib import sha256
from io import BytesIO
import json
import numpy as np

GRIDS = [(5, 1, 1), (10, 2, 2), (20, 4, 4), (40, 8, 8)]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def face_fractions(ny, nz):
    def weights(n):
        w = np.zeros(2 * n + 1)
        for j in range(n):
            w[2 * j : 2 * j + 3] += np.array([1.0, 4.0, 1.0]) / (6 * n)
        return w

    return np.outer(weights(ny), weights(nz))


def check_q2(arr, grid, h, reported, *, bounds=None, geometry=None):
    counts = 2 * np.asarray(grid) + 1
    n = int(counts.prod())
    loc = arr["dof_locations"]
    require(loc.shape == (3, 3 * n), "DOF count or dimension")
    nodes = loc.T.reshape(n, 3, 3)
    xyz = nodes[:, 0]
    require(
        np.array_equal(nodes, np.repeat(xyz[:, None], 3, axis=1))
        and np.isfinite(xyz).all(),
        "component locations",
    )
    origin, upper = xyz.min(axis=0), xyz.max(axis=0)
    extent = upper - origin
    nominal = np.array([100.0, 20.0, h])
    require(
        np.all(abs(origin) <= ref.GEOMETRY_TOL)
        and np.all(extent >= nominal - ref.GEOMETRY_TOL)
        and np.all(extent <= nominal + ref.GEOMETRY_TOL),
        "mesh bounds outside case",
    )
    if bounds is not None:
        require(
            np.shape(bounds) == (6,)
            and np.max(abs(np.r_[origin, upper] - bounds)) <= 1e-10,
            "mesh differs from receipt CAD bounds",
        )
    if geometry is not None:
        require(
            np.shape(geometry["dimensions_mm"]) == (3,)
            and np.all(abs(extent - geometry["dimensions_mm"]) <= 1e-10),
            "candidate dimensions",
        )
        area = extent[1] * extent[2]
        for role in ("support", "load"):
            claimed = geometry["boundaries"][role]["area_mm2"]
            require(
                type(claimed) in (float, int)
                and abs(claimed - area) <= area * ref.APPLIED_TOL,
                "candidate area: " + role,
            )
    spacing = extent / (counts - 1)
    key = np.rint((xyz - origin) / spacing).astype(int)
    require(
        (key >= 0).all()
        and (key < counts).all()
        and np.max(np.abs(xyz - origin - key * spacing)) <= 1e-6
        and len(np.unique(key, axis=0)) == n,
        "incomplete or displaced tensor lattice",
    )
    tip, clamp = key[:, 0] == counts[0] - 1, key[:, 0] == 0
    for role, mask in [("tip_dofs", tip), ("clamp_dofs", clamp)]:
        require(
            np.array_equal(np.sort(arr[role]), np.flatnonzero(np.repeat(mask, 3))), role
        )
    fields = []
    for name in ["displacements", "forces", "residual"]:
        v = arr[name]
        require(v.shape == (3 * n,) and np.isfinite(v).all(), name)
        fields.append(v.reshape(n, 3))
    u, f, r = fields
    require(np.all(u[clamp] == 0), "clamp not fixed")
    w = face_fractions(grid[1], grid[2])[key[tip, 1], key[tip, 2]]
    mean = float(w @ u[tip, 2])
    expected = np.zeros_like(f)
    expected[tip, 2] = 50 * w
    x = xyz - origin - [0, extent[1] / 2, extent[2] / 2]
    F = f.sum(axis=0)
    R = r[clamp].sum(axis=0)
    M = np.cross(x, f).sum(axis=0)
    T = np.cross(x[clamp], r[clamp]).sum(axis=0)
    quantities = dict(
        load_distribution_error_n=float(np.abs(f - expected).sum()),
        force_error=float(np.linalg.norm(F - [0, 0, 50]) / 50),
        moment_error=float(
            np.linalg.norm(M - [0, -50 * extent[0], 0]) / (50 * extent[0])
        ),
        net_force=float(np.linalg.norm(F + R) / 50),
        net_moment=float(np.linalg.norm(M + T) / 5000),
        free_residual=float(np.linalg.norm(r[~clamp]) / np.linalg.norm(f)),
        mean_delta_mm=mean - reported,
    )
    limits = dict(
        load_distribution_error_n=50e-8,
        force_error=1e-8,
        moment_error=1e-8,
        net_force=1e-6,
        net_moment=1e-6,
        free_residual=1e-6,
        mean_delta_mm=1e-10,
    )
    require(
        all(abs(v) <= limits[k] for k, v in quantities.items()),
        "primary field mismatch",
    )
    from .q2_residual import audit

    return dict(
        mean_mm=mean, stiffness=audit(arr, grid, origin, extent, clamp), **quantities
    )


def tensile(deck, mesh, data, *, geometry=None):
    from math import dist, fsum

    nodes, cells = ref._mesh(mesh)
    exterior, grid = ref._exterior(nodes, cells)
    require(list(grid) == [10, 3, 1], "tensile grid")
    low, high = ref.checked_bounds(
        nodes, 8, None if geometry is None else geometry["bounds_mm"]
    )
    length, width, depth = ref._sub(high, low)
    expected = width * depth
    if geometry is not None:
        require(
            dist([length, width, depth], geometry["dimensions_mm"]) <= 1e-10
            and abs(expected - geometry["boundaries"]["load"]["area_mm2"])
            <= expected * ref.APPLIED_TOL,
            "patch geometry",
        )
    root, ar, _, _ = ref._surface(nodes, exterior, low[0])
    tip, area, _, _ = ref._surface(nodes, exterior, high[0])
    require(
        max(abs(ar - expected), abs(area - expected)) <= expected * ref.APPLIED_TOL,
        "tensile area",
    )
    loads = ref._deck(deck, "tensile-patch-mesh.inp", root, tip, tensile=True)
    require(
        loads.keys() == tip.keys()
        and all(
            abs(loads[n] - 50 * w / area) <= 50 * ref.APPLIED_TOL
            for n, w in tip.items()
        )
        and abs(fsum(loads.values()) - 50) <= 50 * ref.APPLIED_TOL,
        "tensile traction",
    )
    clamp, reactions, u = ref._nodal_output(data)
    require(
        clamp.keys() == root.keys() == reactions.keys()
        and u.keys() == tip.keys()
        and all(not any(v) for v in clamp.values()),
        "tensile boundary data",
    )
    force = [fsum(v[i] for v in reactions.values()) for i in range(3)]
    require(dist(force, [-50, 0, 0]) <= 50 * ref.REACTION_TOL, "tensile reaction")
    mean = fsum(w * u[n][0] for n, w in tip.items()) / area
    require(
        abs(mean * 70000 * area / (50 * length) - 1) <= ref.TENSILE_PATCH_TOL,
        "tensile displacement",
    )
    return mean


def raw(root, row, key, name):
    entry = row.get(key)
    path = root / name
    require(
        isinstance(entry, dict)
        and entry.get("path") == name
        and not path.is_symlink()
        and path.is_file()
        and path.stat().st_size <= 64 << 20,
        "missing or invalid artifact: " + name,
    )
    data = path.read_bytes()
    require(sha256(data).hexdigest() == entry.get("sha256"), "artifact_digest: " + name)
    return data


def compare_measurement(actual, claimed):
    # Strict readout agreement across CAD and mesh area normalizations.
    require(
        isinstance(claimed, dict) and actual.keys() == claimed.keys(),
        "measurement fields",
    )
    for name, value in actual.items():
        other = claimed[name]
        if name == "status":
            require(value == other, "measurement status")
            continue
        if name == "displacement_interval_mm":
            require(isinstance(other, list) and len(other) == 2, "interval shape")
            pairs = zip(value, other)
        else:
            pairs = [(value, other)]
        for x, y in pairs:
            require(
                type(y) in (int, float) and abs(x - y) <= 1e-10,
                "measurement mismatch: " + name,
            )


def reconstruct(root, record):
    h = record["geometry"]["dimensions_mm"][2]
    require(
        6 <= h <= 8 and len(record["primary"]) == 4 and len(record["reference"]) == 3,
        "scope",
    )
    primary, reference = [], []
    for i, grid in enumerate(GRIDS):
        row = record["primary"][i]
        data = raw(root, row, "artifact", f"primary-{i}.npz")
        with ZipFile(BytesIO(data)) as archive:
            names = archive.namelist()
            require(
                len(names) == len(set(names)) == 11
                and sum(x.file_size for x in archive.infolist()) <= 32 << 20,
                "unsafe primary archive",
            )
        with np.load(BytesIO(data), allow_pickle=False) as fields:
            primary.append(
                check_q2(
                    fields,
                    grid,
                    h,
                    row["mean_tip_displacement_mm"],
                    bounds=record["geometry"]["bounds_mm"],
                    geometry=record["geometry"],
                )
            )
    for i, row in enumerate(record["reference"]):
        stem = f"reference-{i}"
        mesh = stem + "-mesh.inp"
        values = ref.reconstruct(
            raw(root, row, "artifact", stem + ".inp"),
            raw(root, row, "mesh_artifact", mesh),
            raw(root, row, "nodal_output", stem + ".dat"),
            mesh_name=mesh,
            depth_mm=h,
            bounds=record["geometry"]["bounds_mm"],
        )
        raw(root, row, "solver_log", stem + ".log")
        require(
            list(values["grid_xyz"]) == row["mesh"]["grid_xyz"]
            and abs(
                values["mean_tip_displacement_mm"] - row["mean_tip_displacement_mm"]
            )
            <= 1e-10,
            "reference readout mismatch",
        )
        for key in ("relative_force_residual", "relative_moment_residual"):
            require(
                values["equilibrium"][key] <= ref.REACTION_TOL
                and abs(values["equilibrium"][key] - row["equilibrium"][key]) <= 1e-7,
                "reference equilibrium",
            )
        reference.append(values)
    patch = record["tensile_patch"]
    files = {}
    for key, suffix in [
        ("artifact", ".inp"),
        ("mesh_artifact", "-mesh.inp"),
        ("nodal_output", ".dat"),
        ("solver_log", ".log"),
    ]:
        files[key] = raw(root, patch, key, "tensile-patch" + suffix)
    geometry = patch["geometry"]
    observed = tensile(
        files["artifact"],
        files["mesh_artifact"],
        files["nodal_output"],
        geometry=geometry,
    )
    require(
        abs(observed - patch["mean_tip_displacement_mm"]) <= 1e-12, "tensile readout"
    )
    exact = (
        50
        * geometry["dimensions_mm"][0]
        / (70000 * geometry["boundaries"]["load"]["area_mm2"])
    )
    error = abs(observed - exact) / exact
    require(
        error <= ref.TENSILE_PATCH_TOL
        and abs(error - patch["relative_error"]) <= 1e-12
        and abs(patch["analytic_displacement_mm"] - exact) <= 1e-12,
        "tensile calculation",
    )
    from .replay import qualified_measurement

    measurement = qualified_measurement(
        record["geometry"],
        [dict(mean_tip_displacement_mm=x["mean_mm"]) for x in primary],
        reference,
        dict(relative_error=error),
    )
    require(measurement["status"] == record["status"], "reconstructed verdict mismatch")
    compare_measurement(measurement, record["measurement"])
    return {
        "primary": primary,
        "reference": reference,
        "tensile_mm": observed,
        "measurement": measurement,
    }


def main():
    from cad_evaluations.wide_beam import verify

    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["verify"])
    parser.add_argument("step", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    before = args.receipt.read_bytes()
    verdict = verify(args.step, args.receipt, args.artifacts)
    require(before == args.receipt.read_bytes(), "receipt changed")
    reconstruct(args.artifacts, ref._json(before))
    print(json.dumps(verdict, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
