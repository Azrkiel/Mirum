import cadquery as cq

half_length = 45.0
section_count = 13
section_step = 2.0 * half_length / (section_count - 1)

sections = cq.Workplane("YZ", origin=(-half_length, 0, 0))
for i in range(section_count):
    x = -half_length + i * section_step
    growth = 6.0 * (1.0 - (x / half_length) ** 2)
    if i:
        sections = sections.workplane(offset=section_step)
    sections = sections.ellipse((12.0 + growth) / 2.0, (30.0 + growth) / 2.0)

grip = sections.loft(ruled=False)
mounting_y = -9.0 - 20.0

bosses = (
    cq.Workplane("XZ")
    .pushPoints([(-30.0, 0.0), (30.0, 0.0)])
    .circle(2.0)
    .extrude(-mounting_y)
)

result = grip.union(bosses)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
