import cadquery as cq

thickness = 2.0
outside_length = 100.0
outside_width = 80.0
outside_height = 10.0
inside_radius = 2.0
outside_radius = inside_radius + thickness
corner_setback = 0.5

web_length = outside_length - 2.0 * outside_radius
web_width = outside_width - 2.0 * outside_radius
bottom_z = -outside_height / 2.0
interior_z = bottom_z + thickness
bend_center_z = interior_z + inside_radius
tip_z = bottom_z + outside_height

def formed_edge(tangent_offset, transverse_web_size, angle):
    span = transverse_web_size - 2.0 * corner_setback
    plane = cq.Plane(
        origin=(tangent_offset, span / 2.0, bend_center_z),
        xDir=(1, 0, 0),
        normal=(0, -1, 0),
    )
    diagonal = 2.0 ** -0.5
    tip = tip_z - bend_center_z
    edge = (
        cq.Workplane(plane)
        .moveTo(0, -outside_radius)
        .threePointArc(
            (outside_radius * diagonal, -outside_radius * diagonal),
            (outside_radius, 0),
        )
        .lineTo(outside_radius, tip)
        .lineTo(inside_radius, tip)
        .lineTo(inside_radius, 0)
        .threePointArc(
            (inside_radius * diagonal, -inside_radius * diagonal),
            (0, -inside_radius),
        )
        .close()
        .extrude(span)
    )
    return edge.rotate((0, 0, 0), (0, 0, 1), angle)

result = (
    cq.Workplane("XY", origin=(0, 0, bottom_z))
    .rect(web_length, web_width)
    .extrude(thickness)
)

for tangent_offset, transverse_web_size, angle in (
    (web_length / 2.0, web_width, 0),
    (web_width / 2.0, web_length, 90),
    (web_length / 2.0, web_width, 180),
    (web_width / 2.0, web_length, 270),
):
    result = result.union(formed_edge(tangent_offset, transverse_web_size, angle))

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
