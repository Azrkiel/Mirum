import cadquery as cq
from math import cos, radians, sin
from cad_utils import make_twisted_blade

hub_radius = 20.0
hub_length = 40.0
tip_radius = 200.0
span = tip_radius - hub_radius
root_chord = 50.0
tip_chord = 20.0
buried_radius = 10.0
buried_chord = 18.0
root_pitch = 25.0
tip_pitch = 8.0

reference_blade = make_twisted_blade(
    naca_code="2412",
    root_chord=root_chord,
    tip_chord=root_chord,
    span=30.0,
    root_pitch_deg=0.0,
    tip_pitch_deg=0.0,
    num_stations=4,
)

reference_face = cq.Workplane("XZ").add(reference_blade).faces("<Y").val()
reference_wire = reference_face.outerWire()
sampled_edges = []

for edge in reference_wire.Edges():
    divisions = max(4, min(96, int(2.0 * edge.Length())))
    points = [edge.positionAt(i / divisions) for i in range(divisions + 1)]
    if (points[0] - points[-1]).Length < 1.0e-7:
        mid = divisions // 2
        sampled_edges.extend((points[:mid + 1], points[mid:]))
    else:
        sampled_edges.append(points)

trailing_x = max(point.x for points in sampled_edges for point in points)
trailing_z_values = [
    point.z
    for points in sampled_edges
    for point in points
    if abs(point.x - trailing_x) < 1.0e-6
]
trailing_z = sum(trailing_z_values) / len(trailing_z_values)
quarter_chord_x = trailing_x - 0.75 * root_chord

profile_edges = [
    [
        (
            (point.x - quarter_chord_x) / root_chord,
            (point.z - trailing_z) / root_chord,
        )
        for point in points
    ]
    for points in sampled_edges
]


def smoothstep(value):
    value = max(0.0, min(1.0, value))
    return value**3 * (10.0 + value * (-15.0 + 6.0 * value))


def section_wire(radius, planar_end=False):
    fraction = max(0.0, min(1.0, (radius - hub_radius) / span))
    chord = root_chord + (tip_chord - root_chord) * fraction
    if radius < hub_radius:
        chord = buried_chord + (root_chord - buried_chord) * (
            (radius - buried_radius) / (hub_radius - buried_radius)
        )

    pitch = radians(root_pitch + (tip_pitch - root_pitch) * fraction)
    cp, sp = cos(pitch), sin(pitch)
    wrap = 0.0 if planar_end else smoothstep((radius - 150.0) / 38.0)
    edges = []

    for profile in profile_edges:
        points = []
        for x, z in profile:
            tangential = chord * (x * cp - z * sp)
            axial = chord * (x * sp + z * cp)
            if wrap == 0.0:
                points.append(cq.Vector(tangential, radius, axial))
            else:
                curvature_radius = radius / wrap
                angle = tangential / curvature_radius
                points.append(
                    cq.Vector(
                        curvature_radius * sin(angle),
                        radius - 2.0 * curvature_radius * sin(angle / 2.0)**2,
                        axial,
                    )
                )

        parameters = [i / (len(points) - 1) for i in range(len(points))]
        edges.append(cq.Edge.makeSpline(points, parameters=parameters, tol=1.0e-9))

    return cq.Wire.assembleEdges(edges)


station_radii = (
    buried_radius, 15.0, hub_radius, 45.0, 75.0, 105.0, 135.0, 150.0,
    159.0, 169.0, 179.0, 188.0, 194.0, 198.0, tip_radius, 202.0, 204.0,
)
sections = [section_wire(radius) for radius in station_radii]
sections.append(section_wire(208.0, planar_end=True))
blade_blank = cq.Solid.makeLoft(sections[::-1], ruled=False)

swept_envelope = cq.Solid.makeCylinder(
    tip_radius,
    2.0 * hub_length,
    cq.Vector(0.0, 0.0, -hub_length),
    cq.Vector(0.0, 0.0, 1.0),
)
trimmed_blade = blade_blank.intersect(swept_envelope).clean()
blade_solids = trimmed_blade.Solids()
if len(blade_solids) != 1 or not blade_solids[0].isValid() or blade_solids[0].Volume() <= 0.0:
    raise RuntimeError("Blade did not form one valid solid")

oml_solid = cq.Workplane("XZ").newObject([blade_solids[0]])
hub = cq.Solid.makeCylinder(
    hub_radius,
    hub_length,
    cq.Vector(0.0, 0.0, -hub_length / 2.0),
    cq.Vector(0.0, 0.0, 1.0),
)
blades = [
    oml_solid.val().rotate((0, 0, 0), (0, 0, 1), 120.0 * index)
    for index in range(3)
]
rotor = hub.fuse(*blades).clean()
solids = rotor.Solids()
if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0.0:
    raise RuntimeError("Rotor did not fuse into one valid solid")

result = cq.Workplane("XY").newObject([solids[0]])