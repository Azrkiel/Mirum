import cadquery as cq
from cad_utils import make_hex_bolt

nominal_diameter = 6.35
pitch = 1.27
verified_overall_length = 76.2
head_width_across_flats = 11.11
head_thickness = 4.37
head_chamfer = 0.40
under_head_fillet = 0.25
tip_chamfer = 0.64
material_intent = "plain carbon steel"
thread_representation = "preview"
shank_length = verified_overall_length - head_thickness

result = make_hex_bolt(
    nominal_diameter=nominal_diameter,
    pitch=pitch,
    shank_length=shank_length,
    head_width_across_flats=head_width_across_flats,
    head_thickness=head_thickness,
    representation=thread_representation,
)

bottom_area = sum(face.Area() for face in result.faces("<Z").vals())
top_area = sum(face.Area() for face in result.faces(">Z").vals())
if bottom_area > top_area:
    result = result.rotate((0, 0, 0), (1, 0, 0), 180)

bounds = result.val().BoundingBox()
result = result.translate((0, 0, -(bounds.zmin + bounds.zmax) / 2))
bounds = result.val().BoundingBox()
tip_z = bounds.zmin
underside_z = bounds.zmax - head_thickness
major_radius = nominal_diameter / 2

result = result.faces(">Z").edges().chamfer(head_chamfer)

def is_under_head_edge(edge):
    if edge.geomType() != "CIRCLE":
        return False
    box = edge.BoundingBox()
    return (
        abs(box.zmin - underside_z) < 1e-5
        and abs(box.zmax - underside_z) < 1e-5
    )

junction_edges = [edge for edge in result.edges().vals() if is_under_head_edge(edge)]
if junction_edges:
    try:
        filleted = result.newObject(junction_edges).fillet(under_head_fillet)
        if filleted.val().isValid():
            result = filleted
    except Exception:
        pass

extension = 0.5
tip_tool = (
    cq.Workplane("XZ")
    .polyline(
        [
            (major_radius - tip_chamfer - extension, tip_z - extension),
            (major_radius + 1.0, tip_z - extension),
            (major_radius + 1.0, tip_z + tip_chamfer),
            (major_radius, tip_z + tip_chamfer),
        ]
    )
    .close()
    .revolve(360, (0, 0), (0, 1))
)

result = result.cut(tip_tool)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
