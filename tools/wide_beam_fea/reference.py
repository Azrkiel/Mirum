"""Independent STEP import, Gmsh C3D20 mesh, and CalculiX reference solution."""

from itertools import product
import math
import re
import subprocess

import gmsh
import numpy as np

from .model import (FORCE, GEOMETRY_TOL, MEASURE_TOL, MODULUS, POISSON, REGIONS, artifact,
                    boundary_measure, equilibrium, mesh_measure, oriented_measures, require)


HEX20 = 17
QUAD8 = 16
REGION_NAMES = {"support": "CLAMP", "load": "TIP"}


def import_domain(step, geometry, grid):
    occ = gmsh.model.occ
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    imported = occ.importShapes(str(step))
    occ.synchronize()
    volumes = gmsh.model.getEntities(3)
    require(imported == volumes and len(volumes) == 1, "Gmsh STEP volume mismatch")
    _, volume = volumes[0]
    require(math.isclose(occ.getMass(3, volume), geometry["volume_mm3"], rel_tol=MEASURE_TOL),
            "Gmsh CAD volume mismatch")
    require(np.allclose(occ.getBoundingBox(3, volume), geometry["bounds_mm"], rtol=0, atol=GEOMETRY_TOL),
            "Gmsh CAD bounds mismatch")
    surfaces = gmsh.model.getBoundary(volumes, oriented=False)
    require(len(surfaces) == 6 and all(gmsh.model.getType(*face) == "Plane" for face in surfaces),
            "Gmsh CAD face topology mismatch")
    end_tags = {}
    for role in REGIONS:
        witness = geometry["boundaries"][role]
        center = witness["centroid_mm"]
        tags = [tag for dim, tag in surfaces
                if np.allclose(occ.getCenterOfMass(dim, tag), center, rtol=0, atol=GEOMETRY_TOL)]
        require(len(tags) == 1, f"Gmsh {role} CAD face missing or ambiguous")
        tag = tags[0]
        normal = gmsh.model.getNormal(tag, gmsh.model.getParametrization(2, tag, center))
        outward = np.sign(normal @ (np.asarray(center) - occ.getCenterOfMass(3, volume))) * normal
        require(np.allclose(outward, witness["outward_normal"], atol=1e-9, rtol=0)
                and math.isclose(occ.getMass(2, tag), witness["area_mm2"], rel_tol=MEASURE_TOL),
                f"Gmsh {role} CAD face geometry mismatch")
        end_tags[role] = tag

    curves = gmsh.model.getEntities(1)
    require(len(curves) == 12, "Gmsh CAD edge topology mismatch")
    for dim, tag in curves:
        lo, hi = np.asarray(occ.getBoundingBox(dim, tag)).reshape(2, 3)
        axes = np.flatnonzero(hi - lo > GEOMETRY_TOL)
        require(len(axes) == 1 and gmsh.model.getType(dim, tag) == "Line", "Gmsh non-axis-aligned edge")
        gmsh.model.mesh.setTransfiniteCurve(tag, grid[axes[0]] + 1)
    for dim, tag in surfaces:
        gmsh.model.mesh.setTransfiniteSurface(tag)
        gmsh.model.mesh.setRecombine(dim, tag)
    gmsh.model.mesh.setTransfiniteVolume(volume)
    return volume, end_tags


