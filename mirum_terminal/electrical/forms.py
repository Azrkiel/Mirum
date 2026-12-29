"""The forms of parts that are soldered to a circuit board: their body from its size, their leads from the pads and holes that they go to.

Coordinates are those of the package: the middle of the body is at (0, 0), and the board's surface is at z = 0. The same function serves a part
on its own (``packages.py``) and every part of a board (``circuits/solid.py``), whoever drew the board. Nothing here is copied from a maker: a body
is as large as its standard says, and a lead goes where its pad is.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .draft import Piece, bend, box, middle, strip

MOLD, TIN, STEEL, BRASS, CERAMIC = '#24262a', '#c9ccd0', '#b9bec4', '#c8a04a', '#e9e6dd'
_STEP = re.compile(r'\b((?:outline|block|turned|lofted|wire|around|row|rounded|with|less)_\d+)\b')  # the names that ``Piece`` gives
THROUGH = 1.6 + 1.2  # mm: how far a leg reaches below the surface where nobody says how thick the board is


@dataclass(frozen=True)
class Body:
    wide: float
    deep: float
    high: float
    round: bool = False
    pads: tuple = ()  # (x, y, along x, along y) of each pad on the surface
    holes: tuple = ()  # (x, y, width) of each plated hole
    says: str = ''  # the name of the package
    kind: str = ''  # resistor, capacitor, led, connector, ... where it is known
    below: float = THROUGH
    span: float = 0.0  # from tip to tip of the bent leads, where its standard says so. Otherwise they end shortly before the end of their pads

    def foot(self, half: float, out: float) -> float:
        """How far from the middle a bent lead ends, when its pad ends ``out`` beyond the body, which ends at ``half``."""
        return self.span / 2 if self.span else half + out * 0.86


class _Set:
    """The pieces of one part, by a word for each."""

    def __init__(self, name: str):
        self.name, self.pieces = name, []

    def __call__(self, word: str, color: str) -> Piece:
        p = Piece(f'{self.name}_{word}' if word else self.name, color)
        self.pieces.append((word, p))
        return p


def dress(name: str, b: Body) -> list:
    """[(word, piece)]: the body first."""
    s = _Set(name)
    text = b.says.lower()
    for pattern, kinds, draw in _FORMS:
        if (re.search(pattern, text) or b.kind in kinds) and draw(s, b) is not False:
            return s.pieces
        s.pieces.clear()
    _mold(s, b)
    return s.pieces


# ------------------------------------------------------------------ leads

def _gulls(s: _Set, b: Body, low: float) -> bool:
    """Bent leads from the sides of the body to every pad that sticks out from under it. Equal ones are one piece that is placed many times."""
    rows: dict = {}
    for x, y, lx, ly in b.pads:
        out_x, out_y = abs(x) + lx / 2 - b.wide / 2, abs(y) + ly / 2 - b.deep / 2
        if max(out_x, out_y) < 0.3:
            continue
        if out_x >= out_y:
            turn, half, across, out = (0 if x > 0 else 180), b.wide / 2, ly, out_x
        else:
            turn, half, across, out = (90 if y > 0 else 270), b.deep / 2, lx, out_y
        rows.setdefault((round(half, 3), round(across, 3), round(out, 3)), {}).setdefault(turn, []).append((0, y, 0) if turn in (0, 180) else (x, 0, 0))
    thick = 0.12 if b.high < 1.3 else 0.2
    mid = max(low + thick, min(b.high * 0.5, 1.0 + thick))
    for n, ((half, across, out), sides) in enumerate(rows.items(), 1):
        width = across * (0.62 if across < 1.2 else 0.8)
        foot = b.foot(half, out)
        knee, r = half + max(0.12 + thick, min(out * 0.42, 0.5)), min(0.12, thick)
        points = [(half, mid), (knee, mid), (knee + 0.04, thick / 2), (foot, thick / 2)]
        if foot - knee < thick + r + 0.1:
            points = [(half, mid), (foot - thick / 2, mid), (foot - thick / 2, 0)]
        lead = s('lead' if n == 1 else f'lead_{n}', TIN)
        lead.add(lead.prism('XZ', -width / 2, width / 2, strip(points, thick, r)))
        lead.spots = sorted(sides.items())
    return bool(rows)


def _slab(p: Piece, w: float, d: float, low: float, high: float, slope: float) -> None:
    """A molded body that gets narrower above and below its middle."""
    mid = (low + high) / 2
    ring = lambda less: middle(0, 0, w - 2 * less, d - 2 * less)
    p.add(p.lofted('XY', [(low, ring(slope)), (mid, ring(0))]), p.lofted('XY', [(mid, ring(0)), (high, ring(slope))]))


# ------------------------------------------------------------------ bodies

def _mold(s: _Set, b: Body):
    """Anything in a black molded body with leads: SOIC, TSSOP, LQFP, SOT, DIP, and whatever nobody knows better."""
    if b.round:
        body = s('', MOLD)
        body.add(body.rod('Z', 0, 0, b.wide / 2, 0, b.high))
        _round_legs(s, b, 0)
        return
    legs = bool(b.holes)
    low = min(0.5, b.high * 0.1) if legs else min(0.1, b.high * 0.1) if b.pads else 0.0
    body = s('', MOLD)
    slope = min(0.12, b.wide * 0.03, b.deep * 0.03)
    _slab(body, b.wide, b.deep, low, b.high, slope)
    if min(b.wide, b.deep) > 1.5 and len(b.pads) + len(b.holes) > 3:
        # Pin 1 is at the upper left, where the mark goes.
        spot = min(0.5, min(b.wide, b.deep) * 0.08)
        body.cut(body.rod('Z', -b.wide / 2 + slope + 2.6 * spot, b.deep / 2 - slope - 2.6 * spot, spot, b.high - 0.08, b.high + 1))
    if legs:
        edge = max(abs(x) for x, _, _ in b.holes)
        if edge <= b.wide / 2 or any(abs(abs(x) - edge) > 0.01 for x, _, _ in b.holes):
            _round_legs(s, b, low)
            return
        shoulder = (low + b.high) / 2
        lead = s('lead', TIN)
        lead.add(lead.prism('XZ', -0.23, 0.23, strip([(b.wide / 2, shoulder), (edge, shoulder), (edge, -b.below)], 0.25, 0.3)))
        lead.spots = [(turn, [(0, y, 0) for x, y, _ in b.holes if x * sign > 0]) for turn, sign in ((0, 1), (180, -1)) if any(x * sign > 0 for x, _, _ in b.holes)]
    elif not _gulls(s, b, low):
        flat: dict = {}  # contacts under the body
        for x, y, lx, ly in b.pads:
            x0, x1 = max(x - lx / 2, -b.wide / 2), min(x + lx / 2, b.wide / 2)
            y0, y1 = max(y - ly / 2, -b.deep / 2), min(y + ly / 2, b.deep / 2)
            if x1 - x0 > 0.05 and y1 - y0 > 0.05:
                flat.setdefault((round(x1 - x0, 3), round(y1 - y0, 3)), []).append(((x0 + x1) / 2, (y0 + y1) / 2, 0))
        for n, ((lx, ly), spots) in enumerate(flat.items(), 1):
            contact = s(f'contact_{n}', TIN)
            contact.add(contact.prism('XY', 0, low, middle(0, 0, lx, ly)))
            contact.spots = [(0, spots)]


def _apart(body: Piece, leads: Piece, word: str = 'leads') -> None:
    """What is drawn into the body shares room with it, so the body gives way."""
    body.lines += [_STEP.sub(lambda m: f'{word}_{m[1]}', line) for line in leads.lines]
    body.cut(f'{word}_{leads.body}')


def _chip(s: _Set, b: Body):
    """A resistor, capacitor, coil or LED without leads: a block with a metal end on each side."""
    if b.wide < b.deep or b.high > b.wide:
        return False
    end, t = max(0.12, b.wide * 0.16), min(0.03, b.high * 0.06)
    kind = b.kind or ('capacitor' if re.search(r'(^|:)c_', b.says.lower()) else 'led' if 'led' in b.says.lower() else 'resistor')
    color = {'capacitor': '#b08d62', 'polarized_capacitor': '#d19a3a', 'inductor': '#3b3d42', 'led': CERAMIC, 'fuse': '#4f7f5a'}.get(kind, CERAMIC)
    w, d, h = b.wide, b.deep, b.high
    body = s('', color)
    body.add(body.prism('XY', t, h - (0.0 if kind in ('capacitor', 'inductor') else h * 0.12), middle(0, 0, w - 2 * end, d)))
    for word, sign in (('end_1', -1), ('end_2', 1)):
        cap = s(word, TIN)
        cap.add(cap.prism('XY', 0, h if kind in ('capacitor', 'inductor') else h * 0.88, middle(sign * (w - end) / 2, 0, end, d)))
    if kind == 'led':
        lens = s('lens', '#f2d65c')
        lens.add(lens.lofted('XY', [(h * 0.88, middle(0, 0, w * 0.62, d * 0.9)), (h, middle(0, 0, w * 0.52, d * 0.74))]))
    elif kind not in ('capacitor', 'inductor'):
        glass = s('top', '#1f2124')
        glass.add(glass.prism('XY', h * 0.88, h, middle(0, 0, w - 2 * end, d * 0.92)))


def _axial(s: _Set, b: Body):
    """A round body that lies between two bent legs: resistor or diode."""
    spots = [h for h in b.holes if abs(h[1]) < 0.3]
    if len(spots) != 2 or b.deep > b.wide:
        return False
    r, w = min(b.deep, b.high) / 2, b.wide
    resistor = b.kind == 'resistor' or b.kind == '' and 'axial' in b.says.lower()
    lead = max(0.2, min(0.4, spots[0][2] / 2 - 0.1))
    body = s('', '#d9c29a' if resistor else '#1d1e21' if b.wide > 4.5 else '#b5502c')
    k = r * 0.22
    if resistor:
        way = [(-w / 2, 0), ('to', -w / 2, r - k), ('arc', -w / 2 + k * 0.293, r - k * 0.293, -w / 2 + k, r), ('to', -w * 0.24, r), ('to', -w * 0.18, r * 0.86), ('to', w * 0.18, r * 0.86), ('to', w * 0.24, r),
               ('to', w / 2 - k, r), ('arc', w / 2 - k * 0.293, r - k * 0.293, w / 2, r - k), ('to', w / 2, 0)]
    else:
        way = [(-w / 2, 0), ('to', -w / 2, r), ('to', w / 2, r), ('to', w / 2, 0)]
    # Revolved around an axis through the origin, so the piece is drawn low and placed higher.
    body.add(body.turned('X', way))
    body.rise = r
    if not resistor:  # the ring at the cathode
        ring = s('ring', '#cfd2d6')
        x = -w * 0.30
        ring.add(ring.turned('X', [(x - w * 0.06, r), ('to', x + w * 0.06, r), ('to', x + w * 0.06, r + 0.03), ('to', x - w * 0.06, r + 0.03)]))
        ring.rise = r
    for word, (x, y, _) in zip('ab', sorted(spots)):
        sign = 1 if x > 0 else -1
        r_bend = min(0.8, abs(x) - w / 2 - 0.05, r + b.below - 0.2)
        if r_bend < lead + 0.05:
            return False
        wire = s(f'lead_{word}', TIN)
        wire.add(wire.tube('XZ', -y, bend([(sign * w / 2, r), (x, r), (x, -b.below)], r_bend), lead))


def _can(s: _Set, b: Body):
    """An electrolytic capacitor that stands: a can in its sleeve, with a stripe on the side of the minus leg."""
    if not b.round or b.high < b.wide * 0.5:
        return False
    r, h = b.wide / 2, b.high
    k = min(0.6, r * 0.2)
    body = s('', '#20304f')
    q = k * 0.293
    body.add(body.turned('Z', [(0, 0.3), ('to', r - 0.3, 0.3), ('to', r - 0.3, 0.6), ('to', r, 0.9), ('to', r, h * 0.14), ('to', r - 0.35, h * 0.14 + 0.4), ('to', r - 0.35, h * 0.14 + 0.7), ('to', r, h * 0.14 + 1.1),
                               ('to', r, h - k), ('arc', r - q, h - q, r - k, h), ('to', 0, h)]))
    top = s('top', '#cdd1d6')
    top.add(top.rod('Z', 0, 0, r * 0.82, h - 0.12, h))
    cross = [top.prism('XY', h - 0.06, h + 1, middle(0, 0, r * 1.3, 0.18)), top.prism('XY', h - 0.06, h + 1, middle(0, 0, 0.18, r * 1.3))]
    top.cut(*cross)
    body.cut(body.rod('Z', 0, 0, r * 0.82, h - 0.12, h + 1))
    _round_legs(s, b, 0.3)


def _round_legs(s: _Set, b: Body, top: float) -> None:
    for word, (x, y, width) in zip('abcdefgh', b.holes[:8]):
        leg = s(f'leg_{word}', TIN)
        leg.add(leg.rod('Z', x, y, max(0.15, min(width / 2 - 0.1, width * 0.42)), -b.below, top))


def _lamp(s: _Set, b: Body):
    """A round LED with its dome and the flange that is flat on the side of the cathode."""
    if not b.round or not b.holes:
        return False
    r, h = b.wide / 2, b.high
    body = s('', '#d8312f')
    inner = r * 0.87
    low, dome_at = h * 0.12, h - inner
    k = math.sqrt(0.5)
    body.add(body.turned('Z', [(0, 0), ('to', r, 0), ('to', r, low), ('to', inner, low), ('to', inner, dome_at), ('arc', inner * k, dome_at + inner * k, 0, h)]))
    body.cut(body.prism('XY', -1, low, box(inner + 0.02, -r - 1, r + 1, r + 1)))
    _round_legs(s, b, 0.0)


def _disc(s: _Set, b: Body):
    """A ceramic disc that stands on its edge."""
    if b.wide > b.high * 1.6 or b.deep > b.wide:
        return False
    r = min(b.wide, b.high) / 2
    body = s('', '#c8803a')
    body.add(body.rod('Y', 0, r, r, -b.deep * 0.4, b.deep * 0.4))
    _round_legs(s, b, r * 0.35)
    _hollow(s)


def _hollow(s: _Set) -> None:
    for word, p in s.pieces[1:]:
        _apart(s.pieces[0][1], p, word)


def _pins(s: _Set, b: Body):
    """A row of square pins in a strip of plastic."""
    if not b.holes or b.high < 5:
        return False
    base = 2.54 if b.high < 12 else 2.5
    body = s('', '#1b1c1f')
    body.add(body.prism('XY', 0, base, middle(0, 0, b.wide, b.deep)))
    along = 'Y' if b.deep >= b.wide else 'X'
    k = 1 if along == 'Y' else 0
    steps = sorted({round(h[k], 4) for h in b.holes})
    for at in [(p + q) / 2 for p, q in zip(steps, steps[1:])]:  # the notches where it is broken off
        for side in (-1, 1):
            half = (b.wide if k else b.deep) / 2
            tri = [(side * half, at - 0.4), ('to', side * (half - 0.4), at), ('to', side * half, at + 0.4)] if k else [(at - 0.4, side * half), ('to', at, side * (half - 0.4)), ('to', at + 0.4, side * half)]
            body.cut(body.prism('XY', -1, base + 1, tri))
    for k, (x, y, _) in enumerate(b.holes, 1):
        pins = s(f'pin_{k}', BRASS)
        pins.add(pins.prism('XY', -b.below, b.high - 0.4, middle(x, y, 0.64, 0.64)), pins.lofted('XY', [(b.high - 0.4, middle(x, y, 0.64, 0.64)), (b.high, middle(x, y, 0.3, 0.3))]))
    for x, y, _ in b.holes:
        body.cut(body.prism('XY', -1, base + 1, middle(x, y, 0.64, 0.64)))


def _screws(s: _Set, b: Body):
    """A block with a screw and an opening for each wire. The wires go in from the front (-y)."""
    if not b.holes or b.high < 6:
        return False
    body = s('', '#2f7d4f')
    y0, y1 = -b.deep / 2, b.deep / 2
    body.add(body.prism('YZ', -b.wide / 2, b.wide / 2, [(y0, 0), ('to', y1, 0), ('to', y1, b.high * 0.72), ('to', y1 - b.deep * 0.2, b.high), ('to', y0 + b.deep * 0.2, b.high), ('to', y0, b.high * 0.72)]))
    n = len(b.holes)
    room = min(b.wide / n, 5.08)
    for k, (x, y, width) in enumerate(sorted(b.holes)):
        body.cut(body.prism('XZ', y0 - 1, y0 + b.deep * 0.55, middle(x, b.high * 0.30, room * 0.62, b.high * 0.36)), body.rod('Z', x, y0 + b.deep * 0.42, room * 0.36, b.high * 0.55, b.high + 1))
        metal = s(f'screw_{k + 1}', '#c4c8cc')
        metal.add(metal.rod('Z', x, y0 + b.deep * 0.42, room * 0.34, b.high * 0.55, b.high * 0.86))
        metal.cut(metal.prism('XY', b.high * 0.76, b.high, middle(x, y0 + b.deep * 0.42, room, 0.7)))
        leg = s(f'leg_{k + 1}', TIN)
        leg.add(leg.rod('Z', x, y, max(0.2, min(width / 2 - 0.1, 0.5)), -b.below, 0))


def _transistor(s: _Set, b: Body):
    """TO-92: half a cylinder on three legs."""
    if len(b.holes) < 2 or b.wide > 6:
        return False
    r, top = b.wide / 2, b.high
    flat = r - b.deep
    u = math.sqrt(max(r * r - flat * flat, 0.01))
    body = s('', MOLD)
    body.add(body.prism('XY', 0.2, top, [(-u, flat), ('to', u, flat), ('arc', 0, r, -u, flat)]))
    _round_legs(s, b, 0.2)


def _power(s: _Set, b: Body):
    """TO-220: a body on a metal tab with a hole, on three legs."""
    if len(b.holes) < 2 or b.high < 10:
        return False
    w, d, h = b.wide, b.deep, b.high
    back = d / 2
    body = s('', MOLD)
    split = h * 0.6
    body.add(body.prism('XY', 0, split, box(-w / 2 + 0.05, -d / 2, w / 2 - 0.05, back - 1.3)))
    tab = s('tab', '#b7bcc2')
    tab.add(tab.prism('XY', 0, h, box(-w / 2, back - 1.3, w / 2, back)))
    tab.cut(tab.rod('Y', 0, h * 0.82, 1.85, back - 3, back + 1))
    for word, (x, y, width) in zip('abc', b.holes):
        leg = s(f'leg_{word}', TIN)
        leg.add(leg.prism('XY', -b.below, 0, middle(x, y, 0.75, 0.45)))


def _crystal(s: _Set, b: Body):
    if b.high > 6 and not b.holes:
        return False
    w, d, h = b.wide, b.deep, b.high
    base = s('', STEEL)
    base.add(base.prism('XY', 0, 0.5, middle(0, 0, w, d, d * 0.499)), base.prism('XY', 0.4, h, middle(0, 0, w - 0.8, d - 0.8, (d - 0.8) * 0.499)))
    _round_legs(s, b, 0.0)


def _button(s: _Set, b: Body):
    w, d, h = b.wide, b.deep, b.high
    base = min(3.4, h * 0.7)
    body = s('', '#2a2c30')
    body.add(body.prism('XY', 0, base - 0.3, middle(0, 0, w, d, 0.3)))
    plate = s('plate', '#c5c9ce')
    plate.add(plate.prism('XY', base - 0.3, base, middle(0, 0, w, d, 0.3)))
    plate.cut(plate.rod('Z', 0, 0, w * 0.30, base - 1, base + 1))
    knob = s('knob', '#17181a')
    knob.add(knob.rod('Z', 0, 0, w * 0.29, base - 0.3, h))
    if b.holes:
        _round_legs(s, b, 0.0)
    else:
        _gulls(s, b, 0.2)


def _trimmer(s: _Set, b: Body):
    w, d, h = b.wide, b.deep, b.high
    body = s('', '#2b62b0')
    body.add(body.prism('XY', 0.3, h, middle(0, 0, w, d)))
    r = min(1.1, d * 0.25)
    body.cut(body.rod('Z', -w * 0.33, 0, r, h - 1.0, h + 1))
    screw = s('screw', BRASS)
    screw.add(screw.rod('Z', -w * 0.33, 0, r - 0.02, h - 1.0, h - 0.1))
    screw.cut(screw.prism('XY', h - 0.6, h + 1, middle(-w * 0.33, 0, 3, 0.4)))
    _round_legs(s, b, 0.3)


# What the name of the package says, or the kind of the part. The first form that fits is taken.
_FORMS = (
    (r'(^|[^\d.])(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)', (), _chip),
    (r'axial|\bdo-(35|41|15|201)\b', (), _axial),
    (r'(^|:|_)led[-_]?(d)?[35](\.0)?', (), _lamp),
    (r'radial|cp_radial', ('polarized_capacitor',), _can),
    (r'disc', (), _disc),
    (r'header', (), _pins),
    (r'screw|terminalblock', (), _screws),
    (r'\bto-92', (), _transistor),
    (r'\bto-220', (), _power),
    (r'hc-?49|crystal', ('crystal',), _crystal),
    (r'button|sw_push|tactile', ('button',), _button),
    (r'trimmer|potentiometer', ('potentiometer',), _trimmer),
)