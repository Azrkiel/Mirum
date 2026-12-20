import cadquery as cq
from math import isclose
from cad_utils import make_naca_wire_xz

naca_code = "0006"
root_chord = 80.0
tip_chord = 40.0
span = 100.0

root_wire = make_naca_wire_xz(naca_code, chord_length=root_chord, y=0.0)
tip_wire = make_naca_wire_xz(naca_code, chord_length=tip_chord, y=span)

oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft([tip_wire, root_wire], ruled=True)
])

fin_placement = cq.Location(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 90.0)
result = cq.Workplane("XY").newObject([oml_solid.val().moved(fin_placement)])

for selector, expected_chord in (("<Z", root_chord), (">Z", tip_chord)):
    cap = result.faces(selector).val()
    measured_chord = cap.BoundingBox().xlen
    if not isclose(measured_chord, expected_chord, rel_tol=0.0, abs_tol=0.05):
        raise ValueError(
            f"{selector} cap chord is {measured_chord:.4f} mm; "
            f"expected {expected_chord:.1f} mm"
        )

assembly = cq.Assembly(name="vertical_fin")
assembly.add(result, name="wing_skin")
assembly.save("output.glb")
assembly.save("output.step")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
