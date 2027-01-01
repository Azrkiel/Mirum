"""Standard parts by rule: screws, studs, nuts, washers, thread inserts, dowels, clips, O-rings, bearings. The sizes are those of the standards named with each.

Threads are real spirals (ISO 68-1), the outer one ``AIR`` smaller all round than the inner one, so that a screw stands in its nut without touching it: a real screw rests on one flank.
``ridge`` of a threaded part says how high the middle of its ridge or groove stands at angle 0, and ``meshed`` turns one part until its ridge stands in the other's groove."""
from __future__ import annotations

import math

from .mir import Part, ring_points, turn

# kg/m3, strength MPa (yield or 0.2 %), what it is
MATERIALS = {
    'crank steel': (7850, 1100, '32CrMoV13 steel, forged or from the bar, nitrided'),
    'steel': (7850, 900, '42CrMo4 steel, hardened and tempered'),
    'gear steel': (7850, 1100, '16NiCr6 steel, case hardened and ground'),
    'bearing steel': (7810, 1700, '100Cr6 steel, through hardened'),
    'screw 12.9': (7850, 1080, 'steel of class 12.9 (ISO 898-1)'),
    'screw 10.9': (7850, 940, 'steel of class 10.9 (ISO 898-1)'),
    'screw A286': (7920, 950, 'A286 stainless steel, for hot joints'),
    'stainless steel': (7900, 230, '1.4301 stainless steel'),
    'spring steel': (7850, 1300, 'spring steel'),
    'titanium': (4430, 880, 'Ti-6Al-4V'),
    'titanium 6242': (4540, 850, 'Ti-6Al-2Sn-4Zr-2Mo, for the hot valves'),
    'gamma titanium': (4000, 450, 'gamma titanium aluminide'),
    'piston aluminium': (2770, 330, '2618A aluminium, forged and machined'),
    'cast aluminium': (2680, 260, 'A357-T6 aluminium, cast and machined'),
    'wrought aluminium': (2810, 480, '7075-T6 aluminium'),
    'magnesium': (1810, 150, 'WE43 magnesium, cast'),
    'carbon': (1550, 600, 'carbon fibre in epoxy or, near heat, in bismaleimide'),
    'copper beryllium': (8360, 700, 'copper with 2 % beryllium'),
    'bronze': (8800, 300, 'CuSn8 bronze'),
    'shell': (7900, 200, 'steel back with a lead bronze and a sputtered layer'),
    'inconel 718': (8190, 1030, 'Inconel 718'),
    'inconel 625': (8440, 400, 'Inconel 625, sheet and tube'),
    'inconel 713': (7910, 740, 'Inconel 713LC, cast'),
    'cast steel': (7700, 300, '1.4849 cast stainless steel'),
    'tungsten': (17500, 600, 'tungsten with nickel and iron'),
    'copper': (8930, 70, 'copper'),
    'viton': (1850, 0, 'fluoro rubber (FKM)'),
    'peek': (1300, 100, 'PEEK, some with glass or carbon fibre'),
    'nylon': (1300, 80, 'PA66 with glass fibre'),
    'gasket steel': (7900, 1100, '1.4310 stainless spring steel sheet, coated'),
    'ceramic': (3900, 300, 'alumina ceramic'),
    'silicon nitride': (3200, 700, 'silicon nitride'),
    'wire': (4500, 0, 'copper wires in PTFE, as a bundle'),
    'electronics': (1900, 0, 'a housing full of electronics, by its average density'),
    'motor': (5500, 0, 'an electric machine, by its average density'),
}
AIR = 0.02  # mm all round between a drawn screw and its nut
COARSE = {2.5: 0.45, 3: 0.5, 4: 0.7, 5: 0.8, 6: 1.0, 7: 1.0, 8: 1.25, 10: 1.5, 12: 1.75, 14: 2.0, 16: 2.0}  # ISO 261
AREA = {3: 5.03, 4: 8.78, 5: 14.2, 6: 20.1, 7: 28.9, 8: 36.6, 10: 58.0, 12: 84.3, 14: 115.0, 16: 157.0}  # stress area, mm2, ISO 898-1
FINE_AREA = {(8, 1.0): 39.2, (10, 1.0): 64.5, (10, 1.25): 61.2, (12, 1.25): 92.1, (12, 1.5): 88.1, (14, 1.5): 125.0, (16, 1.5): 167.0, (7, 1.0): 28.9, (9, 1.0): 51.0}
CAP = {3: (5.5, 3, 2.5, 1.3), 4: (7, 4, 3, 2), 5: (8.5, 5, 4, 2.5), 6: (10, 6, 5, 3), 8: (13, 8, 6, 4), 10: (16, 10, 8, 5), 12: (18, 12, 10, 6)}  # ISO 4762: head, height, key, depth of the socket
FLANGED = {5: (8, 5.8, 11.8), 6: (8, 6.6, 14.2), 8: (10, 8.1, 18.0), 10: (13, 9.2, 22.3), 12: (15, 11.5, 26.6)}  # small hexagon and flange, as ISO 15071/15072 have them: across flats, height, flange
WASHER = {3: (3.2, 6, 0.5), 4: (4.3, 8, 0.8), 5: (5.3, 10, 1.0), 6: (6.4, 11, 1.6), 8: (8.4, 15, 1.6), 10: (10.5, 18, 1.6), 12: (13, 20, 2.0)}  # ISO 7092, small series: hole, outside, thickness
HOLE = {3: 3.4, 4: 4.5, 5: 5.5, 6: 6.6, 7: 7.6, 8: 9.0, 10: 11.0, 12: 13.5}  # ISO 273, medium
BEARINGS = {'61801': (12, 21, 5), '61802': (15, 24, 5), '61803': (17, 26, 5), '61804': (20, 32, 7), '61805': (25, 37, 7), '61806': (30, 42, 7), '61807': (35, 47, 7), '61808': (40, 52, 7),
            '61900': (10, 22, 6), '61901': (12, 24, 6), '61902': (15, 28, 7), '61903': (17, 30, 7), '61904': (20, 37, 9), '61905': (25, 42, 9), '6000': (10, 26, 8), '6001': (12, 28, 8), '6002': (15, 32, 9), '6003': (17, 35, 10), '6202': (15, 35, 11)}  # ISO 15


