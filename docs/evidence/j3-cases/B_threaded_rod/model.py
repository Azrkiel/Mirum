import cadquery as cq
from cad_utils import make_metric_thread

nominal_major_diameter = 8.0
pitch = 1.25
length = 60.0
chamfer = 1.0
major_diameter_deviation_6g = -0.028

thread_preview = make_metric_thread(
    diameter=nominal_major_diameter + major_diameter_deviation_6g,
    pitch=pitch,
    length=length,
)

radius = nominal_major_diameter / 2.0
half_length = length / 2.0
end_radius = radius - chamfer

chamfer_envelope = (
    cq.Workplane("XZ")
    .polyline([
        (0.0, -half_length),
        (end_radius, -half_length),
        (radius, -half_length + chamfer),
        (radius, half_length - chamfer),
        (end_radius, half_length),
        (0.0, half_length),
    ])
    .close()
    .revolve(360.0, (0.0, 0.0), (0.0, 1.0))
)

result = thread_preview.intersect(chamfer_envelope)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
