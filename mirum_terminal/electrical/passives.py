"""Resistors, capacitors, coils, a trimmer and fuses."""
from __future__ import annotations

import math

from .component import BACK, DOWN, LEFT, RIGHT, UP, Component, Drawing, engineering, family, size
from .draft import bend, box, circle, middle
from .forms import TIN, Body

COLORS = ('#17181a', '#6b3f22', '#b3261e', '#dd7422', '#e6c229', '#2f8f46', '#2456a6', '#7a3fa0', '#7d8084', '#f1f1ee')
GOLD, SILVER = '#c9a227', '#c3c7cb'
IEC_COLORS = ('Color code of resistors: IEC 60062', 'https://webstore.iec.ch/en/publication/25491')
CHIPS = {'0402': (1.05, 0.54, 0.35, 0.0625), '0603': (1.6, 0.825, 0.45, 0.1), '0805': (2.0, 1.25, 0.5, 0.125), '1206': (3.2, 1.6, 0.55, 0.25), '2512': (6.3, 3.2, 0.55, 1.0)}
CHIP_SIZES = ('Sizes of chip parts: IEC 60115-8 and EIA-481', '')
AXIAL = {0.25: (6.3, 2.4, 0.6), 0.5: (9.0, 3.2, 0.7), 1.0: (11.0, 4.5, 0.8), 2.0: (15.0, 5.0, 0.8), 5.0: (24.0, 8.0, 0.8)}  # watts -> body length, width, lead
CANS = {5: (11, 2.0, 0.5), 6: (11, 2.5, 0.5), 8: (12, 3.5, 0.6), 10: (16, 5.0, 0.6), 13: (20, 5.0, 0.6), 16: (25, 7.5, 0.8), 18: (35, 7.5, 0.8)}  # width -> height, legs apart, leg


def bands(ohms: float) -> list:
    """The colors of the rings: two figures and the tens for a value of the E24 row, three and the tens for a finer one."""
    for figures in (2, 3):
        power = math.floor(math.log10(ohms) + 1e-9) - figures + 1
        whole = round(ohms / 10 ** power)
        if whole == 10 ** figures:
            whole, power = whole // 10, power + 1
        if abs(whole * 10 ** power - ohms) <= 1e-6 * ohms or figures == 3:
            if not -2 <= power <= 9:
                continue
            tens = COLORS[power] if power >= 0 else GOLD if power == -1 else SILVER
            return [COLORS[int(c)] for c in str(whole)] + [tens, GOLD if figures == 2 else COLORS[1]]
    return [COLORS[0]] * 3


def _resistor(d: Drawing, ohms: float, watts: float, volts: float, **more) -> Component:
    amps = math.sqrt(watts / ohms)
    return d.done('resistor', lambda use: f'R1 a b {ohms:.9g}', ('a', 'b'), limits={'watts': watts, 'volts': volts}, rated={'volts': min(volts, amps * ohms), 'amps': min(volts / ohms, amps)},
                  facts=(('Resistance', engineering(ohms, 'ohm')), ('Power', f'{watts:g} W'), ('Voltage', f'at most {volts:g} V')), typical=('largest voltage',), **more)


@family('resistor-axial', 'Resistor with leads', 'A film resistor with its color rings for the value, on two bent leads', 'Resistors, capacitors and coils',
        size('ohms', 4700.0, 'Resistance', 'ohm', low=0.1, high=1e8), size('watts', 0.25, 'Power', 'W', choices=tuple(AXIAL)))
