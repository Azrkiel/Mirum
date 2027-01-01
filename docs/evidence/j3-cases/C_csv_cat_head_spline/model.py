import cadquery as cq
from math import asin, degrees

def ellipsoid(rx, ry, rz, center, bottom_z=None):
    lower_latitude = -90 if bottom_z is None else degrees(
        asin((bottom_z - center[2]) / rz)
    )
    patches = []
    for lat_start, lat_end in ((lower_latitude, 0), (0, 90)):
        for azimuth in (0, 90, 180, 270):
            sector = cq.Solid.makeSphere(
                1.0,
                angleDegrees1=lat_start,
                angleDegrees2=lat_end,
                angleDegrees3=90,
            )
            if azimuth:
                sector = sector.rotate((0, 0, 0), (0, 0, 1), azimuth)
            for face in sector.Faces():
                if face.geomType() == "SPHERE":
                    patches.append(face)
                elif bottom_z is not None and lat_start == lower_latitude:
                    base_height = (bottom_z - center[2]) / rz
                    if abs(face.Center().z - base_height) < 1e-8:
                        patches.append(face)

    sphere = cq.Solid.makeSolid(cq.Shell.makeShell(patches))
    scale = cq.Matrix([
        [rx, 0, 0, 0],
        [0, ry, 0, 0],
        [0, 0, rz, 0],
    ])
    solid = sphere.transformGeometry(scale).translate(cq.Vector(*center))
    return cq.Workplane("XY").newObject([solid])

def require_single_solid(part):
    solids = part.solids().vals()
    if len(solids) != 1 or solids[0].Volume() <= 0 or not solids[0].isValid():
        raise ValueError("Expected one valid connected solid.")
    return solids[0]

head = ellipsoid(75, 100, 85, (0, -10, -27), bottom_z=-110)
snout = ellipsoid(45, 27, 27, (0, 83, -49))
body = head.union(snout)

for side in (1, -1):
    ear_wire = cq.Wire.makePolygon(
        [
            cq.Vector(side * 26, 5, 18),
            cq.Vector(side * 64, 5, 18),
            cq.Vector(side * 53, 5, 110),
        ],
        close=True,
    )
    ear = cq.Solid.extrudeLinear(ear_wire, [], cq.Vector(0, -30, 0))
    body = body.union(ear)

require_single_solid(body)

for x in (-31, 31):
    eye_wire = cq.Workplane("XZ", origin=(x, 120, 1)).ellipse(11.5, 8).val()
    eye_tool = cq.Solid.extrudeLinear(eye_wire, [], cq.Vector(0, -60, 0))
    body = body.cut(eye_tool)

solid = require_single_solid(body)
result = cq.Workplane("XY").newObject([solid])