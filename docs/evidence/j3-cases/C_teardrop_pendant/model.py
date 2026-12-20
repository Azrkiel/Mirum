import cadquery as cq

radius = 15.0
height = 50.0
thickness = 10.0

bottom_y = -height / 2.0
diameter_y = bottom_y + radius
tip_y = bottom_y + height
control_1_y = bottom_y + 25.0
control_2_y = bottom_y + 41.0

result = (
    cq.Workplane("XY")
    .moveTo(-radius, diameter_y)
    .threePointArc((0.0, bottom_y), (radius, diameter_y))
    .bezier(
        [(radius, control_1_y), (5.0, control_2_y), (0.0, tip_y)],
        includeCurrent=True,
    )
    .bezier(
        [(-5.0, control_2_y), (-radius, control_1_y), (-radius, diameter_y)],
        includeCurrent=True,
    )
    .close()
    .extrude(thickness / 2.0, both=True)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