def pitch(d, fine=None) -> float:
    return fine or COARSE[d]


def _outer(p: Part, d, pt, low, long, air=AIR):
    """The spiral of an outer thread from ``low`` up, and the radius of its core; the shank has to stand there already as a cylinder of that radius."""
    h = math.sqrt(3) / 2 * pt
    core = d / 2 - 5 / 8 * h - h / 16 - air  # the rounded root lies a sixteenth of the triangle deeper
    top = d / 2 - air
    foot = pt / 8 / 2 + (top - core) / math.sqrt(3)
    rounds = max(long / pt - 1.0, 0.5)
    z = low + foot
    tooth = p.coil([(core - 0.15, z - foot), (core, z - foot), (top, z - pt / 16), (top, z + pt / 16), (core, z + foot), (core - 0.15, z + foot)], pt, rounds)
    return tooth, core, z


def _core(d, pt, air=AIR):
    h = math.sqrt(3) / 2 * pt
    return d / 2 - 5 / 8 * h - h / 16 - air


def _inner(p: Part, d, pt, low, long):
    """The tool that cuts an inner thread from ``low`` up: a bore and a spiral that runs out at both ends."""
    h = math.sqrt(3) / 2 * pt
    bore = d / 2 - 5 / 8 * h
    foot = pt / 16 + (d / 2 - bore) / math.sqrt(3)
    rounds = max(math.ceil(long / pt) + 1, 1)
    z = low - pt / 2
    tooth = p.coil([(bore - 0.15, z - foot), (bore, z - foot), (d / 2, z - pt / 16), (d / 2, z + pt / 16), (bore, z + foot), (bore - 0.15, z + foot)], pt, rounds)
    return p.join(p.cyl(bore, low - 0.5, low + long + 0.5), tooth), z  # one body, so that copies of it cost little


def meshed(ridge_of_screw, seat, ridge_of_nut, pt) -> float:
    """Degrees by which the nut has to turn about Z so that its groove takes the ridge of a screw that stands ``seat`` higher."""
    return 360.0 * ((ridge_of_nut - (ridge_of_screw + seat)) / pt % 1.0)


def _label(x) -> str:
    return f'{x:g}'.replace('.', 'p')


