"""LEDs, diodes, transistors and chips, each in its package with the leads that its standard gives it."""
from __future__ import annotations

import math

from .component import DOWN, LEFT, RIGHT, Component, Drawing, family, size
from .draft import bend
from .forms import Body

JEDEC = ('Outlines: JEDEC MS-012 (SOIC), MO-153 (TSSOP), MS-026 (LQFP), MS-001 (DIP), TO-236 (SOT-23), TO-261 (SOT-223), TO-92, TO-220, DO-41, MO-220 (QFN)', 'https://www.jedec.org')
GLOW = {'red': (2.0, '#d8312f'), 'yellow': (2.1, '#e5b52c'), 'green': (2.2, '#3aa857'), 'blue': (3.1, '#3d7fe0'), 'white': (3.1, '#eef0ea')}


def _sides(count: int, pitch: float, wide: float, deep: float, reach: float, across: float) -> tuple:
    """The pads of two rows, left and right, pin 1 at the upper left."""
    n = count // 2
    top = (n - 1) * pitch / 2
    x = reach / 2 - 0.35
    left = [(-x, top - k * pitch, 1.5 if pitch > 1 else 1.3, across) for k in range(n)]
    return tuple(left + [(x, -top + k * pitch, 1.5 if pitch > 1 else 1.3, across) for k in range(n)])


def soic(count: int) -> Body:
    wide = 3.9 if count <= 16 else 7.5
    return Body(wide, {8: 4.9, 14: 8.65, 16: 9.9, 18: 11.55, 20: 12.8, 24: 15.4, 28: 17.9}.get(count, count / 2 * 1.27), 1.75 if count <= 16 else 2.65, pads=_sides(count, 1.27, wide, 0, 6.0 if count <= 16 else 10.3, 0.6), says=f'SOIC-{count}', span=6.0 if count <= 16 else 10.3)


def tssop(count: int) -> Body:
    return Body(4.4, {8: 3.0, 14: 5.0, 16: 5.0, 20: 6.5, 24: 7.8, 28: 9.7}.get(count, count / 2 * 0.65), 1.2, pads=_sides(count, 0.65, 4.4, 0, 6.4, 0.38), says=f'TSSOP-{count}', span=6.4)


def lqfp(count: int) -> Body:
    side, pitch = {32: (7.0, 0.8), 44: (10.0, 0.8), 48: (7.0, 0.5), 64: (10.0, 0.5), 100: (14.0, 0.5), 144: (20.0, 0.5)}[count]
    n, x, w = count // 4, side / 2 + 0.75, pitch * 0.56
    top = (n - 1) * pitch / 2
    pads = [(-x, top - k * pitch, 1.4, w) for k in range(n)] + [(-top + k * pitch, -x, w, 1.4) for k in range(n)] + [(x, -top + k * pitch, 1.4, w) for k in range(n)] + [(top - k * pitch, x, w, 1.4) for k in range(n)]
    return Body(side, side, 1.5, pads=tuple(pads), says=f'LQFP-{count}', span=side + 2)


def qfn(count: int) -> Body:
    side, pitch = {16: (3.0, 0.5), 20: (4.0, 0.5), 24: (4.0, 0.5), 32: (5.0, 0.5), 40: (6.0, 0.5), 48: (7.0, 0.5), 64: (9.0, 0.5)}[count]
    n, x, w = count // 4, side / 2 - 0.2, 0.25
    top = (n - 1) * pitch / 2
    pads = [(-x, top - k * pitch, 0.4, w) for k in range(n)] + [(-top + k * pitch, -x, w, 0.4) for k in range(n)] + [(x, -top + k * pitch, 0.4, w) for k in range(n)] + [(top - k * pitch, x, w, 0.4) for k in range(n)]
    return Body(side, side, 0.9, pads=(*pads, (0, 0, side - 1.6, side - 1.6)), says=f'QFN-{count}')


def dip(count: int) -> Body:
    n, wide = count // 2, 6.35 if count <= 20 else 13.97
    row = 3.81 if count <= 20 else 7.62
    top = (n - 1) * 1.27
    holes = [(-row, top - 2.54 * k, 0.8) for k in range(n)] + [(row, -top + 2.54 * k, 0.8) for k in range(n)]
    return Body(wide, n * 2.54, 4.6, holes=tuple(holes), says=f'DIP-{count}', below=3.3)


def _box(b: Body) -> tuple:
    """The box around a part with its leads."""
    if b.holes:
        return max(b.wide, 2 * max(abs(x) for x, _, _ in b.holes) + 0.25), b.deep, b.high + b.below
    around = len({abs(x) > abs(y) for x, y, *_ in b.pads if x or y}) > 1 and b.wide == b.deep
    return max(b.wide, b.span), max(b.deep, b.span) if around else b.deep, b.high


