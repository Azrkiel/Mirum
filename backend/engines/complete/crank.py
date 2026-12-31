"""The crankshaft with its counterweights, bearings, gear and flywheel; the rods and the pistons with all that belongs to them."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .mir import Part, at, frame, hull, ring_points, turn


def _journal(p, radius, fillet, low, high, m=None):
    """A journal between two webs with its rounded corners, and 1 mm of it inside each web."""
    q = 1 - math.sqrt(0.5)
    a = radius + fillet
    return p.revolve([(0, low - 1), (a, low - 1), (a, low), ('arc', radius + fillet * q, low + fillet * q, radius, low + fillet), (radius, high - fillet), ('arc', radius + fillet * q, high - fillet * q, a, high),
                      (a, high + 1), (0, high + 1)], m)


def plugs(S) -> list:
    """(radius of the circle, angles, radius, depth) of the tungsten in one web."""
    r = 0.2 * S.swing
    return [(S.swing - r - 3.0, a, r, S.web - 2.0) for a in ((180, 131, 229) if S.v.get('plugs', 3) == 3 else (155, 205))]


def shaft(S) -> Part:
    p = Part('crankshaft', 'crank steel', 'loads', 'journals, webs and corners as the search sized them for bending and twist (IACS UR M53, reserve 1.15); one oil hole for every rod')
    w = S.web
    faces = []
    solids = []
    for k, z in enumerate(S.main_z):
        solids.append(_journal(p, S.main_r, S.fillet, z - S.main_width / 2, z + S.main_width / 2))
    for z, a in zip(S.throw_z, S.throws):
        m = turn('Z', 90 - a)  # X to the crank pin: the shaft turns from up to the right
        out = m @ at(S.r, 0, 0)
        solids.append(_journal(p, S.pin_r, S.fillet, z - S.pin_width / 2, z + S.pin_width / 2, out))
        for side in (-1, 1):
            low = z + side * S.pin_width / 2 + (0 if side > 0 else -w)
            middle = abs(z + side * S.pitch / 2) < 1e-6  # beside the middle bearing the web carries the thrust washer
            round_ = 46.0 * S.main / 68.679 if middle else S.web_main
            solids.append(p.prism(hull([(0, 0, round_), (S.r, 0, S.web_pin)]), low, low + w, m))
            c, s = math.cos(math.radians(108)), math.sin(math.radians(108))
            solids.append(p.prism([(S.swing * c, S.swing * s), ('arc', -S.swing, 0, S.swing * c, -S.swing * s)], low, low + w, m))
            faces.append((m, z + side * S.pin_width / 2, side))
    # front: the seat of the gear; rear: the flange of the flywheel
    front, rear = S.main_z[0] - S.main_width / 2, S.main_z[-1] + S.main_width / 2
    solids.append(p.cyl(S.nose_r, front - S.nose_long, front + 1))
    solids.append(p.cyl(S.flange_r, rear + 0.5, rear + 0.5 + S.flange_thick))
    solids.append(p.cyl(S.main_r + S.fillet, rear - 0.5, rear + 1))
    body = p.join(solids[0], *solids[1:])
    cuts = [p.tube(S.main_r + S.fillet + 1, S.nose_r, front - 2.0, front)]  # the gear stands on a flat face
    for m, face, side in faces:
        for radius, a, r, deep in plugs(S):
            q = math.radians(a)
            place = m @ at(radius * math.cos(q), radius * math.sin(q), 0)
            cuts.append(p.cyl(r, face - (0.5 if side > 0 else deep), face + (deep if side > 0 else 0.5), place))
    # oil: a hole across every main journal, and from its middle one or two to the rods beside it
    feeds = {k: [] for k in range(S.rows + 1)}
    for j, (z, a) in enumerate(zip(S.throw_z, S.throws)):
        for m_, part in enumerate(S.part):
            feeds[j if part < 1e-9 else j + 1].append((z + part, a))
    for k, zm in enumerate(S.main_z):
        way = math.radians(90 - (S.throws[min(k, S.rows - 1)]))
        cuts.append(p.cyl(2.5, -S.main_r - 1, S.main_r + 1, frame((0, 0, zm), (-math.sin(way), math.cos(way), 0))))
        for z, a in feeds[k]:
            q = math.radians(90 - a)
            pin = np.array([S.r * math.cos(q), S.r * math.sin(q), z])
            ahead = q - math.radians(50)  # the hole comes out ahead of the pin's top, where the film is thick
            end = pin + (S.pin_r + 1) * np.array([math.cos(ahead), math.sin(ahead), 0])
            start = np.array([0, 0, zm])
            cuts.append(p.cyl(2.0, 0, float(np.linalg.norm(end - start)), frame(start, end - start)))
    # threads of the gear's and the flywheel's screws
    tool, ridge = stock._inner(p, 6, 1.0, front, 16.0)
    cuts.append(p.round(p.move(tool, at(S.gear_bolts_r, 0, 0)), 6))
    p.meta['gear_ridge'] = ridge - front
    cuts.append(p.cyl(2.5, front - 1, front + 7, turn('Z', 30) @ at(S.gear_bolts_r, 0, 0)))
    end = rear + 0.5 + S.flange_thick
    tool, ridge = stock._inner(p, 10, 1.0, end - 24.0, 24.0)
    cuts.append(p.round(p.move(tool, turn('Z', 22.5) @ at(S.wheel_bolts_r, 0, 0)), 8))
    p.meta['wheel_ridge'] = ridge - end
    for x, y in ring_points(S.wheel_bolts_r, 2, 0):
        cuts.append(p.cyl(4.0, rear - 6, rear + S.flange_thick + 2, at(x, y, 0)))
    p.cut(body, *cuts)
    return p


def weight_plug(S) -> Part:
    _, _, r, deep = plugs(S)[0]
    p = Part('counterweight_plug', 'tungsten', 'loads', 'pressed into the webs: the counterweights have little room, so a part of them is tungsten')
    p.revolve([(0, 0), (r - 0.5, 0), (r, 0.5), (r, deep), (0, deep)])
    return p


def half_shell(name, title, radius, wall, wide, oil: bool, why) -> Part:
    """The upper half (Y > 0) of a pair of bearing shells about Z; the lower one is the same turned over."""
    p = Part(name, 'shell', 'loads', why, title=title)
    a, b = radius, radius + wall
    body = p.prism([(b, 0), ('arc', 0, b, -b, 0), (-a, 0), ('arc', 0, a, a, 0)], -wide / 2, wide / 2)
    if not oil:  # its inner edges make room for the rounded corners of the pin
        body = p.cut(body, p.cone(a + 0.45, a - 0.1, -wide / 2 - 0.05, -wide / 2 + 1.5), p.cone(a - 0.1, a + 0.45, wide / 2 - 1.5, wide / 2 + 0.05))
    if oil:  # a groove that keeps the hole of the shaft under pressure for half a turn, and two holes into the housing's gallery
        body = p.cut(body, p.tube(a + 0.9, a - 1, -1.75, 1.75), *[p.cyl(2.5, a - 1, b + 1, frame((0, 0, 0), (math.cos(math.radians(q)), math.sin(math.radians(q)), 0), (0, 0, 1))) for q in (50, 130)])
    return p


def thrust_washer(S) -> Part:
    p = Part('thrust_washer', 'shell', 'loads', 'half a ring on each side of the middle main bearing, takes the push of the clutch')
    a, b = S.main_r + S.fillet + 0.6, 45.0 * S.main / 68.679
    t = 2.3
    body = p.prism([(b, 0.15), ('arc', 0, b, -b, 0.15), (-a, 0.15), ('arc', 0, a, a, 0.15)], 0, t)
    p.cut(body, *[p.cyl(1.2, a - 1, b + 1, frame((0, 0, t), (math.cos(math.radians(q)), math.sin(math.radians(q)), 0), (0, 0, 1))) for q in (45, 90, 135)])
    return p


# ---------------------------------------------------------------- rods
def rod_sizes(S) -> dict:
    """The rod in its own frame: the middle of the big end at 0, the small end at Y = rod, Z along the pins."""
    bolt = 8 if S.pull * 1.25 / 2 < 0.8 * stock.pull(39.2) else 10
    u = S.pin_house + bolt / 2 + 0.25
    small = S.wrist / 2 + 0.012 + 1.2
    flange, high = 0.0, 26.0 * S.bore / 81.305
    thick = S.rod_width
    # an I of the area that the loads ask for: how thick its flanges are when its web is 5/8 of the width
    web = 0.62 * thick
    flange = (S.shank - web * high) / (2 * (thick - web))
    return {'bolt': bolt, 'u': u, 'half': u + bolt / 2 + 1.8, 'small': small, 'small_out': small + 4.0, 'web': web, 'flange': max(flange, 3.0), 'high': high, 'cap': S.pin_house + 6.0, 'seat': 18.0, 'thread': 2.2 * bolt}


def rod(S) -> Part:
    z = rod_sizes(S)
    w, L = S.rod_width / 2, S.rod
    p = Part('rod', 'titanium', 'loads', f'H section of {S.shank:.0f} mm2, from {S.pull / 1e3:.0f} kN of pull at top speed and {S.push / 1e3:.0f} kN of push at the highest pressure', title='connecting rod')
    top = z['seat'] + 4
    big = p.prism([(-z['half'], 0), (z['half'], 0), (z['half'], top - 4), (z['half'] - 4, top), (z['high'] / 2 + 6, top + 12), (z['high'] / 2, top + 26), (z['high'] / 2 - 1.5, L - z['small_out'] * 0.75),
                   (-z['high'] / 2 + 1.5, L - z['small_out'] * 0.75), (-z['high'] / 2, top + 26), (-z['high'] / 2 - 6, top + 12), (-z['half'] + 4, top), (-z['half'], top - 4)], -w, w)
    body = p.join(big, p.cyl(z['small_out'], -w, w, at(0, L, 0)))
    deep = (S.rod_width - z['web']) / 2
    a, b = S.pin_house + 9, L - z['small_out'] - 2
    inner = z['high'] / 2 - z['flange']
    from .mir import rounded
    pocket = rounded([(-inner, a), (inner, a), (inner - 1, b), (-inner + 1, b)], 3.0)
    cuts = [p.prism(pocket, w - deep, w + 1), p.prism(pocket, -w - 1, -w + deep), p.cyl(S.pin_house, -w - 1, w + 1), p.cyl(z['small'], -w - 1, w + 1, at(0, L, 0)),
            p.cone(S.pin_house + 3.4, S.pin_house, -w - 0.4, -w + 3.0)]  # room for the rounded corner of the crank pin
    cuts.append(p.cyl(1.5, L + z['small'] - 1, L + z['small_out'] + 1, frame((0, 0, 0), (0, 1, 0), (0, 0, 1))))
    for x in (-z['u'], z['u']):  # threads for the screws of the cap
        tool, ridge = stock._inner(p, z['bolt'], 1.0, 0.0, z['thread'])
        cuts.append(p.move(tool, frame((x, 0, 0), (0, 1, 0), (1, 0, 0))))
        p.meta['ridge'] = ridge
    p.cut(body, *cuts)
    p.meta['pitch'] = 1.0
    return p


def rod_cap(S) -> Part:
    z = rod_sizes(S)
    w = S.rod_width / 2
    p = Part('rod_cap', 'titanium', 'loads', 'holds the lower half of the big end against the pull at top speed', title='rod cap')
    seat = -z['seat']
    c = z['cap']
    r = 7.0 * z['bolt'] / 8
    inner = z['u'] - r - 0.5  # the ring goes past the screw heads inside them
    side = math.sqrt(max(c**2 - inner**2, 1.0))
    body = p.prism([(-z['half'], 0), (-z['half'], seat), (-inner, seat), (-inner, -max(side, 14.5)), ('arc', 0, -c, inner, -max(side, 14.5)), (inner, seat), (z['half'], seat), (z['half'], 0)], -w, w)
    cuts = [p.cyl(S.pin_house, -w - 1, w + 1), p.cone(S.pin_house + 3.4, S.pin_house, -w - 0.4, -w + 3.0)]
    for x in (-z['u'], z['u']):
        cuts += [p.cyl(z['bolt'] / 2 + 0.01, seat - 1, 1, frame((x, 0, 0), (0, 1, 0), (1, 0, 0))), p.cyl(r, seat - 30, seat, frame((x, 0, 0), (0, 1, 0), (1, 0, 0)))]
    p.cut(body, *cuts)
    return p


def bush(S) -> Part:
    p = Part('rod_bush', 'copper beryllium', 'loads', 'pressed into the small end; takes more than tin bronze', title='small end bush')
    a, b, w = S.wrist / 2 + 0.012, rod_sizes(S)['small'], S.rod_width / 2 - 0.2
    p.cut(p.tube(b, a, -w, w), p.cyl(1.5, a - 1, b + 1, frame((0, 0, 0), (0, 1, 0), (0, 0, 1))))
    return p


# ---------------------------------------------------------------- pistons
RINGS = (('ring_top', 4.0, 1.0, 3.0), ('ring_second', 7.6, 1.0, 3.2), ('ring_oil', 11.2, 2.0, 2.6))  # under the crown, height, width; mm for an 81 mm bore


def pin_long(S) -> float:
    return round(0.70 * S.bore, 1)


def piston(S) -> Part:
    """The middle of its pin at 0, the crown up along Y, the pin along Z, X across the bank."""
    p = Part('piston', 'piston aluminium', 'loads', f'crown of {S.crown:.1f} mm for {S.p_max * 1.12:.0f} bar; its dome makes the compression {S.ratio:.2f}')
    h, R = S.height, S.R
    up = frame((0, 0, 0), (0, 1, 0), (1, 0, 0))  # Z of the turned shapes along the bore
    k = S.bore / 81.305
    low = h - S.skirt
    land, skirt = R - 0.25, R - 0.05
    belt = h - 15.0 * k
    body = p.revolve([(0, low), (skirt - 0.8, low), (skirt, low + 0.8), (skirt, belt), (land, belt + 0.4), (land, h - 0.5), (land - 0.5, h), (0, h)], up)
    dome = S.v.get('dome', 1.5)
    run = R - 4.5
    if dome > 0.05:
        flat = run - dome / S.tan
        body = p.join(body, p.keep(p.prism([(-run, h - 1), (run, h - 1), (run, h), (flat, h + dome), (-flat, h + dome), (-run, h)], -R, R), p.cyl(run + 0.6, h - 2, h + dome + 5, up)))
    cuts = []
    # hollow under the crown, then the two bosses of the pin come back
    hollow = p.revolve([(0, low - 1), (R - 3.4 * k, low - 1), (R - 3.4 * k, belt - 2), (R - 6.0 * k, belt + 1), (R - 7.2 * k, h - S.crown - 3), (R - 11 * k, h - S.crown), (0, h - S.crown)], up)
    gap, out = S.rod_width / 2 + 0.9, pin_long(S) / 2 + 2.6
    boss = S.wrist / 2 + 4.6 * k
    keep = []
    for side in (-1, 1):
        a, b = sorted((side * gap, side * (out + 0.5)))
        keep.append(p.prism([(-boss, 0), ('arc', 0, -boss, boss, 0), (boss * 0.80, h), (-boss * 0.80, h)], a, b))
        a, b = sorted((side * (out - 4.5 * k), side * (out + 0.5)))
        keep.append(p.box((-R, R), (low - 1, h), (a, b)))  # the walls that tie the bosses to the skirts
    body = p.cut(body, hollow)
    whole = [p.keep(q, p.cyl(skirt - 0.4, -boss if k % 2 == 0 else low, h - 0.6, up)) for k, q in enumerate(keep)]  # the bosses reach under the skirts
    body = p.join(body, *whole)
    for side in (-1, 1):  # beside the bosses there is no skirt
        a, b = sorted((side * (out + 0.5), side * (R + 2)))
        cuts.append(p.box((-R - 2, R + 2), (low - 1, belt - 1.5 * k), (a, b)))
    cuts.append(p.cyl(S.wrist / 2 + 0.008, -R - 1, R + 1))
    for side in (-1, 1):  # grooves of the clips
        z = side * (pin_long(S) / 2 + 0.6)
        cuts.append(p.cyl(S.wrist / 2 + 0.8, z - 0.55, z + 0.55))
    for _, down, high, wide in RINGS:
        cuts.append(p.tube(R + 1, R - (wide + 0.45) * k, h - down * k - high, h - down * k, up))
    d = RINGS[-1]
    cuts.append(p.round(p.cyl(0.8, R - 9 * k, R + 1, frame((0, h - d[1] * k - d[2] / 2, 0), (1, 0, 0), (0, 0, 1))), 1))
    for a in (20, -20, 160, 200):  # oil from the scraper ring back inside
        q = math.radians(a)
        cuts.append(p.cyl(0.9, R - 9 * k, R + 1, frame((0, h - d[1] * k - d[2] / 2, 0), (math.cos(q), 0, math.sin(q)), (0, 1, 0))))
    cuts += pockets(p, S, h)
    p.cut(body, *cuts)
    return p


def pockets(p, S, h) -> list:
    """What the open valves need of the crown: a flat bottomed round pocket square to every valve."""
    out = []
    for kind, side in (('in', 1), ('ex', -1)):
        deep = S.v.get(f'pocket_{kind}', 0.0)
        if deep <= 0:
            continue
        for z in (-S.valve_z, S.valve_z):
            m = S.valve(kind, side, z)
            m = at(0, h, 0) @ m  # at the top the crown lies level with the block's deck
            # the pocket's floor lies ``deep`` under the valve's closed face, counted along the stem
            out.append(p.cyl(S.g[f'valve_{kind}'] / 2 + 1.6, -deep, 30, m))
    return out


def wrist_pin(S) -> Part:
    p = Part('wrist_pin', 'bearing steel', 'loads', 'carries the push over the width of the small end', title='piston pin')
    a, b, L = S.wrist / 2, S.wrist / 2 * 0.55, pin_long(S) / 2
    p.revolve([(b + 1.5, -L), (a - 0.6, -L), (a, -L + 0.6), (a, L - 0.6), (a - 0.6, L), (b + 1.5, L), (b, L - 12), (b, -L + 12)])
    return p


def pin_clip(S) -> Part:
    p = Part('pin_clip', 'spring steel', 'standard', 'round wire ring, as DIN 73130', title='clip of the piston pin')
    r = S.wrist / 2 + 0.3
    ring = p.revolve([('circle', r, 0, 0.5)])
    p.cut(ring, p.prism([(0, 0), (30, -9), (30, 9)], -2, 2))
    return p


def ring(S, which) -> Part:
    """A piston ring as it stands in the bore, from Z = 0 up, with a gap of 0.3 mm."""
    name, _, high, wide = RINGS[which]
    k = S.bore / 81.305
    p = Part(name, 'spring steel', 'standard', ('barrel faced, against gas', 'taper faced, against oil and gas', 'one piece with two scraping edges and a spring behind it')[which], title=('top ring', 'second ring', 'oil ring')[which])
    a, b, h = S.R - 0.01, S.R - wide * k, high - 0.04
    if which == 0:
        body = p.revolve([(b, 0), (a - 0.05, 0), ('arc', a, h / 2, a - 0.05, h), (b, h)])
    elif which == 1:
        body = p.revolve([(b, 0), (a, 0), (a - 0.06, h), (b, h)])
    else:
        body = p.revolve([(b + 0.9, 0), (a, 0), (a, 0.35), (a - 0.7, 0.5), (a - 0.7, h - 0.5), (a, h - 0.35), (a, h), (b + 0.9, h)])
        body = p.cut(body, p.round(p.box((b, a + 1), (-1.5, 1.5), (0.7, h - 0.7)), 12))
    p.cut(body, p.box((b - 1, a + 1), (-0.15, 0.15), (-1, high + 1)))
    return p


def ring_spring(S) -> Part:
    _, _, high, wide = RINGS[2]
    b = S.R - wide * S.bore / 81.305
    p = Part('ring_oil_spring', 'spring steel', 'stand-in', 'the wound spring behind the oil ring, drawn as a ring of the same outside size', title='spring of the oil ring')
    p.cut(p.revolve([('circle', b + 0.35, high / 2 - 0.02, 0.5)]), p.box((b - 2, b + 3), (-0.1, 0.1), (-1, high + 1)))
    return p