def cap_screw(d, long, *, material='screw 12.9', fine=None, name=None) -> Part:
    """ISO 4762. The head's face lies at z = 0, the shank goes down."""
    head, high, key, deep = CAP[d]
    pt = pitch(d, fine)
    p = Part(name or f'cap_screw_m{_label(d)}x{_label(long)}' + (f'x{_label(fine)}' if fine else ''), material, 'standard', f'ISO 4762 M{d:g} x {long:g}', title=f'cap screw M{d:g} x {long:g}')
    b = min(long - 0.5 * pt, 2 * d + 12)
    core = _core(d, pt)
    body = p.revolve([(0, -long), (core - 0.4 * pt, -long), (core, -long + 0.4 * pt), (core, -long + b)] + ([(d / 2 - AIR, -long + b + 0.6 * pt), (d / 2 - AIR, 0)] if long - b > 0.7 * pt else [(core, 0)])
                     + [(head / 2, 0), (head / 2, high - 0.1 * d), (head / 2 - 0.1 * d, high), (0, high)])
    tooth, _, ridge = _outer(p, d, pt, -long + 0.5 * pt, b - 0.5 * pt)
    body = p.join(body, tooth)
    flats = key / math.sqrt(3)
    p.cut(body, p.prism(ring_points(flats, 6), high - deep, high + 1))
    p.meta = {'d': d, 'long': long, 'pitch': pt, 'ridge': ridge, 'head': (head / 2, high), 'key': key, 'tool': (key / math.sqrt(3) + 0.25, 60.0), 'area': _area(d, fine)}
    return p


def flange_screw(d, long, *, material='screw 10.9', fine=None, name=None) -> Part:
    """A screw with a small hexagon and a flange that needs no washer. Face at z = 0."""
    flats, high, wide = FLANGED[d]
    pt = pitch(d, fine)
    p = Part(name or f'flange_screw_m{_label(d)}x{_label(long)}' + (f'x{_label(fine)}' if fine else ''), material, 'standard', f'ISO 15071 M{d:g} x {long:g}, small series', title=f'flange screw M{d:g} x {long:g}')
    b = min(long - 0.5 * pt, 2 * d + 12)
    core = _core(d, pt)
    rim = 0.12 * d
    body = p.revolve([(0, -long), (core - 0.4 * pt, -long), (core, -long + 0.4 * pt), (core, -long + b)] + ([(d / 2 - AIR, -long + b + 0.6 * pt), (d / 2 - AIR, 0)] if long - b > 0.7 * pt else [(core, 0)])
                     + [(wide / 2, 0), (wide / 2, rim), (flats / 2 * 0.99, 0.32 * high), (flats / 2 * 0.99, high), (0, high)])
    tooth, _, ridge = _outer(p, d, pt, -long + 0.5 * pt, b - 0.5 * pt)
    hexagon = p.prism(ring_points(flats / math.sqrt(3), 6), 0.2 * high, high)
    p.join(body, tooth, hexagon)
    p.meta = {'d': d, 'long': long, 'pitch': pt, 'ridge': ridge, 'head': (wide / 2, high), 'key': flats, 'tool': (flats / math.sqrt(3) + 1.6, 60.0), 'area': _area(d, fine)}
    return p


def stud(d, below, plain, above, *, material='screw 12.9', fine=None, name=None, why='') -> Part:
    """A stud: ``below`` mm of thread under z = 0, ``plain`` of a waisted shank, ``above`` of fine thread."""
    pt, pf = pitch(d), fine or pitch(d)
    p = Part(name or f'stud_m{_label(d)}x{_label(round(below + plain + above, 1))}', material, 'loads', why or f'M{d:g} stud', title=f'stud M{d:g} x {below + plain + above:.0f}')
    a, b = _core(d, pt), _core(d, pf)
    waist = min(a, b)
    body = p.revolve([(0, -below), (a - 0.3 * pt, -below), (a, -below + 0.3 * pt), *([(a, 0), (waist, a - waist)] if a - waist > 1e-6 else []), *([(waist, plain - b + waist), (b, plain)] if b - waist > 1e-6 else []), (b, plain + above - 0.4 * pf), (b - 0.4 * pf, plain + above), (0, plain + above)])
    low, _, ridge = _outer(p, d, pt, -below + 0.4 * pt, below - 0.4 * pt)
    high, _, second = _outer(p, d, pf, plain + 0.1 * pf, above - 0.6 * pf)
    body = p.join(body, low, high)
    p.cut(body, p.prism(ring_points(0.28 * d / math.cos(math.pi / 6), 6), plain + above - 0.4 * d, plain + above + 1))
    p.meta = {'d': d, 'below': below, 'long': below + plain + above, 'pitch': pt, 'ridge': ridge, 'pitch_nut': pf, 'ridge_nut': second, 'area': _area(d, fine)}
    return p


