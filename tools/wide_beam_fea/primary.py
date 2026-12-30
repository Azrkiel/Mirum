"""Structured Q2 solid elasticity and tip integration with scikit-fem."""

import warnings

import numpy as np
from scipy.sparse.linalg import MatrixRankWarning, spsolve
from skfem import Basis, ElementHex2, ElementVector, FacetBasis, LinearForm, MeshHex, asm
from skfem.models.elasticity import lame_parameters, linear_elasticity
from skfem.quadrature import get_quadrature

from .model import (FORCE, GEOMETRY_TOL, MEASURE_TOL, MODULUS, POISSON, REGIONS, NumericalError, artifact, boundary_measure,
                    equilibrium, mesh_measure, oriented_measures, require)


@LinearForm
def unit_traction(v, _):
    return v[2]


def map_face(basis, geometry, role):
    mesh = basis.mesh
    centroid_x = geometry["boundaries"][role]["centroid_mm"][0]
    boundary = mesh.boundary_facets()
    plane = np.abs(mesh.p[0, mesh.facets[:, boundary]] - centroid_x) <= GEOMETRY_TOL
    facets = boundary[np.all(plane, axis=0)]
    require(len(facets) > 0, f"missing {role} mesh face")
    face = FacetBasis(mesh, basis.elem, facets=facets, intorder=5)
    dofs = basis.get_dofs(facets=facets).all()
    expected_dofs = np.flatnonzero(np.abs(basis.doflocs[0] - centroid_x) <= GEOMETRY_TOL)
    require(np.array_equal(dofs, expected_dofs), f"incomplete {role} mesh DOFs")
    xyz = np.unique(basis.doflocs[:, dofs].T, axis=0)
    areas = np.sum(face.dx, axis=1)
    centers = (np.sum(face.global_coordinates() * face.dx, axis=2) / areas).T
    measured = boundary_measure(geometry, role, xyz, areas, centers)
    normal = np.asarray(geometry["boundaries"][role]["outward_normal"])
    require(np.allclose(face.normals, normal[:, None, None], rtol=0, atol=1e-9),
            f"incorrect {role} mesh normal")
    require(face.X.shape[1] == 9, "incorrect primary face quadrature")
    return face, dofs, measured


def tip_weights(face, dofs, size, area):
    weights = asm(unit_traction, face)
    outside = np.setdiff1d(np.arange(size), dofs)
    fraction = float(np.linalg.norm(weights[outside], ord=1) / area)
    require(np.isfinite(weights).all() and fraction <= MEASURE_TOL, "load outside tip DOFs")
    weights[outside] = 0.
    return weights, fraction


def mean_tip(weights, components, area):
    return float(weights @ components / area)


SOLID_QUADRATURE = get_quadrature(ElementHex2(), 5)


def signed_determinants(mesh):
    points, _ = SOLID_QUADRATURE
    require(points.shape[1] == 27, "incorrect primary solid quadrature")
    # DF retains zero samples even for a mesh on which a basis cannot be built.
    derivatives = mesh.mapping().DF(points)
    return np.linalg.det(np.moveaxis(derivatives, (0, 1), (-2, -1)))


def solve(geometry, grid, path):
    lower, upper = np.asarray(geometry["bounds_mm"]).reshape(2, 3)
    axes = [np.linspace(lo, hi, count + 1) for lo, hi, count in zip(lower, upper, grid)]
    mesh = MeshHex.init_tensor(*axes)
    signed = signed_determinants(mesh)
    determinants = oriented_measures(signed, -1, 1., mesh.nelements, geometry["volume_mm3"] / mesh.nelements)
    quality = mesh_measure(geometry, grid, determinants, mesh.nelements)
    basis = Basis(mesh, ElementVector(ElementHex2()), quadrature=SOLID_QUADRATURE)
    faces = {role: map_face(basis, geometry, role) for role in REGIONS}
    _, fixed, clamp = faces["support"]
    tip_face, tip_dofs, tip = faces["load"]
    require(not np.intersect1d(fixed, tip_dofs).size, "overlapping mesh boundary DOFs")
    area = geometry["boundaries"]["load"]["area_mm2"]
    weights, outside_weight = tip_weights(tip_face, tip_dofs, basis.N, area)
    force = weights * (FORCE / area)

    stiffness = asm(linear_elasticity(*lame_parameters(MODULUS, POISSON)), basis)
    free = np.setdiff1d(np.arange(basis.N), fixed)
    u = np.zeros(basis.N)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", MatrixRankWarning)
            u[free] = spsolve(stiffness[free][:, free].tocsc(), force[free],
                             permc_spec="MMD_AT_PLUS_A", use_umfpack=False)
    except MatrixRankWarning as exc:
        raise NumericalError(f"primary stiffness factorization: {exc}") from exc
    require(np.all(np.isfinite(u)) and np.all(u[fixed] == 0), "invalid primary displacement")
    residual = stiffness @ u - force
    free_residual = float(np.linalg.norm(residual[free]) / np.linalg.norm(force[free]))
    require(free_residual <= 1e-6, "primary free-DOF residual")
    displacement = mean_tip(weights, u, area)
    require(0 < displacement <= 0.02 * geometry["dimensions_mm"][0], "primary displacement outside model domain")

    components = np.stack(basis.split_indices(), axis=-1)
    xyz = basis.doflocs[:, components[:, 0]].T
    require(np.array_equal(basis.doflocs[:, components], np.repeat(xyz.T[:, :, None], 3, axis=2)),
            "inconsistent vector DOF locations")
    clamp_nodes = np.all(np.isin(components, fixed), axis=1)
    tip_nodes = np.all(np.isin(components, tip_dofs), axis=1)
    balances = equilibrium(geometry, xyz[clamp_nodes], residual[components[clamp_nodes]],
                           xyz[tip_nodes], force[components[tip_nodes]], axis=2, reaction_tol=1e-6)
    np.savez_compressed(path, vertices=mesh.p, bricks=mesh.t, element_dofs=basis.element_dofs,
                        dof_locations=basis.doflocs, clamp_dofs=fixed, tip_dofs=tip_dofs,
                        clamp_facets=faces["support"][0].find, tip_facets=tip_face.find,
                        forces=force, displacements=u, residual=residual)
    return {"artifact": artifact(path), "mesh": quality, "dof_count": int(basis.N),
            "boundary_map": {"support": clamp, "load": tip}, "relative_free_residual": free_residual,
            "relative_outside_tip_weight_before_zeroing": outside_weight,
            "mean_tip_displacement_mm": displacement, "equilibrium": balances}
