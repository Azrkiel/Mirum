import cadquery as cq
from math import atan, cos, degrees

from cad_utils import make_planform_wires

part_id = "wing_segment_assembly"
half_span = 400.0
root_chord = 200.0
tip_chord = 150.0
rib_thickness = 2.0
web_thickness = 3.0

root_wire, tip_wire = make_planform_wires(
    naca_code="4412",
    root_chord=root_chord,
    tip_chord=tip_chord,
    span=half_span,
    sweep_le_deg=0.0,
    dihedral_deg=6.0,
    twist_tip_deg=0.0,
)

right_oml = cq.Solid.makeLoft([tip_wire, root_wire], ruled=True)
left_oml = right_oml.mirror("XZ")
oml_shape = right_oml.fuse(left_oml).clean()
oml_solid = cq.Workplane("XZ").newObject(oml_shape.Solids())

root_web_x = 0.25 * root_chord
tip_web_x = 0.25 * tip_chord
web_angle = atan((root_web_x - tip_web_x) / half_span)
normal_thickness = web_thickness * cos(web_angle)
blank_y_min = -10.0
blank_y_max = half_span + 10.0

right_web_blank = (
    cq.Workplane(
        "YZ", origin=(root_web_x, (blank_y_min + blank_y_max) / 2.0, 0)
    )
    .box(blank_y_max - blank_y_min, 3.0 * root_chord, normal_thickness)
    .rotate((root_web_x, 0, 0), (root_web_x, 0, 1), degrees(web_angle))
)

right_span_clip = cq.Workplane("XY").box(
    4.0 * root_chord,
    half_span + 5.0,
    4.0 * root_chord,
    centered=(True, False, True),
)

right_web_shape = right_web_blank.intersect(right_span_clip).val()
left_web_shape = right_web_shape.mirror("XZ")
web_blank_shape = right_web_shape.fuse(left_web_shape).clean()
web_blank = cq.Workplane("YZ").newObject(web_blank_shape.Solids())
front_spar = web_blank.intersect(oml_solid)

rib_stations = (
    ("rib_left_outer", -266.667),
    ("rib_left_inner", -133.333),
    ("rib_root", 0.0),
    ("rib_right_inner", 133.333),
    ("rib_right_outer", 266.667),
)

assembly = cq.Assembly(
    name=part_id,
    metadata={
        "skin_model": "Solid outer mold line; the requested 1 mm shell is not modeled.",
        "internal_fit": "Ribs and spar are clipped to the solid outer mold line and overlap its volume. Ribs are notched at the spar.",
        "structural_validation": "Thicknesses are CAD assumptions, not validated structural sizing.",
    },
)
assembly.add(oml_solid, name="wing_skin")

for rib_name, y_station in rib_stations:
    rib_blank = cq.Workplane(
        "XZ", origin=(root_chord / 2.0, y_station, 0)
    ).box(1.5 * root_chord, 2.0 * root_chord, rib_thickness)
    rib = rib_blank.intersect(oml_solid).cut(front_spar)
    assembly.add(cq.Compound.makeCompound(rib.solids().vals()), name=rib_name)

assembly.add(front_spar, name="front_spar")
result = assembly

result.save("output.glb")
result.save("output.step")