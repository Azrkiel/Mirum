"""What makes the car go, as solids: the engine with its block, heads, valves, pipes and turbos, the clutch, the gears and the differential. Millimetres.

Moving parts of the engine come from ``engines.solids`` as they are. Block, heads and manifolds are drawn round them here, in the room that the engine's own sums give them; their insides (water, oil, ports) are not."""
from __future__ import annotations

import cadquery as cq
import numpy as np

from .forms import ball, bent, box, fuse, one, rod, vec
from .solids_run import spring
from .valleys import LOGS, MM, STUB, banks
from .valleys import core as _core

MODULE = 4.0  # mm: the gears' teeth
TURBO_BLADES = 9  # on each wheel of a turbo


def _cyl(at, way, radius, long, inner=0.0):
    at, way = np.asarray(at, float), np.asarray(way, float) / np.linalg.norm(way)
    return rod(at, at + way * long, radius, inner)


def _slab(at, out, side, deep, wide, long_z):
    """A box that stands on a bank: ``out`` along the cylinders from ``deep[0]`` to ``deep[1]``, ``side`` across from ``wide[0]`` to ``wide[1]``, and along the shaft."""
    plane = cq.Plane(origin=(0, 0, float(long_z[0])), xDir=tuple(map(float, side)), normal=(0, 0, 1))
    flip = float(np.cross(side, out)[2])
    mid = (np.asarray(at, float) @ np.asarray(side, float))
    x0, x1 = sorted((mid + wide[0], mid + wide[1]))
    y0, y1 = sorted((flip * deep[0], flip * deep[1]))
    return cq.Workplane(plane).center((x0 + x1) / 2, (y0 + y1) / 2).rect(x1 - x0, y1 - y0).extrude(float(long_z[1] - long_z[0])).val()


def _valve(top, way, long, wide):
    """A poppet valve: stem and a flat cone."""
    way = np.asarray(way, float)
    foot = np.asarray(top, float) - way * long
    head = cq.Solid.makeCone(wide / 2, 3.2, 9.0, vec(foot), vec(way))
    return head.fuse(rod(foot + way * 7, top, 2.7), rod(np.asarray(top, float) - way * 5.0, np.asarray(top, float) - way * 2.0, 10.0)).clean()  # with the plate that its spring pushes against


def engine(card: dict, turned: float = 20.0) -> tuple[list, list]:
    """[(name, solid, colour)] in the engine's own frame: x across, y up, z along the shaft with the clutch at the larger end; and [(kind, point, way)] where its pipes end: 'in' takes charge air, 'ex' gives gas."""
    from engines import solids
    there = card['scene']
    s = {k: v * MM for k, v in there['size'].items()}
    colour = {'crankshaft': 'steel', 'wobble': 'steel', 'rod': 'titanium', 'piston': 'metal', 'bore': 'liner', 'link': 'steel'}
    out = [(n, q, next((c for k, c in colour.items() if n.startswith(k)), 'metal')) for n, q in solids.build(there, turned)]
    out = _rings(there, out, turned)
    long = card['length'] * MM
    if there['kind'] == 'ring':
        more, ports = _drum(there, s, long, card)
    else:
        more, ports = _block(there, s, long, card)
    out += more
    if card.get('turned'):
        out = [(n, q.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), -card['turned']), c) for n, q, c in out]
        a = np.radians(card['turned'])
        lay = np.array([[np.cos(a), np.sin(a), 0], [-np.sin(a), np.cos(a), 0], [0, 0, 1]])
        ports = [(k, lay @ p, lay @ w) for k, p, w in ports]
    return out, ports


