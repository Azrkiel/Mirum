import cadquery as cq
from cad_utils import make_planform_wires

span = 300.0
chord = 80.0
rib_thickness = 1.5

root_wire, tip_wire = make_planform_wires(
    naca_code="2409",
    root_chord=chord,
    tip_chord=chord,
    span=span,
    sweep_le_deg=0.0,
    dihedral_deg=0.0,
    twist_tip_deg=0.0,
)

oml_solid = cq.Workplane("XZ").newObject(
    [cq.Solid.makeLoft([tip_wire, root_wire], ruled=True)]
)
bounds = oml_solid.val().BoundingBox()
center_offset = (-bounds.center.x, -span / 2.0, -bounds.center.z)

assembly = cq.Assembly(name="canard_segment_assembly")
assembly.add(oml_solid.translate(center_offset), name="wing_skin")

for i in (1, 2):
    y_station = i * span / 3.0
    rib_blank = (
        cq.Workplane("XZ", origin=(chord / 2.0, y_station, 0.0))
        .rect(1.2 * chord, chord)
        .extrude(rib_thickness / 2.0, both=True)
    )
    rib = rib_blank.intersect(oml_solid)
    assembly.add(rib.translate(center_offset), name=f"rib_{i}")

result = assembly
result.save("output.glb")
result.save("output.step")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
