"""What moves air or itself: an axial fan, a DC motor, a loudspeaker and a buzzer."""
from __future__ import annotations

import math

from .component import DOWN, LEFT, Component, Drawing, family, size
from .draft import box, circle, dome, flats, middle, num, way

# Side of the frame -> distance of its screw holes, their width, usual thickness, blades, volts, amps, turns a minute, cubic metres a minute.
FANS = {25: (20, 2.8, 10, 7, 5, 0.12, 10000, 0.06), 30: (24, 3.2, 10, 7, 5, 0.14, 8500, 0.10), 40: (32, 3.5, 10, 7, 12, 0.08, 6000, 0.17), 50: (40, 4.3, 15, 7, 12, 0.10, 5000, 0.36),
        60: (50, 4.3, 25, 7, 12, 0.14, 4000, 0.60), 80: (71.5, 4.3, 25, 7, 12, 0.18, 3000, 1.10), 92: (82.5, 4.3, 25, 9, 12, 0.20, 2700, 1.50), 120: (105, 4.3, 25, 9, 12, 0.25, 1900, 2.20),
        140: (124.5, 4.3, 25, 9, 12, 0.28, 1500, 2.80)}
HOLES = ('Frame sizes and screw holes: data sheets of 25 to 140 mm fans, such as Sanyo Denki San Ace 80 (71.5 mm, 4.3 mm)',
         'https://sy-dep-epc-lpc.web.cern.ch/components/datasheets/epc-lpc%20(converters)/9G0824G102-80x80x38mm%20Fan-Sanyo%20Denki.pdf')
# Name -> across the round, across the flats, length of the can, shaft, how far it stands out, volts, ohms of the winding, amps without load, turns a minute.
MOTORS = {'130': (20.4, 15.4, 25.1, 2.0, 9.4, 3.0, 1.1, 0.15, 12000), '180': (20.4, 15.4, 32.1, 2.0, 9.4, 4.5, 1.4, 0.12, 9000),
          '370': (24.4, 24.4, 30.8, 2.3, 11.3, 12.0, 10.0, 0.05, 6000), '385': (27.7, 27.7, 37.8, 2.3, 11.3, 12.0, 4.0, 0.12, 8000),
          '555': (35.8, 35.8, 57.0, 3.175, 14.0, 12.0, 1.0, 0.30, 6000)}


def _leads(d: Drawing, plan, names=(('plus', '#c0272d'), ('minus', '#202124'))) -> None:
    for (name, color), draw in zip(names, plan):
        lead = d.piece(f'lead_{name}', color)
        end, way_ = draw(lead)
        d.terminal(name, lead, end, way_)


@family('fan', 'Axial fan', 'A fan in its frame: rotor with twisted blades, motor, struts and leads', 'Air and movement',
        size('frame', 80, 'Side of the frame', 'mm', choices=tuple(FANS)), size('thickness', 0.0, 'Thickness (0: the usual one)', 'mm', low=0, high=38), size('volts', 0.0, 'Voltage (0: the usual one)', 'V', low=0, high=48))