def axial(d: Drawing, ohms: float, watts: float) -> Component:
    long, wide, lead = AXIAL[watts]
    r, w = wide / 2, long
    span = math.ceil((long + 3.2) / 2.54) * 2.54
    k = r * 0.22
    body = d.piece('body', '#d9c29a' if watts < 1 else '#8fa3b0')
    body.add(body.turned('X', [(-w / 2, 0), ('to', -w / 2, r - k), ('arc', -w / 2 + k * 0.293, r - k * 0.293, -w / 2 + k, r), ('to', -w * 0.27, r), ('to', -w * 0.23, r * 0.88), ('to', w * 0.23, r * 0.88),
                               ('to', w * 0.27, r), ('to', w / 2 - k, r), ('arc', w / 2 - k * 0.293, r - k * 0.293, w / 2, r - k), ('to', w / 2, 0)]))
    found = bands(ohms)
    spots = [-0.36, *(-0.36 + 0.21 + 0.115 * i for i in range(len(found) - 2)), 0.36]
    for n, (color, at) in enumerate(zip(found, spots), 1):
        ring = d.piece(f'ring_{n}', color)
        x, half, rr = at * w, w * 0.03, r if abs(at) > 0.27 else r * 0.88
        ring.add(ring.turned('X', [(x - half, rr), ('to', x + half, rr), ('to', x + half, rr + 0.02), ('to', x - half, rr + 0.02)]))
    for name, sign, way in (('a', -1, DOWN), ('b', 1, DOWN)):
        wire = d.piece(f'lead_{name}', TIN)
        wire.add(wire.tube('XZ', 0, bend([(sign * w / 2, 0), (sign * span / 2, 0), (sign * span / 2, -r - 4)], 0.9), lead / 2))
        d.terminal(name, wire, (sign * span / 2, 0, -r - 4), way)
    return _resistor(d, ohms, watts, 250 if watts < 0.5 else 350 if watts < 2 else 500, basis=(IEC_COLORS,), title=f'Resistor, {engineering(ohms, "ohm")}', size=(span + lead, wide + 0.04, wide + 4.02))


def _pads(w: float, deep: float) -> tuple:
    return ((-w / 2, 0, w * 0.45, deep), (w / 2, 0, w * 0.45, deep))


def _ends(d: Drawing, found: dict, w: float, h: float) -> None:
    for name, word, sign, way in (('a', 'end_1', -1, LEFT), ('b', 'end_2', 1, RIGHT)):
        d.terminal(name, found[word], (sign * w / 2, 0, h / 2), way)


@family('resistor-chip', 'Chip resistor', 'A resistor for the surface of a board', 'Resistors, capacitors and coils', size('ohms', 4700.0, 'Resistance', 'ohm', low=0.01, high=1e8), size('size', '0805', 'Size', choices=tuple(CHIPS)))
def chip(d: Drawing, ohms: float, size: str) -> Component:
    w, deep, h, watts = CHIPS[size]
    _ends(d, d.dressed(Body(w, deep, h, pads=_pads(w, deep), says=size, kind='resistor')), w, h * 0.88)
    return _resistor(d, ohms, watts, {'0402': 50, '0603': 75, '0805': 150}.get(size, 200), basis=(CHIP_SIZES,), title=f'Chip resistor {size}, {engineering(ohms, "ohm")}', size=(w, deep, h))


def _capacitor(d: Drawing, farads: float, volts: float, ohms: float, pins=('a', 'b'), **more) -> Component:
    a, b = pins
    return d.done('capacitor', lambda use: f'C1 {a} inner {farads:.9g}\nR1 inner {b} {ohms:.6g}\nR2 {a} {b} {max(1e6, 100 / farads):.6g}', pins, limits={'volts': volts, **({'one_way': 1} if a == 'plus' else {})}, rated={'volts': volts, 'amps': volts / max(1e6, 100 / farads)},
                  facts=(('Capacitance', engineering(farads, 'F')), ('Voltage', f'at most {volts:g} V'), ('Resistance in series', engineering(ohms, 'ohm'))), typical=('resistance in series', 'leakage'), **more)


