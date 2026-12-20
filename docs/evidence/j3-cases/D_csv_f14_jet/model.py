import cadquery as cq
from math import isclose
from cad_utils import make_planform_wires
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.TopTools import TopTools_ListOfShape

def bounds(shape):
    bb = shape.BoundingBox()
    return bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax

def boolean(operation, base, tool):
    arguments = TopTools_ListOfShape()
    arguments.Append(base.wrapped)
    tools = TopTools_ListOfShape()
    tools.Append(tool.wrapped)
    builder = operation()
    builder.SetRunParallel(False)
    builder.SetNonDestructive(True)
    builder.SetArguments(arguments)
    builder.SetTools(tools)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        raise RuntimeError(f"{operation.__name__} did not produce a shape")
    return cq.Shape.cast(builder.Shape())

def fuse(base, tool):
    return boolean(BRepAlgoAPI_Fuse, base, tool)

def cut(base, tool):
    return boolean(BRepAlgoAPI_Cut, base, tool)

def mirror(shape):
    return shape.mirror("YZ")

def polygon_wire(points):
    return cq.Wire.makePolygon(
        [cq.Vector(*point) for point in points], close=True
    )

def slab(outline, z0, z1):
    wire = polygon_wire([(x, y, z0) for x, y in outline])
    return cq.Solid.extrudeLinear(wire, [], cq.Vector(0, 0, z1 - z0))

def box_at(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(
        x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0)
    )

def ellipse_section(y, rx, rz, x, z):
    plane = cq.Plane(origin=(x, y, z), xDir=(1, 0, 0), normal=(0, -1, 0))
    return cq.Workplane(plane).ellipse(rx, rz).val()

def elliptical_loft(stations, x_scale, z_scale, x=0.0, z=0.0, ruled=False):
    wires = [
        ellipse_section(y, radius * x_scale, radius * z_scale, x, z)
        for y, radius in stations
    ]
    return cq.Solid.makeLoft(wires, ruled)

nose_y = 66.5
fuselage_sections = [
    (-62.0, 8.4, 3.1, -1.6),
    (-50.0, 10.7, 4.4, -1.1),
    (-32.0, 11.5, 5.5, -0.8),
    (-13.0, 11.4, 5.9, -0.6),
    (6.0, 10.3, 6.1, -0.2),
    (22.0, 8.8, 6.2, 0.1),
    (35.0, 7.5, 5.7, 0.4),
    (44.0, 6.0, 4.8, 0.5),
    (51.0, 4.6, 3.6, 0.5),
    (57.0, 3.2, 2.5, 0.4),
    (62.0, 1.7, 1.35, 0.3),
    (65.0, 0.55, 0.46, 0.24),
]
fuselage_builder = BRepOffsetAPI_ThruSections(True, True, 1e-7)
for y, rx, rz, z in fuselage_sections:
    fuselage_builder.AddWire(ellipse_section(y, rx, rz, 0.0, z).wrapped)
fuselage_builder.AddVertex(cq.Vertex.makeVertex(0.0, nose_y, 0.22).wrapped)
fuselage_builder.Build()
if not fuselage_builder.IsDone():
    raise RuntimeError("Fuselage loft failed")
fuselage = cq.Shape.cast(fuselage_builder.Shape())

canopy = elliptical_loft([
    (12.0, 0.55), (18.0, 3.5), (24.0, 5.3), (29.5, 5.95),
    (32.5, 5.82), (35.5, 6.15), (40.5, 4.8), (44.5, 2.55),
    (48.0, 0.3),
], 0.88, 1.17, z=4.0, ruled=True)

engine_x = 10.1
engine_z = -3.0
nacelle = elliptical_loft([
    (-66.5, 6.15), (-63.0, 6.35), (-59.0, 7.2), (-54.0, 7.6),
    (-41.0, 7.6), (-26.0, 7.6), (-12.0, 7.25), (0.0, 6.0),
    (10.0, 4.85), (18.0, 4.1),
], 1.06, 1.0, x=engine_x, z=engine_z, ruled=True)

intake_fairing = slab([
    (7.2, 24.0), (17.1, 24.0), (17.5, 19.0),
    (16.1, -2.0), (13.0, -13.0), (7.2, -10.0),
], -6.2, 2.1)

glove = slab([
    (3.0, 48.0), (9.5, 44.5), (13.3, 35.5), (15.6, 29.0),
    (17.0, 25.4), (17.0, -22.1), (13.5, -29.0),
    (6.0, -25.0), (3.0, -12.0),
], 0.6, 4.15)

