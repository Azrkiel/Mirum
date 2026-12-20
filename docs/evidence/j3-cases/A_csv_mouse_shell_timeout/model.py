import cadquery as cq
from math import asin, atan2, cos, degrees, hypot, sin, sqrt

material = "ABS"
wall = 2.0
length = 120.0
width = 60.0
crown_height = 38.0
crown_y = -18.0

center_z = -32.0
z_radius = crown_height - center_z
shear = crown_y / crown_height
center_y = shear * center_z

rim_scale = sqrt(1.0 - (center_z / z_radius) ** 2)
x_radius = width / (2.0 * rim_scale)
y_radius = length / (2.0 * rim_scale)

def ellipsoid_cap(rx, ry, rz, slope, bottom_z):
    latitude = degrees(asin((bottom_z - center_z) / rz))
    unit_quadrant = cq.Solid.makeSphere(
        1.0, cq.Vector(0, 0, 0), cq.Vector(0, 0, 1),
        latitude, 90.0, 90.0
    )

    quadrants = []
    for ca, sa in ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)):
        transform = cq.Matrix([
            [rx * ca, -rx * sa, 0.0, 0.0],
            [ry * sa,  ry * ca, slope * rz, center_y],
            [0.0,      0.0,     rz,         center_z],
            [0.0,      0.0,     0.0,        1.0],
        ])
        quadrants.append(unit_quadrant.transformGeometry(transform))

    return cq.Workplane("XY").newObject([
        quadrants[0].fuse(*quadrants[1:])
    ])

exterior = ellipsoid_cap(x_radius, y_radius, z_radius, shear, 0.0)

yy = y_radius ** 2 + (shear * z_radius) ** 2
yz = shear * z_radius ** 2
zz = z_radius ** 2
spread = hypot(yy - zz, 2.0 * yz)
major = sqrt((yy + zz + spread) / 2.0)
minor = sqrt((yy + zz - spread) / 2.0)
angle = 0.5 * atan2(2.0 * yz, yy - zz)
ca, sa = cos(angle), sin(angle)

inner_major = major - wall
inner_minor = minor - wall
inner_zz = (inner_major * sa) ** 2 + (inner_minor * ca) ** 2
inner_yz = (inner_major ** 2 - inner_minor ** 2) * ca * sa
inner_z_radius = sqrt(inner_zz)
inner_y_radius = inner_major * inner_minor / inner_z_radius
inner_shear = inner_yz / inner_zz

interior = ellipsoid_cap(
    x_radius - wall, inner_y_radius, inner_z_radius, inner_shear, -1.0
)

result = exterior.cut(interior, clean=False)