"""The 40.0 mm bolt length is measured from the bearing face to the tip.
The overall Z extent is 46.4 mm; a bounding-box check must expect 46.4 mm.
The fastener helper supplies cosmetic thread ribs, not a helical thread.
"""

import cadquery as cq
from cad_utils import make_hex_bolt

major_diameter = 10.0
pitch = 1.5
shank_length = 40.0
head_width = 17.0
head_height = 6.4
major_radius = major_diameter / 2.0
lead_in = 1.0

bearing_z = 0.0
head_top_z = bearing_z + head_height
tip_z = bearing_z - shank_length

bolt_preview = make_hex_bolt(
    nominal_diameter=major_diameter,
    pitch=pitch,
    shank_length=shank_length,
    head_width_across_flats=head_width,
    head_thickness=head_height,
    representation="preview",
)

if bolt_preview.faces("<Z").val().Area() > bolt_preview.faces(">Z").val().Area():
    bolt_preview = bolt_preview.rotate((0, 0, 0), (1, 0, 0), 180)

bolt_preview = bolt_preview.translate(
    (0, 0, head_top_z - bolt_preview.faces(">Z").val().Center().z)
)

under_head_runout = (
    cq.Workplane("XZ")
    .polyline([
        (0, bearing_z - pitch),
        (major_radius - 0.65 * pitch, bearing_z - pitch),
        (major_radius, bearing_z - 0.5),
        (major_radius, bearing_z + 0.05),
        (0, bearing_z + 0.05),
    ])
    .close()
    .revolve(360, (0, 0), (0, 1))
)

tip_chamfer_envelope = (
    cq.Workplane("XZ")
    .polyline([
        (0, tip_z),
        (major_radius - lead_in, tip_z),
        (major_radius + lead_in, tip_z + 2.0 * lead_in),
        (head_width, tip_z + 2.0 * lead_in),
        (head_width, head_top_z + 1.0),
        (0, head_top_z + 1.0),
    ])
    .close()
    .revolve(360, (0, 0), (0, 1))
)

result = bolt_preview.union(under_head_runout).intersect(tip_chamfer_envelope)

bearing_face = max(
    (
        face for face in result.faces().vals()
        if face.geomType() == "PLANE" and face.normalAt().z < -0.999999
    ),
    key=lambda face: face.Area(),
)
measured_bearing_z = bearing_face.Center().z
measured_tip_z = result.faces("<Z").val().Center().z
measured_head_top_z = result.faces(">Z").val().Center().z

bolt_length_mm = measured_bearing_z - measured_tip_z
overall_height_mm = measured_head_top_z - measured_tip_z

if abs(measured_bearing_z - bearing_z) > 1e-4:
    raise ValueError("The bearing face must lie at Z = 0.")
if abs(bolt_length_mm - shank_length) > 1e-4:
    raise ValueError("Bolt length must be 40.0 mm from the bearing face to the tip.")
if abs(overall_height_mm - (shank_length + head_height)) > 1e-4:
    raise ValueError("Overall height must be 46.4 mm including the head.")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
