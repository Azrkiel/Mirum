"""What everything hangs on, and what fills the car: tub, crash tubes, frames, seats, controls, radiators, tanks, pipes, exhaust, battery, relays and wires. Millimetres.

Tub, crash tubes and frames follow the sums. Radiators, tanks and battery have the size that the sums ask for and are packed into the free room by a small search. Seats, dash and pedals are plain stand-ins."""
from __future__ import annotations

import cadquery as cq
import numpy as np

from .crash import FRONT, REAR
from .forms import ball, bent, box, fuse, loft, mirrored, one, plate, rod
from .route import Room
from .drawn import Placed
from .solids_power import engine, gearbox, place, turbo

MM = 1e3
TUBE = 38.0  # mm: half the width of the tube round a shaft along the car


def _points(middle, long, high, thick, turn, lean) -> np.ndarray:
    """Points all through a flat box that stands ``turn`` degrees out of the car's line and leans ``lean`` degrees."""
    a, b = np.radians(turn), np.radians(lean)
    n = [max(int(np.ceil(q / 18)) + 1, 2) for q in (long, thick, high)]
    g = np.stack(np.meshgrid(*(np.linspace(-q / 2, q / 2, k) for q, k in zip((long, thick, high), n)), indexing='ij'), -1).reshape(-1, 3)
    g = np.stack([g[:, 0], g[:, 1] * np.cos(b) - g[:, 2] * np.sin(b), g[:, 1] * np.sin(b) + g[:, 2] * np.cos(b)], -1)
    return np.stack([g[:, 0] * np.cos(a) - g[:, 1] * np.sin(a), g[:, 0] * np.sin(a) + g[:, 1] * np.cos(a), g[:, 2]], -1) + np.asarray(middle, float)


def pack(room: Room, area: float, thick: float, seed: int, x_span, side=1, *, tries=9000) -> dict | None:
    """A place on one side for a cooler of ``area`` m2, as far out as there is room."""
    rng = np.random.default_rng(seed)
    best, found = 1e9, None
    low, small = room.car.v['ride'] * MM, min(np.sqrt(area / 0.05), 1.0)  # a small cooler may be shorter and lower than the large ones are
    for _ in range(tries):
        long = rng.uniform(220 * small, 950)
        high = area * 1e6 / long
        if not 160 * small < high < 680:
            continue
        x, turn, lean = rng.uniform(*x_span), rng.uniform(-60, 60), rng.uniform(-40, 40)
        z, y = low + 30 + 0.5 * high * rng.uniform(0.85, 1.5), side * rng.uniform(280, 950)
        cost = -0.4 * abs(y) + 0.15 * abs(turn) + 0.2 * abs(lean) + 0.03 * z
        if cost > best:
            continue
        g = _points((x, y, z), long, high, thick + 16, turn, lean)
        if not room.fits(g[::17]) or not room.fits(g):
            continue
        if room.car.shell().depth(g[:, 0] / MM, g[:, 1] / MM, g[:, 2] / MM).max() > 0.99:  # the cells of the room are coarser than a corner that touches the skin
            continue
        best, found = cost, {'at': (x, y, z), 'long': long, 'high': high, 'turn': turn, 'lean': lean, 'thick': thick, 'corners': g}
    return found


def cooler(spot: dict) -> cq.Shape:
    """Core with fins, and a tank at both ends."""
    long, high, thick = spot['long'], spot['high'], spot['thick']
    w = cq.Workplane('XY').box(long - 70, thick * 0.80, high)
    fins = cq.Workplane('XY').pushPoints([(x, 0) for x in np.arange(-long / 2 + 45, long / 2 - 40, 14.0)]).box(3.0, thick, high * 0.985, combine=False)
    tanks = cq.Workplane('XY').pushPoints([(-long / 2 + 20, 0), (long / 2 - 20, 0)]).box(40, thick * 1.04, high, combine=False)
    s = one(w.union(fins).union(tanks).val())
    return s.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), spot['lean']).rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), spot['turn']).moved(cq.Location(cq.Vector(*map(float, spot['at']))))


