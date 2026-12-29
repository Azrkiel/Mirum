"""A whole car as solids: the body cut from its smooth skin, wheels, axles, bearings, clips, washers, screw eyes and cartridge."""
from __future__ import annotations

import cadquery as cq
import numpy as np
from smooth.skin import solid

from .car import CarSpec

X, Y, Z = cq.Vector(1, 0, 0), cq.Vector(0, 1, 0), cq.Vector(0, 0, 1)
CARTRIDGE = (18.6, 66.0)  # diameter and length of an 8 g cartridge, nominal


def _cylinder(radius, height, at, along) -> cq.Solid:
    return cq.Solid.makeCylinder(radius, height, cq.Vector(*at), along)


def _well(well: dict, side: int) -> cq.Shape:
    low = -5.0
    width, r = well['outer'] - well['inner'], well['radius']
    y0 = well['inner'] if side > 0 else -well['outer']
    box = cq.Solid.makeBox(2 * r, width, well['z'] - low, cq.Vector(well['x'] - r, y0, low))
    return box.fuse(_cylinder(r, width, (well['x'], y0, well['z']), Y))


def body(car: CarSpec) -> cq.Solid:
    h = car.hardware
    tools = [_cylinder(car.pocket_diameter / 2, car.pocket_depth + 5, (car.length - car.pocket_depth, 0, car.pocket_z), X)]
    tools += [_well(w, side) for w in car.wells() for side in (-1, 1)]
    tools.append(cq.Solid.makeBox(car.length + 20, car.groove, car.roof + 5, cq.Vector(-10, -car.groove / 2, -5)))
    for w in car.wheels()[:2]:
        half = w['body_half']
        tools.append(_cylinder(h.axle_diameter / 2 + 0.3, 2 * half + 10, (w['x'], -half - 5, w['z']), Y))
        for side in (-1, 1):  # a seat for each bearing, from outside
            y0 = half - h.bearing_width - 0.2 if side > 0 else -half - 5
            tools.append(_cylinder(h.bearing_outer / 2, h.bearing_width + 5.2, (w['x'], y0, w['z']), Y))
    made = solid(car.body).cut(*tools)
    found = made.Solids()
    if len(found) != 1 or not found[0].isValid():
        raise ValueError(f'The cuts leave {len(found)} bodies instead of one')
    return found[0]


def _turned(profile, y: float, x: float, z: float) -> cq.Solid:
    """A ring profile [(r, y), ...] turned about the axle line."""
    face = cq.Workplane('XY').polyline([(r, t) for r, t in profile]).close()
    made = face.revolve(360, (0, 0, 0), (0, 1, 0)).val()
    return made.translate(cq.Vector(x, y, z))


def wheel(w: dict, axle: float) -> cq.Solid:
    """Rim, disc and hub in one piece, the disc in the middle of the rim."""
    k = w['wheel']
    r, hub, half, disc, long = k.diameter / 2, k.hub_diameter / 2, k.width / 2, min(k.disc, k.width) / 2, min(k.hub_width, k.width) / 2
    if half - disc < 1e-6:
        outline = [(axle / 2, -half), (r, -half), (r, half), (axle / 2, half)]
    else:
        outline = [(axle / 2, -long), (hub, -long), (hub, -disc), (r - k.rim, -disc), (r - k.rim, -half), (r, -half), (r, half), (r - k.rim, half), (r - k.rim, disc),
                   (hub, disc), (hub, long), (axle / 2, long)]
        outline = [p for n, p in enumerate(outline) if n == 0 or p != outline[n - 1]]
    return _turned(outline, w['y'] * w.get('side', 1), w['x'], w['z'])


def cartridge(car: CarSpec) -> cq.Solid:
    r, length = CARTRIDGE[0] / 2, CARTRIDGE[1]
    neck = 4.0
    outline = [(0, 0)]
    outline += [(r * np.sin(a), r * (1 - np.cos(a))) for a in np.linspace(0.15, np.pi / 2, 8)]
    outline += [(r, length - 18), (r * .93, length - 14), (r * .72, length - 9.5), (neck, length - 7), (neck, length), (0, length)]
    made = cq.Workplane('XY').polyline(outline).close().revolve(360, (0, 0, 0), (0, 1, 0)).val()
    made = made.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), -90)  # its length now runs along +X
    return made.translate(cq.Vector(car.length - car.pocket_depth, 0, car.pocket_z))


def eye(car: CarSpec, x: float) -> cq.Shape:
    h = car.hardware
    r, wire = h.eye_inside / 2 + h.eye_wire / 2, h.eye_wire / 2
    ring = cq.Solid.makeTorus(r, wire, cq.Vector(x, 0, car.line_z), X)
    foot = car.line_z + r
    shank = _cylinder(wire, max(float(car.body.at(x)['bottom']), car.roof) + 6 - foot, (x, 0, foot), Z)
    return ring.fuse(shank)


def parts(car: CarSpec) -> list[tuple[str, cq.Shape]]:
    """Every solid of the car in place, by name. The cartridge is last: the rules weigh the car without it."""
    h = car.hardware
    out = [('Body', body(car))]
    for w in car.wheels()[:2]:
        name, half = w['axle'].capitalize(), w['body_half']
        reach = max(half, w['y'] + w['wheel'].width / 2)
        out.append((f'{name} axle', _cylinder(h.axle_diameter / 2, 2 * reach, (w['x'], -reach, w['z']), Y)))
        for side, label in ((-1, 'left'), (1, 'right')):
            out.append((f'{name} wheel {label}', wheel({**w, 'side': side}, h.axle_diameter)))
            y0 = half - h.bearing_width if side > 0 else -half
            ring = _cylinder(h.bearing_outer / 2, h.bearing_width, (w['x'], y0, w['z']), Y).cut(_cylinder(h.axle_diameter / 2, h.bearing_width + 2, (w['x'], y0 - 1, w['z']), Y))
            out.append((f'{name} bearing {label}', ring))
    out += [(f'Screw eye {n}', eye(car, x)) for n, x in (('front', car.eyes[0]), ('rear', car.eyes[1]))]
    out.append(('Cartridge', cartridge(car)))
    return out
