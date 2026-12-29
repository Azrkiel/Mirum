"""What is touched and what is plugged: switches, sockets, pin rows, terminals and plugs."""
from __future__ import annotations

import math

from .component import BACK, DOWN, FRONT, UP, Component, Drawing, family, size
from .draft import box, middle
from .forms import TIN, Body

GROUP = 'To touch and to join'
CLOSED, OPEN = 0.02, 1e9  # ohm


def _switch(d: Drawing, volts: float, amps: float, **more) -> Component:
    return d.done('switch', lambda use: f'R1 a b {CLOSED if use["closed"] >= 0.5 else OPEN:g}', ('a', 'b'), uses={'closed': (1.0, 0.0, 1.0)}, limits={'amps': amps, 'volts': volts}, rated={'volts': CLOSED * amps, 'amps': amps},
                  facts=(('Current', f'at most {amps:g} A'), ('Voltage', f'at most {volts:g} V')), typical=('resistance of the contact',), **more)


@family('switch-rocker', 'Rocker switch', 'A switch that snaps into a panel, with two tags', GROUP)
def rocker(d: Drawing) -> Component:
    # Its opening in the panel is 19.2 x 13 mm. The panel's outer face is at z = 0.
    case = d.piece('case', '#1b1c1f')
    case.add(case.prism('XY', -13.5, 0, middle(0, 0, 19.0, 12.8)), case.prism('XY', 0, 2, middle(0, 0, 21, 15, 1)))
    case.cut(case.prism('XY', -6, 3, middle(0, 0, 16.4, 10.4)))
    knob = d.piece('knob', '#b3261e')
    knob.add(knob.prism('XZ', -5.0, 5.0, [(-8, -2.5), ('arc', 0, -5.5, 8, -2.5), ('to', 8, 2.2), ('arc', 0.4, 2.0, -8, 4.6)]))
    clip = [case.prism('XZ', -3, 3, [(s * 9.4, -5), ('to', s * 9.5, -5), ('to', s * 10.1, -1.5), ('to', s * 9.4, -1.5)]) for s in (-1, 1)]
    case.add(*clip)
    pivot = case.rod('Y', 0, -3.6, 1.0, -5.4, 5.4)
    case.add(pivot)
    knob.cut(knob.rod('Y', 0, -3.6, 1.0, -6, 6))
    for name, x in (('a', -5.0), ('b', 5.0)):
        tag = d.piece(f'tag_{name}', '#c98a3c')
        tag.add(tag.prism('XZ', -2.4, 2.4, box(x - 0.4, -21.5, x + 0.4, -13.5)))
        tag.cut(tag.rod('X', 0, -19, 0.8, x - 2, x + 2))
        d.terminal(name, tag, (x, 0, -21.5), DOWN)
    d.point('panel', case, (0, 0, 0))
    return _switch(d, 250, 6, size=(21, 15, 26.1), basis=(('Panel opening: the usual 19.2 x 13 mm. Tags of 4.8 x 0.8 mm: IEC 61210', ''),))


@family('switch-slide', 'Slide switch', 'A small slide switch with three legs', GROUP)
def slide(d: Drawing) -> Component:
    case = d.piece('case', '#b9bec4')
    case.add(case.prism('XY', 0, 3.6, middle(0, 0, 8.6, 4.3)))
    case.cut(case.prism('XY', 1.6, 5, middle(0, 0, 4.4, 1.7)))
    knob = d.piece('knob', '#17181b')
    knob.add(knob.prism('XY', 1.6, 6.6, middle(-1.0, 0, 2.0, 1.6)))
    for name, x in (('a', -2.5), ('b', 0.0), ('c', 2.5)):
        leg = d.piece(f'leg_{name}', TIN)
        leg.add(leg.prism('XY', -3.5, 0, middle(x, 0, 0.5, 0.3)))
        d.terminal(name, leg, (x, 0, -3.5), DOWN)
    return _switch(d, 12, 0.3, size=(8.6, 4.3, 10.1), basis=(('Outside sizes: the usual ones of SS12 switches with legs 2.5 mm apart', ''),))