def _rings(there, made, turned) -> list:
    """The pistons with three grooves, and a ring in each: two that hold the gas and one that wipes oil."""
    from engines import solids
    from engines.scene import pose
    s, twins = there['size'], there['kind'] == 'opposed'
    r, top = s['bore'] / 2 * MM, s['height'] * MM
    grooves = [(top - (0.045 + 0.055 * k) * s['bore'] * MM, 1.3 if k < 2 else 2.0) for k in range(3)]
    a_piston = solids.piston(s).cut(*[rod((0, 0, z - h - 0.05), (0, 0, z + 0.05), r + 1, r - 2.6) for z, h in grooves])
    rings = [rod((0, 0, z - h), (0, 0, z), 0.9995 * r, r - 2.4).cut(box((r - 4, r + 2), (-0.2, 0.2), (z - h - 1, z + 1))) for z, h in grooves]
    across, more = (0, 0, 1) if there['kind'] != 'ring' else (1, 0, 0), []
    at = {}
    for n, p in enumerate(pose(there, turned)):
        at[f'{n // 2 + 1}{"ab"[n % 2]}' if twins else f'{n + 1}'] = (np.array(p['small']) * MM, p['along'])
    out = []
    for name, shape, colour in made:
        key = name.removeprefix('piston-')
        if name.startswith('piston-') and key in at:
            small, along = at[key]
            shape = solids._at(a_piston, small, across, along)
            more += [(f'piston ring {k + 1} of piston {key}', solids._at(q, small, across, along), 'steel') for k, q in enumerate(rings)]
        out.append((name, shape, colour))
    return out + more


def _block(there, s, long, card):
    out, rows = [], banks(there, card.get('turned', 0.0))
    zs = sorted({round(float(d[2]), 3) for b in rows for d in b['decks']})
    pitch, half = s['pitch'], s['barrel'] / 2 + 6
    z0, z1 = zs[0] - half, zs[-1] + half
    ends = [z0 - 1, z1 + 1]
    inner = _core(s)
    shafts = [(sh['x'] * MM, sh['y'] * MM, sh) for sh in there['shafts']]
    whole, holes = [], []
    for x, y, sh in shafts:
        whole.append(rod((x, y, ends[0] - 12), (x, y, ends[1] + 12), inner + 8))
    for b in rows:
        deck = float(b['decks'][0] @ b['out'])
        whole.append(_slab(b['decks'][0], b['out'], b['side'], (inner * 0.45, deck), (-half, half), ends))
        holes += [_cyl(d, -b['out'], s['barrel'] / 2 + 0.3, deck - 0.2 * inner) for d in b['decks']]
        b['deck'] = deck
    block = fuse(whole)
    for x, y, sh in shafts:
        holes.append(rod((x, y, ends[0] - 4), (x, y, ends[1] + 4), inner))
        holes.append(rod((x, y, ends[0] - 40), (x, y, ends[1] + 40), s['main'] / 2 + 0.4))
    block = block.cut(*holes)
    walls = []
    for x, y, sh in shafts:
        places = [t['z'] * MM for t in sh['throws']]
        for z in [places[0] - pitch / 2] + [p + pitch / 2 for p in places]:
            w = 0.46 * s['main_width']
            if ends[0] < z - w and z + w < ends[1]:
                walls.append(rod((x, y, z - w), (x, y, z + w), inner + 2, s['main'] / 2 + 0.4))
    if walls:
        block = block.fuse(*walls).cut(*[h for h in holes[:-2 * len(shafts)]]).clean()
    out.append(('engine block', one(block), 'cast'))
    # heads, with cams and valves in them
    high = s['tip'] - s['deck']
    for n, b in enumerate(rows, 1):
        side, up, d = b['in'], b['out'], b['deck']
        at = b['decks'][0]
        w = 56.0
        head = _slab(at, up, b['side'], (d + 0.6, d + 0.60 * high), (-w, w), ends)
        cover = _slab(at, up, b['side'], (d + 0.60 * high + 0.4, d + 0.97 * high), (-w + 2, w - 2), ends)
        cams, valves, plugs, cuts, springs, injectors = [], [], [], [], [], []
        rise = min(0.70 * high, high - 36.0)
        seat, coil = 0.34 * rise, None
        wide_in, wide_ex = s['valve_in'], s['valve_ex']
        for sign, wide, way_name in ((1, wide_in, 'in'), (-1, wide_ex, 'ex')):
            lean = np.radians(12.0) * sign
            way = up * np.cos(lean) + side * np.sin(lean)
            across = 0.255 * s['bore']
            foot_y = d + 1.5
            for p in b['decks']:
                for k in (-1, 1):
                    foot = p + side * sign * across + up * 2.0 + np.array([0, 0, k * 0.245 * s['bore']])
                    valves.append(_valve(foot + way * min(0.70 * high, high - 36.0), way, min(0.70 * high, high - 36.0), wide * 0.97))
                    cuts.append(_cyl(foot - way * 4, way, wide / 2 * 1.02, 16.0))
                    cuts.append(_cyl(foot, way, 7.0, 0.80 * high))
                    cuts.append(_cyl(foot + way * seat, way, 11.6, 0.80 * high - seat))
                    coil = coil or spring((0, 0, 0), (0, 0, 1), rise - seat - 6.0, {'wire': 0.0028, 'across': 0.0190, 'turns': 4.5})
                    springs.append(coil.moved(cq.Plane(origin=vec(foot + way * (seat + 0.4)), normal=vec(way)).location))
            reach = min(0.70 * high, high - 36.0) + 14.0
            line = b['decks'][0] + side * sign * across + up * 2.0 + way * reach
            a, e = np.array([line[0], line[1], ends[0] + 3]), np.array([line[0], line[1], ends[1] - 3])
            lobes = [rod(np.array([line[0], line[1], p[2] + k * 0.245 * s['bore'] - 5]), np.array([line[0], line[1], p[2] + k * 0.245 * s['bore'] + 5]), 13.0) for p in b['decks'] for k in (-1, 1)]
            cams.append((f'{"inlet" if sign > 0 else "exhaust"} camshaft, bank {n}', fuse([rod(a, e, 9.5), *lobes]), 'steel'))
            cuts.append(rod(a - (0, 0, 1), e + (0, 0, 1), 14.0))
            del foot_y
        for p in b['decks']:
            plugs.append(rod(p + up * 1.0, p + up * (0.98 * high), 6.0))
            cuts.append(rod(p - up * 1.0, p + up * (1.2 * high), 6.4))
            into = p + side * (0.30 * s['bore']) + up * 1.5  # petrol goes straight into the chamber, from under the inlet valves
            way = up * 0.45 + side * np.sqrt(1 - 0.45**2)
            deep = (w - 4 - 0.30 * s['bore']) / way.dot(side)
            injectors.append(rod(into, into + way * deep, 4.2))
            cuts.append(rod(into - way * 6, into + way * (deep + 20), 4.6))
        out.append((f'cylinder head, bank {n}', one(head.cut(*cuts)), 'cast'))
        out.append((f'cam cover, bank {n}', one(cover.cut(*cuts)), 'cover'))
        out += cams
        out += [(f'valve {k + 1}, bank {n}', v, 'steel') for k, v in enumerate(valves)]
        out += [(f'spark plug with coil {k + 1}, bank {n}', v, 'black') for k, v in enumerate(plugs)]
        out += [(f'valve spring {k + 1}, bank {n}', v, 'spring') for k, v in enumerate(springs)]
        out += [(f'injector {k + 1}, bank {n}', v, 'gold') for k, v in enumerate(injectors)]
    # the drive of the cams in front, the flywheel behind
    case = []
    for b in rows:
        case.append(_slab(b['decks'][0], b['out'], b['side'], (0, b['deck'] + 0.90 * high), (-46, 46), (ends[0] - 32, ends[0] - 13)))
    x, y, _ = shafts[0]
    front = fuse([rod((x, y, ends[0] - 32), (x, y, ends[0] - 13), inner + 6), *case]).cut(rod((x, y, ends[0] - 50), (x, y, ends[0]), s['main'] / 2 + 1.0))
    out.append(('case of the cam drive', one(front), 'cover'))
    more, ports = _pipes(rows, s, ends, high, card)
    return out + more, ports


