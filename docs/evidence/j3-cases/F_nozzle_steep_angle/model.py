import cadquery as cq
from cad_utils import make_nozzle_profile, make_combustion_chamber, make_nacelle_cowl

chamber_length_mm = 60.0
nozzle = make_nozzle_profile(
    chamber_radius=50.0,
    throat_radius=25.0,
    exit_radius=75.0,
    chamber_length=chamber_length_mm,
    conv_half_angle_deg=30.0,
    div_half_angle_deg=15.0,
    wall_thickness=5.0,
)

bounds = nozzle.val().BoundingBox()
axial_midpoint = (bounds.xmin + bounds.xmax) / 2.0
nozzle = nozzle.translate((-axial_midpoint, 0.0, 0.0))

result = cq.Assembly()
result.add(nozzle, name="nozzle_body")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
