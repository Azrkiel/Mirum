import cadquery as cq
from math import radians, tan
from cad_utils import make_planform_wires
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.TopTools import TopTools_ListOfShape

naca_code = "2412"
semispan = 300.0
root_chord = 200.0
tip_chord = 100.0
sweep_le_deg = 25.0
dihedral_deg = 4.0
rib_thickness = 1.5
spar_thickness = 3.0

sweep_slope = tan(radians(sweep_le_deg))
chord_slope = (tip_chord - root_chord) / semispan
blank_semispan = semispan + 5.0
blank_height = 2.0 * root_chord


def serial_boolean(operation, base, *tools):
    arguments = TopTools_ListOfShape()
    arguments.Append(base.wrapped)
    tool_shapes = TopTools_ListOfShape()
    for tool in tools:
        tool_shapes.Append(tool.wrapped)

    builder = operation()
    builder.SetRunParallel(False)
    builder.SetArguments(arguments)
    builder.SetTools(tool_shapes)
    builder.Build()
    if not builder.IsDone():
        raise RuntimeError(f"{operation.__name__} failed")

    shape = builder.Shape()
    if shape.IsNull():
        raise RuntimeError(f"{operation.__name__} returned a null shape")

    result_shape = cq.Shape.cast(shape)
    if not result_shape.Solids():
        raise RuntimeError(f"{operation.__name__} returned no solid")
    return result_shape


root_wire, right_tip_wire = make_planform_wires(
    naca_code=naca_code,
    root_chord=root_chord,
    tip_chord=tip_chord,
    span=semispan,
    sweep_le_deg=sweep_le_deg,
    dihedral_deg=dihedral_deg,
    twist_tip_deg=0.0,
)
left_tip_wire = right_tip_wire.mirror("XZ")

oml_solid = cq.Solid.makeLoft(
    [right_tip_wire, root_wire, left_tip_wire],
    ruled=True,
)


def make_spar_blank(chord_fraction):
    root_x = chord_fraction * root_chord
    slope = sweep_slope + chord_fraction * chord_slope

    straight_half = (
        cq.Workplane("YZ")
        .center(blank_semispan / 2.0, 0.0)
        .rect(blank_semispan, blank_height)
        .extrude(spar_thickness, combine=False, clean=False)
        .translate((root_x - spar_thickness / 2.0, 0.0, 0.0))
        .val()
    )
    shear = cq.Matrix([
        [1.0, slope, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
    ])
    right_half = straight_half.transformGeometry(shear)
    left_half = right_half.mirror("XZ")

    web_blank = serial_boolean(BRepAlgoAPI_Fuse, right_half, left_half)
    solids = web_blank.Solids()
    if len(solids) != 1:
        raise RuntimeError("The spar blank did not join at the centerline")
    return solids[0]


spar_specs = (("front_spar", 0.25), ("rear_spar", 0.70))
spar_blanks = {
    name: make_spar_blank(fraction) for name, fraction in spar_specs
}
spars = {}
for name, blank in spar_blanks.items():
    trimmed_web = serial_boolean(BRepAlgoAPI_Common, blank, oml_solid)
    solids = trimmed_web.Solids()
    if len(solids) != 1:
        raise RuntimeError(f"{name} is not one continuous solid")
    spars[name] = solids[0]

rib_specs = (
    ("rib_left_297", -297.0),
    ("rib_left_150", -150.0),
    ("rib_center", 0.0),
    ("rib_right_150", 150.0),
    ("rib_right_297", 297.0),
)
ribs = {}
for name, y in rib_specs:
    chord = root_chord + chord_slope * abs(y)
    chord_mid_x = sweep_slope * abs(y) + chord / 2.0
    rib_blank = (
        cq.Workplane("XZ")
        .center(chord_mid_x, 0.0)
        .rect(1.5 * root_chord, blank_height)
        .extrude(rib_thickness, combine=False, clean=False)
        .translate((0.0, y + rib_thickness / 2.0, 0.0))
        .val()
    )
    rib = serial_boolean(BRepAlgoAPI_Common, rib_blank, oml_solid)
    ribs[name] = serial_boolean(BRepAlgoAPI_Cut, rib, *spar_blanks.values())

assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin")
for name, rib in ribs.items():
    assembly.add(rib, name=name)
for name, spar in spars.items():
    assembly.add(spar, name=name)

result = assembly

print(
    "wing_skin is the solid outer mold line, not an outward-offset 0.8 mm shell. "
    "Hide wing_skin to inspect the slotted ribs and continuous spars."
)

assembly.save("output.step")
assembly.save("output.glb")