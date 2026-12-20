import cadquery as cq

outside_diameter = 35.0
housing_length = 12.0
seat_diameter = 22.0
opening_diameter = 18.0
lip_thickness = 2.0
bearing_width_mm = 8.0

seat_depth = housing_length - lip_thickness
bearing_recess_mm = seat_depth - bearing_width_mm

housing = cq.Workplane("XY").cylinder(
    housing_length, outside_diameter / 2.0, centered=(True, True, True)
)
housing = housing.faces("<Z").workplane().hole(opening_diameter)
result = (
    housing.faces(">Z")
    .workplane()
    .circle(seat_diameter / 2.0)
    .cutBlind(-seat_depth)
)

pending_machining_checks = (
    "Verify against the bearing drawing that the shoulder contacts only the outer ring.",
    "Verify that the 18.0 mm opening clears all rotating components.",
    "Specify the 22.0 mm seat tolerance for the intended fit before machining.",
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
