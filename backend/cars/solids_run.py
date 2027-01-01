"""What rolls, holds and stops: tyres, rims, hubs, uprights, discs, calipers, wishbones, springs, rack, half shafts. Millimetres; the right side is the left one's mirror image."""
from __future__ import annotations

import cadquery as cq
import numpy as np

from .forms import ball, box, fuse, mirrored, one, plate, ring_y, rod, vec
from .suspension import disc_middle

MM = 1e3


def tyre(t) -> cq.Shape:
    """Round the y axis, middle in the origin: bead, wall, shoulder, tread with three grooves."""
    R, r, w = t.outer / 2 * MM, t.rim / 2 * MM, t.width / 2 * MM
    bead = w * 0.90
    outside = [(r - 2, -bead), (r + 0.35 * (R - r), -w), (R - 16, -w * 0.975), (R - 5, -w * 0.90), (R - 1.2, -w * 0.78)]
    tread = []
    for y in (-0.42, 0.0, 0.42):
        tread += [(R, y * w - 6), (R - 5, y * w - 5), (R - 5, y * w + 5), (R, y * w + 6)]
    other = [(a, -b) for a, b in outside[::-1]]
    inner = [(r - 2, bead - 14), (r + 8, bead - 16), (r + 0.5 * (R - r), w - 13), (R - 15, w - 22), (R - 15, -w + 22), (r + 0.5 * (R - r), -w + 13), (r + 8, -bead + 16), (r - 2, -bead + 14)]
    return ring_y(0, 0, outside + tread + other + inner)


def rim(t, disc, spokes=9) -> cq.Shape:
    """Carbon barrel, and forked spokes that follow a dish: a flat star cut by the space between two turned surfaces."""
    r, w = t.rim / 2 * MM, t.width / 2 * MM * 0.90
    face = w * 0.80
    barrel = ring_y(0, 0, [(r - 3, -w), (r + 12, -w), (r + 12, -w + 7), (r - 3, -w + 14), (r - 9, -w * 0.4), (r - 9, w * 0.35), (r - 3, w - 14), (r + 12, w - 7), (r + 12, w), (r - 6, w), (r - 14, w - 12), (r - 15, -w * 0.4), (r - 9, -w)])
    hub = 74.0
    star = []
    for k in range(spokes):
        a = 2 * np.pi * k / spokes
        for side in (-1, 1):
            u, v = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
            b = a + side * np.pi / spokes * 0.52
            u2, v2 = np.array([np.cos(b), np.sin(b)]), np.array([-np.sin(b), np.cos(b)])
            corners = [u * (hub - 24) + v * side * 1, u * (hub - 24) + v * side * 24, u2 * (r + 2) + v2 * 10, u2 * (r + 2) - v2 * 10]
            middle = sum(corners) / 4
            corners.sort(key=lambda q: np.arctan2(*(q - middle)[::-1]))
            star.append(cq.Workplane('XZ').polyline([tuple(map(float, q)) for q in corners]).close().extrude(-2 * w).translate((0, -w, 0)).val())
    dish = ring_y(0, 0, [(20, face * 0.55), (hub, face * 0.60), (0.62 * r, face * 0.82), (r - 8, w - 15), (r - 8, w - 44), (0.62 * r, face * 0.82 - 32), (hub, face * 0.60 - 44), (20, face * 0.55 - 44)])
    arms = fuse(star).intersect(dish)
    middle = ring_y(0, 0, [(32, face * 0.55 - 46), (hub + 6, face * 0.55 - 46), (hub + 6, face * 0.62), (40, face * 0.56), (32, face * 0.56)])
    del disc
    return one(barrel.fuse(arms, middle).clean())