@family('switch-push', 'Push switch', 'A round button for a panel, with its thread, nut and two tags', GROUP, size('hole', 12.0, 'Hole in the panel', 'mm', choices=(12.0, 16.0, 19.0, 22.0)))
def push(d: Drawing, hole: float) -> Component:
    r = hole / 2
    case = d.piece('case', '#c5c9ce')  # the panel's outer face is at z = 0
    case.add(case.turned('Z', [(0, -20), ('to', r - 0.6, -20), ('to', r - 0.6, -13), ('to', r - 0.1, -13), ('to', r - 0.1, 0), ('to', r + 1.4, 0), ('to', r + 1.4, 1.4), ('to', r + 0.9, 2.0), ('to', r * 0.72, 2.0), ('to', r * 0.72, -3), ('to', 0, -3)]))
    knob = d.piece('knob', '#8f969c')
    knob.add(knob.turned('Z', [(0, -3), ('to', r * 0.68, -3), ('to', r * 0.68, 2.3), ('to', r * 0.60, 2.7), ('to', 0, 2.7)]))
    nut = d.piece('nut', '#d9c48a')
    corners = [((r + 1.6) * math.cos(math.radians(60 * k)), (r + 1.6) * math.sin(math.radians(60 * k))) for k in range(6)]
    nut.add(nut.prism('XY', -5.0, -2.5, [corners[0], *(('to', *p) for p in corners[1:])]))
    nut.cut(nut.rod('Z', 0, 0, r - 0.1, -6, 0))
    for name, x in (('a', -r * 0.45), ('b', r * 0.45)):
        tag = d.piece(f'tag_{name}', '#c98a3c')
        tag.add(tag.prism('XZ', -1.4, 1.4, box(x - 0.25, -26, x + 0.25, -20)))
        tag.cut(tag.rod('X', 0, -24.2, 0.6, x - 2, x + 2))
        d.terminal(name, tag, (x, 0, -26), DOWN)
    d.point('panel', case, (0, 0, 0))
    return _switch(d, 36, 2 if hole < 16 else 3, title=f'Push switch, {hole:g} mm', size=(2 * r + 3.2, max(2 * r + 2.8, (2 * r + 3.2) * math.cos(math.radians(30))), 28.7), basis=(('Panel holes: the usual 12, 16, 19 and 22 mm', ''),))


@family('usb-c', 'USB-C socket', 'A USB-C socket with its shell, tongue and power tags', GROUP)
def usb_c(d: Drawing) -> Component:
    # The plug comes from the front (-y). The opening is 8.94 x 3.26 mm, as the standard has it.
    shell = d.piece('shell', '#c4c8cc')
    outer = lambda w, h: middle(0, 1.65, w, h, h / 2 - 0.001)
    shell.add(shell.prism('XZ', 0, 7.35, outer(9.54, 3.86)))
    shell.cut(shell.prism('XZ', -1, 6.9, outer(8.94, 3.26)))
    for x in (-4.32, 4.32):
        shell.add(shell.prism('XY', -1.4, 1.2, box(x - 0.4, 5.6, x + 0.4, 6.9)))
    tongue = d.piece('tongue', '#1b1c1f')
    tongue.add(tongue.prism('XY', 1.30, 2.00, box(-3.35, 1.1, 3.35, 6.9)))
    contact = d.piece('contact', '#d0a63f')
    contact.add(contact.prism('XY', 2.0, 2.04, box(-0.125, 1.5, 0.125, 5.2)))
    d.many(contact, 'contacts', [(-2.75 + 0.5 * k, 0, 0) for k in range(12)])
    for name, x in (('plus', -2.4), ('minus', 2.4)):
        tag = d.piece(f'tag_{name}', TIN)
        tag.add(tag.prism('XY', 0.2, 0.5, box(x - 0.5, 8.0, x + 0.5, 10.2)))
        d.terminal(name, tag, (x, 10.2, 0.35), BACK)
    base = d.piece('base', '#1b1c1f')
    base.add(base.prism('XY', 0.0, 3.2, box(-3.8, 7.35, 3.8, 8.0)))
    # A socket is where power comes in from outside.
    return d.done('supply', lambda use: f'V1 inner minus {use["volts"]:g}\nR1 inner plus 0.1', ('plus', 'minus'), uses={'volts': (5.0, 0.0, 20.0)}, limits={'gives': 3.0}, rated={'open': 5.0}, size=(9.54, 10.2, 4.98),
                  facts=(('Voltage', '5 V unless something asks for more'), ('Current', 'up to 3 A')), typical=('resistance of the cable',), basis=(('Opening and tongue: USB Type-C Cable and Connector Specification, figure 3-1', 'https://www.usb.org/usb-type-cr-cable-and-connector-specification'),))