def fan(d: Drawing, frame: int, thickness: float, volts: float) -> Component:
    from ..shapes import SizeError
    holes, wide, usual, blades, usual_volts, amps, turns, flow = FANS[frame]
    if thickness and thickness < 8:
        raise SizeError('A fan is at least 8 mm thick')
    if volts and volts < 3:
        raise SizeError('A fan runs from 3 V or more')
    a, t = float(frame), thickness or float(usual)
    watts = amps * usual_volts * (t / usual) ** 0.5
    u = volts or float(usual_volts)
    amps = float(num(round(watts / u, 3)))
    bore, wall = a / 2 - max(0.8, a * 0.014), max(0.8, a * 0.014)
    hub, plate = a * 0.185, min(3.5, t * 0.16)
    gap = max(0.4, a * 0.006)
    body = d.piece('frame', '#1c1e22')
    body.add(body.prism('XY', 0, t, middle(0, 0, a, a, a * 0.055)))
    if t >= 15:  # between the two flanges only the ring and four posts are left
        ring = body.prism('XY', plate, t - plate, middle(0, 0, a + 2, a + 2))
        keep = body.rod('Z', 0, 0, bore + 1.4 * wall, plate - 1, t - plate + 1)
        around = body._step('boolean', 'pockets', operation='"subtract"', target=ring, tool=keep)
        post = body.rod('Z', holes / 2, holes / 2, wide / 2 + max(1.3, a * 0.02), plate - 2, t - plate + 2)
        around = body._step('boolean', 'open_pockets', operation='"subtract"', target=around, tool=body.ring_of(post, 4))
        body.cut(around)
    # The struts and the seat of the motor are on the side where the air leaves.
    body.cut(body.rod('Z', 0, 0, bore, -1, t + 1))
    seat = body.rod('Z', 0, 0, hub * 0.98, 0, plate)
    strut = body.prism('XY', 0, plate * 0.9, middle((hub + bore) / 2, 0, bore - hub + 2 * wall, max(1.2, a * 0.028)))
    body.add(body.ring_of(strut, 4), seat, body.rod('Z', 0, 0, max(1.0, hub * 0.2), plate - 0.5, plate + gap))
    body.cut(body.ring_of(body.rod('Z', holes / 2, holes / 2, wide / 2, -1, t + 1), 4))
    rotor = d.piece('rotor', '#3a3f47')
    low, high = plate + gap, t - gap
    rotor.add(rotor.turned('Z', [(0, low), ('to', hub, low), ('to', hub, high - 1), ('to', hub - 1, high), ('to', 0, high)]))
    tip = bore - gap
    half = min((high - low) / 2 * 0.86, a * 0.17)  # height of a blade above and below its middle
    mid = (low + high) / 2
    sections = []
    pitch = 2 * half * 1.15 * blades / 1.9  # mm that a point of the blade would climb in one turn
    for r in (hub * 0.72, (hub + tip) / 2, tip * 0.965):
        beta = math.atan2(pitch, 2 * math.pi * max(r, hub))
        chord = min(2 * half / math.sin(beta), 2 * math.pi * r / blades * 1.05 / math.cos(beta))
        if r < hub:
            chord = min(chord, 1.25 * hub)
        chord = min(chord, 2 * math.sqrt(max(tip ** 2 - r ** 2, 1)) / math.cos(beta) * 0.98)
        thick, camber = max(0.7, a * 0.012) * (1.15 if r < hub else 1), 0.09 * chord
        c, s = math.cos(beta), math.sin(beta)
        spot = lambda x, y: (x * c - y * s, mid + x * s + y * c)
        p0, p1 = spot(-chord / 2, -camber / 2), spot(chord / 2, -camber / 2)
        q0, q1 = spot(-chord / 2, -camber / 2 + thick), spot(chord / 2, -camber / 2 + thick)
        sections.append((r, [p0, ('arc', *spot(0, camber / 2), *p1), ('to', *q1), ('arc', *spot(0, camber / 2 + thick), *q0)]))
    rotor.add(rotor.ring_of(rotor.lofted('YZ', sections), blades))
    label = d.piece('label', '#d9dce0')
    label.add(label.rod('Z', 0, 0, hub * 0.8, high, high + 0.1))
    r = 0.6
    z = plate + 0.3 + r
    for name, y, color in (('plus', -1.4, '#c0272d'), ('minus', 1.4, '#202124')):
        # Out of the frame beside a corner, where a real one has its notch.
        lead = d.piece(f'lead_{name}', color)
        x, at = -a / 2, y + a * 0.28
        near = -math.sqrt((bore + 1.4 * wall) ** 2 - (at - r) ** 2) if t >= 15 else x  # it starts at the ring
        lead.add(lead.tube('XZ', -at, way((near, z if t >= 15 else t / 2), (x - 22, z if t >= 15 else t / 2)), r))
        d.terminal(name, lead, (x - 22, at, z if t >= 15 else t / 2), LEFT)
    for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1)), 1):
        d.point(f'mount_{k}', body, (sx * holes / 2, sy * holes / 2, 0))
    d.point('middle', body, (0, 0, 0))
    ohms = u / amps
    return d.done('fan', lambda use: f'B1 plus minus I={{max(0, V(plus, minus)) / {ohms:.6g} * {use["load"]:g}}}\nR1 plus minus 10Meg', ('plus', 'minus'), uses={'load': (1.0, 0.0, 3.0)},
                  limits={'supply': (0.0, u * 1.15), 'amps': amps * 1.25}, rated={'volts': u, 'amps': amps},
                  title=f'Fan, {frame} mm', size=(a + 22, a, t),
                  facts=(('Voltage', f'{u:g} V'), ('Current', f'{amps * 1000:.3g} mA'), ('Turns', f'about {turns:,} a minute'), ('Air', f'about {flow:g} m3 a minute in the open'),
                         ('Screw holes', f'{holes:g} mm apart, {wide:g} mm wide')),
                  typical=('current', 'speed', 'flow'), basis=(HOLES,))


