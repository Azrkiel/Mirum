import cadquery as cq
from cad_utils import make_naca_wire_xz

chord = 200.0
span = 500.0

root_wire = make_naca_wire_xz(naca_code="0012", chord_length=chord)
tip_wire = make_naca_wire_xz(naca_code="0012", chord_length=chord, y=span)

solid = cq.Solid.makeLoft([tip_wire, root_wire], ruled=True)
solid = solid.translate(cq.Vector(-chord / 2.0, -span / 2.0, 0.0))
oml_solid = cq.Workplane("XZ").newObject([solid])
result = oml_solid

assembly = cq.Assembly(name="naca_0012_wing")
assembly.add(oml_solid, name="wing_skin")
assembly.save("output.glb")
assembly.save("output.step")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