def _pipes(rows, s, ends, high, card):
    """Inlet pipes from a box in every inlet valley, exhaust pipes to a pipe in every exhaust valley; and where these two end."""
    out, open_ = [], []
    groups: dict = {}
    for n, b in enumerate(rows, 1):
        for kind in ('in', 'ex'):
            way = b['out'] + b[kind]
            other = next((o for o in rows if o is not b and np.allclose(o['out'] @ b[kind] > 0.05, True) and np.linalg.norm(o[kind] + b[kind]) < 1.99 and (o['out'] - b['out']) @ b[kind] > 0 and (b['out'] - o['out']) @ o[kind] > 0), None)
            middle = b['out'] + (other['out'] if other is not None else b[kind] * 0.75)
            size = np.linalg.norm(middle)
            middle = middle / size if size > 0.1 else np.array([0.0, 1.0, 0.0]) * np.sign(b[kind][1] or 1)
            key = (kind, round(float(middle[0]), 2), round(float(middle[1]), 2))
            groups.setdefault(key, []).append((n, b, way))
    count = {'in': 0, 'ex': 0}
    for (kind, mx, my), members in groups.items():
        count[kind] += 1
        middle = np.array([mx, my, 0.0]) / np.hypot(mx, my)
        radius = LOGS[kind]
        ports = []
        for n, b, _ in members:
            for p in b['decks']:
                ports.append((n, b, p + b['out'] * (0.30 * high) + b[kind] * 56.0))
        # far enough out that the box passes heads and ports
        reach = max(float(q @ middle) for _, _, q in ports) + radius + 16.0
        if len(members) == 1:
            b = members[0][1]
            middle = b[kind]
            base = b['decks'][0] @ b['out'] + 0.30 * high
            centre = b['out'] * base + b[kind] * (56.0 + STUB + radius) + b['side'] * float(b['decks'][0] @ b['side'])
        else:
            limit = (s['tip'] + 20) if kind == 'in' else s['tip']
            far = min(reach, limit + radius * 0.5)
            a = np.radians(card.get('turned', 0.0))
            down = float(middle[0] * np.sin(a) - middle[1] * np.cos(a))
            if down > 0.3 and card.get('turned'):  # the valley under the engine: tucked in, over the floor
                far = min(far, (card['below'] * MM - radius - 3.0) / down)
            centre = middle * far
        z0, z1 = ends[0] + 8, ends[1] - 8
        log = rod((centre[0], centre[1], z0), (centre[0], centre[1], z1 + (22 if kind == 'ex' else 0)), radius)
        caps = [ball((centre[0], centre[1], z0), radius)]
        tubes = []
        for n, b, port in ports:
            r = 19.0 if kind == 'in' else 16.0
            to = np.array([centre[0], centre[1], port[2]])
            knee = port + b[kind] * max(12.0, 0.25 * np.linalg.norm(to - port))
            tubes.append(bent([port - b[kind] * 0.0, knee, to], r, 26.0))
        solid = fuse([log, *caps, *tubes])
        solid = solid.cut(rod((centre[0], centre[1], z0), (centre[0], centre[1], z1 + 40), radius - 3.0))
        label = 'inlet box with its pipes' if kind == 'in' else 'exhaust manifold'
        out.append((f'{label} {count[kind]}', one(solid), 'carbon' if kind == 'in' else 'hot'))
        open_.append((kind, np.array([centre[0], centre[1], z1 + (22 if kind == 'ex' else 0)]), np.array([0.0, 0.0, 1.0])))
    return out, open_


