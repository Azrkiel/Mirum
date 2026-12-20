import cadquery as cq

from cad_utils import make_naca_wire_xz
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.TopTools import TopTools_ListOfShape


part_id = "wing_segment_assembly"
naca_code = "2412"
material = "2024-T3 aluminum"

span = 8000.0
chord = 1100.0
midspan_y = span / 2.0
front_spar_x = 275.0
rear_spar_x = 660.0
web_thickness = 2.0
cap_width = 30.0
cap_thickness = 4.0
rib_thickness = 1.5
rib_spacing = 400.0
z_extent = chord / 2.0


def require_solid(shape, name):
    solids = shape.Solids()
    if len(solids) != 1:
        raise RuntimeError(f"{name}: expected one solid, found {len(solids)}")
    solid = solids[0]
    if not solid.isValid() or solid.Volume() <= 0.0:
        raise RuntimeError(f"{name}: invalid or zero-volume solid")
    return solid


def require_spanwise_extent(solid, name, y_min, y_max, tolerance=0.01):
    bounds = solid.BoundingBox()
    if abs(bounds.ymin - y_min) > tolerance or abs(bounds.ymax - y_max) > tolerance:
        raise RuntimeError(
            f"{name}: expected Y=[{y_min}, {y_max}], "
            f"got Y=[{bounds.ymin}, {bounds.ymax}]"
        )
    return solid


def serial_boolean(operation, left, right, name):
    arguments = TopTools_ListOfShape()
    arguments.Append(left.wrapped)
    tools = TopTools_ListOfShape()
    tools.Append(right.wrapped)
    builder = operation()
    builder.SetRunParallel(False)
    builder.SetNonDestructive(True)
    builder.SetArguments(arguments)
    builder.SetTools(tools)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        raise RuntimeError(f"{name}: {operation.__name__} failed")
    return cq.Shape.cast(builder.Shape())


root_wire = make_naca_wire_xz(naca_code=naca_code, chord_length=chord)
tip_wire = make_naca_wire_xz(naca_code=naca_code, chord_length=chord, y=span)
oml_solid = require_spanwise_extent(
    require_solid(cq.Solid.makeLoft([tip_wire, root_wire]), "wing_skin"),
    "wing_skin",
    0.0,
    span,
)

upper_cap_trim = oml_solid.translate((0.0, 0.0, -cap_thickness))
lower_cap_trim = oml_solid.translate((0.0, 0.0, cap_thickness))


def spar_blank(x_center, width, z_min, z_max):
    return (
        cq.Workplane(
            "YZ",
            origin=(x_center - width / 2.0, midspan_y, (z_min + z_max) / 2.0),
        )
        .rect(span + 20.0, z_max - z_min)
        .extrude(width, combine=False, clean=False)
        .val()
    )


def build_spar_mm(x_center, name):
    web = serial_boolean(
        BRepAlgoAPI_Common,
        spar_blank(x_center, web_thickness, -z_extent, z_extent),
        oml_solid,
        f"{name} web",
    )
    upper = serial_boolean(
        BRepAlgoAPI_Common,
        spar_blank(x_center, cap_width, 0.0, z_extent),
        oml_solid,
        f"{name} upper blank",
    )
    lower = serial_boolean(
        BRepAlgoAPI_Common,
        spar_blank(x_center, cap_width, -z_extent, 0.0),
        oml_solid,
        f"{name} lower blank",
    )
    upper_cap = serial_boolean(
        BRepAlgoAPI_Cut, upper, upper_cap_trim, f"{name} upper cap"
    )
    lower_cap = serial_boolean(
        BRepAlgoAPI_Cut, lower, lower_cap_trim, f"{name} lower cap"
    )
    spar = serial_boolean(BRepAlgoAPI_Fuse, web, upper_cap, f"{name} upper fuse")
    spar = serial_boolean(BRepAlgoAPI_Fuse, spar, lower_cap, f"{name} lower fuse")
    return require_spanwise_extent(require_solid(spar, name), name, 0.0, span)