def tub(car) -> list:
    """The walls of ``shells.panels`` with their real thickness, as one piece; and what stands on it."""
    from .shells import panels
    from .strength import THICK
    t = THICK * MM + 2 * car.v['ply']
    solids = []
    for axis, at, a, b, _ in panels(car):
        q = [None] * 3
        others = [k for k in range(3) if k != axis]
        q[axis] = (at * MM - t / 2, at * MM + t / 2)
        for k, r in zip(others, (a, b)):
            q[k] = (r[0] * MM - t / 2, r[1] * MM + t / 2)
        if q[0][1] - q[0][0] > 1 and q[1][1] - q[1][0] > 1 and q[2][1] - q[2][0] > 1:
            solids.append(box(*q))
    whole = one(fuse(solids))
    # the upper corners of the wall behind the seats are cut off as far as the roof asks for it
    shell, (x, half, top) = car.shell(), (car.at['wall'] * MM, car.tub['half'] * MM + t / 2, whole.BoundingBox().zmax)
    size = 0.0
    while size < 260 and shell.depth((x + 12) / MM, np.array([half - size, half]) / MM, np.array([top, top - size]) / MM).max() > 0.97:
        size += 20
    if size:
        for s in (-1, 1):
            whole = whole.cut(cq.Workplane('YZ', origin=(x - 40, 0, 0)).polyline([(s * (half - size), top + 1), (s * (half + 1), top + 1), (s * (half + 1), top - size)]).close().extrude(80).val())
    return [('carbon tub', one(whole), 'tub')]