@family('capacitor-chip', 'Chip capacitor', 'A ceramic capacitor for the surface of a board', 'Resistors, capacitors and coils', size('microfarads', 0.1, 'Capacitance', 'uF', low=1e-6, high=100), size('volts', 50.0, 'Voltage', 'V', low=4, high=1000), size('size', '0805', 'Size', choices=tuple(CHIPS)[:4]))
def ceramic(d: Drawing, microfarads: float, volts: float, size: str) -> Component:
    w, deep, h, _ = CHIPS[size]
    h = deep * 0.95
    _ends(d, d.dressed(Body(w, deep, h, pads=_pads(w, deep), says=size, kind='capacitor')), w, h)
    return _capacitor(d, microfarads * 1e-6, volts, 0.02, basis=(CHIP_SIZES,), title=f'Chip capacitor {size}, {engineering(microfarads * 1e-6, "F")}', size=(w, deep, h))


@family('capacitor-electrolytic', 'Electrolytic capacitor', 'A can with its sleeve, vent and two legs', 'Resistors, capacitors and coils', size('microfarads', 470.0, 'Capacitance', 'uF', low=0.1, high=22000), size('volts', 25.0, 'Voltage', 'V', low=4, high=450),
        size('diameter', 10, 'Diameter', 'mm', choices=tuple(CANS)))
def electrolytic(d: Drawing, microfarads: float, volts: float, diameter: int) -> Component:
    high, apart, leg = CANS[diameter]
    found = d.dressed(Body(diameter, diameter, high, True, holes=((-apart / 2, 0, leg + 0.2), (apart / 2, 0, leg + 0.2)), says='radial', below=5.0))
    stripe = d.piece('stripe', '#c9ced6')  # on the side of the minus leg
    r = diameter / 2
    a, b = math.radians(-24), math.radians(24)
    spot = lambda q, x: (q * math.cos(x), q * math.sin(x))
    stripe.add(stripe.prism('XY', high * 0.14 + 1.3, high - min(0.6, r * 0.2) - 0.2, [spot(r, a), ('to', *spot(r + 0.03, a)), ('arc', r + 0.03, 0, *spot(r + 0.03, b)), ('to', *spot(r, b)), ('arc', r, 0, *spot(r, a))]))
    d.terminal('plus', found['leg_a'], (-apart / 2, 0, -5), DOWN)
    d.terminal('minus', found['leg_b'], (apart / 2, 0, -5), DOWN)
    return _capacitor(d, microfarads * 1e-6, volts, round(1.2 / math.sqrt(microfarads * volts / 25), 4), ('plus', 'minus'), title=f'Electrolytic capacitor, {engineering(microfarads * 1e-6, "F")} {volts:g} V', size=(diameter + 0.03, diameter, high + 5),
                      basis=(('Cans and legs: the usual sizes of radial capacitors, as in IEC 60384-4', ''),))


@family('capacitor-disc', 'Ceramic disc capacitor', 'A round ceramic capacitor on two legs', 'Resistors, capacitors and coils', size('nanofarads', 10.0, 'Capacitance', 'nF', low=0.001, high=100), size('volts', 50.0, 'Voltage', 'V', low=16, high=1000), size('diameter', 5.0, 'Diameter', 'mm', low=4, high=16))
def disc(d: Drawing, nanofarads: float, volts: float, diameter: float) -> Component:
    apart = 2.5 if diameter < 5 else 5.0 if diameter < 9 else 7.5
    apart = min(apart, diameter * 0.9) if diameter < 5 else apart if apart < diameter else 2.5
    found = d.dressed(Body(diameter, 2.5, diameter, holes=((-apart / 2, 0, 0.8), (apart / 2, 0, 0.8)), says='disc', below=5.0))
    d.terminal('a', found['leg_a'], (-apart / 2, 0, -5), DOWN)
    d.terminal('b', found['leg_b'], (apart / 2, 0, -5), DOWN)
    return _capacitor(d, nanofarads * 1e-9, volts, 0.1, title=f'Disc capacitor, {engineering(nanofarads * 1e-9, "F")}', size=(diameter, 2.0, diameter + 5), basis=(('Sizes: the usual ones of ceramic disc capacitors', ''),))