def build_rib_mm(y_station, name, front_spar, rear_spar):
    y_min = y_station - rib_thickness / 2.0
    y_max = y_station + rib_thickness / 2.0
    blank = (
        cq.Workplane("XZ", origin=(chord / 2.0, y_max, 0.0))
        .rect(chord * 1.2, 2.0 * z_extent)
        .extrude(rib_thickness, combine=False, clean=False)
        .val()
    )
    bay_limit = (
        cq.Workplane(
            "XZ",
            origin=((front_spar_x + rear_spar_x) / 2.0, y_max + 1.0, 0.0),
        )
        .rect(rear_spar_x - front_spar_x, 2.0 * z_extent + 2.0)
        .extrude(rib_thickness + 2.0, combine=False, clean=False)
        .val()
    )
    rib = serial_boolean(BRepAlgoAPI_Common, blank, oml_solid, f"{name} airfoil trim")
    rib = serial_boolean(BRepAlgoAPI_Common, rib, bay_limit, f"{name} bay trim")
    rib = serial_boolean(BRepAlgoAPI_Cut, rib, front_spar, f"{name} front clearance")
    rib = serial_boolean(BRepAlgoAPI_Cut, rib, rear_spar, f"{name} rear clearance")
    return require_spanwise_extent(require_solid(rib, name), name, y_min, y_max)


front_spar = build_spar_mm(front_spar_x, "spar_front")
rear_spar = build_spar_mm(rear_spar_x, "spar_rear")

assembly = cq.Assembly(
    name=part_id,
    metadata={
        "status": "Concept CAD only; not for fabrication or flight.",
        "units": "Millimeters",
        "frame": "Leading edge at X=0; span Y=0 to 8000; midspan Y=4000; thickness along Z.",
        "representation": (
            "The wing_skin body is a solid outer mold line reference, not a skin material "
            "volume. The requested 1.0 mm open-ended skin and inward-offset core are "
            "not modeled. Hide wing_skin to view the internals. The internals are "
            "trimmed to the outer mold line and are not inset for skin thickness. "
            "Do not use this assembly for mass calculations."
        ),
        "cap_thickness_definition": "Nominal 4.0 mm measured along Z, not surface-normal.",
        "trainer_mass_kg": 600.0,
        "cruise_speed_mm_s": 55000.0,
        "cruise_altitude_mm": 2000000.0,
        "structural_margin_of_safety_min_unverified": 0.5,
        "sectional_Cl_max_min_unverified": 1.4,
        "whole_wing_CL_max": "Not evaluated; report separately for the relevant configuration.",
        "release_checks": (
            "Verify the load envelope, strength, buckling, joints, and aeroelastic behavior. "
            "Validate sectional Cl_max and report whole-wing CL_max separately."
        ),
    },
)

assembly.add(
    oml_solid,
    name="wing_skin",
    color=cq.Color(0.74, 0.78, 0.82, 0.24),
    metadata={"material": material, "role": "solid outer mold line reference"},
)
assembly.add(
    front_spar,
    name="spar_front",
    color=cq.Color(0.46, 0.53, 0.60),
    metadata={"material": material, "web_center_x_mm": front_spar_x},
)
assembly.add(
    rear_spar,
    name="spar_rear",
    color=cq.Color(0.46, 0.53, 0.60),
    metadata={"material": material, "web_center_x_mm": rear_spar_x},
)

for index, station in enumerate(range(-9, 10), start=1):
    y_station = midspan_y + station * rib_spacing
    rib_name = f"rib_{index:02d}"
    assembly.add(
        build_rib_mm(y_station, rib_name, front_spar, rear_spar),
        name=rib_name,
        color=cq.Color(0.66, 0.70, 0.74),
        metadata={"material": material, "station_y_mm": y_station},
    )

result = assembly
assembly.save("output.step")
assembly.save("output.glb")