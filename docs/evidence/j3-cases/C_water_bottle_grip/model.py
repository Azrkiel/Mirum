# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
WORKPLANE_PARAM = -50  # mm
OFFSET = 25  # mm
OFFSET_2 = 25  # mm
OFFSET_3 = 25  # mm
OFFSET_4 = 25  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from math import cos, sin, tau

samples = 144
angles = [tau * i / samples for i in range(samples + 1)]

def grip_section(h):
    scale = 13.0 + 2.0 * ((h - 50.0) / 50.0) ** 2
    points = []
    for theta in angles[:-1]:
        radius = scale * (0.94 + 0.06 * cos(3.0 * theta))
        points.append((radius * cos(theta), radius * sin(theta)))
    return points

result = (
    cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM))
    .spline(grip_section(0.0), parameters=angles, periodic=True, makeWire=True)
    .workplane(offset=OFFSET, centerOption="ProjectedOrigin")
    .spline(grip_section(25.0), parameters=angles, periodic=True, makeWire=True)
    .workplane(offset=OFFSET_2, centerOption="ProjectedOrigin")
    .spline(grip_section(50.0), parameters=angles, periodic=True, makeWire=True)
    .workplane(offset=OFFSET_3, centerOption="ProjectedOrigin")
    .spline(grip_section(75.0), parameters=angles, periodic=True, makeWire=True)
    .workplane(offset=OFFSET_4, centerOption="ProjectedOrigin")
    .spline(grip_section(100.0), parameters=angles, periodic=True, makeWire=True)
    .loft(ruled=False)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
