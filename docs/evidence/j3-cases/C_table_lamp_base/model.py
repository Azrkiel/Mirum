import cadquery as cq

height = 100.0
waist_z = 70.0
waist_radius = 17.5
floor_radius = 40.0
top_radius = 25.0

b = (7.5 / 900.0 - 22.5 / 4900.0) / 100.0
a = 7.5 / 900.0 - 30.0 * b

def radial_slope(z):
    h = z - waist_z
    return 2.0 * a * h + 3.0 * b * h * h

def cubic_span(z0, r0, z1, r1):
    span = (z1 - z0) / 3.0
    return [
        (r0 + span * radial_slope(z0), z0 + span),
        (r1 - span * radial_slope(z1), z1 - span),
        (r1, z1),
    ]

result = (
    cq.Workplane("XZ")
    .moveTo(0.0, 0.0)
    .lineTo(floor_radius, 0.0)
    .bezier(cubic_span(0.0, floor_radius, height, top_radius), includeCurrent=True)
    .lineTo(0.0, height)
    .close()
    .revolve(360.0, (0.0, 0.0), (0.0, 1.0), clean=False)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
