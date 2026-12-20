import cadquery as cq

axial_span = 250.0
lip_station = 15.0
throat_station = 85.0
fan_station = axial_span

highlight_radius = 150.0
lip_radius = 15.0
inner_lip_radius = highlight_radius - lip_radius
outer_lip_radius = highlight_radius + lip_radius
throat_radius = 120.0
fan_radius = 130.0
wall_thickness = 12.0

def z(station):
    return station - axial_span / 2.0

def cubic_to(profile, s0, r0, s1, r1):
    ds = s1 - s0
    return profile.bezier(
        [
            (r0, z(s0 + ds / 3.0)),
            (r1, z(s1 - ds / 3.0)),
            (r1, z(s1)),
        ],
        includeCurrent=True,
    )

outer_throat_radius = throat_radius + wall_thickness
outer_fan_radius = fan_radius + wall_thickness

section = cq.Workplane("XZ").moveTo(inner_lip_radius, z(lip_station))
section = cubic_to(section, lip_station, inner_lip_radius, throat_station, throat_radius)
section = cubic_to(section, throat_station, throat_radius, fan_station, fan_radius)
section = section.lineTo(outer_fan_radius, z(fan_station))
section = cubic_to(section, fan_station, outer_fan_radius, throat_station, outer_throat_radius)
section = cubic_to(section, throat_station, outer_throat_radius, lip_station, outer_lip_radius)
section = section.threePointArc(
    (highlight_radius, z(0.0)),
    (inner_lip_radius, z(lip_station)),
).close()

result = section.revolve(360.0, (0.0, 0.0), (0.0, 1.0))

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
