import cadquery as cq

shaft_radius = 10.0
shaft_length = 100.0
shaft = cq.Workplane("XY").cylinder(
    shaft_length, shaft_radius, centered=(True, True, True)
)

keyway_width = 5.0
keyway_depth = 3.0
keyway_length = 30.0
keyway_start_z = -shaft_length / 2.0 + 10.0
keyway_floor_x = shaft_radius - keyway_depth
cutter_outer_x = shaft_radius + 1.0

keyway_cutter = (
    cq.Workplane("XY")
    .box(
        cutter_outer_x - keyway_floor_x,
        keyway_width,
        keyway_length,
        centered=(False, True, False),
    )
    .translate((keyway_floor_x, 0.0, keyway_start_z))
)

result = shaft.cut(keyway_cutter)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
