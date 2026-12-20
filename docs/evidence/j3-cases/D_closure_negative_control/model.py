import cadquery as cq
from cad_utils import make_naca_wire_xz

span = 7000.0
chord = 1200.0
spar_thickness = 2.0
rib_thickness = 2.0
bay_length = span / 5.0
spar_x = 0.25 * chord

root_wire = make_naca_wire_xz(naca_code="2412", chord_length=chord)
tip_wire = make_naca_wire_xz(naca_code="2412", chord_length=chord, y=span)
oml_solid = cq.Workplane("XZ").newObject(
    [cq.Solid.makeLoft([tip_wire, root_wire])]
)

spar_blank = (
    cq.Workplane("YZ", origin=(spar_x - spar_thickness / 2.0, 0.0, 0.0))
    .center(span / 2.0, 0.0)
    .rect(span * 1.1, chord * 0.5)
    .extrude(spar_thickness)
)
forward_spar = spar_blank.intersect(oml_solid)

centered_location = cq.Location(cq.Vector(-chord / 2.0, -span / 2.0, 0.0))
assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin", loc=centered_location)
assembly.add(forward_spar, name="forward_spar", loc=centered_location)

for index in range(1, 5):
    rib_station = index * bay_length
    rib_blank = (
        cq.Workplane("XZ", origin=(0.0, rib_station, 0.0))
        .center(chord / 2.0, 0.0)
        .rect(chord * 1.2, chord)
        .extrude(rib_thickness / 2.0, both=True)
    )
    rib = rib_blank.intersect(oml_solid).cut(spar_blank)
    assembly.add(rib, name=f"rib_{index}", loc=centered_location)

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
