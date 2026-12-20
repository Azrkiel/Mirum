import cadquery as cq
from math import cos, sin, pi

length = 120.0
width = 80.0
thickness = 1.2
overall_height = 12.0
inside_radius = 2.0 * thickness
outside_radius = inside_radius + thickness
base_top = thickness / 2.0
base_bottom = -thickness / 2.0
bend_center_z = base_top + inside_radius
flange_top = base_bottom + overall_height
bend_tangent_y = width / 2.0 - outside_radius

def bend_point(side, radius, angle):
    return (
        side * (bend_tangent_y + radius * sin(angle)),
        bend_center_z - radius * cos(angle),
    )

result = cq.Workplane("XY").box(length, 2.0 * bend_tangent_y, thickness)

for side in (-1, 1):
    bend = (
        cq.Workplane("YZ", origin=(-length / 2.0, 0, 0))
        .moveTo(*bend_point(side, inside_radius, 0))
        .threePointArc(
            bend_point(side, inside_radius, pi / 4.0),
            bend_point(side, inside_radius, pi / 2.0),
        )
        .lineTo(*bend_point(side, outside_radius, pi / 2.0))
        .threePointArc(
            bend_point(side, outside_radius, pi / 4.0),
            bend_point(side, outside_radius, 0),
        )
        .close()
        .extrude(length)
    )
    flange = (
        cq.Workplane("XY")
        .box(length, thickness, flange_top - bend_center_z)
        .translate((
            0,
            side * (width / 2.0 - thickness / 2.0),
            (bend_center_z + flange_top) / 2.0,
        ))
    )
    result = result.union(bend).union(flange)

relief_depth = 0.5
mid_radius = (inside_radius + outside_radius) / 2.0
half_angle = thickness / (2.0 * mid_radius)
angle_a = pi / 4.0 - half_angle
angle_b = pi / 4.0 + half_angle
clearance = 0.1

for side in (-1, 1):
    for x_start, x_stop in (
        (-length / 2.0 - clearance, -length / 2.0 + relief_depth),
        (length / 2.0 - relief_depth, length / 2.0 + clearance),
    ):
        relief = (
            cq.Workplane("YZ", origin=(x_start, 0, 0))
            .polyline([
                bend_point(side, inside_radius - clearance, angle_a),
                bend_point(side, outside_radius + clearance, angle_a),
                bend_point(side, outside_radius + clearance, angle_b),
                bend_point(side, inside_radius - clearance, angle_b),
            ])
            .close()
            .extrude(x_stop - x_start)
        )
        result = result.cut(relief)

hole_centers = [
    (sx * (length / 2.0 - 8.0), sy * (width / 2.0 - 8.0))
    for sx in (-1, 1)
    for sy in (-1, 1)
]
result = (
    result.faces("<Z")
    .workplane(centerOption="CenterOfBoundBox")
    .pushPoints(hole_centers)
    .hole(3.0, depth=thickness + clearance)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