@family('capacitor-film', 'Film capacitor', 'A box-shaped film capacitor on two legs', 'Resistors, capacitors and coils', size('microfarads', 0.1, 'Capacitance', 'uF', low=0.001, high=10), size('volts', 63.0, 'Voltage', 'V', low=50, high=1000), size('pitch', 10.0, 'Distance of its legs', 'mm', choices=(5.0, 7.5, 10.0, 15.0, 22.5, 27.5)))
def film(d: Drawing, microfarads: float, volts: float, pitch: float) -> Component:
    w, deep, h = pitch + 3, max(2.5, pitch * 0.45), max(6.5, pitch * 0.95)
    body = d.piece('body', '#c23a2f')
    body.add(body.rounded(body.prism('XY', 0, h, middle(0, 0, w, deep)), 'end_edges', 0.4))
    for name, x in (('a', -pitch / 2), ('b', pitch / 2)):
        leg = d.piece(f'leg_{name}', TIN)
        leg.add(leg.rod('Z', x, 0, 0.3 if pitch < 15 else 0.4, -5, 0))
        d.terminal(name, leg, (x, 0, -5), DOWN)
    return _capacitor(d, microfarads * 1e-6, volts, 0.03, title=f'Film capacitor, {engineering(microfarads * 1e-6, "F")}', size=(w, deep, h + 5), basis=(('Distances of the legs: IEC 60384-2', ''),))


def _coil(d: Drawing, henries: float, ohms: float, amps: float, **more) -> Component:
    return d.done('inductor', lambda use: f'L1 a inner {henries:.9g}\nR1 inner b {ohms:.6g}', ('a', 'b'), limits={'amps': amps}, rated={'volts': ohms * amps, 'amps': amps},
                  facts=(('Inductance', engineering(henries, 'H')), ('Resistance of the wire', engineering(ohms, 'ohm')), ('Current', f'at most {amps:g} A')), typical=('largest current',), **more)


def _copper(turns: int, around: float, r: float) -> float:
    return 1.724e-5 * turns * around / (math.pi * r * r)


@family('inductor-drum', 'Drum coil', 'Copper wire on a ferrite drum with two legs', 'Resistors, capacitors and coils', size('microhenries', 100.0, 'Inductance', 'uH', low=1, high=10000), size('diameter', 8.0, 'Diameter', 'mm', low=5, high=20))
def drum(d: Drawing, microhenries: float, diameter: float) -> Component:
    r, h = diameter / 2, diameter * 1.1
    disk, turns = h * 0.14, 10
    room = h - 2 * disk
    wire = room / turns / 2
    core = d.piece('core', '#3a3b3f')
    core.add(core.turned('Z', [(0, 0), ('to', r, 0), ('to', r, disk), ('to', r * 0.5, disk), ('to', r * 0.5, h - disk), ('to', r, h - disk), ('to', r, h), ('to', 0, h)]))
    coil = d.piece('coil', '#b8693a')
    outer = r * 0.86
    way = [(r * 0.5, disk), ('to', outer - wire, disk)]
    for k in range(turns):
        z = disk + 2 * wire * k
        way.append(('arc', outer, z + wire, outer - wire, z + 2 * wire))
    coil.add(coil.turned('Z', [*way, ('to', r * 0.5, h - disk)]))
    apart = 5.0 if diameter >= 7 else 2.5
    for name, x in (('a', -apart / 2), ('b', apart / 2)):
        leg = d.piece(f'leg_{name}', TIN)
        leg.add(leg.rod('Z', x, 0, 0.35, -5, 0))
        d.terminal(name, leg, (x, 0, -5), DOWN)
    n = math.sqrt(microhenries * 1e-6 / (0.055e-6 * diameter / 8))
    fine = math.sqrt(room * r * 0.36 * 0.6 / n / math.pi)
    ohms = _copper(round(n), 2 * math.pi * r * 0.68, fine)
    return _coil(d, microhenries * 1e-6, float(f'{ohms:.3g}'), float(f'{min(10, 5 * math.pi * fine ** 2 * 1.6):.2g}'), title=f'Drum coil, {engineering(microhenries * 1e-6, "H")}', size=(diameter, diameter, h + 5),
                 basis=(('Turns and resistance are worked out from the room for the wire. Copper: 1.724e-8 ohm m', ''),))


