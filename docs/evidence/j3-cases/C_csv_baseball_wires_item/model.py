import cadquery as cq
from math import cos, pi, radians, sin, sqrt

body_radius = 39.5
crest_radius = 40.0
latitude_amplitude = radians(35.0)
groove_width = 0.8
groove_depth = 0.3
stitch_count = 108
stitch_span = 3.2
stitch_width = 0.7
stitch_angle = radians(25.0)
turn = 2.0 * pi

def seam_frame(longitude):
    latitude = latitude_amplitude * sin(2.0 * longitude)
    slope = 2.0 * latitude_amplitude * cos(2.0 * longitude)
    c, s = cos(longitude), sin(longitude)
    cl, sl = cos(latitude), sin(latitude)
    radial = cq.Vector(cl * c, cl * s, sl)
    derivative = cq.Vector(
        -cl * s - slope * sl * c,
        cl * c - slope * sl * s,
        slope * cl,
    )
    return radial, derivative.normalized()

def seam_speed(longitude):
    latitude = latitude_amplitude * sin(2.0 * longitude)
    slope = 2.0 * latitude_amplitude * cos(2.0 * longitude)
    return body_radius * sqrt(cos(latitude) ** 2 + slope ** 2)

groove_bottom = body_radius - groove_depth
groove_lip_height = sqrt(body_radius ** 2 - (groove_width / 2.0) ** 2)
cutter_center_radius = (body_radius ** 2 - groove_bottom ** 2) / (
    2.0 * (groove_lip_height - groove_bottom)
)
cutter_radius = cutter_center_radius - groove_bottom

groove_samples = 180
groove_points = [
    seam_frame(turn * i / groove_samples)[0] * cutter_center_radius
    for i in range(groove_samples)
]
groove_edge = cq.Edge.makeSpline(groove_points, periodic=True)
groove_path = cq.Wire.assembleEdges([groove_edge])
groove_profile = cq.Wire.makeCircle(
    cutter_radius, groove_edge.startPoint(), groove_edge.tangentAt(0.0)
)
groove_tool = cq.Solid.sweep(
    groove_profile, [], groove_path, makeSolid=True, isFrenet=True
)
body = cq.Workplane("XY").sphere(body_radius).val().cut(groove_tool)

integration_steps = 16384
step = turn / integration_steps
arc_lengths = [0.0]
previous_speed = seam_speed(0.0)
for i in range(1, integration_steps + 1):
    speed = seam_speed(i * step)
    arc_lengths.append(arc_lengths[-1] + step * (previous_speed + speed) / 2.0)
    previous_speed = speed

def longitude_at_length(distance):
    low, high = 0, len(arc_lengths) - 1
    while high - low > 1:
        mid = (low + high) // 2
        if arc_lengths[mid] <= distance:
            low = mid
        else:
            high = mid
    fraction = (distance - arc_lengths[low]) / (arc_lengths[high] - arc_lengths[low])
    return step * (low + fraction)

half_span = stitch_span / 2.0
arch_drop = sqrt(crest_radius ** 2 - half_span ** 2) - sqrt(
    body_radius ** 2 - half_span ** 2
)
rib_half_height = 0.265
stations = (
    -1.78, -1.60, -1.35, -1.00, -0.65, -0.32, 0.0,
    0.32, 0.65, 1.00, 1.35, 1.60, 1.78,
)

def section_center(x):
    return (
        sqrt(crest_radius ** 2 - x ** 2)
        - arch_drop * (x / half_span) ** 2
        - rib_half_height
    )

def section_half_width(x):
    return (stitch_width / 2.0) * sqrt(1.0 - (x / 2.0) ** 2)

def make_rib_template():
    chain = cq.Workplane("XY", origin=(0.0, 0.0, stations[0]))
    previous_x = stations[0]
    for x in stations:
        chain = (
            chain.workplane(offset=x - previous_x)
            .moveTo(0.0, section_center(x))
            .ellipse(section_half_width(x), rib_half_height)
        )
        previous_x = x
    return chain.loft(combine=True).val()

rib_template = make_rib_template()

def make_stitch(longitude, angle):
    radial, tangent = seam_frame(longitude)
    cross_seam = radial.cross(tangent).normalized()
    along = (cross_seam * cos(angle) + tangent * sin(angle)).normalized()
    across = radial.cross(along).normalized()
    plane = cq.Plane(origin=(0.0, 0.0, 0.0), xDir=across, normal=along)
    return rib_template.moved(plane.location)

ribs = [
    make_stitch(
        longitude_at_length(arc_lengths[-1] * i / stitch_count),
        stitch_angle if i % 2 == 0 else -stitch_angle,
    )
    for i in range(stitch_count)
]
fused = body.fuse(*ribs).clean()
solid, = fused.Solids()
result = cq.Workplane("XY").newObject([solid])

leather = cq.Color(0.93, 0.90, 0.83)
thread = cq.Color(0.65, 0.045, 0.065)
appearance = cq.Assembly(name="stitched_baseball")
appearance.add(result, name="baseball", color=leather)
if hasattr(appearance, "addSubshape"):
    for face in solid.Faces():
        bounds = face.BoundingBox()
        if face.geomType() == "BSPLINE" and max(bounds.xlen, bounds.ylen, bounds.zlen) < 4.0:
            appearance.addSubshape(face, color=thread)