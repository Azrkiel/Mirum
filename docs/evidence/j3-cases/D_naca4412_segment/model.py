import cadquery as cq
from cad_utils import make_naca_wire_xz

naca_code = "4412"
chord = 120.0
span = 250.0

root_wire = make_naca_wire_xz(naca_code, chord_length=chord, y=0.0)
tip_wire = make_naca_wire_xz(naca_code, chord_length=chord, y=span)

oml_solid = cq.Workplane("XZ").newObject(
    [cq.Solid.makeLoft([tip_wire, root_wire])]
)
result = oml_solid

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