exposed_root_x = 17.0
exposed_root_aft = 42.0
exposed_root_chord = 46.0
exposed_root_thickness = 2.8
tip_x = 40.5
tip_aft = 100.17
tip_chord = 8.0
tip_thickness = 0.9
inboard_x = 9.5
extension = (exposed_root_x - inboard_x) / (tip_x - exposed_root_x)
inboard_aft = exposed_root_aft - extension * (tip_aft - exposed_root_aft)
inboard_chord = exposed_root_chord + extension * (exposed_root_chord - tip_chord)
inboard_thickness = exposed_root_thickness + extension * (
    exposed_root_thickness - tip_thickness
)
wing_span = tip_x - inboard_x

raw_root, raw_tip = make_planform_wires(
    naca_code="0012",
    root_chord=inboard_chord,
    tip_chord=tip_chord,
    span=wing_span,
    sweep_le_deg=58.0,
    dihedral_deg=0.0,
    twist_tip_deg=0.0,
)

root_le = bounds(raw_root)[0]
tip_le = bounds(raw_tip)[0]
sweep_scale = (tip_aft - inboard_aft) / (tip_le - root_le)

def calibrate_section(wire, chord, thickness, station_y):
    xmin, ymin, zmin, xmax, ymax, zmax = bounds(wire)
    local = wire.translate((-xmin, -(ymin + ymax) / 2, -(zmin + zmax) / 2))
    matrix = cq.Matrix([
        [chord / (xmax - xmin), 0, 0, 0],
        [0, 1, 0, 0],
        [0, 0, thickness / (zmax - zmin), 0],
    ])
    return local.transformGeometry(matrix).translate(
        ((xmin - root_le) * sweep_scale, station_y, 0)
    )

root_wire = calibrate_section(raw_root, inboard_chord, inboard_thickness, 0.0)
tip_wire = calibrate_section(raw_tip, tip_chord, tip_thickness, wing_span)
oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft([tip_wire, root_wire], True)
])
wing = oml_solid.val().rotate((0, 0, 0), (0, 0, 1), -90.0)
wing = wing.translate((inboard_x, nose_y - inboard_aft, 2.35))

tailplane = slab([
    (10.8, -39.6), (33.0, -54.6), (33.0, -62.0),
    (10.8, -64.6),
], 0.45, 1.8)

body = fuse(fuselage, canopy)
for form in (nacelle, intake_fairing, glove, tailplane):
    body = fuse(body, form)
    body = fuse(body, mirror(form))

fin_base_z = 0.8
fin_tip_z = bounds(body)[2] + 34.0
fin_outline = [
    (-40.1, fin_base_z),
    (-51.9, fin_tip_z - 0.8),
    (-53.3, fin_tip_z),
    (-60.6, fin_tip_z),
    (-62.0, fin_tip_z - 0.7),
    (-65.0, fin_base_z),
]
fin_wire = polygon_wire([
    (9.5 + 0.24 * (z - fin_base_z), y, z) for y, z in fin_outline
])
fin = cq.Solid.extrudeLinear(fin_wire, [], cq.Vector(2.1, 0, 0))
body = fuse(body, fin)
body = fuse(body, mirror(fin))

intake_recess = box_at(11.3, 16.1, 21.5, 28.0, -5.25, -0.95)
exhaust_recess = cq.Solid.makeCylinder(
    4.35, 3.45, cq.Vector(engine_x, -67.25, engine_z), cq.Vector(0, 1, 0)
)
for tool in (intake_recess, exhaust_recess):
    body = cut(body, tool)
    body = cut(body, mirror(tool))

body = fuse(body, wing)
body = fuse(body, mirror(wing))

solids = body.Solids()
assert len(solids) == 1, f"Expected one connected solid, found {len(solids)}"
solid = solids[0]
assert solid.isValid() and solid.Volume() > 0.0

xmin, ymin, zmin, xmax, ymax, zmax = bounds(solid)
solid = solid.translate((
    -(xmin + xmax) / 2,
    -(ymin + ymax) / 2,
    -(zmin + zmax) / 2,
))
xmin, ymin, zmin, xmax, ymax, zmax = bounds(solid)
for axis, lo, hi, target in zip(
    "XYZ", (xmin, ymin, zmin), (xmax, ymax, zmax), (81.0, 133.0, 34.0)
):
    assert isclose(hi - lo, target, rel_tol=0.0, abs_tol=5e-5), (axis, hi - lo, target)
    assert isclose((lo + hi) / 2, 0.0, rel_tol=0.0, abs_tol=5e-5), (axis, lo, hi)

result = cq.Workplane("XY").newObject([solid])