@family('jack', 'Barrel jack', 'A socket for a power supply with a round plug', GROUP, size('volts', 12.0, 'Voltage of the supply', 'V', low=3, high=48))
def jack(d: Drawing, volts: float) -> Component:
    case = d.piece('case', '#1b1c1f')  # the plug comes from the front (-y)
    case.add(case.prism('XY', 0, 11, box(-4.5, 0, 4.5, 3.4)), case.prism('XY', 0, 9.6, box(-4.5, 3.3, 4.5, 14.2)))
    case.cut(case.rod('Y', 0, 6.4, 3.0, -1, 10.5))
    pin = d.piece('pin', '#d2d5d8')
    pin.add(pin.rod('Y', 0, 6.4, 1.05, 1.0, 10.5))
    for name, x, y in (('plus', 0, 13.6), ('minus', 0, 7.6)):
        tag = d.piece(f'tag_{name}', TIN)
        tag.add(tag.prism('XY', -4.0, 0, box(x - 1.2, y - 0.25, x + 1.2, y + 0.25)))
        d.terminal(name, tag, (x, y, -4.0), DOWN)
    return d.done('supply', lambda use: f'V1 inner minus {use["volts"]:g}\nR1 inner plus 0.1', ('plus', 'minus'), uses={'volts': (volts, 0.0, 48.0)}, limits={'gives': 5.0}, rated={'open': volts}, size=(9, 14.2, 15),
                  facts=(('Voltage', f'{volts:g} V'), ('Current', 'up to 5 A'), ('Plug', '5.5 x 2.1 mm')), basis=(('Plug of 5.5 x 2.1 mm: the usual form for 12 V supplies', ''),))


def _join(d: Drawing, count: int, amps: float, **more) -> Component:
    """Something that only joins: its model has a contact for each place, to nothing."""
    pins = tuple(f'pin_{k}' for k in range(1, count + 1))
    return d.done('connector', lambda use: '\n'.join(f'R{k} pin_{k} 0 1e12' for k in range(1, count + 1)), pins, limits={'amps': amps}, facts=(('Places', str(count)), ('Current', f'at most {amps:g} A each')), **more)