def nut(d, *, fine=None, material='steel', high=None, flats=None, twelve=False) -> Part:
    """A nut with a collar on z = 0."""
    pt = pitch(d, fine)
    flats = flats or {5: 8, 6: 8, 7: 10, 8: 10, 10: 13, 12: 15}[d]
    high = high or 1.0 * d
    p = Part(f'nut_m{_label(d)}' + (f'x{_label(fine)}' if fine else ''), material, 'standard', f'ISO 4161 M{d:g}, small series', title=f'flange nut M{d:g}' + (f' x {fine:g}' if fine else ''))
    collar = 0.5 * flats * 1.32
    body = p.join(p.revolve([(0, 0), (collar, 0), (collar, 0.12 * d), (flats / 2 * 0.99, 0.3 * d), (flats / 2 * 0.99, high), (0, high)]), p.prism(ring_points(flats / math.sqrt(3), 6), 0.15 * d, high))
    tool, ridge = _inner(p, d, pt, 0, high)
    p.cut(body, tool)
    p.meta = {'d': d, 'pitch': pt, 'ridge': ridge, 'head': (collar, high), 'tool': (flats / math.sqrt(3) + 1.6, 60.0)}
    return p


def insert(d, long, *, fine=None) -> Part:
    """A solid thread insert for light metal: its top lies at z = 0. Its own outer thread stands in the metal as a plain cylinder."""
    pt = pitch(d, fine)
    outside = insert_hole(d)
    p = Part(f'insert_m{_label(d)}x{_label(long)}' + (f'x{_label(fine)}' if fine else ''), 'stainless steel', 'standard', f'solid thread insert M{d:g}, length {long:g}; its outer thread is drawn as a plain cylinder', title=f'thread insert M{d:g}')
    body = p.cyl(outside, -long, 0)
    tool, ridge = _inner(p, d, pt, -long, long)
    p.cut(body, tool)
    p.meta = {'d': d, 'pitch': pt, 'ridge': ridge, 'long': long, 'outside': outside}
    return p


def insert_hole(d) -> float:
    """Radius of the hole that an insert stands in."""
    return {3: 2.5, 4: 3.0, 5: 3.75, 6: 4.5, 7: 5.0, 8: 6.0, 10: 7.0, 12: 8.0}[d]


def washer(d, *, material='steel') -> Part:
    """On z = 0."""
    hole, outside, thick = WASHER[d]
    p = Part(f'washer_m{_label(d)}', material, 'standard', f'ISO 7092 M{d:g}, 300 HV', title=f'washer M{d:g}')
    p.tube(outside / 2, hole / 2, 0, thick)
    p.meta = {'thick': thick, 'outside': outside / 2}
    return p


def dowel(d, long, *, hollow=0.0, material='bearing steel') -> Part:
    """From z = -long / 2 to long / 2."""
    p = Part(f'dowel_{_label(d)}x{_label(long)}' + (f'_hole_{_label(hollow)}' if hollow else ''), material, 'standard', f'ISO 8734 {d:g} x {long:g}' + (', hollow for a screw' if hollow else ''), title=f'dowel {d:g} x {long:g}')
    r, c = d / 2, 0.12 * d if not hollow else 0.4
    inner = hollow / 2
    p.revolve([(inner, -long / 2), (r - c, -long / 2), (r, -long / 2 + c), (r, long / 2 - c), (r - c, long / 2), (inner, long / 2)])
    p.meta = {'d': d, 'long': long}
    return p


def o_ring(inside, thick, *, material='viton', squeeze=0.2, gap=0.0) -> Part:
    """ISO 3601, drawn as it lies in its groove. Pressed flat between two faces it is ``squeeze`` lower and as much wider; round a spigot it fills the ``gap`` between
    the bottom of its groove and the bore. On z = 0, up to ``height``."""
    area = math.pi / 4 * thick**2
    if gap:
        wide, high = gap - 0.01, area / gap * 1.03
    else:
        high = thick * (1 - squeeze)
        wide = area / high * 1.06
    name = f'o_ring_{_label(round(inside, 2))}x{_label(thick)}' + (f'_in_{_label(round(gap, 2))}' if gap else '')
    p = Part(name, material, 'standard', f'ISO 3601 {inside:g} x {thick:g}, drawn as squeezed in its groove', title=f'O-ring {inside:g} x {thick:g}')
    r, c = inside / 2, 0.22 * min(high, wide)
    p.revolve([(r + c, 0), (r + wide - c, 0), ('arc', r + wide - c * 0.293, c * 0.293, r + wide, c), (r + wide, high - c), ('arc', r + wide - c * 0.293, high - c * 0.293, r + wide - c, high), (r + c, high),
               ('arc', r + c * 0.293, high - c * 0.293, r, high - c), (r, c), ('arc', r + c * 0.293, c * 0.293, r + c, 0)])
    p.meta = {'height': high, 'inside': r, 'outside': r + wide}
    return p


