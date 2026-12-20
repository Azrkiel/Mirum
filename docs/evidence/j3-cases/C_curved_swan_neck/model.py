import cadquery as cq
from math import cos, degrees, pi, sin

bend_radius = 45.0
bend_length = pi * bend_radius
target_height = 200.0
inlet_radius = 14.0
outlet_radius = 9.0
wall = 2.0


def crown_angle(rise):
    taper = (inlet_radius - outlet_radius) / (rise + bend_length)
    low, high = 0.0, pi / 2.0
    for _ in range(48):
        angle = (low + high) / 2.0
        radius = inlet_radius - taper * (rise + bend_radius * angle)
        slope = (bend_radius + radius) * cos(angle) - taper * bend_radius * sin(angle)
        if slope > 0.0:
            low = angle
        else:
            high = angle
    return (low + high) / 2.0


def loft_sections(stations, taper, radial_inset):
    center, angle, distance = stations[0]
    plane = cq.Plane(origin=center, xDir=(0.0, 1.0, 0.0), normal=(0.0, 0.0, 1.0))
    chain = cq.Workplane(plane).circle(inlet_radius - taper * distance - radial_inset)
    previous_angle = angle
    for center, angle, distance in stations[1:]:
        offset = chain.plane.toLocalCoords(cq.Vector(*center))
        chain = chain.transformed(
            offset=(offset.x, offset.y, offset.z),
            rotate=(degrees(angle - previous_angle), 0.0, 0.0),
        ).circle(inlet_radius - taper * distance - radial_inset)
        previous_angle = angle
    return chain.loft(ruled=False, combine=True, clean=False).val()


def split_faces(shape):
    caps, sides = [], []
    for face in shape.Faces():
        if face.geomType() == "PLANE":
            caps.append(face)
        else:
            sides.append(face)
    return caps, sides


def loft_body(rise, radial_inset=0.0):
    taper = (inlet_radius - outlet_radius) / (rise + bend_length)
    straight_stations = [
        ((0.0, 0.0, z), 0.0, z) for z in (0.0, rise / 2.0, rise)
    ]

    angles = [i * pi / 32.0 for i in range(1, 32)]
    angles[15] = crown_angle(rise)
    bend_stations = [straight_stations[-1]]
    for angle in angles:
        center = (
            bend_radius * (1.0 - cos(angle)),
            0.0,
            rise + bend_radius * sin(angle),
        )
        bend_stations.append((center, angle, rise + bend_radius * angle))
    bend_stations.append(((2.0 * bend_radius, 0.0, rise), pi, rise + bend_length))

    straight = loft_sections(straight_stations, taper, radial_inset)
    bend = loft_sections(bend_stations, taper, radial_inset)
    straight_caps, straight_sides = split_faces(straight)
    bend_caps, bend_sides = split_faces(bend)
    inlet = min(straight_caps, key=lambda face: face.Center().z)
    outlet = max(bend_caps, key=lambda face: face.Center().x)
    return [inlet, outlet], straight_sides + bend_sides


def solid_from_faces(faces):
    shell = cq.Shell.makeShell(faces)
    solid = cq.Solid.makeSolid(shell)
    if solid.Volume() < 0.0:
        solid = cq.Solid(solid.wrapped.Reversed())
    return solid


def z_limits(shape):
    bounds = shape.BoundingBox(tolerance=0.0)
    return bounds.zmin, bounds.zmax


def check_result(shape, rise):
    if not shape.isValid() or len(shape.Solids()) != 1 or shape.Volume() <= 0.0:
        raise ValueError("Expected one valid faucet solid")

    zmin, zmax = z_limits(shape)
    if abs(zmin) > 1.0e-5 or abs(zmax - target_height) > 1.0e-5:
        raise ValueError("Faucet does not span the required Z limits")

    caps, _ = split_faces(shape)
    if len(caps) != 2:
        raise ValueError("Expected two flat annular end faces")
    caps.sort(key=lambda face: face.Center().x)
    for cap, x, z, radius in zip(
        caps, (0.0, 2.0 * bend_radius), (0.0, rise), (inlet_radius, outlet_radius)
    ):
        center = cap.Center()
        if max(abs(center.x - x), abs(center.y), abs(center.z - z)) > 1.0e-5:
            raise ValueError("Incorrect end location")
        radii = sorted(wire.Length() / (2.0 * pi) for wire in cap.Wires())
        if (
            len(radii) != 2
            or abs(radii[0] - (radius - wall)) > 1.0e-6
            or abs(radii[1] - radius) > 1.0e-6
        ):
            raise ValueError("Incorrect annular end dimensions")


rise = target_height - bend_radius - 11.0
for _ in range(8):
    angle = crown_angle(rise)
    radius = inlet_radius - (inlet_radius - outlet_radius) * (
        rise + bend_radius * angle
    ) / (rise + bend_length)
    rise = target_height - (bend_radius + radius) * sin(angle)

for _ in range(12):
    end_caps, exterior_sides = loft_body(rise)
    exterior = solid_from_faces(exterior_sides + end_caps)
    error = target_height - z_limits(exterior)[1]
    if abs(error) < 1.0e-7:
        break
    rise += error
else:
    raise ValueError("Could not converge to the specified exterior height")

try:
    exterior_wp = cq.Workplane("XY").newObject([exterior])
    opening_faces, _ = split_faces(exterior)
    candidate = exterior_wp.newObject(opening_faces).shell(-wall)
    check_result(candidate.val(), rise)
    result = candidate
except Exception:
    bore_caps, bore_sides = loft_body(rise, wall)
    rims = [
        cq.Face.makeFromWires(outer.outerWire(), [inner.outerWire()])
        for outer, inner in zip(end_caps, bore_caps)
    ]
    reversed_bore = [cq.Face(face.wrapped.Reversed()) for face in bore_sides]
    solid = solid_from_faces(exterior_sides + reversed_bore + rims)
    check_result(solid, rise)
    result = cq.Workplane("XY").newObject([solid])

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