@family('pin-row', 'Row of pins', 'Square pins 2.54 mm apart, in one or two rows', GROUP, size('pins', 6, 'Pins in a row', low=1, high=40), size('rows', 1, 'Rows', choices=(1, 2)))
def pin_row(d: Drawing, pins: int, rows: int) -> Component:
    spots = [((c - (rows - 1) / 2) * 2.54, ((pins - 1) / 2 - r) * 2.54) for r in range(pins) for c in range(rows)]
    body = d.piece('body', '#1b1c1f')
    body.add(body.prism('XY', 0, 2.54, middle(0, 0, rows * 2.54, pins * 2.54)))
    for c in range(rows):
        x = (c - (rows - 1) / 2) * 2.54
        body.cut(body.row_of(body.prism('XY', -1, 4, middle(x, -(pins - 1) / 2 * 2.54, 0.64, 0.64)), pins, 'Y', 2.54))
    pin = d.piece('pin', '#c8a04a')
    pin.add(pin.prism('XY', -3.0, 8.1, middle(0, 0, 0.64, 0.64)), pin.lofted('XY', [(8.1, middle(0, 0, 0.64, 0.64)), (8.5, middle(0, 0, 0.3, 0.3))]))
    d.many(pin, 'pins', [(x, y, 0) for x, y in spots])
    for k, (x, y) in enumerate(spots, 1):
        d.terminal(f'pin_{k}', body, (x, y, 8.5), UP)
    return _join(d, pins * rows, 3.0, title=f'Row of pins, {pins} x {rows}', size=(rows * 2.54, pins * 2.54, 11.5), basis=(('Pins of 0.64 mm, 2.54 mm apart: IEC 60603-13', ''),))


@family('screw-terminal', 'Screw terminal', 'A block in which wires are held by screws', GROUP, size('places', 2, 'Places', low=2, high=12))
def screw_terminal(d: Drawing, places: int) -> Component:
    wide = places * 5.08
    xs = [(k - (places - 1) / 2) * 5.08 for k in range(places)]
    found = d.dressed(Body(wide, 9.8, 10.0, holes=tuple((x, 0.3, 1.3) for x in xs), says='screw', below=4.0))
    for k, x in enumerate(xs, 1):
        # The end of the wire is inside, under the screw.
        d.terminal(f'pin_{k}', found['body'], (x, -4.9 + 9.8 * 0.55, 10.0 * 0.30), FRONT)
    return _join(d, places, 10.0, title=f'Screw terminal, {places} places', size=(wide, 9.8, 14), basis=(('Places 5.08 mm apart: the usual form', ''),))


@family('plug', 'Small plug', 'The housing at the end of a cable for a JST plug, and its contacts', GROUP, size('places', 2, 'Places', low=2, high=15), size('series', 'PH', 'Series', choices=('PH', 'XH')))
def plug(d: Drawing, places: int, series: str) -> Component:
    pitch, tall, deep = (2.0, 7.8, 4.5) if series == 'PH' else (2.5, 9.8, 5.75)
    amps = 2.0 if series == 'PH' else 3.0
    wide = (places - 1) * pitch + (3.8 if series == 'PH' else 4.8)
    body = d.piece('body', '#efece2')
    body.add(body.prism('XY', 0, tall, middle(0, 0, wide, deep, 0.3)))
    xs = [(k - (places - 1) / 2) * pitch for k in range(places)]
    cut = body.prism('XY', -1, tall + 1, middle(xs[0], 0, pitch * 0.62, pitch * 0.62))
    body.cut(body.row_of(cut, places, 'X', pitch), body.prism('XZ', -deep / 2 - 1, -deep / 2 + 0.5, box(-wide * 0.3, tall * 0.35, wide * 0.3, tall + 1)))
    contact = d.piece('contact', '#d0c08a')
    contact.add(contact.prism('XY', 0.6, tall - 1.2, middle(0, 0, pitch * 0.62, pitch * 0.5)))
    contact.cut(contact.prism('XY', 0, tall * 0.6, middle(0, 0, pitch * 0.40, pitch * 0.30)))
    d.many(contact, 'contacts', [(x, 0, 0) for x in xs])
    for k, x in enumerate(xs, 1):
        d.terminal(f'pin_{k}', body, (x, 0, tall - 1.2), UP)
    return _join(d, places, amps, title=f'{series} plug, {places} places', size=(wide, deep, tall), basis=((f'Distances of JST {series} plugs: {pitch:g} mm', 'https://www.jst-mfg.com'),))