@family('motor', 'DC motor', 'A small brushed motor with its can, cap, shaft and tags', 'Air and movement', size('size', '130', 'Size', choices=tuple(MOTORS)))
def motor(d: Drawing, size: str) -> Component:
    dia, flat, long, shaft, out, volts, ohms, idle, turns = MOTORS[size]
    r, cap = dia / 2, long * 0.24
    round_ = flat >= dia
    outline = lambda less=0.0: circle(0, 0, r - less) if round_ else flats(r - less, flat / 2 - less)
    can = d.piece('can', '#b4babf')
    can.add(can.prism('XY', cap, long, outline()), can.rod('Z', 0, 0, r * 0.32, long - 0.5, long + 1.6))
    slots = can.ring_of(can.rod('Z', r * 0.62, 0, r * 0.10, long - 1.2, long + 2), 4) if round_ else can.ring_of(can.rod('Z', 0, r * 0.45, r * 0.09, long - 1.2, long + 2), 2)
    can.cut(slots, can.rod('Z', 0, 0, shaft / 2 + 0.05, long * 0.5, long + 3))
    end = d.piece('cap', '#e9e7e1' if size in ('130', '180') else '#26282c')
    end.add(end.prism('XY', 0.0, cap, outline(0.15)), end.rod('Z', 0, 0, r * 0.35, -1.4, 0.5))
    axle = d.piece('shaft', '#8f969c')
    axle.add(axle.turned('Z', [(0, long * 0.5), ('to', shaft / 2, long * 0.5), ('to', shaft / 2, long + 1.6 + out - 0.3), ('to', shaft / 2 - 0.3, long + 1.6 + out), ('to', 0, long + 1.6 + out)]))
    for name, x in (('plus', -r * 0.62), ('minus', r * 0.62)):
        tag = d.piece(f'tag_{name}', '#c98a3c')
        tag.add(tag.prism('YZ', x - 0.15, x + 0.15, box(-1.1, -4.5, 1.1, 1.0)))
        tag.cut(tag.rod('X', 0, -3.0, 0.5, x - 1, x + 1))
        end.cut(end.prism('YZ', x - 0.15, x + 0.15, box(-1.1, -5, 1.1, 1.0)))
        d.terminal(name, tag, (x, 0, -4.5), DOWN)
    d.point('front', can, (0, 0, long))
    d.point('shaft_end', axle, (0, 0, long + 1.6 + out))
    # What a turning motor pushes back is the voltage that the idle current does not use up.
    back = volts - idle * ohms
    return d.done('motor', lambda use: f'R1 plus mid {ohms:.6g}\nL1 mid back {ohms * 0.4e-3:.6g}\nE1 back minus plus minus {back / volts * (1 - use["held"]):.6g}', ('plus', 'minus'),
                  uses={'held': (0.25, 0.0, 1.0)}, limits={'supply': (-volts * 1.5, volts * 1.5), 'amps': volts / ohms * 0.35}, rated={'volts': volts, 'amps': (volts - back * 0.75) / ohms},
                  title=f'DC motor {size}', size=(dia, min(flat, dia), long + 1.6 + out + 4.5),
                  facts=(('Voltage', f'{volts:g} V'), ('Current without a load', f'{idle * 1000:.3g} mA'), ('Current when held still', f'{volts / ohms:.3g} A'), ('Turns without a load', f'about {turns:,} a minute')),
                  typical=('winding', 'current', 'speed'), basis=(('Outside sizes: the usual ones of the motor sizes 130 to 555', ''),))