@family('inductor-toroid', 'Ring coil', 'Copper wire around a ring core, with its two ends', 'Resistors, capacitors and coils', size('microhenries', 47.0, 'Inductance', 'uH', low=0.5, high=5000), size('diameter', 20.0, 'Diameter of the core', 'mm', low=10, high=60), size('turns', 24, 'Turns', low=6, high=60))
def toroid(d: Drawing, microhenries: float, diameter: float, turns: int) -> Component:
    from ..shapes import SizeError
    ro, ri, h = diameter / 2, diameter * 0.29, diameter * 0.38
    # Both ends leave at a gap in the winding.
    step = 330 / turns
    r = min(0.6, (ri - 0.2) * math.radians(step) / 2 * 0.86 / 1.05)
    if r < 0.12:
        raise SizeError(f'{turns} turns do not fit through a ring of {diameter:g} mm')
    core = d.piece('core', '#e0c341')
    core.add(core.turned('Z', [(ri, 0), ('to', ro, 0), ('to', ro, h), ('to', ri, h)]))
    one = d.piece('turn', '#b8693a')
    g = 0.05
    near = math.sqrt(ri ** 2 - (0.9 * r) ** 2) - 0.02  # the flat side of the wire inside a round hole
    outer, inner = box(near - 2 * r, -2 * r, ro + 2 * r + g, h + 2 * r, r), box(near, 0, ro + g, h)
    loop = one.prism('XZ', -r * 0.9, r * 0.9, outer)
    one.add(loop)
    one.cut(one.prism('XZ', -r - 1, r + 1, inner))
    d.items.remove(f'  place turn = {one.name};')
    d.items.append(f'  array turns = {one.name} {{ turn = [["Z", {15 + step / 2:.6f} deg]]; ring = ["Z", {step:.6f} deg, {turns}]; }}')
    for name, y in (('a', -max(1.2, 2.4 * r)), ('b', max(1.2, 2.4 * r))):
        x = math.sqrt((ro + r * 0.9) ** 2 - y ** 2)  # against the core
        end = d.piece(f'end_{name}', '#b8693a')
        end.add(end.rod('Z', x, y, r * 0.9, -7, h * 0.5))
        d.terminal(name, end, (x, y, -7), DOWN)
    turned = [math.radians(15 + step * (k + 0.5)) for k in range(turns)]
    reach = [max(c * f(t) + r * 0.9 * abs(g_(t)) for t in turned) for c, f, g_ in ((ro + 2 * r + g, math.cos, math.sin), (-ro - 2 * r - g, math.cos, math.sin), (ro + 2 * r + g, math.sin, math.cos), (-ro - 2 * r - g, math.sin, math.cos))]
    around = 2 * (h + ro - ri) + 8 * r
    return _coil(d, microhenries * 1e-6, float(f'{_copper(turns, around, r):.3g}'), float(f'{5 * math.pi * r * r:.2g}'), title=f'Ring coil, {engineering(microhenries * 1e-6, "H")}', size=(max(reach[0], x + r * 0.9) + reach[1], reach[2] + reach[3], h + 7 + 2 * r),
                 basis=(('Copper: 1.724e-8 ohm m, and 5 A for each mm2', ''),))


