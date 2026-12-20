import cadquery as cq
from math import radians, tan
from OCP.OSD import OSD_ThreadPool
from cad_utils import make_planform_wires

OSD_ThreadPool.DefaultPool_s(1)

part_id = "horizontal_stabilizer_assembly"
half_span = 250.0
root_chord = 150.0
tip_chord = 80.0
sweep_deg = 30.0
spar_thickness = 1.0

sweep_slope = tan(radians(sweep_deg))
chord_slope = (tip_chord - root_chord) / half_span

root_wire, positive_tip_wire = make_planform_wires(
    naca_code="0009",
    root_chord=root_chord,
    tip_chord=tip_chord,
    span=half_span,
    sweep_le_deg=sweep_deg,
    dihedral_deg=0.0,
    twist_tip_deg=0.0,
)
negative_tip_wire = positive_tip_wire.translate(
    cq.Vector(0.0, -2.0 * half_span, 0.0)
)

oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft(
        [positive_tip_wire, root_wire, negative_tip_wire],
        ruled=True,
    )
])

def planar_face(points):
    wire = cq.Wire.makePolygon([cq.Vector(*point) for point in points], close=True)
    return cq.Face.makeFromWires(wire)

def clip_spar_web_mm(x_fraction):
    half_thickness = 0.5 * spar_thickness
    blank_half_span = half_span + 5.0
    blank_half_height = 0.5 * root_chord

    def web_center_x(y):
        return x_fraction * root_chord + abs(y) * (
            sweep_slope + x_fraction * chord_slope
        )

    stations = (-blank_half_span, 0.0, blank_half_span)
    footprint = [
        (web_center_x(y) + half_thickness, y) for y in stations
    ] + [
        (web_center_x(y) - half_thickness, y) for y in reversed(stations)
    ]
    lower = [(x, y, -blank_half_height) for x, y in footprint]
    upper = [(x, y, blank_half_height) for x, y in footprint]
    faces = [planar_face(lower[::-1]), planar_face(upper)]
    for i in range(len(footprint)):
        j = (i + 1) % len(footprint)
        faces.append(planar_face([lower[i], lower[j], upper[j], upper[i]]))

    blank_solid = cq.Solid.makeSolid(cq.Shell.makeShell(faces))
    blank = cq.Workplane("YZ").newObject([blank_solid])
    return blank.intersect(oml_solid)

front_spar = clip_spar_web_mm(0.25)
rear_spar = clip_spar_web_mm(0.65)

assembly = cq.Assembly(name=part_id)
assembly.add(
    oml_solid,
    name="wing_skin",
    metadata={"representation": "solid outer mold line, not a 0.6 mm shell"},
)
assembly.add(front_spar, name="front_spar")
assembly.add(rear_spar, name="rear_spar")
result = assembly

assembly.save("output.glb")
assembly.save("output.step")