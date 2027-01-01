# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
COMBINE_PARAM = 0.00  # mm
WIDTH = 1000  # mm
HEIGHT = 1000  # mm
ADD_PARAM = 0.78  # mm
ADD_PARAM_2 = 0.81  # mm
ADD_PARAM_3 = 0.68  # mm
ADD_PARAM_4 = 0.72  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from cad_utils import make_nose_cone, make_fuselage_loft

length = 4000.0
cabin_x = length / 2.0
wall = 3.0
extension = 25.0
frame_thickness = 5.0
opening_reduction = 30.0
ring_centers = (250.0, 750.0, 1250.0, 1750.0, 2250.0, 2750.0, 3250.0, 3750.0)

def yz_plane(x):
    return cq.Plane(origin=(x, 0.0, 0.0), xDir=(0.0, 1.0, 0.0), normal=(1.0, 0.0, 0.0))

def one_solid(shape, name):
    solids = shape.Solids()
    if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0.0:
        raise RuntimeError(f"{name} did not produce one valid solid.")
    return solids[0]

def section_spans(shape, x):
    section = cq.Workplane(yz_plane(x)).newObject([shape]).section().val()
    if not section.Edges():
        raise RuntimeError(f"Empty section at X={x:g} mm.")
    bounds = section.BoundingBox()
    return bounds.ylen, bounds.zlen

def cap_inner_surface(side):
    faces = [side]
    for x in (0.0, length):
        end_edges = []
        for edge in side.Edges():
            bounds = edge.BoundingBox()
            if max(abs(bounds.xmin - x), abs(bounds.xmax - x)) < 1.0e-4:
                end_edges.append(edge)
        wires = cq.Wire.combine(end_edges, COMBINE_PARAM)
        if len(wires) != 1 or not wires[0].IsClosed():
            raise RuntimeError(f"The inner boundary at X={x:g} mm is not closed.")
        faces.append(cq.Face.makeFromWires(wires[0]))
    return one_solid(cq.Solid.makeSolid(cq.Shell.makeShell(faces)), "inner_void")

end_ratio = ((cabin_x + extension) / cabin_x) ** 2
extended_width = 600.0 - 400.0 * end_ratio
extended_height = 500.0 - 320.0 * end_ratio

loft_tool = make_fuselage_loft(
    stations=[
        (0.0, extended_width, extended_height),
        (cabin_x + extension, 600.0, 500.0),
        (length + 2.0 * extension, extended_width, extended_height),
    ],
    wall_thickness=0.0,
    num_frames=0,
    frame_thickness=frame_thickness,
    frame_height=opening_reduction / 2.0,
    close_nose=True,
    close_tail=True,
)

if isinstance(loft_tool, cq.Assembly):
    loft_shape = loft_tool.toCompound()
else:
    loft_shape = loft_tool.val()

extended_exterior = one_solid(loft_shape, "Exterior loft").translate((-extension, 0.0, 0.0))
trim_slab = cq.Workplane("XY").box(length, WIDTH, HEIGHT).translate((cabin_x, 0.0, 0.0)).val()
exterior = one_solid(extended_exterior.intersect(trim_slab), "Trimmed exterior")

lateral_faces = [
    face for face in extended_exterior.Faces()
    if face.BoundingBox().xlen > length * 0.5
]
if len(lateral_faces) != 1:
    raise RuntimeError("Expected one continuous lateral face on the exterior loft.")

inner_void = None
offset_band = None
errors = []

for distance in (-wall, wall):
    try:
        band = one_solid(lateral_faces[0].thicken(distance).intersect(trim_slab), "Offset band")
        sides = [
            face for face in band.Faces()
            if face.BoundingBox().xlen > length * 0.5
        ]
        if len(sides) != 2:
            raise RuntimeError("The offset band does not have two continuous side faces.")
        inner_side = min(sides, key=lambda face: face.BoundingBox().ylen)
        candidate = cap_inner_surface(inner_side)
        width, height = section_spans(candidate, cabin_x)
        if abs(width - (600.0 - 2.0 * wall)) > 0.05 or abs(height - (500.0 - 2.0 * wall)) > 0.05:
            raise RuntimeError("The offset band did not grow inward from the exterior.")
        inner_void = candidate
        offset_band = band
        break
    except (RuntimeError, ValueError) as error:
        errors.append(str(error))

if inner_void is None:
    raise RuntimeError("Could not build the inward normal-offset core: " + "; ".join(errors))

try:
    skin = one_solid(exterior.cut(inner_void), "Open-ended skin")
    if abs(skin.Volume() - offset_band.Volume()) > 1.0e-4 * offset_band.Volume():
        skin = offset_band
except (RuntimeError, ValueError):
    skin = offset_band

def ellipse_solid(x_start, width, height, depth):
    return (
        cq.Workplane(yz_plane(x_start))
        .ellipse(width / 2.0, height / 2.0)
        .extrude(depth, combine=False)
        .val()
    )

assembly = cq.Assembly(
    name="fuselage_section_assembly",
    metadata={"material_intent": "Aluminum alloy", "grade": "Unspecified"},
)
assembly.add(skin, name="skin", color=cq.Color(0.76, ADD_PARAM, ADD_PARAM_2))

for index, x in enumerate(ring_centers, start=1):
    name = f"frame_{index:02d}"
    x_start = x - frame_thickness / 2.0
    blank = ellipse_solid(x_start, 700.0, 600.0, frame_thickness)
    fitted_blank = one_solid(blank.intersect(inner_void), f"{name} fitted blank")
    width, height = section_spans(inner_void, x)
    opening = ellipse_solid(
        x_start - 1.0,
        width - opening_reduction,
        height - opening_reduction,
        frame_thickness + 2.0,
    )
    ring = one_solid(fitted_blank.cut(opening), name)
    assembly.add(ring, name=name, color=cq.Color(0.65, ADD_PARAM_3, ADD_PARAM_4))

result = assembly

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