def map_face(geometry, role, tag, xyz, exterior, grid):
    mesh = gmsh.model.mesh
    types, _, nodes = mesh.getElements(2, tag)
    require(list(types) == [QUAD8], f"Gmsh {role} face element type")
    facets = nodes[0].reshape(-1, 8)
    require(len(facets) == grid[1] * grid[2], f"Gmsh {role} facet count")
    witness_x = geometry["boundaries"][role]["centroid_mm"][0]
    matching = {face for face in exterior if all(abs(xyz[node][0] - witness_x) <= GEOMETRY_TOL for node in face)}
    require(matching == {tuple(sorted(face)) for face in facets}, f"Gmsh {role} exterior face mismatch")
    positions = np.asarray([[xyz[node] for node in face] for face in facets])
    corners = positions[:, :4]
    next_corners = np.roll(corners, -1, axis=1)
    require(np.allclose(positions[:, 4:], (corners + next_corners) / 2, rtol=0, atol=GEOMETRY_TOL),
            f"Gmsh {role} non-affine midside nodes")
    areas = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 3] - corners[:, 0]), axis=1)
    face_nodes = sorted({node for face in facets for node in face})
    require(face_nodes == sorted(node for node, point in xyz.items() if abs(point[0] - witness_x) <= GEOMETRY_TOL),
            f"Gmsh {role} incomplete face nodes")
    measure = boundary_measure(geometry, role, np.asarray([xyz[node] for node in face_nodes]),
                               areas, corners.mean(axis=1))
    weights = dict.fromkeys(face_nodes, 0.0)
    for facet, area in zip(facets, areas):
        for node, factor in zip(facet, [-1 / 12] * 4 + [1 / 3] * 4):
            weights[node] += float(area * factor)
    return weights, {"gmsh_surface_tag": tag, **measure}


def signed_determinants(volume):
    gauss = np.polynomial.legendre.leggauss(3)[0]
    points = np.ravel(list(product(gauss, repeat=3)))
    _, determinants, _ = gmsh.model.mesh.getJacobians(HEX20, points, volume)
    return determinants


