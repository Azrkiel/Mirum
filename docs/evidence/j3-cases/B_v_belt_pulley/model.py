import cadquery as cq
from math import radians, tan

outer_radius = 60.0 / 2.0
bore_radius = 20.0 / 2.0
width = 15.0
groove_depth = 4.0
groove_angle = 40.0

root_radius = outer_radius - groove_depth
flank_slope = tan(radians(groove_angle / 2.0))
cutter_radius = outer_radius + 1.0
cutter_half_width = (cutter_radius - root_radius) * flank_slope

blank = (
    cq.Workplane("XY", origin=(0.0, 0.0, -width / 2.0))
    .circle(outer_radius)
    .circle(bore_radius)
    .extrude(width)
)

groove_cutter = (
    cq.Workplane("XZ")
    .moveTo(root_radius, 0.0)
    .lineTo(cutter_radius, -cutter_half_width)
    .lineTo(cutter_radius, cutter_half_width)
    .close()
    .revolve(360.0, (0.0, 0.0), (0.0, 1.0))
)

result = blank.cut(groove_cutter)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
