import cadquery as cq
from cad_utils import make_naca_wire_xz

naca_code = "2412"
chord = 150.0
span = 300.0
rib_stations = (75.0, 150.0, 225.0)
rib_thickness = 1.5
spar_thickness = 2.0
spar_x = 0.25 * chord

root_wire = make_naca_wire_xz(naca_code, chord_length=chord)
tip_wire = make_naca_wire_xz(naca_code, chord_length=chord, y=span)
oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft([tip_wire, root_wire])
])

spar_blank = (
    cq.Workplane("YZ")
    .workplane(offset=spar_x - spar_thickness / 2.0)
    .center(span / 2.0, 0.0)
    .rect(span * 1.1, chord * 0.5)
    .extrude(spar_thickness)
)
spar = spar_blank.intersect(oml_solid)

assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin")

for index, station in enumerate(rib_stations, start=1):
    rib_blank = (
        cq.Workplane("XZ", origin=(chord / 2.0, station, 0.0))
        .rect(chord * 1.2, chord)
        .extrude(rib_thickness / 2.0, both=True)
    )
    slotted_rib = rib_blank.intersect(oml_solid).cut(spar_blank)
    assembly.add(slotted_rib, name=f"rib_{index}")

assembly.add(spar, name="spar_forward")
result = assembly

result.save("output.step")
result.save("output.glb")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