@family('speaker', 'Loudspeaker', 'A small loudspeaker: frame, cone, magnet and tags', 'Air and movement', size('diameter', 40.0, 'Diameter', 'mm', low=20, high=120), size('ohms', 8.0, 'Impedance', 'ohm', low=3, high=64))
def speaker(d: Drawing, diameter: float, ohms: float) -> Component:
    r = diameter / 2
    deep, magnet = 0.20 * r + 1.5, 0.30 * r + 2
    basket = d.piece('basket', '#5a6068')
    basket.add(basket.turned('Z', [(r * 0.42, magnet), ('to', r * 0.62, magnet), ('to', r * 0.94, magnet + deep), ('to', r, magnet + deep), ('to', r, magnet + deep + 1), ('to', r * 0.90, magnet + deep + 1),
                                   ('to', r * 0.58, magnet + 1), ('to', r * 0.42, magnet + 1)]))
    basket.cut(basket.ring_of(basket.prism('XY', magnet + 1.6, magnet + deep - 0.6, middle(r * 0.8, 0, r * 0.5, r * 0.36)), 4))
    iron = d.piece('magnet', '#2c2e32')
    iron.add(iron.turned('Z', [(0, 0), ('to', r * 0.52, 0), ('to', r * 0.56, 0.4), ('to', r * 0.56, magnet), ('to', 0, magnet)]))
    cone = d.piece('cone', '#17181b')
    top = magnet + deep + 1
    cone.add(cone.turned('Z', [(0, magnet + 1.4), ('to', r * 0.30, magnet + 1.4), ('to', r * 0.80, top), ('arc', r * 0.875, top + r * 0.05, r * 0.95, top), ('to', r * 0.95, top + 0.4),
                               ('arc', r * 0.875, top + r * 0.05 + 0.4, r * 0.80, top + 0.4), ('to', r * 0.30, magnet + 2.2), ('arc', *dome(r * 0.30, magnet + 2.2, r * 0.13), 0, magnet + 2.2 + r * 0.13)]))
    for name, y in (('plus', -2.0), ('minus', 2.0)):
        tag = d.piece(f'tag_{name}', '#c98a3c')
        tag.add(tag.prism('XY', magnet + deep - 0.3, magnet + deep, box(-r - 4, y - 0.9, -r * 0.96, y + 0.9)))
        d.terminal(name, tag, (-r - 4, y, magnet + deep - 0.15), LEFT)
    return d.done('speaker', lambda use: f'R1 plus mid {ohms * 0.9:.6g}\nL1 mid minus {ohms * 0.03e-3:.6g}\n', ('plus', 'minus'), limits={'watts': round(0.0006 * diameter ** 2, 2)}, rated={'volts': ohms * 0.9, 'amps': 1.0},
                  title=f'Loudspeaker, {diameter:g} mm', size=(diameter + 4, diameter, top + r * 0.05 + 0.4),
                  facts=(('Impedance', f'{ohms:g} ohm'), ('Resistance of the coil', f'{ohms * 0.9:.3g} ohm'), ('Power', f'about {0.0006 * diameter ** 2:.2g} W')), typical=('power', 'inductance'),
                  basis=(('IEC 60268-5 has the rated impedance at most a quarter above the resistance of the coil', ''),))


@family('buzzer', 'Buzzer', 'A round buzzer that sounds when it gets its voltage', 'Air and movement', size('volts', 5.0, 'Voltage', 'V', low=1.5, high=24))
def buzzer(d: Drawing, volts: float) -> Component:
    case = d.piece('case', '#17181b')
    case.add(case.turned('Z', [(0, 0), ('to', 6, 0), ('to', 6, 9), ('arc', 6 - 0.147, 9.354, 5.5, 9.5), ('to', 1.25, 9.5), ('to', 1.25, 7.5), ('to', 0, 7.5)]))
    for name, x in (('plus', -3.8), ('minus', 3.8)):
        pin = d.piece(f'pin_{name}', '#d6d3c8')
        pin.add(pin.rod('Z', x, 0, 0.3, -6.5, 0))
        d.terminal(name, pin, (x, 0, -6.5), DOWN)
    amps = 0.03
    return d.done('buzzer', lambda use: f'R1 plus minus {volts / amps:.6g}', ('plus', 'minus'), limits={'supply': (0, volts * 1.6), 'amps': amps * 1.6}, rated={'volts': volts, 'amps': amps},
                  size=(12, 12, 16), facts=(('Voltage', f'{volts:g} V'), ('Current', '30 mA')), typical=('current',), basis=(('Outside sizes: the usual 12 mm round form with pins 7.6 mm apart', ''),))

