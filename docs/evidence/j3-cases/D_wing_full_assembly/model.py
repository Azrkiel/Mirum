import cadquery as cq
from cad_utils import make_naca_wire_xz

model_note = (
    "Preliminary CAD-fit geometry only. wing_skin is the solid outer mold line "
    "reference, not a pair of 1.5 mm skin panels. The ribs and spars intentionally "
    "overlap the reference solid; hide wing_skin to inspect them. This model is "
    "not structurally substantiated or ready for flight fabrication."
)

chord = 250.0
span = 600.0
rib_thickness = 1.5
web_thickness = 2.0
front_x = 0.25 * chord
rear_x = 0.65 * chord
rib_stations = (100.0, 200.0, 300.0, 400.0, 500.0)

root_wire = make_naca_wire_xz(naca_code="2412", chord_length=chord)
tip_wire = make_naca_wire_xz(naca_code="2412", chord_length=chord, y=span)
oml_solid = cq.Workplane("XZ").newObject(
    [cq.Solid.makeLoft([tip_wire, root_wire])]
)

spars = {}
for name, x in (("spar_front", front_x), ("spar_rear", rear_x)):
    blank = (
        cq.Workplane("YZ", origin=(x - web_thickness / 2.0, span / 2.0, 0.0))
        .rect(1.1 * span, chord)
        .extrude(web_thickness)
    )
    spars[name] = blank.intersect(oml_solid)

rib_x_min = front_x + web_thickness / 2.0
rib_x_max = rear_x - web_thickness / 2.0
rib_bay = (
    cq.Workplane("XY", origin=((rib_x_min + rib_x_max) / 2.0, span / 2.0, 0.0))
    .box(rib_x_max - rib_x_min, 1.1 * span, chord)
)

ribs = []
for y in rib_stations:
    blank = (
        cq.Workplane("XZ", origin=(chord / 2.0, y + rib_thickness / 2.0, 0.0))
        .rect(1.2 * chord, chord)
        .extrude(rib_thickness)
    )
    ribs.append(blank.intersect(oml_solid).intersect(rib_bay))

bounds = oml_solid.val().BoundingBox()
shift = (-chord / 2.0, -span / 2.0, -(bounds.zmin + bounds.zmax) / 2.0)

assembly = cq.Assembly(
    name="wing_segment_assembly",
    metadata={"model_note": model_note},
)
assembly.add(oml_solid.translate(shift), name="wing_skin")
for i, rib in enumerate(ribs, 1):
    assembly.add(rib.translate(shift), name=f"rib_{i:02d}")
for name, spar in spars.items():
    assembly.add(spar.translate(shift), name=name)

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
