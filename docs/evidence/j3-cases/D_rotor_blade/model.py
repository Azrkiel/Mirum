import cadquery as cq
from math import isclose
from cad_utils import make_twisted_blade

span = 1200.0
root_chord_mm = 80.0
tip_chord_mm = 50.0
root_pitch_deg = 10.0
tip_pitch_deg = 4.0

blade = make_twisted_blade(
    naca_code="0012",
    root_chord=root_chord_mm,
    tip_chord=tip_chord_mm,
    span=span,
    root_pitch_deg=root_pitch_deg,
    tip_pitch_deg=tip_pitch_deg,
    num_stations=11,
)

solid = blade.val() if isinstance(blade, cq.Workplane) else blade
solid = solid.mirror(cq.Vector(1, -1, 0), cq.Vector(0, 0, 0))
solid = solid.translate(cq.Vector(-span / 2.0, 0, 0))
oml_solid = cq.Workplane("YZ").newObject([solid])

def measure_section_chord(selector, station_x, pitch_deg):
    """Measure chord on the unpitched end face, not on the full blade bounding box."""
    end_face = oml_solid.faces(selector).val()
    bounds = end_face.BoundingBox()
    if not (
        end_face.geomType() == "PLANE"
        and isclose(bounds.xmin, station_x, abs_tol=1e-4)
        and isclose(bounds.xmax, station_x, abs_tol=1e-4)
    ):
        raise ValueError(f"{selector}: expected a planar end face at X={station_x} mm")

    axis_start = (station_x, 0, 0)
    axis_end = (station_x + 1.0, 0, 0)
    unpitched_face = end_face.rotate(axis_start, axis_end, pitch_deg)
    return unpitched_face.BoundingBox().ylen

measured_root_chord_mm = measure_section_chord("<X", -span / 2.0, root_pitch_deg)
measured_tip_chord_mm = measure_section_chord(">X", span / 2.0, tip_pitch_deg)

for name, measured, expected in (
    ("root", measured_root_chord_mm, root_chord_mm),
    ("tip", measured_tip_chord_mm, tip_chord_mm),
):
    if not isclose(measured, expected, rel_tol=0.005):
        raise ValueError(
            f"{name}: measured section chord {measured:.3f} mm; "
            f"expected {expected:.3f} mm"
        )

print(
    f"Unpitched end-face chords: root {measured_root_chord_mm:.3f} mm, "
    f"tip {measured_tip_chord_mm:.3f} mm. "
    f"The full-blade Y bounding-box extent ({solid.BoundingBox().ylen:.3f} mm) "
    "is not the tip chord."
)

assembly = cq.Assembly(name="rotor_blade")
assembly.add(oml_solid, name="wing_skin")
assembly.save("output.glb")
assembly.save("output.step")

result = oml_solid

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
