import cadquery as cq
from math import acos, cos, pi, sin, sqrt
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.OSD import OSD_ThreadPool
from OCP.TopTools import TopTools_ListOfShape

try:
    OSD_ThreadPool.DefaultPool_s(1).Init(1)
except (AttributeError, TypeError, RuntimeError):
    pass

material = "316L stainless steel, food-contact grade"
butt_x = -152.5
bowl_x = 142.5
bowl_radius = 10.0
neck_x = bowl_x - bowl_radius
taper_x = neck_x - 30.0
wall = 1.5
rim_radius = 0.5

sphere_z = 11.5
outer_sphere_radius = 17.0
shoulder_radius = 2.5
shoulder_r = bowl_radius - shoulder_radius
shoulder_z = sphere_z - sqrt(
    (outer_sphere_radius - shoulder_radius) ** 2 - shoulder_r ** 2
)
shoulder_angle = -acos(shoulder_r / (outer_sphere_radius - shoulder_radius))


def arc_point(r, z, radius, angle):
    return r + radius * cos(angle), z + radius * sin(angle)


def bowl_profile():
    return cq.Workplane("XZ", origin=(bowl_x, 0.0, 0.0))


def outer_profile():
    return (
        bowl_profile()
        .moveTo(0.0, sphere_z - outer_sphere_radius)
        .threePointArc(
            arc_point(
                0.0,
                sphere_z,
                outer_sphere_radius,
                (-pi / 2.0 + shoulder_angle) / 2.0,
            ),
            arc_point(0.0, sphere_z, outer_sphere_radius, shoulder_angle),
        )
        .threePointArc(
            arc_point(shoulder_r, shoulder_z, shoulder_radius, shoulder_angle / 2.0),
            (bowl_radius, shoulder_z),
        )
    )


def revolve_bowl(profile):
    return profile.close().revolve(
        360.0, (0.0, 0.0), (0.0, 1.0), combine=False, clean=False
    )


def analytic_bowl():
    inner_r = bowl_radius - wall
    inner_shoulder_radius = shoulder_radius - wall
    inner_sphere_radius = outer_sphere_radius - wall
    outer_rim_center = bowl_radius - rim_radius
    inner_rim_center = inner_r + rim_radius
    return revolve_bowl(
        outer_profile()
        .lineTo(bowl_radius, -rim_radius)
        .threePointArc(
            arc_point(outer_rim_center, -rim_radius, rim_radius, pi / 4.0),
            (outer_rim_center, 0.0),
        )
        .lineTo(inner_rim_center, 0.0)
        .threePointArc(
            arc_point(inner_rim_center, -rim_radius, rim_radius, 3.0 * pi / 4.0),
            (inner_r, -rim_radius),
        )
        .lineTo(inner_r, shoulder_z)
        .threePointArc(
            arc_point(
                shoulder_r, shoulder_z, inner_shoulder_radius, shoulder_angle / 2.0
            ),
            arc_point(
                shoulder_r, shoulder_z, inner_shoulder_radius, shoulder_angle
            ),
        )
        .threePointArc(
            arc_point(
                0.0,
                sphere_z,
                inner_sphere_radius,
                (shoulder_angle - pi / 2.0) / 2.0,
            ),
            (0.0, -4.0),
        )
    )


def one_solid(shape):
    solids = shape.Solids()
    if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0.0:
        raise ValueError("Expected one valid watertight solid")
    return solids[0]


def fuse_serial(left, right):
    args = TopTools_ListOfShape()
    tools = TopTools_ListOfShape()
    args.Append(left.wrapped)
    tools.Append(right.wrapped)
    operation = BRepAlgoAPI_Fuse()
    operation.SetArguments(args)
    operation.SetTools(tools)
    operation.SetRunParallel(False)
    operation.Build()
    if not operation.IsDone():
        raise ValueError("Solid fusion failed")
    return one_solid(cq.Shape.cast(operation.Shape()).clean())


try:
    blank = revolve_bowl(outer_profile().lineTo(bowl_radius, 0.0).lineTo(0.0, 0.0))
    shelled = blank.faces(">Z").shell(-wall)
    rim_edges = [
        edge
        for edge in shelled.val().Edges()
        if edge.geomType() == "CIRCLE"
        and abs(edge.BoundingBox().zmin) < 1.0e-6
        and abs(edge.BoundingBox().zmax) < 1.0e-6
    ]
    if len(rim_edges) != 2:
        raise ValueError("Unexpected rim topology")
    bowl = one_solid(shelled.newObject(rim_edges).fillet(rim_radius).val())
