import cadquery as cq

base_z = 0.0
middle_section_height_mm = 30.0
overall_height_mm = 80.0

result = (
    cq.Workplane("XY", origin=(0.0, 0.0, base_z))
    .circle(40.0 / 2.0)
    .workplane(offset=middle_section_height_mm, centerOption="ProjectedOrigin")
    .circle(50.0 / 2.0)
    .workplane(
        offset=overall_height_mm - middle_section_height_mm,
        centerOption="ProjectedOrigin",
    )
    .circle(22.0 / 2.0)
    .loft(ruled=False)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
