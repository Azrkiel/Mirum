import cadquery as cq
from cad_utils import make_planform_wires
from math import radians, tan

chord = 140.0
span = 320.0
dihedral_deg = 5.0
rib_thickness = 1.2

root_wire, tip_wire = make_planform_wires(
    naca_code="2412",
    root_chord=chord,
    tip_chord=chord,
    span=span,
    sweep_le_deg=0.0,
    dihedral_deg=dihedral_deg,
    twist_tip_deg=0.0,
)

oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft([tip_wire, root_wire])
])

assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin")

for index in (1, 2):
    y_station = span * index / 3.0
    z_station = y_station * tan(radians(dihedral_deg))
    rib_blank = (
        cq.Workplane("XZ")
        .center(chord / 2.0, 0.0)
        .rect(chord * 1.2, chord)
        .extrude(rib_thickness / 2.0, both=True)
        .translate((0.0, y_station, z_station))
    )
    rib = rib_blank.intersect(oml_solid)
    assembly.add(rib, name=f"rib_{index}")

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
