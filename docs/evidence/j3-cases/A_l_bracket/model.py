# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 50  # mm
WIDTH = 30  # mm
HEIGHT = 4  # mm
TRANSLATE_PARAM = -23  # mm
LENGTH_2 = 4  # mm
WIDTH_2 = 30  # mm
HEIGHT_2 = 50  # mm
WORKPLANE_PARAM = -26  # mm
DISTANCE = 6  # mm
PUSHPOINTS_PARAM = -15  # mm
DISTANCE_2 = 6  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

horizontal = cq.Workplane("XY").box(LENGTH, WIDTH, HEIGHT).translate((0, 0, TRANSLATE_PARAM))
vertical = cq.Workplane("XY").box(LENGTH_2, WIDTH_2, HEIGHT_2).translate((-23, 0, 0))
bracket = horizontal.union(vertical)

horizontal_bores = (
    cq.Workplane("XY", origin=(0, 0, WORKPLANE_PARAM))
    .pushPoints([(-15, 0), (15, 0)])
    .circle(3)
    .extrude(DISTANCE)
)
vertical_bores = (
    cq.Workplane("YZ", origin=(-26, 0, 0))
    .pushPoints([(0, PUSHPOINTS_PARAM), (0, 15)])
    .circle(3)
    .extrude(DISTANCE_2)
)

result = bracket.cut(horizontal_bores).cut(vertical_bores)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
