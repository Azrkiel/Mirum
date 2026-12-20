import cadquery as cq
from cad_utils import make_planform_wires

root_chord = 600.0
tip_chord = 15.0
full_span = 400.0
half_span = full_span / 2.0
rib_thickness = 0.50
trailing_edge_x = root_chord

root_wire, construction_tip_wire = make_planform_wires(
    naca_code="0006",
    root_chord=root_chord,
    tip_chord=tip_chord,
    span=half_span,
    sweep_le_deg=45.0,
    dihedral_deg=0.0,
    twist_tip_deg=0.0,
)

root_bounds = root_wire.BoundingBox()
root_wire = root_wire.translate(
    cq.Vector(-root_bounds.xmin, -root_bounds.center.y, 0.0)
)

tip_bounds = construction_tip_wire.BoundingBox()
positive_tip_wire = construction_tip_wire.translate(
    cq.Vector(
        trailing_edge_x - tip_bounds.xmax,
        half_span - tip_bounds.center.y,
        0.0,
    )
)
negative_tip_wire = positive_tip_wire.translate(
    cq.Vector(0.0, -full_span, 0.0)
)

oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft(
        [positive_tip_wire, root_wire, negative_tip_wire],
        ruled=True,
    )
])

assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin")

for name, station in (
    ("rib_center", 0.0),
    ("rib_negative_y", -100.0),
    ("rib_positive_y", 100.0),
):
    rib_blank = (
        cq.Workplane("XZ")
        .center(root_chord / 2.0, 0.0)
        .rect(root_chord * 1.5, root_chord)
        .extrude(rib_thickness / 2.0, both=True)
        .translate((0.0, station, 0.0))
    )
    rib = rib_blank.intersect(oml_solid)
    assembly.add(rib, name=name)

result = assembly
assembly.save("output.step")
assembly.save("output.glb", exportType="GLTF")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