def frames(car, room: Room, gear: dict) -> list:
    """Roll hoop with roof bars, crash tubes with their beams in front and behind, and the tubes that carry engine and rear wheels."""
    a, v, t = car.at, car.v, car.tub
    out = []
    wall, z0 = a['wall'] * MM, a['floor'] * MM
    half = t['half'] * MM
    # hoop: up from the sills behind the heads, along the inside of the roof
    x = wall + 14
    top = min(a['top'] * MM + 38, 1e9)
    for _ in range(60):
        if room.deep([(x, 0, top + 26), (x, half * 0.40, top + 20)]).max() < 0.99:
            break
        top -= 5
    foot = z0 + v['sill'] * MM
    points = [(x, half - 10, foot)]
    for h, w in ((0.45, 1.0), (0.80, 0.80), (1.0, 0.42)):
        z = foot + (top - foot) * h
        points.append((x, min(half * w, max(room.wide(x, z) - 22, 120)), z))
    hoop = points + [(p[0], -p[1], p[2]) for p in points[::-1]]
    of = 'carbon' if car.plan.carbon else 'steel'
    out.append(('roll hoop', bent(hoop, 22, 90), of))
    canopy = car.shell().canopy
    front = (canopy.start + 0.26 * (canopy.peak - canopy.start)) * MM
    ps = [(x + 4, points[2][1], points[2][2])]
    for k in np.linspace(0.15, 1.0, 5):
        xx = x + (front - x) * k
        roof = car.shell().section(car.shell().s_of(np.array([xx])), 121)
        yy, zz = roof[0][0], roof[1][0]
        want = 0.70 * float(canopy.half * MM) * (1 - 0.30 * k)
        upper = np.argmax(yy)
        z = float(np.interp(-want, -yy[upper:], zz[upper:])) - 34
        ps.append((xx, want, z))
    bar = bent(ps, 15, 600)
    out += [('roof bar, left', bar, 'tub'), ('roof bar, right', mirrored(bar), 'tub')]
    # in front: two tubes and a beam, a frame for the front suspension on the tub's front wall
    legs = t['legs'] * MM
    aside = max(0.62 * legs, min(car.card['width'] / 2 * MM + 68, legs - 58)) if car.plan.place in ('front', 'both') else 0.62 * legs  # past an engine in front
    x0 = (a['feet'] - 0.06) * MM
    nose = 0.0
    beam_z = z0 + 130
    beam_x = 60.0
    while room.deep([(beam_x - 26, aside + 40, beam_z + 45), (beam_x - 26, aside + 40, beam_z - 45), (beam_x - 26, 0, beam_z + 45)]).max() > 0.95 and beam_x < x0 - 120:
        beam_x += 8
    del nose
    for s, name in ((1, 'left'), (-1, 'right')):
        y = s * aside
        (w0, h0), (w1, h1) = ([q * MM / 2 for q in size] for size in FRONT)
        thick = car.crash['front_wall'] * MM
        tube = loft([[(x0 - 2, y + p * w0, beam_z + q * h0) for p, q in ((-1, -1), (1, -1), (1, 1), (-1, 1))], [(beam_x + 14, y + p * w1, beam_z + q * h1) for p, q in ((-1, -1), (1, -1), (1, 1), (-1, 1))]])
        core = loft([[(x0 - 1, y + p * (w0 - thick), beam_z + q * (h0 - thick)) for p, q in ((-1, -1), (1, -1), (1, 1), (-1, 1))], [(beam_x + 13, y + p * (w1 - thick), beam_z + q * (h1 - thick)) for p, q in ((-1, -1), (1, -1), (1, 1), (-1, 1))]])
        out.append((f'front crash tube, {name}', one(tube.cut(core)), 'carbon'))
    wide = min(aside + 120, room.wide(beam_x - 20, beam_z + 40, margin=10), room.wide(beam_x - 20, beam_z - 40, margin=10))
    out.append(('front bumper beam', box((beam_x - 14, beam_x + 14), (-max(wide, 80), max(wide, 80)), (beam_z - 42, beam_z + 42), 6), 'metal'))
    # behind: tubes from the wall past the engine to the gearbox, and a crash tube to the tail
    gx = sorted((gear['start'], gear['far']))
    zc = (gear['low'] + gear['high']) / 2
    y_box = 100.0
    out_w = max(car.at['engine_wide'] / 2 * MM - 60, 235) if car.plan.place in ('middle', 'pair', 'both') else 260
    for s, name in ((1, 'left'), (-1, 'right')):
        for k, (z_a, z_b) in enumerate(((z0 + 0.66 * 740, gear['high'] - 20), (z0 + 40, gear['low'] + 24))):
            start = (wall + 14, s * (half - (40 if k == 0 else 8)), z_a)
            past = (a['tank'][1] * MM + 60, start[1], z_a) if car.plan.place != 'rear' else (wall + 40, start[1], z_a)
            ways = []
            tries = [(up, 0.0, 0.0) for up in ((0, 45, 90, -35) if k else (0, -15, 15, -30, 30))]
            if gear.get('drawn'):  # past turbochargers and pipes as they really are
                tries = [(up, wide, on) for up in range(-120, 181, 20) for wide in range(-40, 221, 20) for on in (0.0, 120.0, 240.0)]
            for up, wide, on in tries:  # the lower tubes pass over the wishbones or under them, the upper ones past the springs, wherever there is most room
                mid = (gx[0] - 20 + on if car.plan.place != 'rear' else gx[0] + 40, s * (out_w + wide), (z_a + z_b) / 2 + up)
                end = (min(a['rear'] * MM - 60, gx[1] - 60), s * (y_box + 22), z_b + (up if not gear.get('drawn') else float(np.clip(up, -30, 60))))
                p = np.concatenate([np.linspace(past, mid, 25), np.linspace(mid, end, 40)[:-12]])
                around = np.concatenate([p + (0, dy, dz) for dy, dz in ((0, 16), (0, -16), (16, 0), (-16, 0))])
                ways.append((int(room.blocked(around).sum()), abs(up) + 0.5 * abs(wide) + 0.1 * on, mid, end))
            _, _, mid, end = min(ways)
            out.append((f'rear frame, {"upper" if k == 0 else "lower"} {name}', bent([start, past, mid, end], 20 if car.plan.carbon else 15, 70), of))
    last = max(gx[1], a.get('rear_engine', (0, 0))[1] * MM)
    end = a['end'] * MM - 70
    low = car.floor_at(a['end']) * MM
    zb = float(max(zc, low + 90))
    places = np.arange(low + 60, zb + 200, 5.0)  # a flat tail has room for the tubes only lower down, or higher up
    around = np.array([(x, y, z) for x in np.linspace(max(last + 20, end - 160), end, 3) for y in (0, 142) for z in (-54, 54)])
    fits = [z for z in places if room.deep(around + (0, 0, z)).max() < 0.985]
    zb = float(min(fits, key=lambda z: abs(z - zb), default=zb))
    if end - last > 60:
        for s, name in ((1, 'left'), (-1, 'right')):
            (w, h), thick = [q * MM / 2 for q in REAR], car.crash['rear_wall'] * MM
            out.append((f'rear crash tube, {name}', box((last + 2, end - 14), (s * 95 - w, s * 95 + w), (zb - h, zb + h)).cut(box((last - 9, end), (s * 95 - w + thick, s * 95 + w - thick), (zb - h + thick, zb + h - thick))), 'carbon'))
    w = min(room.wide(end, zb + 45), room.wide(end, zb - 45), 480)
    out.append(('rear bumper beam', box((end - 13, end + 13), (-w, w), (zb - 45, zb + 45), 6), 'metal'))
    return out


