import cadquery as cq
from cad_utils import make_naca_wire_xz
from math import isclose

naca_code = "0010"
root_chord = 90.0
tip_chord = 60.0
span = 200.0
rib_thickness = 1.0

root_wire = make_naca_wire_xz(naca_code, chord_length=root_chord, y=0.0)
tip_wire = make_naca_wire_xz(naca_code, chord_length=tip_chord, y=span)

oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft([tip_wire, root_wire], ruled=True)
])

end_face_bounds = [
    face.BoundingBox() for face in oml_solid.faces().vals()
    if face.geomType() == "PLANE"
]

for station, expected_chord in ((0.0, root_chord), (span, tip_chord)):
    matches = [
        bb for bb in end_face_bounds
        if abs(bb.ymin - station) < 1e-5 and abs(bb.ymax - station) < 1e-5
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected one end section at Y={station:.3f} mm")
    section_chord = matches[0].xlen
    if not isclose(section_chord, expected_chord, rel_tol=0.0, abs_tol=0.05):
        raise ValueError(
            f"Section at Y={station:.3f} mm: expected chord "
            f"{expected_chord:.3f} mm, measured {section_chord:.3f} mm"
        )

assembly = cq.Assembly(name="horizontal_stabilizer_assembly")
assembly.add(oml_solid, name="wing_skin")

for index in (1, 2):
    fraction = index / 3.0
    y_station = span * fraction
    local_chord = root_chord + (tip_chord - root_chord) * fraction
    rib_blank = (
        cq.Workplane("XZ")
        .center(local_chord / 2.0, 0.0)
        .rect(local_chord * 1.2, local_chord)
        .extrude(rib_thickness / 2.0, both=True)
        .translate((0.0, y_station, 0.0))
    )
    rib = rib_blank.intersect(oml_solid)
    assembly.add(rib, name=f"rib_{index}")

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