def _drum(there, s, long, card):
    """Cylinders in a ring round the shaft, all pointing along it."""
    out, open_ = [], []
    ring, half = s['ring'], s['barrel'] / 2
    from engines.scene import pose
    decks = []
    for c, p in zip(there['cylinders'], pose(there, 0.0)):
        decks.append((np.array(p['small']) + np.array(p['along']) * (s['height'] + p['way'] + s['clear'])) * MM)
    top = decks[0][2]
    r = ring + half + 8
    foot = top - (s['clear'] + s['stroke'] + 0.8 * s['skirt']) - 30
    whole = rod((0, 0, foot - 120), (0, 0, top), r)
    cuts = [rod((d[0], d[1], foot - 6), (d[0], d[1], top + 1), half + 0.3) for d in decks] + [rod((0, 0, foot - 112), (0, 0, foot - 5), r - 8), rod((0, 0, foot - 200), (0, 0, top + 50), s['main'] / 2 + 0.4)]
    blocks = sorted((one(q) for q in whole.cut(*cuts).Solids()), key=lambda q: -q.Volume())
    out += [('engine block' if k == 0 else f'engine block, core {k}', q, 'cast') for k, q in enumerate(blocks) if q.Volume() > 500]  # where the bores run into each other a core stands alone between them
    head = rod((0, 0, top + 0.6), (0, 0, top + 92), r, s['main'] / 2 + 0.4)
    out.append(('cylinder head', head, 'cast'))
    for kind, z, rr, colour in (('inlet box with its pipes 1', top + 62, 24.0, 'carbon'), ('exhaust manifold 1', top + 16, 18.0, 'hot')):
        torus = cq.Solid.makeTorus(r + rr + 10, rr, cq.Vector(0, 0, z), cq.Vector(0, 0, 1))
        stubs = [rod((d[0] / ring * (r - 1), d[1] / ring * (r - 1), z), (d[0] / ring * (r + rr + 10), d[1] / ring * (r + rr + 10), z), 15.0) for d in decks]
        out.append((kind, one(torus.fuse(*stubs).cut(rod((0, 0, z - 40), (0, 0, z + 40), r + 0.5))), colour))
        open_ += [('in' if colour == 'carbon' else 'ex', np.array([k * (r + rr + 10), 0.0, z]), np.array([float(k), 0.0, 0.0])) for k in (-1, 1)]
    return out, open_