def cabin(car, room: Room) -> list:
    """Two seats, wheel with column, pedals, a bar with a screen. Stand-ins of the right size in the right place."""
    from .car import ALONE, BACK, SIDE, SPINE
    a, v = car.at, car.v
    out = []
    lean = np.radians(v['lean'])
    for n, name in enumerate(('driver', 'passenger')[:1 if car.plan.seats == ALONE else 2]):
        y = 0.0 if car.plan.narrow else (SIDE[car.plan.seats] if n == 0 else -SIDE[car.plan.seats]) * MM
        dx = (0.0 if n == 0 else BACK[car.plan.seats]) * MM
        hip, z = a['hip'] * MM + dx, a['floor'] * MM
        up = np.array([np.sin(lean), np.cos(lean)])
        across = np.array([up[1], -up[0]])  # behind the back
        line = [np.array([hip - 330, z + 125]), np.array([hip - 150, z + 62]), np.array([hip + 40, z + 40])]
        for k in np.linspace(0.12, 1.0, 5):
            line.append(np.array([hip, z + 100]) + up * SPINE * MM * k + across * 72)
        head = np.array([a['head'] * MM + dx + 0.6 * 155 + 40, a['eyes'] * MM - 10])
        line += [head]
        sections = []
        for k, p in enumerate(line):
            w = np.interp(k, [0, 2, 5, 7, 8], [205, 225, 235, 190, 110])
            tan = line[min(k + 1, len(line) - 1)] - line[max(k - 1, 0)]
            tan = tan / np.linalg.norm(tan)
            nor = np.array([-tan[1], tan[0]])
            if nor[1] < 0:
                nor = -nor
            wing = np.interp(k, [0, 2, 5, 7, 8], [40, 85, 95, 45, 20])
            outline = [(-w, wing), (-w * 0.80, 0), (w * 0.80, 0), (w, wing), (w - 9, wing + 4), (w * 0.80 - 5, 9), (-w * 0.80 + 5, 9), (-w + 9, wing + 4)]
            sections.append([(p[0] + nor[0] * q, y + s, p[1] + nor[1] * q) for s, q in outline])
        out.append((f'seat, {name}', loft(sections), 'seat'))
    y = 0.0 if car.plan.narrow else SIDE[car.plan.seats] * MM
    lean_wheel = np.radians(24)
    c = np.array([a['hip'] * MM - 395, y, a['floor'] * MM + 455.0])
    rim = c + 158 * np.array([-np.sin(lean_wheel), 0, np.cos(lean_wheel)])
    skin = car.shell().section(car.shell().s_of(np.array([rim[0]])), 121)
    upper = int(np.argmax(skin[0][0]))
    c[2] -= max(rim[2] + 15 + 64 - float(np.interp(-abs(y) - 60, -skin[0][0][upper:], skin[1][0][upper:])), 0)  # the roof bar passes between it and the skin
    way = np.array([-np.cos(lean_wheel), 0, -np.sin(lean_wheel)])
    ring = cq.Solid.makeTorus(158, 15, cq.Vector(*map(float, c)), cq.Vector(*map(float, way)))
    side = np.array([0, 1.0, 0])
    bars = [rod(c - side * 152, c + side * 152, 11), rod(c - way * 14, c + way * 26, 42)]
    out.append(('steering wheel', one(ring.fuse(*bars)), 'black'))
    rack = np.array([(a['front'] + a['rack']) * MM, y * 0.75, a['floor'] * MM + 215.0 + a['rack_up'] * MM])
    mid = c + way * 330
    out.append(('steering column', bent([c + way * 28, mid, rack + (60, 0, 30)], 11, 40), 'metal'))
    out.append(('dash with its bar', loft([[(c[0] - 150 + dx, yy, c[2] + dz) for dx, dz in ((-147, 38), (-138, 17), (-18, -23), (-2, -20), (10, 20), (18, 55), (8, 62), (-112, 90), (-133, 88))] for yy in (-_side_room(car), _side_room(car))]), 'black'))
    high = 178.0
    while high > 60 and room.deep([(c[0] - 128, y + s * 145, c[2] + high) for s in (-1, 1)]).max() > 0.86:  # under the windscreen and the bars along it
        high -= 6
    out.append(('screen', box((c[0] - 128, c[0] - 118), (y - 145, y + 145), (c[2] + high - 90, c[2] + high)), 'glass'))
    for k, (name, dy, w) in enumerate((('brake pedal', 35, 34), ('throttle pedal', -75, 24))):
        x, z = a['feet'] * MM + 45, a['floor'] * MM
        out.append((name, plate([(x, z + 40), (x + 10, z + 40), (x + 30, z + 235), (x + 18, z + 238)], 2 * w, at=y + dy - w), 'metal'))
    return out


