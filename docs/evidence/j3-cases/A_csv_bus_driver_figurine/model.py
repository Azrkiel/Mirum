import cadquery as cq


def rounded_box(width, depth, z0, z1, radius, x=0, y=0):
    return (
        cq.Workplane("XY")
        .box(width, depth, z1 - z0, centered=(True, True, False))
        .edges("|Z")
        .fillet(radius)
        .translate((x, y, z0))
    )


def ellipse_prism(width, depth, z0, z1, y=0):
    return (
        cq.Workplane("XY", origin=(0, y, z0))
        .ellipse(width / 2, depth / 2)
        .extrude(z1 - z0, combine=False)
    )


def front_tool(x=0, z=0):
    return cq.Workplane("XZ", origin=(x, 22, z))


part = rounded_box(150, 60, 0, 8, 6)

for x in (-21, 21):
    part = part.union(rounded_box(32, 48, 6, 24, 4, x=x, y=4))
    part = part.union(rounded_box(28, 34, 20, 88, 4, x=x))

part = part.union(rounded_box(72, 42, 83, 150, 4))

for x in (-43, 43):
    part = part.union(rounded_box(22, 32, 88, 145, 4, x=x))
    part = part.union(rounded_box(20, 28, 73, 93, 4, x=x))

neck = (
    cq.Workplane("XY", origin=(0, 0, 146))
    .circle(12)
    .extrude(18, combine=False)
)

part = part.union(neck)
part = part.union(rounded_box(48, 42, 158, 190, 10))
part = part.union(ellipse_prism(54, 44, 186, 200))
part = part.union(ellipse_prism(52, 20, 185, 189, y=18))

for x in (-8, 8):
    eye = front_tool(x, 176).circle(2).extrude(2, combine=False)
    part = part.cut(eye)

mouth = front_tool(0, 167).slot2D(12, 2).extrude(2, combine=False)
part = part.cut(mouth)

tie = (
    front_tool()
    .polyline([(-2, 144), (2, 144), (4, 124), (0, 120), (-4, 124)])
    .close()
    .extrude(2, combine=False)
)
badge = front_tool(-20, 135).rect(14, 7).extrude(2, combine=False)

part = part.cut(tie).cut(badge).clean()

solids = part.solids().vals()
if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0:
    raise ValueError("Expected one valid solid with positive volume.")

solid = solids[0]
bbox = solid.BoundingBox()
centered_solid = solid.translate((-bbox.center.x, -bbox.center.y, -bbox.center.z))
result = cq.Workplane("XY").newObject([centered_solid])

bbox = result.val().BoundingBox()
tol = 1e-5
if any(
    abs(actual - expected) > tol
    for actual, expected in zip((bbox.xlen, bbox.ylen, bbox.zlen), (150, 60, 200))
):
    raise ValueError("Finished envelope must be 150 x 60 x 200 mm.")
if bbox.center.Length > tol:
    raise ValueError("The bounding box is not centered at the origin.")