def place(car, key, y=0.0) -> cq.Location:
    """From the engine's frame into the car: the clutch looks at the gearbox."""
    a = car.at
    x = sum(a[key]) / 2 * MM
    ahead = sum(a['gearbox']) / 2 * MM > x or key == 'front_engine'
    sign = 1 if ahead else -1
    return cq.Plane(origin=(float(x), float(y), a['shaft'] * MM), xDir=(0, sign, 0), normal=(sign, 0, 0)).location


def turbo(at, sign, size=1.0) -> list:
    """A turbo with its shaft along the car: turbine housing, bearing housing, compressor housing with its snail."""
    x, y, z = at
    out = []
    r = 58.0 * size
    for name, x0, wide, colour in (('turbine housing', x + 34, 44, 'hot'), ('compressor housing', x - 78, 44, 'metal')):
        snail = cq.Solid.makeTorus(r, 17 * size, cq.Vector(x0 + wide / 2, y, z), cq.Vector(1, 0, 0)).fuse(rod((x0 + 4, y, z), (x0 + wide - 4, y, z), r + 4), rod((x0 - 30 if colour == 'metal' else x0 + wide - 8, y, z), (x0 + 8 if colour == 'metal' else x0 + wide + 30, y, z), 36 * size))
        bore = rod((x0 - 60, y, z), (x0 + wide + 60, y, z), 31 * size)
        inside = rod((x0 + 10, y, z), (x0 + wide - 10, y, z), r - 6)
        out.append((name, one(snail.cut(bore, inside).clean()), colour))
    core = rod((x - 36, y, z), (x + 36, y, z), 27 * size, 7.5)
    out.append(('bearing housing', core, 'cast'))
    shaft = rod((x - 74, y, z), (x + 74, y, z), 6.5)
    wheels = []
    for sgn, x0 in ((1, x + 42), (-1, x - 72)):
        hub = cq.Solid.makeCone(12, 26 * size, 30, cq.Vector(x0 if sgn > 0 else x0, y, z), cq.Vector(1, 0, 0)) if sgn < 0 else cq.Solid.makeCone(26 * size, 12, 30, cq.Vector(x0, y, z), cq.Vector(1, 0, 0))
        blades = [cq.Workplane('XY').box(26, 1.6, 28 * size).translate((x0 + 15, 0, 14 * size)).val().rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 360 / TURBO_BLADES * k).moved(cq.Location(cq.Vector(0, y, z))) for k in range(TURBO_BLADES)]
        wheels.append(hub.fuse(*blades))
    out.append(('turbo shaft with both wheels', one(shaft.fuse(*wheels).clean()), 'steel'))
    del sign
    return out


def gear(at, way, radius, wide, bore=0.0, module=MODULE) -> cq.Shape:
    """A gear with straight-sided teeth: right in count and size, not the ground flank of a real one."""
    n = max(int(round(2 * radius / module)), 9)
    r = n * module / 2
    pts = []
    for k in range(n):
        for share, h in ((-0.27, -1.2), (-0.13, 0.95), (0.13, 0.95), (0.27, -1.2)):
            a = 2 * np.pi * (k + share) / n
            pts.append(((r + h * module) * np.cos(a), (r + h * module) * np.sin(a)))
    w = cq.Workplane(cq.Plane(origin=tuple(map(float, at)), normal=tuple(map(float, way)))).polyline(pts).close().extrude(float(wide))
    s = w.val()
    return s.cut(_cyl(np.asarray(at, float) - np.asarray(way, float), way, bore, wide + 2)) if bore else s