def _side_room(car):
    from .car import SIDE
    return (SIDE[car.plan.seats] + 0.235) * MM


def heart(car, room: Room, reductions) -> tuple[list, dict]:
    """Engines and gearbox in their places."""
    a, out, ports = car.at, [], []
    made, gear = gearbox(car, reductions)
    out += made
    drawn, ends = engine(car.card)
    real = (car.card.get('drawn') or {}).get('cubes')
    if real:  # its pipes are drawn with it
        drawn, ends = [q for q in drawn if not q[0].startswith(('inlet box', 'exhaust manifold', 'case of the cam'))], []
    for key in ('front_engine', 'rear_engine'):
        if key not in a:
            continue
        sides = (car.at['engine_wide'] / 4 * MM + 12, -car.at['engine_wide'] / 4 * MM - 12) if car.plan.place == 'pair' else (0.0,)
        for y in sides:
            where = place(car, key, y)
            tag = '' if car.plan.engines == 1 else f'{"left " if y > 0 else "right " if y < 0 else key.split("_")[0] + " "}'
            out += [(f'{tag}engine, {n}', s.moved(where), 'carbon' if car.plan.carbon and n.startswith('cam cover') else c) for n, s, c in drawn]
            m = np.array(where.toTuple()[0]), 1 if (a['gearbox'][0] + a['gearbox'][1]) / 2 > sum(a[key]) / 2 or key == 'front_engine' else -1
            turn = np.array([[0, 0, m[1]], [m[1], 0, 0], [0, 1, 0]], float)
            ports += [(tag, kind, turn @ p + m[0], turn @ w) for kind, p, w in ends]
            if real:
                gear['drawn'] = Placed(car.card['drawn'], turn, m[0])
                gear['drawn'].take(room)
    gear['ports'] = ports
    if car.plan.place == 'front':  # the engine's power runs back through the tunnel, in a tube that keeps its shaft from whipping
        ends = np.array([[a['front_engine'][1] * MM + 4, 0, a['shaft'] * MM], [gear['start'] - 2, 0, gear['crank']]])
        way = ends[1] - ends[0]
        out.append(('tube of the shaft along the car', rod(ends[0], ends[1], TUBE, TUBE - 3), 'carbon'))
        out.append(('shaft along the car', rod(ends[0] + way * 0.01, ends[1] - way * 0.01, 22, 18), 'steel'))
        out += [(f'bearing of the shaft along the car, {k + 1}', rod(ends[0] + way * q - way / np.linalg.norm(way) * 7, ends[0] + way * q + way / np.linalg.norm(way) * 7, TUBE - 3.5, 22.5), 'metal') for k, q in enumerate((0.03, 0.27, 0.50, 0.73, 0.97))]
    return out, gear


__all__ = ['Room', 'ball', 'cabin', 'cooler', 'frames', 'heart', 'mirrored', 'pack', 'tub', 'turbo']