def ring_clip(outside, wide, thick, *, name=None, gap=20.0) -> Part:
    """A clip that springs outward into a groove, as DIN 472 but plain: from z = 0 up."""
    p = Part(name or f'clip_{_label(round(outside, 1))}', 'spring steel', 'standard', f'spring ring for a bore, as DIN 472, for a groove of {outside:g} mm', title=f'clip {outside:g}')
    ring = p.tube(outside / 2, outside / 2 - wide, 0, thick)
    a = math.radians(gap / 2)
    p.cut(ring, p.prism([(0, 0), (outside * math.cos(a), -outside * math.sin(a)), (outside * math.cos(a), outside * math.sin(a))], -1, thick + 1))
    p.meta = {'thick': thick}
    return p


def bearing(code) -> list:
    """The rings, balls and cage of a deep groove ball bearing (ISO 15), about z = 0. The curves of its grooves and the number of its balls are usual values, not those of one maker."""
    bore, outside, wide = BEARINGS[code]
    middle, ball = (bore + outside) / 4, 0.30 * (outside - bore)
    n = int(0.55 * math.pi * 2 * middle / ball)
    groove, b = ball / 2 * 1.03 + 0.01, wide / 2
    c = 0.3
    dip = middle - groove
    lip = 0.29 * (outside - bore) / 2  # thickness of a ring at its shoulder
    y = math.sqrt(groove**2 - (middle - bore / 2 - lip) ** 2) if groove > middle - bore / 2 - lip else 0.6 * ball / 2
    inner = Part(f'bearing_{code}_inner_ring', 'bearing steel', 'standard', f'ISO 15, {code}: {bore} x {outside} x {wide}', title=f'bearing {code}, inner ring')
    r0, r1 = bore / 2, bore / 2 + lip
    inner.revolve([(r0 + c, -b), (r1, -b), (r1, -y), ('arc', dip, 0, r1, y), (r1, b), (r0 + c, b), (r0, b - c), (r0, -b + c)])
    outer = Part(f'bearing_{code}_outer_ring', 'bearing steel', 'standard', f'ISO 15, {code}', title=f'bearing {code}, outer ring')
    r2, r3 = outside / 2, outside / 2 - lip
    outer.revolve([(r3, -b), (r2 - c, -b), (r2, -b + c), (r2, b - c), (r2 - c, b), (r3, b), (r3, y), ('arc', middle + groove, 0, r3, -y)])
    one = Part(f'bearing_{code}_ball', 'silicon nitride', 'standard', f'ISO 3290 ball {ball:.2f}', title=f'bearing {code}, ball')
    one.ball(ball / 2)
    cage = Part(f'bearing_{code}_cage', 'peek', 'standard', f'{n} pockets', title=f'bearing {code}, cage')
    body = cage.tube(middle + 0.16 * ball, middle - 0.16 * ball, -min(b - 0.3, 0.62 * ball), min(b - 0.3, 0.62 * ball))
    cage.cut(body, cage.round(cage.cyl(ball / 2 + 0.05, middle - ball, middle + ball, _along_x()), n))
    whole = {'inner': inner, 'outer': outer, 'ball': one, 'cage': cage, 'n': n, 'middle': middle, 'size': (bore, outside, wide)}
    return whole


def _along_x():
    from .mir import frame
    return frame((0, 0, 0), (1, 0, 0), (0, 1, 0))


def _area(d, fine):
    return FINE_AREA.get((d, fine), AREA.get(d, 0.0)) if fine else AREA.get(d, 0.0)


def pull(area, grade=12.9, share=0.75) -> float:
    """N of a screw tightened to ``share`` of its proof load (ISO 898-1)."""
    return share * {12.9: 970, 10.9: 830, 8.8: 600, 'A286': 660}[grade] * area


def turned(m, angle):
    return m @ turn('Z', angle)


def lip_seal(inside, outside, wide) -> Part:
    """A shaft seal: its steel case and rubber body, from Z = 0 to ``wide``; the lip looks to Z = 0 and is drawn as it lies on the shaft."""
    p = Part(f'lip_seal_{_label(inside)}x{_label(outside)}x{_label(wide)}', 'viton', 'standard', f'ISO 6194 {inside:g} x {outside:g} x {wide:g}, the steel ring inside it counted as rubber', title=f'shaft seal {inside:g} x {outside:g} x {wide:g}')
    a, b = inside / 2, outside / 2
    p.revolve([(b, 0), (b, wide), (a + 0.5, wide), (a + 0.05, wide - 0.6), (a + 1.6, wide - 1.6), (a + 1.6, 0.45 * wide), (a, 0.32 * wide), (a + 1.6, 0.12 * wide), (a + 3.2, 0.2 * wide), (a + 3.2, wide - 2.4), (b - 1.6, wide - 2.4), (b - 1.6, 0)])
    return p