def gearbox(car, reductions) -> tuple[list, dict]:
    """Clutch, a pair of gears that takes the drive beside the differential, the gear pairs behind the axle, a bevel drive and the differential, in one housing. Built for an engine ahead of the rear axle; behind it, it is the same turned round."""
    a = car.at
    axle = np.array([a['rear'] * MM, 0.0, car.tyres[1].outer / 2 * MM])
    behind = car.plan.place == 'rear'
    s = -1.0 if behind else 1.0  # the way from the engine to the gears
    start = a['gearbox'][1 if behind else 0] * MM
    crank_z = a['shaft'] * MM if car.plan.place != 'front' else axle[2] - 20
    X = np.array([s, 0, 0])
    main = np.array([0.0, -83.7, axle[2] - 45.0])  # a shaft that passes under the half shaft
    lay = np.array([0.0, 0.0, axle[2]])
    out = []

    def on(line, x):
        return np.array([x, line[1], line[2]])
    crank = np.array([0.0, 0.0, crank_z])
    begins = start
    if car.electric.get('rear'):  # a flat motor round the shaft, between engine and clutch
        big, long = (q * MM for q in a['mate'])
        inner = min(62.0, 0.62 * big)
        out.append(('motor at the gearbox, windings and case', rod(on(crank, start + 6 * s), on(crank, start + (6 + long) * s), big, inner), 'metal'))
        out.append(('motor at the gearbox, rotor on the shaft', rod(on(crank, start + 1 * s), on(crank, start + (14 + long) * s), 15).fuse(rod(on(crank, start + 12 * s), on(crank, start + long * s), inner - 2)).clean(), 'steel'))
        start += (14 + long) * s
    if car.plan.place == 'pair':  # five gears in a row bring both engines to one shaft
        c = a['engine_wide'] / 4 * MM + 12
        r5, z5 = c / 4, crank_z
        for k, y in enumerate((-c, -c / 2, 0.0, c / 2, c)):
            out.append((f'joining gear {k + 1}', gear((start + 10 * s, y, z5), X, r5, 26, 13.0 if y else 15.0), 'steel'))
            out.append((f'joining shaft {k + 1}', rod((start + 1 * s, y, z5), (start + (43 if y else 52) * s, y, z5), 12.6 if y else 14.6), 'steel'))
        case = box((start + 3 * s, start + 44 * s), (-c - r5 - 14, c + r5 + 14), (z5 - r5 - 14, z5 + r5 + 14), 12).cut(box((start + 8 * s, start + 39 * s), (-c - r5 - 9, c + r5 + 9), (z5 - r5 - 9, z5 + r5 + 9), 8))
        case = case.cut(*[rod((start - 9 * s, y, z5), (start + 60 * s, y, z5), 16.0) for y in (-c, -c / 2, 0.0, c / 2, c)])
        out.append(('joining gear case', one(case), 'cast'))
        start += 46 * s
    # clutch: a pack of seven plates in a basket
    torque = car.card['torque'] * car.plan.engines
    r = 92.0
    basket = rod(on(crank, start + 6 * s), on(crank, start + 58 * s), r, r - 7).fuse(rod(on(crank, start + 2 * s), on(crank, start + 9 * s), r, 20)).clean()
    out.append(('clutch basket', one(basket), 'steel'))
    out += [(f'clutch plate {k + 1}', rod(on(crank, start + (13 + 6 * k) * s), on(crank, start + (16.4 + 6 * k) * s), r - 8.5, 30), 'black' if k % 2 else 'metal') for k in range(7)]
    # down and beside
    apart = float(np.hypot(main[1] - crank[1], main[2] - crank[2]))
    x_drop = start + 72 * s
    step = on(crank, 0) - on(main, 0)
    del step
    n = max(int(round(apart / MODULE)), 9)
    out.append(('input shaft with its gear', fuse([rod(on(crank, start + 11 * s), on(crank, x_drop + 52 * s), 14.5), rod(on(crank, start + 12 * s), on(crank, start + 56 * s), 29.0), gear(on(crank, x_drop), X, apart / 2, 38)]), 'steel'))
    # gear pairs
    final = float(np.clip(reductions[-1] / 0.80, 2.4, 4.2))
    pairs = [g / final for g in reductions]
    c = float(np.hypot(main[1] - lay[1], main[2] - lay[2]))
    ring_r = min(108.0, 36.0 * final)
    pinion_r = ring_r / final
    first = axle[0] + s * (pinion_r * 0 + 128)
    room = abs((a['gearbox'][0 if behind else 1]) * MM - first) - 34
    wide = float(np.clip(room / len(pairs) - 5, 12, 26))
    tools_main, tools_lay = [], []
    x = first
    order = list(range(len(pairs)))
    for k in order:
        r1 = c / (1 + pairs[k])
        tools_main.append(gear(on(main, x), X, r1, wide, module=3.0))
        tools_lay.append((k, gear(on(lay, x), X, c - r1, wide, 22.0, module=3.0)))
        x += s * (wide + 5)
    last = x
    out.append(('main shaft with its gears', fuse([rod(on(main, x_drop - 4 * s), on(main, last + 14 * s), 15.0), gear(on(main, x_drop), X, apart / 2, 38), *tools_main]), 'steel'))
    out += [(f'gear {k + 1}', one(g), 'steel') for k, g in tools_lay]
    out.append(('pinion shaft', fuse([rod(on(lay, axle[0] + s * 70), on(lay, last + 14 * s), 21.5), cq.Solid.makeCone(pinion_r * 0.62, pinion_r, 46, vec(on(lay, axle[0] + s * 58)), vec(X))]), 'steel'))
    # differential with the bevel gear beside it
    y_ring = 40.0
    ring = cq.Solid.makeCone(ring_r, ring_r - 26, 20, vec(axle + (0, y_ring + 6, 0)), vec((0, -1, 0))).cut(rod(axle + (0, -90, 0), axle + (0, 90, 0), 58))
    ring = ring.cut(cq.Solid.makeCone(pinion_r * 0.62 + 2, pinion_r + 2, 46, vec(on(lay, axle[0] + s * 58)), vec(X)))
    case = rod(axle + (0, -61, 0), axle + (0, y_ring + 24, 0), 57, 40).fuse(rod(axle + (0, -67, 0), axle + (0, -57, 0), 57, 21), rod(axle + (0, y_ring + 20, 0), axle + (0, y_ring + 30, 0), 57, 21)).clean()
    out.append(('bevel gear', one(ring), 'steel'))
    out.append(('differential case', one(case), 'metal'))
    out += [(f'differential plate {k + 1}', rod(axle + (0, -56 + 7 * k, 0), axle + (0, -52 + 7 * k, 0), 39, 20.5), 'black') for k in range(6)]
    for sign, y0, y1 in ((1, 6, 178), (-1, -178, -14)):
        lo, hi = sorted((y0, y1))
        out.append((f'output shaft, {"left" if sign > 0 else "right"}', rod(axle + (0, lo, 0), axle + (0, hi, 0), 19.5), 'steel'))
    for name, line, at, inner_r, outer_r in (('main shaft', main, last + 1 * s, 15.1, 31.0), ('pinion shaft', lay, last + 1 * s, 21.6, 38.0)):
        out.append((f'bearing of the {name}', rod(on(line, at), on(line, at + 11 * s), outer_r, inner_r), 'metal'))
    out += [(f'bearing of the output shaft, {n}', rod(axle + (0, k * 138, 0), axle + (0, k * 156, 0), 39.6, 19.7), 'metal') for k, n in ((1, 'left'), (-1, 'right'))]
    # housing: a bell over the clutch, a case round the rest, 6 mm thick
    lo_z, hi_z = min(main[2], crank_z) - 74, axle[2] + 112
    x_far = last + 26 * s
    parts, holes = [], []
    bell_x = x_drop - 6 * s
    parts.append(rod(on(crank, start), on(crank, bell_x + 30 * s), r + 16))
    holes.append(rod(on(crank, start - 2 * s), on(crank, bell_x + 24 * s), r + 9))
    y0, y1 = -83.7 - c * 0.80 - 10, 118.0
    y0 = max(y0, -168.0)
    parts.append(box((bell_x - 0, x_far), (y0, y1), (lo_z, hi_z), 18))
    holes.append(box((bell_x + 6 * s, x_far - 6 * s), (y0 + 6, y1 - 6), (lo_z + 6, hi_z - 6), 14))
    for sign in (1, -1):
        parts.append(rod(axle + (0, sign * 60, 0), axle + (0, sign * 168, 0), 52))
        holes.append(rod(axle + (0, sign * 50, 0), axle + (0, sign * 169, 0), 40))
    case = fuse(parts).cut(*holes)
    out.append(('gearbox housing', one(case), 'carbon' if car.plan.carbon else 'cast'))
    return out, {'final': final, 'pairs': pairs, 'far': x_far, 'low': lo_z, 'high': hi_z, 'side': (y0, y1), 'torque': torque, 'start': begins, 'crank': crank_z, 'teeth': n, 'way': s}


__all__ = ['banks', 'engine', 'gear', 'gearbox', 'place', 'turbo']