def corner(car, end, made, travel=0.0) -> list:
    """(name, solid, colour) for the left wheel at one end. ``made``: that end of ``suspension.design``."""
    k = 0 if end == 'front' else 1
    v, t = car.v, car.tyres[k]
    p = {n: q * MM for n, q in made['points'].items()}
    c = p['wheel'].copy()
    c[2] = t.outer / 2 * MM  # drawn round, standing on the road
    at = cq.Location(vec(c))
    disc, thick = v[f'{end}_disc'] * MM, v[f'{end}_thick'] * MM
    w = t.width / 2 * MM * 0.90
    plane = disc_middle(car, end) * MM  # the disc's middle: inside of the spokes
    out = [('tyre', tyre(t).moved(at), 'rubber'), ('rim', rim(t, disc).moved(at), 'wheel')]
    ring = ring_y(0, 0, [(disc * 0.29, -thick / 2), (disc / 2, -thick / 2), (disc / 2, thick / 2), (disc * 0.29, thick / 2)])
    holes = [cq.Solid.makeCylinder(thick * 0.27, disc * 0.60, cq.Vector(0, 0, 0), cq.Vector(np.cos(a), 0, np.sin(a))) for a in np.arange(36) * 2 * np.pi / 36]
    ring = ring.cut(*holes)
    out.append(('brake disc', one(ring).moved(cq.Location(vec(c + (0, plane, 0)))), 'disc'))
    bell = ring_y(0, 0, [(36, plane + thick / 2 + 1), (disc * 0.29 - 1, plane - thick / 2), (disc * 0.29 - 1, plane + thick / 2), (62, w * 0.80 * 0.55 - 47), (36, w * 0.80 * 0.55 - 47)])
    out.append(('disc bell', bell.moved(at), 'metal'))
    # caliper: over the disc, behind the axle in front and ahead of it at the rear; pads inside
    span = 74 if end == 'front' else 60
    mid = 0 if p['rod ball'][0] < c[0] else 180  # on the other side than the track rod
    tilt = 12 if mid else -12
    r0, r1 = disc * 0.315, min(disc / 2 + 17, t.rim / 2 * MM - 19)
    half = thick / 2 + 34
    outer = min(half, w * 0.80 * 0.72 - plane)
    block = ring_y(0, 0, [(r0, -half), (r1, -half), (r1, outer), (r0, outer), (r0, thick / 2 + 13), (disc / 2 + 5, thick / 2 + 13), (disc / 2 + 5, -thick / 2 - 13), (r0, -thick / 2 - 13)], span, 0)
    block = block.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 1, 0), 0)
    centre = block.Center()
    turned = np.degrees(np.arctan2(centre.z, centre.x))
    block = block.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 1, 0), turned - mid - tilt)
    out.append(('caliper', block.moved(cq.Location(vec(c + (0, plane, 0)))), 'gold'))
    for n, y0 in (('outer', thick / 2 + 0.6), ('inner', -thick / 2 - 11.6)):
        pad = ring_y(0, 0, [(r0 + 6, y0), (disc / 2 - 2, y0), (disc / 2 - 2, y0 + 11), (r0 + 6, y0 + 11)], span - 14)
        q = pad.Center()
        pad = pad.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 1, 0), np.degrees(np.arctan2(q.z, q.x)) - mid - tilt)
        out.append((f'brake pad, {n}', pad.moved(cq.Location(vec(c + (0, plane, 0)))), 'black'))
    # hub, nut, upright
    seat = w * 0.80 * 0.55 - 46
    hub = ring_y(0, 0, [(0, seat - 120), (24, seat - 120), (24, seat - 14), (60, seat - 14), (60, seat - 1), (31, seat - 1), (31, seat + 62), (0, seat + 62)])
    out.append(('hub', hub.moved(at), 'metal'))
    out.append(('wheel nut', cq.Workplane('XZ').polygon(6, 78).circle(31.5).extrude(-26).translate((0, seat + 48, 0)).val().moved(at), 'gold'))
    y_low = c[1] + seat - 112
    core = ring_y(0, 0, [(40.3, seat - 112), (50, seat - 112), (50, seat - 40), (40.3, seat - 40)]).moved(at)
    out.append(('wheel bearing', ring_y(0, 0, [(24.2, seat - 108), (40, seat - 108), (40, seat - 44), (24.2, seat - 44)]).moved(at), 'metal'))
    bars = []
    for name in ('lower ball', 'upper ball', 'rod ball'):
        q = p[name]
        away = np.hypot(q[0] - c[0], q[2] - c[2])
        near = 47.0 / max(away, 1.0)  # the bar begins inside the ring round the bearing
        foot = np.array([c[0] + (q[0] - c[0]) * near, y_low + 34, c[2] + (q[2] - c[2]) * near])
        bars += [rod(foot, q, 13), ball(q, 17)]
    upright = core.fuse(*bars).cut(ring_y(0, 0, [(0, seat - 200), (40.3, seat - 200), (40.3, seat + 90), (0, seat + 90)]).moved(at)).clean()
    out.append(('upright', one(upright), 'metal'))
    # wishbones, track rod, pushrod
    for wish, a, b, c_ in (('lower wishbone', 'lower front', 'lower rear', 'lower ball'), ('upper wishbone', 'upper front', 'upper rear', 'upper ball')):
        ra, rb = made['rods'][f'{a} to {c_}']['outer'] * MM / 2, made['rods'][f'{b} to {c_}']['outer'] * MM / 2
        q = p[c_]
        head = q + (0, -21, 0)
        shape = rod(p[a], head, ra).fuse(rod(p[b], head, rb), ball(head, 15), rod(p[a] - (14, 0, 0), p[a] + (14, 0, 0), ra + 5), rod(p[b] - (14, 0, 0), p[b] + (14, 0, 0), rb + 5)).cut(ball(q, 17.6)).clean()
        out.append((wish, one(shape), 'carbon'))
    q = p['rod ball']
    way = (p['rod inner'] - q) / np.linalg.norm(p['rod inner'] - q)
    out.append(('track rod', one(rod(q + way * 19, p['rod inner'], made['rods']['rod inner to rod ball']['outer'] * MM / 2)), 'metal'))
    low, high = p['push low'], p['push high']
    way = (high - low) / np.linalg.norm(high - low)
    r = made['rods']['pushrod']['outer'] * MM / 2
    out.append(('pushrod', one(rod(low + way * 26, high - way * 14, r)), 'metal'))
    # rocker with spring and damper lying along the car
    s = made['coil']
    along = 1.0 if end == 'rear' and high[0] > c[0] else -1.0  # behind a pushrod that stands behind the axle
    pivot = high + np.array([0, -52.0, -8.0])
    long = s['long'] * MM
    for drop, down in ((d, w) for d in (0, 15, 30, 45) for w in range(0, 31, 5)):  # under a low nose the damper hangs lower and points down, as far as it has to
        arm = high + np.array([along * 58.0, -46.0, 14.0 - drop])
        start = arm + np.array([along * 24.0, 0, 0])
        x = np.array([along * np.cos(np.radians(down)), 0, -np.sin(np.radians(down))])
        reach = [(start + x * k + np.array([0, q, s['across'] * MM / 2 + 10])) / MM for k in np.linspace(0, long + 46, 9) for q in (-22, 22)]
        if car.shell().depth(*np.array(reach).T).max() < 0.985:
            break
    rocker = plate([(0, 0), (1, 0), (0, 1)], 1)
    del rocker
    normal = np.cross(high - pivot, arm - pivot)
    normal = normal / np.linalg.norm(normal)
    outline = [pivot + (pivot - (high + arm) / 2) / np.linalg.norm(pivot - (high + arm) / 2) * 16, high + (high - pivot) / np.linalg.norm(high - pivot) * 12, arm + (arm - pivot) / np.linalg.norm(arm - pivot) * 12]
    face = cq.Face.makeFromWires(cq.Wire.makePolygon([vec(q - normal * 6) for q in outline], close=True))
    out.append(('rocker', cq.Solid.extrudeLinear(face, vec(normal * 12)).cut(rod(pivot - normal * 20, pivot + normal * 20, 6)), 'metal'))
    far = start + x * (long + 46)
    damper = rod(start - x * 6, start + x * (0.45 * long), 7).fuse(rod(start + x * 0.40 * long, far, s['across'] * MM / 2 - s['wire'] * MM / 2 - 3), rod(start + x * 1, start + x * 7, s['across'] * MM / 2 + s['wire'] * MM / 2), rod(start + x * (long + 7), start + x * (long + 14), s['across'] * MM / 2 + s['wire'] * MM / 2)).clean()
    out.append(('damper', one(damper), 'gold'))
    out.append(('spring', spring(start + x * 7.5, x, long - 1, s), 'spring'))
    return out