PACKAGES = {**{f'SOIC-{n}': soic(n) for n in (8, 14, 16, 20, 24, 28)}, **{f'TSSOP-{n}': tssop(n) for n in (8, 14, 16, 20, 24, 28)}, **{f'LQFP-{n}': lqfp(n) for n in (32, 44, 48, 64, 100, 144)},
            **{f'QFN-{n}': qfn(n) for n in (16, 20, 24, 32, 40, 48, 64)}, **{f'DIP-{n}': dip(n) for n in (8, 14, 16, 18, 20, 24, 28, 40)}}
THREE = {'SOT-23': Body(1.3, 2.9, 1.1, pads=((-1.0, 0.95, 0.9, 0.6), (-1.0, -0.95, 0.9, 0.6), (1.0, 0, 0.9, 0.6)), says='SOT-23', span=2.4),
         'SOT-223': Body(3.5, 6.5, 1.7, pads=((-3.1, 2.3, 1.8, 1.0), (-3.1, 0, 1.8, 1.0), (-3.1, -2.3, 1.8, 1.0), (3.1, 0, 1.8, 3.6)), says='SOT-223', span=7.0),
         'TO-92': Body(4.8, 3.6, 4.6, holes=((-1.27, 0, 0.65), (0, 0, 0.65), (1.27, 0, 0.65)), says='TO-92', below=13.0),
         'TO-220': Body(10.0, 4.4, 15.6, holes=((-2.54, 0, 1.1), (0, 0, 1.1), (2.54, 0, 1.1)), says='TO-220', below=13.0)}


@family('led', 'LED', 'A light-emitting diode with its dome and two legs', 'Semiconductors', size('diameter', 5.0, 'Diameter', 'mm', choices=(3.0, 5.0)), size('color', 'red', 'Color', choices=tuple(GLOW)))
def led(d: Drawing, diameter: float, color: str) -> Component:
    volts, tint = GLOW[color]
    found = d.dressed(Body(diameter, diameter, 8.6 if diameter == 5 else 5.2, True, holes=((-1.27, 0, 0.7), (1.27, 0, 0.7)), says=f'LED-{diameter:g}', below=20.0))
    found['body'].color = tint
    d.terminal('anode', found['leg_a'], (-1.27, 0, -20), DOWN)
    d.terminal('cathode', found['leg_b'], (1.27, 0, -20), DOWN)
    # At 20 mA it has its usual voltage: 10 ohm of that is resistance, the rest a junction with N = 2.
    n, series = 2.0, 5.0
    sat = 0.02 / (math.exp((volts - 0.02 * series) / (n * 0.0258649)) - 1)
    return d.done('led', lambda use: f'D1 anode cathode glow\n.model glow D (IS={sat:.6g} N={n:g} RS={series:g})', ('anode', 'cathode'), limits={'amps': 0.02, 'back': 5}, rated={'volts': volts, 'amps': 0.02},
                  title=f'LED, {color}, {diameter:g} mm', size=(max(diameter * 0.939, 3.04), diameter, 28.6 if diameter == 5 else 25.2), facts=(('Voltage', f'about {volts:g} V at 20 mA'), ('Current', 'at most 20 mA')), typical=('voltage',),
                  basis=(('Outside sizes: the usual ones of round LEDs of 3 and 5 mm', ''),))


@family('diode', 'Diode with leads', 'A rectifier or signal diode with its ring at the cathode', 'Semiconductors', size('kind', 'rectifier', 'Kind', choices=('rectifier', 'schottky', 'signal')))
def diode(d: Drawing, kind: str) -> Component:
    long, wide, lead, volts, amps, line = {'rectifier': (5.2, 2.7, 0.8, 400, 1.0, 'IS=7e-9 N=1.8 RS=0.04 BV=400 IBV=5u CJO=15p TT=5u'), 'schottky': (5.2, 2.7, 0.8, 40, 1.0, 'IS=1e-6 N=1.05 RS=0.05 BV=40 IBV=1m CJO=110p'),
                                           'signal': (4.0, 1.9, 0.5, 100, 0.2, 'IS=4e-9 N=1.9 RS=0.6 BV=100 IBV=5u CJO=2p TT=5n')}[kind]
    r = wide / 2
    body = d.piece('body', '#b5502c' if kind == 'signal' else '#1d1e21')
    body.add(body.rod('X', 0, 0, r, -long / 2, long / 2))
    ring = d.piece('ring', '#17181a' if kind == 'signal' else '#cfd2d6')
    x = long * 0.32
    ring.add(ring.turned('X', [(x - 0.3, r), ('to', x + 0.3, r), ('to', x + 0.3, r + 0.02), ('to', x - 0.3, r + 0.02)]))
    span = 10.16 if long > 5 else 7.62
    for name, sign in (('anode', -1), ('cathode', 1)):
        wire = d.piece(f'lead_{name}', '#c9ccd0')
        wire.add(wire.tube('XZ', 0, bend([(sign * long / 2, 0), (sign * span / 2, 0), (sign * span / 2, -r - 4)], 1.0), lead / 2))
        d.terminal(name, wire, (sign * span / 2, 0, -r - 4), DOWN)
    return d.done('diode', lambda use: f'D1 anode cathode inside\n.model inside D ({line})', ('anode', 'cathode'), limits={'amps': amps, 'back': volts}, title=f'Diode, {kind}', size=(span + lead, wide + 0.04, wide + 4.02),
                  facts=(('Current', f'at most {amps:g} A'), ('Blocks', f'{volts:g} V')), typical=('voltage in use',), basis=(JEDEC,))


