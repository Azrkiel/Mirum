# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
WORKPLANE_PARAM = -30  # mm
OFFSET = 30  # mm
OFFSET_2 = 30  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from math import cos, sin, tau

def flower_profile(diameter, samples=120):
    points = []
    for i in range(samples):
        theta = tau * i / samples
        radius = (diameter / 2.0) * (0.88 + 0.12 * cos(3.0 * theta))
        points.append((radius * cos(theta), radius * sin(theta)))
    return points

parameters = [i / 120 for i in range(121)]

result = (
    cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM))
    .spline(flower_profile(35.0), periodic=True, parameters=parameters, makeWire=True)
    .workplane(offset=OFFSET)
    .spline(flower_profile(45.0), periodic=True, parameters=parameters, makeWire=True)
    .workplane(offset=OFFSET_2)
    .spline(flower_profile(35.0), periodic=True, parameters=parameters, makeWire=True)
    .loft(ruled=False, combine=False)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