def spring(start, way, long, s) -> cq.Shape:
    wire, across, turns = s['wire'] * MM, s['across'] * MM, s['turns'] + 1.0
    long = long - wire
    helix = cq.Wire.makeHelix(long / turns, long, across / 2)
    shape = cq.Workplane('XZ', origin=(across / 2, 0, 0)).circle(wire / 2 * 0.98).sweep(cq.Workplane(helix), isFrenet=True).val()
    plane = cq.Plane(origin=vec(np.asarray(start) + np.asarray(way) * wire / 2), normal=vec(way))
    return shape.moved(plane.location)


def brackets(car, design, gear) -> list:
    """What the wishbones, track rods and rockers are screwed to: short bars from the side of the tub in front, and from the gearbox behind."""
    out = []
    tub = car.tub
    for end in ('front', 'rear'):
        p = {n: q * MM for n, q in design[end]['points'].items()}
        for side, name in ((1, 'left'), (-1, 'right')):
            wall = tub['legs'] * MM + 8 if end == 'front' else (gear['side'][1] if side > 0 else -gear['side'][0]) - 3
            for point in ('lower front', 'lower rear', 'upper front', 'upper rear'):
                q = p[point]
                if q[1] - 12 - wall < 6:
                    continue
                x, z = q[0], q[2]
                if end == 'rear':
                    x = float(np.clip(x, *(sorted((gear['start'] + 100 * gear['way'], gear['far'])) + np.array([25, -25]))))
                    z = float(np.clip(z, gear['low'] + 25, gear['high'] - 25))
                out.append((f'{end} {name} bracket, {point}', rod((x, side * wall, z), (q[0], side * (q[1] - 13), q[2]), 11), 'metal'))
    return out


