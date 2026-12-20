import cadquery as cq
from cad_utils import make_naca_wire_xz

naca_code = "4412"
chord = 800.0
span = 12000.0
spar_thickness = 8.0
spar_center_x = 0.30 * chord

root_wire = make_naca_wire_xz(naca_code=naca_code, chord_length=chord)
tip_wire = make_naca_wire_xz(naca_code=naca_code, chord_length=chord, y=span)
oml_solid = cq.Workplane("XZ").newObject(
    [cq.Solid.makeLoft([tip_wire, root_wire])]
)

spar_blank = (
    cq.Workplane("YZ")
    .workplane(offset=spar_center_x - spar_thickness / 2.0)
    .center(span / 2.0, 0.0)
    .rect(span * 1.1, chord * 0.5)
    .extrude(spar_thickness)
)
spar = spar_blank.intersect(oml_solid)

assembly = cq.Assembly(
    name="wing_segment_assembly",
    metadata={
        "span_mm": span,
        "chord_mm": chord,
        "aspect_ratio": span / chord,
        "spanwise_extent_mm": (0.0, span),
        "material_intent": "Carbon-fiber composite",
        "requested_skin_thickness_mm": 0.75,
        "skin_representation": "Solid outer mold line, not an open-ended shell. The spar overlaps this reference volume.",
        "cruise_speed_mm_s": 30000.0,
        "cruise_altitude_mm": 1500000.0,
        "target_finite_wing_lift_to_drag": 25.0,
        "cruise_verification": "Unverified: cruise weight and aerodynamic analysis, including profile and induced drag, were not supplied.",
        "structural_verification": "Unverified: thicknesses are CAD placeholders.",
    },
)
assembly.add(oml_solid, name="wing_skin")
assembly.add(spar, name="spar")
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
