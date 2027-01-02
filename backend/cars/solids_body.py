"""The outside of the finished car as solids: shell, doors, glass, lamps, grilles, wing, fin, floor.

The skin is one surface with continuous curvature. A second one inside it, 2.5 mm deeper, makes it a shell; doors, windows, covers and lamps are cut out of that shell along gaps, so every panel is a piece of the
same surface."""
from __future__ import annotations

import cadquery as cq
import numpy as np

from .air import walled
from .car import BUMP
from .forms import box, loft, mirrored, one, plate, rod, vec, wing_section

THICK = 2.5  # mm of carbon
SLIT = 3.0  # mm between two panels
ALONG, AROUND = 161, 73


class _Net:
    """What ``smooth.skin`` asks of a body, from points that are already there."""
    def __init__(self, points):
        self.points, self.round_nose, self.round_tail = points, True, False
        self.length = float(points[-1, 0, 0])

    def grid(self, along, around, s=None):
        return self.points


def inward(points, deep):
    """The grid of the skin ``deep`` mm further in."""
    du, dv = np.gradient(points, axis=0), np.gradient(points, axis=1)
    normal = np.cross(du, dv)
    normal[:, 0], normal[:, -1] = normal[:, 1] * [1, 0, 1], normal[:, -2] * [1, 0, 1]
    size = np.linalg.norm(normal, axis=-1, keepdims=True)
    normal = normal / np.maximum(size, 1e-9)
    middle = points[len(points) // 2].mean(axis=0) * [1, 0, 1]
    if ((points[len(points) // 2] - middle) * normal[len(points) // 2]).sum() < 0:
        normal = -normal
    out = points - normal * deep
    out[..., 1] = np.maximum(out[..., 1], 0)
    out[:, 0, 1] = out[:, -1, 1] = 0.0
    out[-1, :, 0] = points[-1, 0, 0] + 5.0  # the shell is open at the tail
    out[0] = points[0, 0] + [deep * 1.2, 0, 0]
    # near the tip the rows of points lie close together: move them back in a smooth way
    return out


def skins(car, along=ALONG, around=AROUND):
    """(outer body, inner body) as closed solids."""
    from smooth import skin
    points = car.shell().grid(along, around, rays=361)
    outer = skin.solid(_Net(points), along, around)
    inner = skin.solid(_Net(inward(points, THICK)), along, around)
    return outer, inner


def arch(car, end, outer=True):
    """What a wheel takes out of the shell: a drum round the axle, open to the side and below. Above the axle the skin stays whole over the inner half of the tyre, which has its room under there (``judge.swept``)."""
    k = 0 if end == 'front' else 1
    t, x = car.tyres[k], car.at[end] * 1e3
    r = (t.outer / 2 + 0.030) * 1e3
    y0 = (car.tracks[k] / 2 - t.width / 2 - (0.10 if end == 'front' else 0.035)) * 1e3
    z0, middle = (t.outer / 2 + 0.012) * 1e3, car.tracks[k] / 2 * 1e3
    drum = cq.Workplane('XZ', origin=(x, 0, z0)).circle(r).extrude(-1400).translate((0, y0, 0)).val()
    rise = (BUMP + 0.010) * 1e3 - (z0 + r - t.outer * 1e3)  # at its stop the tyre still has a centimetre to the edge of the opening
    low = drum.intersect(box((x - 2 * r, x + 2 * r), (0, 2000), (z0 - 2 * r, z0)))
    side = drum.fuse(drum.translate(cq.Vector(0, 0, rise))).intersect(box((x - 2 * r, x + 2 * r), (middle, 2000), (z0 - 2 * r, z0 + 2 * r)))
    return low.fuse(side).clean()


def body(car) -> list:
    """(name, solid, colour) of every panel."""
    from .car import SIDE
    a, v = car.at, car.v
    outer, inner = skins(car)
    shell = car.shell()
    whole = outer.cut(inner)
    out = []
    big = 4000.0
    # ---- wheels
    for end in ('front', 'rear'):
        drum = arch(car, end)
        whole = whole.cut(drum, mirrored(drum))
    # ---- windows: pieces of the shell inside outlines seen from the side and from above
    c = shell.canopy
    mm = 1e3
    h = lambda x: {k: float(q) * mm for k, q in shell.hull(np.array([x / mm])).items()}  # noqa: E731
    top = a['top'] * mm
    start, peak = c.start * mm, c.peak * mm
    half = c.half * mm
    end_glass = min(a['wall'] * mm + 40, c.end * mm - 150)
    low = lambda x: h(x)['top'] + 18  # noqa: E731
    x0 = start + 0.30 * (peak - start)
    x1 = peak - 0.10 * (peak - start)
    screen = cq.Workplane('XY').polyline([(x0, 0), (x0 + 60, half * 0.60), (x0 + 0.62 * (x1 - x0), half * 0.98), (x1, half * 0.80), (x1 - 25, 0), (x1, -half * 0.80), (x0 + 0.62 * (x1 - x0), -half * 0.98), (x0 + 60, -half * 0.60)]).close().extrude(big).val()
    screen = screen.intersect(box((x0 - 10, x1 + 10), (-big, big), (low(x0) - 25, big)))
    sill = lambda x: h(x)['top'] + 8  # noqa: E731
    s0, s1 = x0 + 0.60 * (x1 - x0), end_glass
    ridge = lambda x: float(np.interp(x, [s0, peak, s1], [sill(s0) + 40, top * 0.965, max(sill(s1) + 70, top * 0.83)]))  # noqa: E731
    line = [(s0 + 70, sill(s0) + 12)] + [(x, sill(x)) for x in np.linspace(s0 + 130, s1 - 60, 5)] + [(s1, sill(s1) + 40)] + [(x, ridge(x)) for x in np.linspace(s1 - 40, s0 + 260, 6)]
    side = plate(line, big, at=half * 0.55)
    glass = []
    windows = [('windscreen', screen), ('side window, left', side), ('side window, right', mirrored(side))]
    for name, tool in windows:
        try:
            piece = one(whole.intersect(tool))
        except ValueError:
            continue
        glass.append((name, piece, 'glass'))
    keep = [(n, _gap(t)) for n, t in windows]
    for _, tool in keep:
        whole = whole.cut(tool)
    # ---- doors: from the sill up to the roof, between the front wheel and the wall behind the seats
    f, r = car.tyres
    d0 = max((a['front'] + f.outer / 2 + 0.11) * mm, (a['hip'] - 0.62) * mm)
    d1 = min(a['wall'] * mm + 30, (a['rear'] - r.outer / 2 - 0.12) * mm)
    z0 = (a['floor'] + min(v['sill'], 0.30) * 0.55) * mm
    y_in = max(half * 0.30, 160.0)
    outline = [(d0, z0 + 60), (d0 + 90, z0), (d1 - 60, z0), (d1, z0 + 90), (d1 - 40, top + 200), (d0 + 0.42 * (d1 - d0), top + 200), (d0 + 20, h(d0)['top'] - 60)]
    door = plate(outline, big, at=y_in)
    small = plate(_shrunk(outline, SLIT), big, at=y_in + SLIT)
    for name, tool, cutter in (('door, left', small, door), ('door, right', mirrored(small), mirrored(door))):
        try:
            cut = sorted(whole.intersect(tool).Solids(), key=lambda s: -abs(s.Volume()))
        except ValueError:
            continue
        cut = [one(s) for s in cut if abs(s.Volume()) > 2e3]
        if not cut:
            continue
        out.append((name, cut[0], 'paint'))  # the side window can cut the frame above it off; that stays as a part of its own
        out += [(f'{name.replace("door", "frame above the door")}{"" if k == 0 else f" {k + 1}"}', s, 'paint') for k, s in enumerate(cut[1:])]
        whole = whole.cut(cutter)
    # ---- lamps
    lamp_x = (0.10 * a['front'] + 0.05) * mm, (a['front'] - f.outer / 2 * 0.62) * mm
    y_mid = (car.tracks[0] / 2 - 0.02) * mm
    front = cq.Workplane('XY').polyline([(lamp_x[1], y_mid + 95), (lamp_x[1] - 40, y_mid - 40), (lamp_x[1] - 250, y_mid - 110), (lamp_x[1] - 210, y_mid - 20), (lamp_x[1] - 120, y_mid + 80)]).close().extrude(big).val()
    front = front.intersect(box((-10, big), (-big, big), (h(lamp_x[1] - 120)['wide'] + 25, big)))
    for name, tool in (('headlamp, left', front), ('headlamp, right', mirrored(front))):
        try:
            out.append((name, one(whole.intersect(tool)), 'lens'))
        except ValueError:
            continue
        whole = whole.cut(_gap(tool))
    # ---- openings for air: into the sides behind the doors, in the nose, out behind the front wheels and in the tail
    closed, cut_floor = whole, _floor_tool(car, h)
    back = box((d1 + 45, big * 2), (-big, big), (0, big))
    ahead = box((-10, d1 + 45 - SLIT), (-big, big), (0, big))
    for nudge in range(4):  # now and then a round hole in the curved nose comes out broken; a square one, or a little larger, does not
        tools, holes = openings(car, h, nudge)
        whole = closed
        for _, tool in tools:
            whole = whole.cut(tool)
        # the rest: hood and front fenders, engine cover, floor
        under = whole.intersect(cut_floor)
        whole = whole.cut(cut_floor)
        if all(one(q).isValid() for q in (under, whole.intersect(ahead), whole.intersect(back))):
            break
    out += [(n, s, 'black') for n, s in holes]
    out.append(('floor and diffuser', one(under), 'carbon'))
    for k, piece in enumerate(sorted(one(whole.intersect(ahead)).Solids(), key=lambda s: -s.Volume())):  # where doors and glass meet, the roof is a panel of its own
        out.append(('body, front' if k == 0 else 'body, roof' if piece.BoundingBox().zmax > 0.8 * a['top'] * mm else f'body, panel {k}', piece, 'paint'))
    out.append(('body, rear', one(whole.intersect(back)), 'paint'))
    out += glass
    del SIDE
    return out


def _gap(tool):
    """The tool a little larger, so that a seam stays open round what it cut out."""
    b = tool.BoundingBox()
    c = b.center
    s = [1 + 2 * SLIT / max(min(q, 1500), 60) for q in (b.xlen, b.ylen, b.zlen)]
    m = cq.Matrix([[s[0], 0, 0, c.x * (1 - s[0])], [0, s[1], 0, c.y * (1 - s[1])], [0, 0, s[2], c.z * (1 - s[2])]])
    return tool.transformGeometry(m)


def _shrunk(outline, by):
    p = np.array(outline, float)
    w = cq.Workplane('XY').polyline([tuple(q) for q in p]).close().offset2D(-by).val()
    return [(q.X, q.Y) for q in w.Vertices()]


def _floor_tool(car, h):
    """Everything of the shell that lies within some 35 mm of the underside."""
    a = car.at
    xs = np.linspace(-50, a['end'] * 1e3 + 60, 40)
    top = [(x, float(np.interp(x, [0, 250, 400], [h(5)['bottom'] - 30, h(250)['bottom'] + 25, h(400)['bottom'] + 25])) if x < 400 else h(x)['bottom'] + 25) for x in xs]
    return plate([(xs[0], -50), *top, (xs[-1], -50)], 5000, at=-2500)


SLATS = 4
ONE_DUCT = 72.0  # mm: a wider pipe finds no way past half shafts and pushrods, so its air comes through two


def brake_pipes(car) -> list:
    """The ducts to one brake: [(name, mm above the middle, radius)], one pipe or two above each other with the same area."""
    r = float(np.sqrt(car.v['brake_air'] / 4 / np.pi)) * 1e3
    if r <= ONE_DUCT:
        return [('', 0.0, r)]
    r /= np.sqrt(2)
    return [(', upper', r + 5, r), (', lower', -r - 5, r)]


def brake_inlets(car) -> dict:
    """Where the ducts of the front brakes begin, left and right: (x of the skin there, y, z, radius) in mm."""
    if car.v['brake_air'] < 0.004:
        return {}
    shell, t, out = car.shell(), car.tyres[0], {}
    y, middle = min((car.tracks[0] - t.width) / 2 - 0.16, 0.62), t.outer / 2 + 0.02
    x = np.linspace(0.02, car.at['front'] - t.outer / 2, 120)
    for name, up, r in brake_pipes(car):
        z = middle + up / 1e3
        here = (shell.depth(x, y + r / 1e3, z + r / 1e3) < 0.97) & (shell.depth(x, y + r / 1e3, z - r / 1e3) < 0.97)
        first = float(x[int(np.argmax(here))] if here.any() else x[-1]) * 1e3
        out.update({f'left{name}': (first, y * 1e3, z * 1e3, r), f'right{name}': (first, -y * 1e3, z * 1e3, r)})
    return out


def openings(car, h, nudge=0):
    """(tools that cut the shell, bars and frames that stay in the holes)."""
    a, v, mm = car.at, car.v, 1e3
    f, r = car.tyres
    tools, stay = [], []
    face = (v['radiator'] + (v['cooler'] if car.card['turbo'] else 0)) * v['grille'] / 2  # m2 of opening on each side
    # ---- side: a scoop ahead of the rear wheel, as high as the body allows
    x1 = (a['rear'] - r.outer / 2 - 0.10) * mm
    q = h(x1 - 200)
    z0, z1 = q['bottom'] + 60, q['bottom'] + 0.86 * (q['top'] - q['bottom'])
    high = z1 - z0
    long = float(np.clip(face * 0.62 * 1e6 / high * 0.9, 120, 420))
    y_in = max(q['half'] * 0.80, 300)
    scoop = plate([(x1 - long, z0 + 30), (x1 - 30, z0), (x1, z0 + 0.35 * high), (x1 - 40, z1), (x1 - 0.7 * long, z1 - 20)], 2500, at=y_in)
    tools += [('side opening, left', scoop), ('side opening, right', mirrored(scoop))]
    # ---- nose: a low mouth above its tip, with a middle bar. Under the tip it would take the floor away, and open what a wall under the nose keeps shut
    ducts = brake_inlets(car)
    wide = min([0.62 * h(0.30 * a['front'] * mm)['half'], *(abs(y) - r - 25 for _, y, _, r in ducts.values())])
    slot_h = float(np.clip(face * 0.38 * 1e6 / max(wide - 40, 60), 40, 130))
    low = h(12)['wide'] + 6
    floor = _floor_tool(car, h)
    for s in (1, -1):
        tools.append((f'nose opening {s}', one(box((-60, 0.62 * a['front'] * mm), tuple(sorted((s * 40, s * wide))), (low, low + slot_h)).cut(floor))))
    # ---- two round holes in the nose for the front brakes
    for side, (x, y, z, r) in ducts.items():
        q = r + 3 * nudge
        tools.append((f'brake duct, {side}', rod((-60, y, z), (x + 60, y, z), r) if nudge == 0 else box((-60, x + 60), (y - q, y + q), (z - q, z + q))))
    # ---- out: louvres on the fenders behind the front wheels, and the open tail
    x2 = (a['front'] + f.outer / 2 + 0.05) * mm
    y_mid = car.tracks[0] / 2 * mm
    for k in range(4):
        x = (a['front'] - 0.10 + 0.075 * k) * mm
        slit = box((x, x + 30), (y_mid - 85, y_mid + 60), (h(x)['wide'] + 60, 4000))
        tools += [(f'louvre {k}, left', slit), (f'louvre {k}, right', mirrored(slit))]
    del x2
    return tools, stay


def shutters(car, outer) -> list:
    """Slats that close the holes for the front brakes at top speed, each on its own pin; drawn as they stand on the track, edge on to the wind."""
    out = []
    for side, (x, y, z, r) in brake_inlets(car).items():
        for k in range(SLATS):
            up = z + r * (2 * k + 1 - SLATS) / SLATS
            half = float(np.sqrt(max(r**2 - (up - z) ** 2, 0))) - 1.0
            try:
                slat = one(box((x - 2 * r / SLATS + 8, x + 8), (y - half, y + half), (up - 1.2, up + 1.2)).fuse(rod((x - r / SLATS + 8, y - half, up), (x - r / SLATS + 8, y + half, up), 3.5)).intersect(outer))
            except ValueError:  # so close to the rim that the skin is in its way
                continue
            out.append((f'brake duct shutter, {side}, slat {k + 1}', slat, 'black'))
    return out


def grilles(car, outer) -> list:
    """Bars in the side openings and the nose, and the mesh over the open tail: cut out of plates by the car's own skin."""
    from .solids_body import openings as made
    a, mm = car.at, 1e3
    shell = car.shell()
    h = lambda x: {k: float(q) * mm for k, q in shell.hull(np.array([x / mm])).items()}  # noqa: E731
    inside = outer
    out = []
    tools, _ = made(car, h)
    for name, tool in tools:
        if not name.startswith(('side', 'nose')):
            continue
        b = tool.BoundingBox()
        bars = []
        if name.startswith('side'):
            sign = 1 if 'left' in name else -1
            for z in np.arange(b.zmin + 22, b.zmax - 8, 32):
                bars.append(box((b.xmin - 6, b.xmax + 6), tuple(sorted((sign * (h((b.xmin + b.xmax) / 2)['half'] - 120), sign * (h((b.xmin + b.xmax) / 2)['half'] + 80)))), (z, z + 4)))
        else:
            for y in np.arange(b.ymin + 25, b.ymax - 8, 45):
                bars.append(box((0, b.xmax), (y, y + 3.5), (b.zmin - 4, b.zmax + 4)))
        for k, bar in enumerate(bars):
            for up in (0, 3, -3, 6):  # a bar that only grazes the skin comes out broken, a little higher or lower it doesn't
                try:
                    piece = bar.translate(cq.Vector(0, 0, up)).intersect(inside)
                    piece = one(piece.cut(piece.translate(cq.Vector(45, 0, 0))) if name.startswith('nose') else piece)  # in the nose a fin that follows the skin, 45 mm deep
                except ValueError:
                    continue
                if piece.Volume() > 50 and piece.isValid():
                    out.append((f'grille, {name.replace("opening", "").strip()}, bar {k + 1}', piece, 'black'))
                    break
    # the tail: a mesh frame 25 mm inside the open end
    end = a['end'] * mm
    q = h(end - 40)
    for k, z in enumerate(np.arange(q['bottom'] + 60, q['top'] - 40, 36)):
        try:
            out.append((f'grille, tail, bar {k + 1}', one(box((end - 45, end - 25), (-1500, 1500), (z, z + 4)).intersect(inside)), 'black'))
        except ValueError:
            pass
    return out


def extras(car) -> list:
    """Wing with plates and struts, fin, tail lamp, strakes in the diffuser, cameras for the mirrors, wiper."""
    a, v, mm = car.at, car.v, 1e3
    shell = car.shell()
    h = lambda x: {k: float(q) * mm for k, q in shell.hull(np.array([x / mm])).items()}  # noqa: E731
    out = []
    end = a['end'] * mm
    if car.wing:
        span, chord = v['span'] * v['wide'] * mm, v['chord'] * mm
        z = h(end)['top'] + v['above'] * mm
        x = end - chord + 25
        turn = 3.0 + 6.0 * v['lift']
        main = wing_section(chord * (0.74 if v['lift'] > 1.3 else 1.0), 0.13, 0.055, -turn)
        sections = []
        for y in np.linspace(-span / 2, span / 2, 9):
            u = abs(y) / (span / 2)
            sections.append([(x + p + 40 * u**2, y, z + q - 12 * u**2) for p, q in main])
        out.append(('wing', cq.Solid.makeLoft([cq.Wire.assembleEdges([cq.Edge.makeSpline([vec(p) for p in s], periodic=False), cq.Edge.makeLine(vec(s[-1]), vec(s[0]))]) if np.linalg.norm(np.subtract(s[0], s[-1])) > 1e-6 else cq.Wire.makePolygon([vec(p) for p in s], close=True) for s in sections], False), 'carbon'))
        if v['lift'] > 1.3:
            flap = wing_section(chord * 0.30, 0.12, 0.06, -turn - 22)
            fx, fz = x + chord * 0.76, z + np.sin(np.radians(turn)) * chord * 0.74 + 22
            out.append(('wing flap', loft([[(fx + p + 40 * u**2, y, fz + q - 12 * u**2) for p, q in flap] for y in np.linspace(-span / 2, span / 2, 9) for u in (abs(y) / (span / 2),)]), 'carbon'))
        for s in (-1, 1):
            y = s * span / 2
            out.append((f'wing plate, {"left" if s > 0 else "right"}', plate([(x + 20, z - 70), (x + chord + 55, z - 80), (x + chord + 70, z + 95), (x + 60, z + 40)], 5, at=y - (0 if s > 0 else 5)), 'carbon'))
            ys = s * min(span * 0.22, h(end - 200)['half'] * 0.45)
            foot = h(x - 60)['top'] - 30
            out.append((f'wing strut, {"left" if s > 0 else "right"}', plate([(x - 130, foot), (x - 20, foot), (x + 20, z - 25), (x + 0.42 * chord, z + 2), (x + 0.30 * chord, z + 14), (x + 5, z + 18), (x - 60, z - 20)], 9, at=ys - 4.5), 'black'))
    if v['fin'] > 0.02:
        high = np.sqrt(v['fin']) * mm
        long = v['fin'] * 1e6 / (0.75 * high)
        start = end - long + 10
        roof = [(x, float(_top(shell, x))) for x in np.linspace(start, end - 30, 9)]
        out.append(('fin', plate([(x, z - 12) for x, z in roof] + [(end + 5, roof[-1][1] + high), (end - 0.50 * long, roof[-1][1] + high * 1.02)], 7, at=-3.5), 'paint'))
    now = 0.0 if walled(car) else v['flap']
    most = max(now, v['flap_fast'])
    if most > 0.02:  # two flaps hinged to the floor under the nose, drawn as they stand on the track: behind a wall they lie flat until it is lifted for top speed
        x = 0.34 * a['front'] * mm
        wide = 0.52 * h(x)['half']
        chord = float(np.clip(most / 2 / 1.5 * 1e6 / wide, 60, 170))
        turn = np.radians(4 + 10 * now / most if now else 0.0)
        z = h(x + chord)['bottom'] - 9
        for s in (1, -1):
            out.append((f'nose flap, {"left" if s > 0 else "right"}', plate([(x, z), (x + chord, z - chord * np.sin(turn)), (x + chord, z - chord * np.sin(turn) - 4), (x, z - 4)], wide, at=(60 if s > 0 else -60 - wide)), 'carbon'))
    q = h(end - 6)
    wide = q['half'] * 0.90
    zl = q['wide'] + 0.55 * (q['top'] - q['wide'])
    out.append(('tail lamp', box((end - 22, end + 4), (-wide, wide), (zl, zl + 16)).intersect(box((0, 9e3), (-wide, wide), (0, 9e3))), 'red'))
    start = (a['wall'] + (a['rear'] + 0.10 - a['wall']) * v['throat']) * mm
    for k, y in enumerate(np.linspace(-0.66, 0.66, 6) * q['half']):
        xs = np.linspace(max(start, a['rear'] * mm - 250), end - 15, 8)
        up = [(x, h(x)['bottom'] + 3) for x in xs]
        low = [(x, max(h(x)['bottom'] - 8 - 95 * (x - xs[0]) / (xs[-1] - xs[0]), (v['ride'] + 0.004) * mm)) for x in xs[::-1]]
        out.append((f'diffuser strake {k + 1}', plate(up + low, 4, at=y - 2), 'carbon'))
    x = (shell.canopy.start + 0.40 * (shell.canopy.peak - shell.canopy.start)) * mm
    z = h(x)['top'] + 25
    across = np.linspace(0, 1.2 * shell.canopy.half, 200)
    y = float(across[int(np.argmax(shell.depth(np.full(200, x / mm), across, np.full(200, (z + 60) / mm)) > 1))]) * mm  # the canopy's side at the camera's height; further out the fenders may stand higher again
    for s in (1, -1):
        out.append((f'camera for the mirror, {"left" if s > 0 else "right"}', loft([[(x + dx, s * (y - 10 + k * 150), z + 60 + dz) for dx, dz in ((0, -6), (60 - 15 * k, -9), (70 - 15 * k, 0), (60 - 15 * k, 9), (0, 6), (-10, 0))] for k in (0.0, 1.0)]), 'black'))
    return out


def _top(shell, x):
    y, z = shell.section(shell.s_of(np.array([x])), 61)
    del y
    return z[0, -1]


__all__ = ['body', 'extras', 'grilles', 'shutters', 'skins', 'rod']
