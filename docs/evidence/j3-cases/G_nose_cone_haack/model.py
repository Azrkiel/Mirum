import cadquery as cq
from math import atan2, degrees, isclose
from cad_utils import make_nose_cone, make_fuselage_loft

base_diameter = 100.0
exposed_length = 250.0
shoulder_length = 25.0
overall_length = exposed_length + shoulder_length
provisional_shoulder_diameter = 95.0
receiving_bore_diameter = None

if receiving_bore_diameter is not None and provisional_shoulder_diameter >= receiving_bore_diameter:
    raise ValueError("Verify the required fit before fabrication: the shoulder must be smaller than the receiving bore.")

nose = make_nose_cone(
    base_diameter=base_diameter,
    length=exposed_length,
    profile="haack",
    wall_thickness=0.0,
    shoulder_length=0.0,
)

nose_solid = nose.val()
base_face = max(
    (face for face in nose_solid.Faces() if face.geomType() == "PLANE"),
    key=lambda face: face.Area(),
)
base_center = base_face.Center()
base_normal = base_face.normalAt()
target_normal = cq.Vector(0, 0, -1)
rotation_axis = base_normal.cross(target_normal)
alignment = base_normal.dot(target_normal)
nose_solid = nose_solid.translate(base_center.multiply(-1))

if rotation_axis.Length > 1e-9:
    angle = degrees(atan2(rotation_axis.Length, alignment))
    nose_solid = nose_solid.rotate((0, 0, 0), rotation_axis.toTuple(), angle)
elif alignment < 0:
    nose_solid = nose_solid.rotate((0, 0, 0), (1, 0, 0), 180)

shoulder_radius = provisional_shoulder_diameter / 2.0
shoulder = (
    cq.Workplane("XZ")
    .moveTo(0, 0)
    .lineTo(shoulder_radius, 0)
    .lineTo(shoulder_radius, -shoulder_length)
    .lineTo(0, -shoulder_length)
    .close()
    .revolve(360, (0, 0), (0, 1))
)

def verify_bounds(shape, expected_diameter, expected_zmin, expected_zmax, feature):
    bounds = shape.BoundingBox()
    radius = expected_diameter / 2.0
    expected = (-radius, radius, -radius, radius, expected_zmin, expected_zmax)
    measured = (bounds.xmin, bounds.xmax, bounds.ymin, bounds.ymax, bounds.zmin, bounds.zmax)
    if not all(
        isclose(actual, target, rel_tol=0.0, abs_tol=0.01)
        for actual, target in zip(measured, expected)
    ):
        raise ValueError(f"{feature}: expected XYZ bounds {expected} mm, got {measured} mm.")

verify_bounds(nose_solid, base_diameter, 0.0, exposed_length, "250 mm exposed nose")
verify_bounds(
    shoulder.val(),
    provisional_shoulder_diameter,
    -shoulder_length,
    0.0,
    "25 mm shoulder",
)

result = cq.Workplane("XY").newObject([nose_solid]).union(shoulder)

solids = result.solids().vals()
if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0:
    raise ValueError("The nose and shoulder must form one valid solid with positive volume.")

verify_bounds(
    solids[0],
    base_diameter,
    -shoulder_length,
    exposed_length,
    f"Finished part ({overall_length:g} mm overall; 250 mm and 25 mm are feature lengths, not overall bounding-box extents)",
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