def running_gear(car, design) -> list:
    out = []
    for end in ('front', 'rear'):
        for name, shape, colour in corner(car, end, design[end]):
            out += [(f'{end} left {name}', shape, colour), (f'{end} right {name}', mirrored(shape), colour)]
    # rack
    p = design['front']['points']['rod inner'] * MM
    out.append(('steering rack', rod((p[0], -p[1] + 16, p[2]), (p[0], p[1] - 16, p[2]), 17).fuse(rod((p[0], 60, p[2]), (p[0], min(p[1] - 30, 260), p[2]), 32)).clean(), 'metal'))
    for end in ('front', 'rear'):
        q = design[end]['points']['push high'] * MM
        r = 11
        a = np.array([q[0] + (58 if end == 'front' else -58) * 0.2, q[1] - 120, q[2] + 38])
        if end == 'front' and 'front_engine' in car.at:  # behind the engine
            a[0] = max(a[0], car.at['front_engine'][1] * MM + 45)
        shell, steps = car.shell(), np.arange(0, 90, 6.0)  # under a low tail it hangs lower
        under = shell.depth(np.full(len(steps), a[0] / MM), np.full(len(steps), (a[1] + 6) / MM), (a[2] - steps + r + 6) / MM) < 0.99
        a[2] -= steps[int(np.argmax(under))] if under.any() else 0.0
        out.append((f'{end} roll bar', rod((a[0], -a[1], a[2]), a, r), 'metal'))
    # half shafts
    drive = [('rear', 1)] + ([('front', 0)] if car.plan.drive == 'all' or car.electric.get('front') else [])
    for end, k in drive:
        t = car.tyres[k]
        x, z = car.at[end] * MM, t.outer / 2 * MM
        y1 = car.tracks[k] / 2 * MM + t.width / 2 * MM * 0.90 * 0.80 * 0.55 - 46 - 121
        y0 = 178 if end == 'rear' else 120
        if y1 - y0 < 60:
            y0 = y1 - 60
        s = rod((x, y0 + 40, z), (x, y1 - 40, z), 14).fuse(rod((x, y0, z), (x, y0 + 52, z), 44), rod((x, y1 - 48, z), (x, y1, z), 40)).clean()
        out += [(f'{end} left half shaft', s, 'metal'), (f'{end} right half shaft', mirrored(s), 'metal')]
    return out


__all__ = ['box', 'brackets', 'running_gear']
