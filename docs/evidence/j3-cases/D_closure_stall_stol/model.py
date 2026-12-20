# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
COLOR_PARAM = 0.72  # mm
COLOR_PARAM_2 = 0.75  # mm
COLOR_PARAM_3 = 0.79  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from cad_utils import make_naca_wire_xz

chord = 1500.0
span = 9000.0
naca_code = "4415"
rib_thickness = 2.0
spar_thickness = 3.0
spar_x = 0.25 * chord
rib_stations = (2250.0, 4500.0, 6750.0)


def checked_solid(part, feature_name):
    solids = part.val().Solids()
    if not solids or any(not solid.isValid() or solid.Volume() <= 0.0 for solid in solids):
        raise RuntimeError(f"{feature_name}: expected valid positive-volume solids")
    return part


root_wire = make_naca_wire_xz(naca_code=naca_code, chord_length=chord, y=0.0)
tip_wire = make_naca_wire_xz(naca_code=naca_code, chord_length=chord, y=span)
oml_solid = checked_solid(
    cq.Workplane("XZ").newObject([cq.Solid.makeLoft([tip_wire, root_wire])]),
    "Outer mold line",
)

spar_blank = (
    cq.Workplane("YZ", origin=(spar_x - spar_thickness / 2.0, span / 2.0, 0.0))
    .rect(1.10 * span, 0.50 * chord)
    .extrude(spar_thickness, combine=False, clean=False)
)
spar = checked_solid(spar_blank.intersect(oml_solid, clean=False), "Forward spar")

assembly = cq.Assembly(
    name="wing_segment_assembly",
    metadata={
        "material_intent": "Aircraft aluminum; alloy and temper unspecified",
        "coordinate_frame": "Root leading edge at origin; X aft, Y toward tip, Z up",
        "skin_representation": "Solid outer mold line overlapping the internal parts; not a hollow or open-ended skin",
        "requested_skin_thickness_mm": 1.0,
        "sizing_status": "Thicknesses are CAD placeholders, not flight-qualified sizing",
        "cruise_true_airspeed_mm_s": 40000.0,
        "cruise_altitude_mm": 1000000.0,
        "minimum_required_stall_angle_deg": 12.0,
        "flight_validation": "Geometry does not establish stall angle or STOL performance. Verify both for the intended aircraft configuration before flight.",
    },
)
aluminum_color = cq.Color(COLOR_PARAM, COLOR_PARAM_2, COLOR_PARAM_3)
assembly.add(oml_solid, name="wing_skin", color=aluminum_color)
assembly.add(spar, name="spar_front", color=aluminum_color)

for index, station in enumerate(rib_stations, start=1):
    rib_name = f"rib_{index:02d}"
    rib_blank = (
        cq.Workplane("XZ", origin=(chord / 2.0, station + rib_thickness / 2.0, 0.0))
        .rect(1.20 * chord, chord)
        .extrude(rib_thickness, combine=False, clean=False)
    )
    rib_full = checked_solid(rib_blank.intersect(oml_solid, clean=False), rib_name)
    rib = checked_solid(rib_full.cut(spar_blank, clean=False), f"{rib_name} spar trim")
    assembly.add(rib, name=rib_name, color=aluminum_color)

result = assembly
assembly.save("output.step")
assembly.save("output.glb")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
