import cadquery as cq
from cad_utils import make_naca_wire_xz

chord = 200.0
span = 500.0
rib_thickness = 1.5
spar_thickness = 1.5
spar_x = 0.25 * chord

print(
    "The wing_skin is a solid outer-mold-line master, not an open-ended "
    "1.5 mm shell. Hide wing_skin to inspect the ribs and spar."
)

root_wire = make_naca_wire_xz("0015", chord_length=chord)
tip_wire = make_naca_wire_xz("0015", chord_length=chord, y=span)
oml_solid = cq.Workplane("XZ").newObject(
    [cq.Solid.makeLoft([tip_wire, root_wire])]
)

spar_blank = (
    cq.Workplane("YZ")
    .center(span / 2.0, 0.0)
    .rect(span * 1.1, chord * 0.5)
    .extrude(spar_thickness)
    .translate((spar_x - spar_thickness / 2.0, 0.0, 0.0))
)
spar = spar_blank.intersect(oml_solid)

assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin")
assembly.constrain("wing_skin", "Fixed")

for index in (1, 2):
    rib_y = index * span / 3.0
    rib_blank = (
        cq.Workplane("XZ")
        .center(chord / 2.0, 0.0)
        .rect(chord * 1.2, chord)
        .extrude(rib_thickness)
        .translate((0.0, rib_y + rib_thickness / 2.0, 0.0))
    )
    rib = rib_blank.intersect(oml_solid).cut(spar_blank)
    rib_name = f"rib_{index}"
    assembly.add(rib, name=rib_name)
    assembly.constrain(rib_name, "Fixed")

assembly.add(spar, name="forward_spar")
assembly.constrain("forward_spar", "Fixed")

result = assembly
assembly.save("output.glb")
assembly.save("output.step")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