@family('transistor', 'Transistor', 'A transistor, or a regulator, in its package with three legs', 'Semiconductors', size('package', 'TO-220', 'Package', choices=tuple(THREE)), size('kind', 'nmos', 'Kind', choices=('nmos', 'pmos', 'npn', 'pnp')))
def transistor(d: Drawing, package: str, kind: str) -> Component:
    b = THREE[package]
    found = d.dressed(b)
    fet = kind.endswith('mos')
    power = package in ('TO-220', 'SOT-223')
    names = ('gate', 'drain', 'source') if fet else ('base', 'collector', 'emitter')
    order = names if package != 'TO-92' or fet else ('emitter', 'base', 'collector')
    if package == 'SOT-23':
        order = (names[0], names[2], names[1])
    for k, name in enumerate(order):
        if b.holes:
            x, y, _ = b.holes[k]
            d.terminal(name, found[f'leg_{"abc"[k]}'], (x, y, -b.below), DOWN)
        else:
            x, y, lx, _ = b.pads[k]
            half = b.wide / 2
            d.terminal(name, found['body'], (math.copysign(b.foot(half, abs(x) + lx / 2 - half), x), y, 0.2 if b.high > 1.3 else 0.12), LEFT if x < 0 else RIGHT)
    if fet:
        sign = '' if kind == 'nmos' else '-'
        on = 0.02 if power else 1.0
        model = f'M1 drain gate source source part\n.model part {kind.upper()} (VTO={sign}2 KP={20 if power else 0.3} RD={on} RS={on / 2:g})\nD1 {"source drain" if kind == "nmos" else "drain source"} body\n.model body D (IS=1e-12 RS=0.02)'
        limits = {'amps': 20.0 if package == 'TO-220' else 3.0 if power else 0.2, 'volts': 55.0}
    else:
        model = f'Q1 collector base emitter part\n.model part {kind.upper()} (IS={"1e-12" if power else "2e-14"} BF={60 if power else 250} VAF=80 RB={2 if power else 10} RC={0.1 if power else 1})'
        limits = {'amps': 4.0 if package == 'TO-220' else 1.0 if power else 0.2, 'volts': 45.0}
    return d.done('transistor', lambda use: model, names, limits=limits, title=f'{kind.upper()} transistor, {package}', size=_box(b), facts=(('Package', package), ('Current', f'at most {limits["amps"]:g} A'), ('Voltage', f'at most {limits["volts"]:g} V')),
                  typical=('every value of the model',), basis=(JEDEC,))


@family('chip', 'Chip in its package', 'A molded body with all its leads. What is inside is up to you', 'Semiconductors', size('package', 'SOIC-8', 'Package', choices=tuple(PACKAGES)))
def chip(d: Drawing, package: str) -> Component:
    b = PACKAGES[package]
    found = d.dressed(b)
    for k, (x, y, *more) in enumerate(b.holes or b.pads, 1):
        if b.holes:
            d.terminal(f'pin_{k}', found['body'], (x, y, -b.below), DOWN)
        elif abs(x) > 0.5 or abs(y) > 0.5:
            side = abs(x) > abs(y) if package.startswith(('LQFP', 'QFN')) else True
            flat = package.startswith('QFN')
            half, lx = b.wide / 2, more[0] if side else more[1]
            out = half if flat else b.foot(half, abs(x if side else y) + lx / 2 - half)
            z = 0.05 if flat else 0.06 if b.high < 1.3 else 0.1
            at = (math.copysign(out, x), y, z) if side else (x, math.copysign(out, y), z)
            d.terminal(f'pin_{k}', found['body'], at, (LEFT if x < 0 else RIGHT) if side else (0, math.copysign(1, y), 0))
    return d.done('chip', lambda use: '', (), title=f'Chip, {package}', size=_box(b), facts=(('Package', package), ('Pins', str(len(b.holes or b.pads) - package.startswith('QFN')))), basis=(JEDEC,))

