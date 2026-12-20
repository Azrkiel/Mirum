import cadquery as cq
from math import atan2, cos, isclose, pi, sin, sqrt, tan
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Torus, gp_Vec

wall_thickness = 2.0
exterior_round = 220.0
core_half_width = 900.0 - exterior_round
core_half_length = 2250.0 - exterior_round
core_half_height = 750.0 - exterior_round
x_axis = cq.Vector(1.0, 0.0, 0.0)

section_vertices = (
    (-core_half_length, -core_half_height),
    (core_half_length, -core_half_height),
    (core_half_length, -275.0),
    (1120.0, -195.0),
    (500.0, core_half_height),
    (-480.0, core_half_height),
    (-1370.0, -80.0),
    (-core_half_length, -105.0),
)
setbacks = (110.0, 120.0, 100.0, 190.0, 255.0, 235.0, 190.0, 105.0)


def rotate_section_vector(vector, angle):
    c = cos(angle)
    s = sin(angle)
    return cq.Vector(vector.x, c * vector.y - s * vector.z,
                     s * vector.y + c * vector.z)


def outward_normal(direction):
    return cq.Vector(0.0, direction.z, -direction.y)


def make_section_segments():
    points = [cq.Vector(0.0, y, z) for y, z in section_vertices]
    count = len(points)
    directions = [
        (points[(i + 1) % count] - points[i]).normalized()
        for i in range(count)
    ]
    corners = []
    for i, point in enumerate(points):
        incoming = directions[i - 1]
        outgoing = directions[i]
        turn = atan2(incoming.cross(outgoing).x, incoming.dot(outgoing))
        setback = setbacks[i]
        normal = outward_normal(incoming)
        start = point - incoming * setback
        end = point + outgoing * setback
        signed_radius = setback / tan(turn / 2.0)
        if abs(signed_radius) <= exterior_round:
            raise RuntimeError("The section radius is too small for the shoulder")
        center = start - normal * signed_radius
        corners.append((start, end, normal, center, turn))

    section_segments = []
    for i, corner in enumerate(corners):
        next_start = corners[(i + 1) % count][0]
        end = corner[1]
        direction = directions[i]
        if (next_start - end).dot(direction) <= 0.0:
            raise RuntimeError("Adjacent corner blends overlap")
        section_segments.append(corner)
        section_segments.append(
            (end, next_start, outward_normal(direction), None, 0.0)
        )
    return section_segments


segments = make_section_segments()


def contour_edge(segment, distance, x):
    start, end, normal, center, turn = segment
    shift = x_axis * x
    first = start + normal * distance
    if center is None:
        last = end + normal * distance
        return cq.Edge.makeLine(first + shift, last + shift)
    last = end + rotate_section_vector(normal, turn) * distance
    middle = center + rotate_section_vector(first - center, turn / 2.0)
    return cq.Edge.makeThreePointArc(first + shift, middle + shift, last + shift)


def contour_wire(distance, x):
    return cq.Wire.assembleEdges(
        [contour_edge(segment, distance, x) for segment in segments]
    )


def shoulder_face(segment, side, radius):
    start, end, normal, center, turn = segment
    side_x = side * core_half_width
    if center is None:
        base = start + x_axis * side_x
        axial = x_axis * side
        blend = cq.Edge.makeThreePointArc(
            base + axial * radius,
            base + (axial + normal) * (radius / sqrt(2.0)),
            base + normal * radius,
        )
        direction = end - start
        prism = BRepPrimAPI_MakePrism(
            blend.wrapped, gp_Vec(direction.x, direction.y, direction.z),
            False, True
        )
        return cq.Face(prism.Shape())

    radial = (start - center).normalized()
    frame = gp_Ax3(
        gp_Pnt(side_x, center.y, center.z),
        gp_Dir(1.0, 0.0, 0.0),
        gp_Dir(radial.x, radial.y, radial.z),
    )
    torus = gp_Torus(frame, (start - center).Length, radius)
    u_min, u_max = sorted((0.0, turn))
    if turn > 0.0:
        v_min, v_max = sorted((0.0, side * pi / 2.0))
    else:
        v_min, v_max = sorted((pi, pi - side * pi / 2.0))
    patch = BRepBuilderAPI_MakeFace(torus, u_min, u_max, v_min, v_max)
    if not patch.IsDone():
        raise RuntimeError("Could not construct the toroidal shoulder face")
    return cq.Face(patch.Face())


def closed_parallel_solid(radius):
    belt = cq.Solid.extrudeLinear(
        contour_wire(radius, -core_half_width),
        [],
        x_axis * (2.0 * core_half_width),
    )
    faces = [
        face for face in belt.Faces()
        if face.BoundingBox().xlen > core_half_width
    ]
    if len(faces) != len(segments):
        raise RuntimeError("Could not identify the exterior belt faces")

    for side in (-1.0, 1.0):
        cap_x = side * (core_half_width + radius)
        faces.append(cq.Face.makeFromWires(contour_wire(0.0, cap_x)))
        faces.extend(shoulder_face(segment, side, radius) for segment in segments)

    shell = cq.Shell.makeShell(faces)
    if shell.ShapeType() != "Shell" or not shell.Closed():
        raise RuntimeError("The parallel surface did not sew into one closed shell")

    solid = cq.Solid.makeSolid(shell)
    if not solid.isValid() or solid.Volume() <= 0.0:
        raise RuntimeError("Invalid parallel solid")
    return solid


exterior = closed_parallel_solid(exterior_round)
cavity = closed_parallel_solid(exterior_round - wall_thickness)
body = cq.Workplane("XY").newObject([exterior]).cut(cavity, clean=False)
solids = body.solids().vals()

if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0.0:
    raise RuntimeError("The body is not one valid connected solid")

shell_body = solids[0]
shells = shell_body.Shells()
if len(shells) != 2 or not all(shell.Closed() for shell in shells):
    raise RuntimeError("Expected one closed exterior and one enclosed cavity")

if not isclose(
    shell_body.Volume(), exterior.Volume() - cavity.Volume(), rel_tol=1.0e-6
):
    raise RuntimeError("The enclosed cavity volume does not match the inward offset")

bounds = Bnd_Box()
BRepBndLib.AddOptimal_s(shell_body.wrapped, bounds, False, False)
limits = bounds.Get()
targets = (-900.0, -2250.0, -750.0, 900.0, 2250.0, 750.0)
if any(abs(actual - target) > 1.0e-4 for actual, target in zip(limits, targets)):
    raise RuntimeError("The exterior bounding box is off dimension or off center")

result = cq.Workplane("XY").newObject([shell_body])