def generate_mesh(step, geometry, grid, path):
    gmsh.initialize(readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
        gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.model.add("wide-beam")
        volume, ends = import_domain(step, geometry, grid)
        physical = gmsh.model.addPhysicalGroup(3, [volume])
        gmsh.model.setPhysicalName(3, physical, "SOLID")
        mesh = gmsh.model.mesh
        mesh.generate(3)
        mesh.setOrder(2)
        types, elements, _ = mesh.getElements(3, volume)
        require(list(types) == [HEX20], "Gmsh solid element type")
        element_count = len(elements[0])
        require(element_count > 0, "empty Gmsh solid mesh")
        measures = oriented_measures(signed_determinants(volume), 1, 8., element_count,
                                     geometry["volume_mm3"] / element_count)
        quality = mesh_measure(geometry, grid, measures, len(elements[0]))
        tags, coordinates, _ = mesh.getNodes()
        xyz = dict(zip(tags.tolist(), coordinates.reshape(-1, 3)))
        faces = mesh.getElementFaceNodes(HEX20, 4, volume).reshape(-1, 8)
        faces, counts = np.unique(np.sort(faces, axis=1), axis=0, return_counts=True)
        require(np.all(counts <= 2), "Gmsh nonmanifold brick faces")
        require(np.count_nonzero(counts == 1) == 2 * (grid[0] * grid[1] + grid[0] * grid[2] + grid[1] * grid[2]),
                "Gmsh incorrect number of exterior brick faces")
        exterior = [tuple(face) for face in faces[counts == 1]]
        mapped = {role: map_face(geometry, role, ends[role], xyz, exterior, grid) for role in REGIONS}
        gmsh.write(str(path))
        version = gmsh.option.getString("General.Version")
        require(version == "4.8.4", f"unexpected Gmsh library {version}")
        return xyz, mapped, quality
    finally:
        gmsh.finalize()


def write_deck(path, mesh_path, fixed, weights, traction, axis, poisson):
    text = mesh_path.read_text(encoding="ascii")
    require(len(re.findall(r"(?im)^\*element,\s*type=C3D20(?:,|\s*$)", text)) == 1
            and re.search(r"(?im)^\*elset,\s*elset=SOLID\s*$", text), "invalid Gmsh CalculiX export")
    lines = [f"*INCLUDE,INPUT={mesh_path.name}"]
    for role, nodes in (("support", fixed), ("load", weights)):
        lines.append(f"*NSET,NSET={REGION_NAMES[role]}")
        ordered = sorted(nodes)
        for start in range(0, len(ordered), 12):
            lines.append(",".join(str(node) for node in ordered[start:start + 12]))
    lines.extend(["*MATERIAL,NAME=SYNTHETIC", "*ELASTIC", f"{MODULUS},{poisson}",
                  "*SOLID SECTION,ELSET=SOLID,MATERIAL=SYNTHETIC", "*BOUNDARY", "CLAMP,1,3,0",
                  "*STEP,NLGEOM=NO", "*STATIC,SOLVER=SPOOLES", "*CLOAD"])
    lines.extend(f"{node},{axis + 1},{traction * weight:.16g}" for node, weight in sorted(weights.items()) if weight)
    lines.extend(["*NODE PRINT,NSET=CLAMP", "U,RF", "*NODE PRINT,NSET=TIP", "U", "*END STEP"])
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def read_dat(path):
    blocks = {}
    block = None
    for line in path.read_text(encoding="ascii").splitlines():
        columns = line.split()
        header = re.fullmatch(r"\s*(displacements|forces) \([^)]+\) for set (CLAMP|TIP) and time\s+(\S+)\s*", line)
        if header:
            field, region, time = header.groups()
            require(float(time) == 1 and (field, region) not in blocks, "unexpected CalculiX output increment")
            block = blocks[field, region] = {}
        elif block is not None and columns and columns[0].isdigit():
            node = int(columns[0])
            require(len(columns) == 4 and node not in block, "invalid CalculiX nodal output")
            block[node] = [float(value) for value in columns[1:]]
    require(set(blocks) == {("displacements", "CLAMP"), ("forces", "CLAMP"), ("displacements", "TIP")},
            "missing CalculiX output blocks")
    return blocks


def mean_tip(weights, components, axis, area):
    return sum(weight * components[node][axis] for node, weight in weights.items()) / area


def solve(step, geometry, grid, path, *, tensile=False):
    mesh_path = path.with_name(f"{path.stem}-mesh.inp")
    xyz, mapped, quality = generate_mesh(step, geometry, grid, mesh_path)
    fixed, clamp = mapped["support"]
    weights, tip = mapped["load"]
    require(fixed.keys().isdisjoint(weights), "overlapping Gmsh boundary nodes")
    axis = 0 if tensile else 2
    area = geometry["boundaries"]["load"]["area_mm2"]
    traction = FORCE / area
    write_deck(path, mesh_path, fixed, weights, traction, axis, 0.0 if tensile else POISSON)
    log = path.with_suffix(".log")
    with log.open("wb") as output:
        result = subprocess.run(["/usr/bin/ccx", "-i", path.stem], cwd=path.parent,
                                stdout=output, stderr=subprocess.STDOUT, timeout=300)
    messages = log.read_text(encoding="ascii")
    require(result.returncode == 0 and "CalculiX Version 2.20" in messages and "Job finished" in messages
            and "symmetric spooles solver" in messages and "*ERROR" not in messages,
            f"CalculiX solve failed: {log.name}")

    dat = path.with_suffix(".dat")
    blocks = read_dat(dat)
    clamp_u, reactions, tip_u = (blocks["displacements", "CLAMP"], blocks["forces", "CLAMP"],
                                blocks["displacements", "TIP"])
    require(clamp_u.keys() == reactions.keys() == fixed.keys() and tip_u.keys() == weights.keys(),
            "CalculiX output nodes differ from boundary map")
    require(np.all(np.asarray(list(clamp_u.values())) == 0) and np.all(np.isfinite(list(tip_u.values()))),
            "invalid CalculiX displacement")
    forces = np.zeros((len(weights), 3))
    forces[:, axis] = [float(f"{traction * weight:.16g}") for weight in weights.values()]
    balances = equilibrium(geometry, np.asarray([xyz[node] for node in fixed]),
                           np.asarray([reactions[node] for node in fixed]), np.asarray([xyz[node] for node in weights]),
                           forces, axis=axis, reaction_tol=2e-5)
    displacement = mean_tip(weights, tip_u, axis, area)
    require(0 < displacement <= 0.02 * geometry["dimensions_mm"][0], "CalculiX displacement outside model domain")
    return {"artifact": artifact(path), "mesh_artifact": artifact(mesh_path), "nodal_output": artifact(dat),
            "solver_log": artifact(log), "mesh": quality, "node_count": len(xyz),
            "boundary_map": {"support": clamp, "load": tip}, "mean_tip_displacement_mm": displacement,
            "equilibrium": balances}