except Exception:
    bowl = one_solid(analytic_bowl().val())

grip_z = -3.25
butt_center_x = butt_x + 6.0
grip_end_x = taper_x
grip_blank = (
    cq.Workplane("XY", origin=(0.0, 0.0, grip_z - 2.0))
    .moveTo(grip_end_x, 6.0)
    .lineTo(butt_center_x, 6.0)
    .threePointArc((butt_x, 0.0), (butt_center_x, -6.0))
    .lineTo(grip_end_x, -6.0)
    .close()
    .extrude(4.0, combine=False, clean=False)
)

grip_edges = []
for edge in grip_blank.val().Edges():
    box = edge.BoundingBox()
    if (
        box.zlen < 1.0e-6
        and abs(abs(box.zmin - grip_z) - 2.0) < 1.0e-6
        and box.xmin < grip_end_x - 1.0e-6
    ):
        grip_edges.append(edge)

grip = one_solid(grip_blank.newObject(grip_edges).fillet(1.5).val())

stations = [
    (taper_x - 0.8, 12.000, 4.000, grip_z, 1.500),
    (taper_x, 12.000, 4.000, grip_z, 1.500),
    (104.0, 11.988, 3.996, grip_z, 1.499),
    (108.5, 11.710, 3.913, grip_z, 1.462),
    (114.5, 10.413, 3.524, grip_z, 1.294),
    (120.5, 8.587, 2.976, grip_z, 1.056),
    (126.5, 7.290, 2.587, grip_z, 0.888),
    (neck_x, 7.000, 2.500, grip_z, 0.850),
    (133.7, 6.980, 2.470, -3.270, 0.840),
    (134.8, 6.700, 2.260, -3.330, 0.780),
    (135.6, 5.700, 1.580, -3.360, 0.580),
    (136.1, 4.400, 0.940, -3.350, 0.400),
]


def rounded_section(profile, width, thickness, radius):
    a = width / 2.0
    b = thickness / 2.0
    u = a - radius
    v = b - radius
    d = radius / sqrt(2.0)
    return (
        profile.moveTo(-u, b)
        .lineTo(u, b)
        .threePointArc((u + d, v + d), (a, v))
        .lineTo(a, -v)
        .threePointArc((u + d, -v - d), (u, -b))
        .lineTo(-u, -b)
        .threePointArc((-u - d, -v - d), (-a, -v))
        .lineTo(-a, v)
        .threePointArc((-u - d, v + d), (-u, b))
        .close()
    )


def add_section(profile, dx, dz, width, thickness, radius):
    return rounded_section(
        profile.transformed(offset=(0.0, dz, dx)), width, thickness, radius
    )


def make_neck(sections):
    x0, width, thickness, z0, radius = sections[0]
    chain = rounded_section(
        cq.Workplane("YZ", origin=(x0, 0.0, z0)), width, thickness, radius
    )
    for x, width, thickness, z, radius in sections[1:]:
        chain = add_section(chain, x - x0, z - z0, width, thickness, radius)
        x0, z0 = x, z
    return chain.loft(ruled=False, combine=True, clean=False)


neck = one_solid(make_neck(stations).val())
handle = fuse_serial(grip, neck)
joined = fuse_serial(bowl, handle)

bowl_boundary = cq.Compound.makeCompound(bowl.Faces())
handle_boundary = cq.Compound.makeCompound(handle.Faces())
junction = []
for edge in joined.Edges():
    box = edge.BoundingBox()
    if box.xmin < 131.5 or box.xmax > 136.3 or box.zmax > -0.7:
        continue
    vertices = [
        cq.Vertex.makeVertex(p.x, p.y, p.z)
        for p in (edge.positionAt(u) for u in (0.2, 0.5, 0.8))
    ]
    if all(
        bowl_boundary.distance(vertex) < 2.0e-5
        and handle_boundary.distance(vertex) < 2.0e-5
        for vertex in vertices
    ):
        junction.append(edge)

finished = joined
if junction:
    for radius in (0.65, 0.5, 0.35, 0.22, 0.12):
        try:
            finished = one_solid(joined.fillet(radius, junction))
            break
        except Exception:
            continue

result = cq.Workplane("XY").newObject([one_solid(finished)])