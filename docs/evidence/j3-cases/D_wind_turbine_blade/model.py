import cadquery as cq
from math import cos, radians, sin
from cad_utils import make_twisted_blade

span_mm = 2000.0
root_chord_mm = 150.0
tip_chord_mm = 60.0
root_pitch_deg = 15.0
tip_pitch_deg = 3.0
num_stations = 12

def build_blade(root_pitch, tip_pitch):
    blade = make_twisted_blade(
        naca_code="4418",
        root_chord=root_chord_mm,
        tip_chord=tip_chord_mm,
        span=span_mm,
        root_pitch_deg=root_pitch,
        tip_pitch_deg=tip_pitch,
        num_stations=num_stations,
    )
    return blade.val() if isinstance(blade, cq.Workplane) else blade

def end_caps(blade, span_axis):
    caps = [
        face for face in blade.Faces()
        if face.geomType() == "PLANE"
        and abs(face.normalAt().dot(span_axis)) > 1.0 - 1e-8
    ]
    root, tip = sorted(caps, key=lambda face: face.Area(), reverse=True)
    return root, tip

def trailing_edge_point(cap):
    candidates = [vertex.Center() for vertex in cap.Vertices()]
    for edge in cap.Edges():
        candidates.extend(edge.positionAt(i / 256.0) for i in range(257))
    return max(candidates, key=lambda point: point.x)

reference = build_blade(0.0, 0.0)
bounds = reference.BoundingBox()
native_span = (
    cq.Vector(0, 1, 0) if bounds.ylen > bounds.zlen else cq.Vector(0, 0, 1)
)
native_thickness = (
    cq.Vector(0, 0, 1) if bounds.ylen > bounds.zlen else cq.Vector(0, 1, 0)
)
reference_root, reference_tip = end_caps(reference, native_span)
span_direction = (reference_tip.Center() - reference_root.Center()).dot(native_span)
reference_te = trailing_edge_point(reference_root)
suction_direction = (reference_root.Center() - reference_te).dot(native_thickness)

def place_in_local_frame(blade):
    if bounds.ylen > bounds.zlen:
        blade = blade.rotate((0, 0, 0), (1, 0, 0), 90.0)
        if suction_direction > 0.0:
            blade = blade.mirror("XZ")
    elif suction_direction < 0.0:
        blade = blade.mirror("XZ")
    if span_direction < 0.0:
        blade = blade.mirror("XY")
    return blade

local_span = cq.Vector(0, 0, 1)
reference_local = place_in_local_frame(reference)
reference_root_local, _ = end_caps(reference_local, local_span)
reference_chord_direction = (
    trailing_edge_point(reference_root_local) - reference_root_local.Center()
)

oml_solid = place_in_local_frame(build_blade(root_pitch_deg, tip_pitch_deg))
root_cap, _ = end_caps(oml_solid, local_span)
pitched_chord_direction = trailing_edge_point(root_cap) - root_cap.Center()

if reference_chord_direction.cross(pitched_chord_direction).z < 0.0:
    oml_solid = place_in_local_frame(build_blade(-root_pitch_deg, -tip_pitch_deg))
    root_cap, _ = end_caps(oml_solid, local_span)

root_te = trailing_edge_point(root_cap)
root_pitch_rad = radians(root_pitch_deg)
root_quarter_chord = cq.Vector(
    root_te.x - 0.75 * root_chord_mm * cos(root_pitch_rad),
    root_te.y - 0.75 * root_chord_mm * sin(root_pitch_rad),
    root_cap.Center().z,
)
oml_solid = oml_solid.translate(
    cq.Vector(0.0, 0.0, -span_mm / 2.0) - root_quarter_chord
)

result = cq.Workplane("XY").newObject([oml_solid])

assembly = cq.Assembly(name="wind_turbine_blade")
assembly.add(result, name="wing_skin")
assembly.save("output.glb", exportType="GLTF")
assembly.save("output.step", exportType="STEP")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
