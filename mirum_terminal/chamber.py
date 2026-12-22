"""Mesh builder for the regeneratively cooled chamber, in numpy and VTK.

The Docker image builds this shape with PicoGK, whose runtime Mirum only has for Linux. This builder samples the
same typed spec as a signed distance field and extracts its zero surface, so the shape also builds on Windows and
macOS from ordinary Python packages. It is written from the spec alone and shares no code with the checker:
``engineering.regen_mesh.verify`` (the repo's own, unchanged) decides whether the mesh is accepted.

Part = wall between the hot-gas contour and contour + wall thickness, minus the coolant circuit:
helical channels at mid-wall, one manifold ring near each end, and one radial port per ring.
"""
from __future__ import annotations

import math

import numpy as np

_NUDGE = 1e-4  # mm: no sample sits exactly on the surface, so no triangle collapses to a point


def contour(spec, z):
    """Hot-gas side radius at ``z`` (array): cylinder, then cosine blends to the throat and to the exit."""
    z = np.clip(np.asarray(z, dtype=np.float64), 0.0, spec.total_length_mm)
    rc, rt, re = spec.chamber_radius_mm, spec.throat_radius_mm, spec.exit_radius_mm
    zt = spec.throat_z_mm
    into = np.clip((z - spec.chamber_length_mm) / spec.convergent_length_mm, 0.0, 1.0)
    out = np.clip((z - zt) / spec.divergent_length_mm, 0.0, 1.0)
    before = rt + (rc - rt) * 0.5 * (1 + np.cos(np.pi * into))
    after = rt + (re - rt) * 0.5 * (1 - np.cos(np.pi * out))
    return np.where(z <= zt, before, after)


def channel_distance(spec, x, y, z):
    """Distance from points to the nearest channel centreline (the ideal helix at mid-wall, ends clamped).

    Starts at the point's own height and takes Newton steps along the curve's tangent. The nearest channel is the
    nearest in angle, which holds because the spec keeps a rib between neighbours."""
    z0, z1 = spec.manifold_z_mm
    pitch = 2 * math.pi / spec.channel_count
    twist, half = spec.channel_twist_rad_per_mm, spec.wall_thickness_mm / 2
    angle = np.arctan2(y, x)
    s = np.clip(z, z0, z1)
    start = np.round((angle - s * twist) / pitch) * pitch
    for _ in range(3):
        r = contour(spec, s) + half
        slope = (contour(spec, s + 1e-3) - contour(spec, s - 1e-3)) / 2e-3
        a = start + s * twist
        c, n = np.cos(a), np.sin(a)
        dx, dy, dz = x - r * c, y - r * n, z - s
        tx, ty = slope * c - r * twist * n, slope * n + r * twist * c
        s = np.clip(s + (dx * tx + dy * ty + dz) / (tx * tx + ty * ty + 1), z0, z1)
    r = contour(spec, s) + half
    a = start + s * twist
    return np.sqrt((x - r * np.cos(a)) ** 2 + (y - r * np.sin(a)) ** 2 + (z - s) ** 2)


def field(spec, x, y, z):
    """Signed distance-like field of the part at points: negative inside the metal, zero on its surface."""
    from engineering.regen_spec import PORT_OVERSHOOT_MM
    rho = np.hypot(x, y)
    inner, wall = contour(spec, z), spec.wall_thickness_mm
    solid = np.maximum(np.maximum(inner - rho, rho - inner - wall), np.maximum(-z, z - spec.total_length_mm))
    out = np.array(solid, dtype=np.float64)
    reach = 3 * spec.voxel_size_mm
    # channels: only near the mid-wall surface, where they can be
    near = np.abs(rho - inner - wall / 2) < spec.channel_radius_mm * (1 + spec.max_slope) + 2 * reach
    if near.any():
        shape = np.broadcast_shapes(x.shape, y.shape, z.shape)
        px, py, pz = (np.broadcast_to(v, shape)[near] for v in (x, y, z))
        out[near] = np.maximum(out[near], spec.channel_radius_mm - channel_distance(spec, px, py, pz))
    for mz in spec.manifold_z_mm:
        r = float(contour(spec, mz)) + wall / 2
        out = np.maximum(out, spec.manifold_radius_mm - np.hypot(rho - r, z - mz))
        end = float(contour(spec, mz)) + wall + PORT_OVERSHOOT_MM
        along = np.clip(x, r, end)
        port = np.sqrt((x - along) ** 2 + y ** 2 + (z - mz) ** 2)
        out = np.maximum(out, spec.manifold_radius_mm - port)
    return out


def build_mesh(spec, progress=lambda done, total: None) -> np.ndarray:
    """Triangles (n, 3, 3) float32 of the part's surface, outward normals, in mm."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkSMPTools
    from vtkmodules.vtkCommonDataModel import vtkImageData
    from vtkmodules.vtkFiltersCore import vtkFlyingEdges3D

    v = spec.voxel_size_mm
    rmax = max(spec.chamber_radius_mm, spec.exit_radius_mm) + spec.wall_thickness_mm
    half = int(math.ceil(rmax / v)) + 2
    # Grid planes sit off the part's own planes (z = 0, y = 0) by an irrational-looking fraction of a voxel.
    ax = (np.arange(-half, half + 1) + 0.137) * v
    ay = (np.arange(-half, half + 1) + 0.219) * v
    az = np.arange(int(math.ceil(spec.total_length_mm / v)) + 5) * v - 2 * v + 0.171 * v
    values = np.empty((len(az), len(ay), len(ax)), dtype=np.float32)
    x, y = ax[None, None, :], ay[None, :, None]
    step = max(1, int(2_000_000 // (len(ax) * len(ay))))
    for k in range(0, len(az), step):
        block = field(spec, x, y, az[k:k + step, None, None])
        block[np.abs(block) < _NUDGE] = _NUDGE
        values[k:k + step] = block
        progress(min(k + step, len(az)), len(az))
    image = vtkImageData()
    image.SetDimensions(len(ax), len(ay), len(az))
    image.SetSpacing(v, v, v)
    image.SetOrigin(ax[0], ay[0], az[0])
    flat = values.reshape(-1)
    image.GetPointData().SetScalars(numpy_to_vtk(flat, deep=False))
    vtkSMPTools.Initialize(1)  # one thread: the same spec gives the same triangles in the same order
    contourer = vtkFlyingEdges3D()
    contourer.SetInputData(image)
    contourer.SetValue(0, 0.0)
    contourer.ComputeNormalsOff()
    contourer.ComputeGradientsOff()
    contourer.ComputeScalarsOff()
    contourer.Update()
    poly = contourer.GetOutput()
    points = vtk_to_numpy(poly.GetPoints().GetData()).astype(np.float32)
    faces = vtk_to_numpy(poly.GetPolys().GetConnectivityArray()).reshape(-1, 3)
    tris = points[faces]
    a, b, c = (tris[:, i].astype(np.float64) for i in range(3))
    if np.einsum('ij,ij->i', a, np.cross(b, c)).sum() < 0:
        tris = tris[:, [0, 2, 1]]
    return np.ascontiguousarray(tris)
