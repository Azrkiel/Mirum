import cadquery as cq
from cad_utils import make_naca_wire_xz

chord_mm = 1000.0
span_mm = 6000.0

profile_wire = make_naca_wire_xz("2412", chord_length=chord_mm)
profile_face = cq.Face.makeFromWires(profile_wire)

oml_solid = cq.Workplane("XZ").add(profile_face).extrude(span_mm)
result = oml_solid.translate((-chord_mm / 2.0, span_mm / 2.0, 0.0))

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