@family('trimmer', 'Trimmer', 'A resistor that is set with a screwdriver', 'Resistors, capacitors and coils', size('ohms', 10000.0, 'Resistance', 'ohm', low=10, high=1e6))
def trimmer(d: Drawing, ohms: float) -> Component:
    found = d.dressed(Body(9.53, 4.83, 10.0, holes=((-2.54, 0, 0.8), (0, 0, 0.8), (2.54, 0, 0.8)), says='trimmer', below=4.0))
    for name, leg, x in (('a', 'leg_a', -2.54), ('wiper', 'leg_b', 0), ('b', 'leg_c', 2.54)):
        d.terminal(name, found[leg], (x, 0, -4), DOWN)
    return d.done('potentiometer', lambda use: f'R1 a wiper {max(ohms * use["set"], 0.01):.6g}\nR2 wiper b {max(ohms * (1 - use["set"]), 0.01):.6g}', ('a', 'wiper', 'b'), uses={'set': (0.5, 0.0, 1.0)}, limits={'watts': 0.5},
                  title=f'Trimmer, {engineering(ohms, "ohm")}', size=(9.53, 4.83, 14), facts=(('Resistance', engineering(ohms, 'ohm')), ('Power', '0.5 W')), basis=(('Outside size: the usual 3/8 inch form with many turns', ''),))


@family('fuse', 'Glass fuse', 'A fuse of 5 x 20 mm in its open holder', 'To touch and to join', size('amps', 2.0, 'Current', 'A', low=0.05, high=15))
def fuse(d: Drawing, amps: float) -> Component:
    glass = d.piece('glass', '#cfe3e6')
    glass.add(glass.turned('X', [(-5.6, 1.7), ('to', 5.6, 1.7), ('to', 5.6, 2.35), ('to', -5.6, 2.35)]))
    thread = d.piece('thread', '#8d9196')
    thread.add(thread.rod('X', 0, 0, 0.12, -9.6, 9.6))
    base = d.piece('base', '#202226')
    base.add(base.prism('XY', -5.4, -4.0, middle(0, 0, 22.5, 7)))
    for name, sign, way in (('a', -1, LEFT), ('b', 1, RIGHT)):
        cap = d.piece(f'cap_{name}', '#d2d5d8')
        x0, x1 = sorted((sign * 5.6, sign * 10))
        shut = sorted((sign * 9.6, sign * 10))
        cap.add(cap.rod('X', 0, 0, 2.6, x0, x1))
        cap.cut(cap.rod('X', 0, 0, 2.35, min(x0, x1) - (0 if sign > 0 else -0.4), max(x0, x1) - (0.4 if sign > 0 else 0)))
        del shut
        clip = d.piece(f'clip_{name}', '#c8a04a')
        a, b = sorted((sign * 6.2, sign * 9.4))
        clip.add(clip.prism('YZ', a, b, box(-3.1, -4.0, 3.1, 1.6)))
        clip.cut(clip.rod('X', 0, 0, 2.6, a - 1, b + 1), clip.prism('YZ', a - 1, b + 1, box(-1.6, 0, 1.6, 3)), clip.prism('YZ', a - 1, b + 1, box(-2.7, -3.6, 2.7, -2.0)))
        tag0, tag1 = sorted((sign * 9.0, sign * 15.5))
        clip.add(clip.prism('XY', -4.0, -3.6, box(tag0, -1.5, tag1, 1.5)))
        d.terminal(name, clip, (sign * 15.5, 0, -3.8), way)
    return d.done('fuse', lambda use: f'R1 a b {0.12 / amps:.6g}', ('a', 'b'), limits={'amps': amps, 'volts': 250}, rated={'volts': 0.12, 'amps': amps}, title=f'Fuse, {amps:g} A', size=(31, 7, 8),
                  facts=(('Current', f'{amps:g} A'), ('Resistance', engineering(0.12 / amps, 'ohm'))), typical=('resistance',), basis=(('Fuse of 5 x 20 mm: IEC 60127-2', ''),))


_ = (BACK, UP, circle)
