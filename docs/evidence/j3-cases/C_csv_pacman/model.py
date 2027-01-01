# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
RADIUS = 15  # mm
PLANE_PARAM = 16  # mm
DISTANCE = 32  # mm
WORKPLANE_PARAM = 15  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
import math

body = cq.Workplane("XY").sphere(RADIUS)

wedge_height = 20.0 * math.tan(math.radians(30.0))
mouth_plane = cq.Plane(origin=(0.0, PLANE_PARAM, 0.0),
    xDir=(1.0, 0.0, 0.0),
    normal=(0.0, -1.0, 0.0),
)
cutter = (
    cq.Workplane(mouth_plane)
    .polyline([(0.0, 0.0), (20.0, -wedge_height), (20.0, wedge_height)])
    .close()
    .extrude(DISTANCE)
)

eye = cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM)).sphere(2.0)
result = body.cut(cutter).union(eye)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
