import cadquery as cq
from cad_utils import make_nose_cone, make_fuselage_loft
from math import sqrt

base_diameter = 80.0
length = 200.0
arc_radius = 520.0
wall = 2.0
shoulder_length = 20.0
shoulder_radius = 76.0 / 2.0
bore_radius = 72.0 / 2.0
web_front_z = 2.0

nose = make_nose_cone(
    base_diameter=base_diameter,
    length=length,
    profile="ogive",
    wall_thickness=wall,
    shoulder_length=shoulder_length,
)

base_radius = base_diameter / 2.0
center_offset = arc_radius - base_radius
inner_arc_radius = arc_radius - wall
inner_tip_z = sqrt(inner_arc_radius**2 - center_offset**2)

def meridian_radius(z, radius):
    return sqrt(radius**2 - z**2) - center_offset

rear_z = -shoulder_length
outer_mid_z = length / 2.0
inner_mid_z = (inner_tip_z + web_front_z) / 2.0

meridian = (
    cq.Workplane("XZ")
    .moveTo(bore_radius, rear_z)
    .lineTo(shoulder_radius, rear_z)
    .lineTo(shoulder_radius, 0.0)
    .lineTo(base_radius, 0.0)
    .threePointArc(
        (meridian_radius(outer_mid_z, arc_radius), outer_mid_z),
        (0.0, length),
    )
    .lineTo(0.0, inner_tip_z)
    .threePointArc(
        (meridian_radius(inner_mid_z, inner_arc_radius), inner_mid_z),
        (meridian_radius(web_front_z, inner_arc_radius), web_front_z),
    )
    .lineTo(bore_radius, web_front_z)
    .close()
    .val()
)

solid = cq.Solid.revolve(
    meridian,
    [],
    360.0,
    cq.Vector(0.0, 0.0, 0.0),
    cq.Vector(0.0, 0.0, 1.0),
)

result = cq.Workplane("XY").newObject([solid])

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
