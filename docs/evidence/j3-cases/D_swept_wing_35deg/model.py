import cadquery as cq
from math import atan, degrees, radians, tan

from cad_utils import make_planform_wires

span = 800.0
half_span = span / 2.0
root_chord = 250.0
tip_chord = 120.0
sweep_deg = 35.0
rib_thickness = 2.0
spar_thickness = 2.0
sweep_slope = tan(radians(sweep_deg))

root_wire, right_tip_wire = make_planform_wires(
    naca_code="2412",
    root_chord=root_chord,
    tip_chord=tip_chord,
    span=half_span,
    sweep_le_deg=sweep_deg,
    dihedral_deg=0.0,
    twist_tip_deg=0.0,
)
left_tip_wire = right_tip_wire.translate(cq.Vector(0.0, -span, 0.0))

oml_solid = cq.Workplane("XZ").newObject([
    cq.Solid.makeLoft([right_tip_wire, root_wire, left_tip_wire], ruled=True)
])


def local_chord(y):
    return root_chord + (tip_chord - root_chord) * abs(y) / half_span


def leading_edge_x(y):
    return abs(y) * sweep_slope


def make_clipped_spar(chord_fraction):
    root_x = chord_fraction * root_chord
    tip_x = leading_edge_x(half_span) + chord_fraction * tip_chord
    web_angle = degrees(atan((tip_x - root_x) / half_span))
    oversized_length = 2.0 * span

    straight_blank = (
        cq.Workplane("YZ", origin=(-spar_thickness / 2.0, 0.0, 0.0))
        .rect(oversized_length, root_chord)
        .extrude(spar_thickness, combine=False, clean=False)
    )

    halves = []
    for side in (-1, 1):
        half_space = (
            cq.Workplane("XY")
            .box(oversized_length, span, 2.0 * root_chord)
            .translate((0.0, side * span / 2.0, 0.0))
        )
        rotated_blank = (
            straight_blank
            .rotate((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), -side * web_angle)
            .translate((root_x, 0.0, 0.0))
        )
        halves.append(rotated_blank.intersect(half_space, clean=False))

    spar_blank = halves[0].union(halves[1], clean=True)
    return spar_blank.intersect(oml_solid, clean=False)


front_spar = make_clipped_spar(0.25)
rear_spar = make_clipped_spar(0.65)

assembly = cq.Assembly(name="wing_segment_assembly")
assembly.add(oml_solid, name="wing_skin")

rib_stations = (
    ("rib_left_outer", -300.0),
    ("rib_left_inner", -100.0),
    ("rib_right_inner", 100.0),
    ("rib_right_outer", 300.0),
)

for name, y in rib_stations:
    center_x = leading_edge_x(y) + local_chord(y) / 2.0
    rib_blank = (
        cq.Workplane("XZ", origin=(center_x, y + rib_thickness / 2.0, 0.0))
        .rect(1.5 * root_chord, root_chord)
        .extrude(rib_thickness, combine=False, clean=False)
    )
    clipped_rib = rib_blank.intersect(oml_solid, clean=False)
    notched_rib = clipped_rib.cut(front_spar, clean=False).cut(rear_spar, clean=False)
    assembly.add(notched_rib, name=name)

assembly.add(front_spar, name="front_spar")
assembly.add(rear_spar, name="rear_spar")

result = assembly
assembly.save("output.step")
assembly.save("output.glb")