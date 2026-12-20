import cadquery as cq
from cad_utils import make_involute_spur_gear

result = make_involute_spur_gear(
    num_teeth=20,
    module=2.0,
    pressure_angle_deg=20.0,
    thickness=10.0,
    bore_diameter=8.0,
    pitch_diameter=None,
)

bounds = result.val().BoundingBox()
result = result.translate((0.0, 0.0, -(bounds.zmin + bounds.zmax) / 2.0))

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
