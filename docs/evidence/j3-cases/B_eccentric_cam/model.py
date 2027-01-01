import cadquery as cq
import math

try:
    confirmation = input(
        "Does the 8.0 mm offset refer only to a separate construction datum, "
        "not to the profile's area centroid? Type 'yes' to confirm: "
    ).strip().casefold()
except EOFError:
    confirmation = ""

if confirmation != "yes":
    print(
        "Design hold: no solid generated. Confirm that the 8.0 mm offset "
        "is a separate construction datum, or revise the centroid offset "
        "or lift requirement."
    )
    raise SystemExit(0)

thickness = 12.0
bore_radius = 5.0
base_radius = 20.0
lift = 10.0
samples = 720

points = []
for i in range(samples):
    angle = math.tau * i / samples
    half_cosine = math.cos(angle / 2.0)
    radius = base_radius + lift * (1.0 - half_cosine**10)
    points.append((radius * math.cos(angle), radius * math.sin(angle)))

blank = (
    cq.Workplane("XY", origin=(0, 0, -thickness / 2.0))
    .polyline(points)
    .close()
    .extrude(thickness)
)
bore = (
    cq.Workplane("XY", origin=(0, 0, -thickness / 2.0 - 1.0))
    .circle(bore_radius)
    .extrude(thickness + 2.0)
)
result = blank.cut(bore)