"""The solid of a board, as a Reverie assembly: the plate with its holes, and every part on it with its body and its leads.

The engine says what the board looks like (``look`` in ``morpheus_board_v1``). This writes it down as designs that Mirum
builds, shows, saves as STEP and places in other assemblies like any other. Pure: no CAD kernel.
"""
from __future__ import annotations

import math
import re

from ..assembly import Model, make_model
from ..electrical import forms
from ..electrical.draft import num
from .engine import CircuitError

MAX_DESIGNS, MAX_PLACED = 100, 2000  # bodies of one board: what is left out of a crowded board stays the same
ASSUMED = 1.0  # mm that a part stands up where nothing says how high it is
MOST_HOLES = 120  # a design file has room for about this many
MOST_POINTS = 32  # of each kind that the board names for others to attach to
CONNECTOR = re.compile(r'(J|P|X|CN|CON|USB)\d+$|.*(connector|header|terminal|usb|jst|jack|socket)', re.I)
REACH = 1.2  # mm that a soldered leg stands out on the other side
KINDS = {'R': 'resistor', 'C': 'capacitor', 'L': 'inductor', 'F': 'fuse', 'Y': 'crystal', 'RV': 'potentiometer'}  # what the letters of a name say
MOST_CORNERS = 45  # what the language solves within its limits is the cube of this


def mm(value: float) -> str:
    text = f'{value:.9f}'.rstrip('0').rstrip('.')
    return ('0' if text in ('-0', '') else text) + ' mm'


def _way(pieces: list) -> list:
    """The profile of a closed way of lines, bows and circles."""
    if 'circle' in pieces[0]:
        c = pieces[0]['circle']
        return [f'["circle", {mm(c["at"][0])}, {mm(c["at"][1])}, {mm(c["radius"])}]']
    k = next((i for i, p in enumerate(pieces) if 'line' in p), 0)  # the way closes with a line where it has one
    pieces = pieces[k + 1:] + pieces[:k + 1]
    ends = [p.get('line') or p['arc'] for p in pieces]
    out = [f'["start", {mm(ends[0][0][0])}, {mm(ends[0][0][1])}]']
    for p, e in zip(pieces, ends):
        to = f'"u", {mm(e[-1][0])}, "v", {mm(e[-1][1])}]'
        if 'arc' in p:
            out.append(f'["arc", "via", {mm(e[1][0] - e[0][0])}, {mm(e[1][1] - e[0][1])}, {to}')
        elif p is not pieces[-1]:
            out.append(f'["line", {to}')
    return [*out, '["close"]']


def _slot(a, b, width: float) -> list:
    """The outline of a long hole: two lines and two half circles."""
    long = math.dist(a, b)
    x, y = (b[0] - a[0]) / long, (b[1] - a[1]) / long
    r = width / 2
    at = lambda p, along, side: [p[0] + r * (along * x - side * y), p[1] + r * (along * y + side * x)]
    return [{'line': [at(a, 0, -1), at(b, 0, -1)]}, {'arc': [at(b, 0, -1), at(b, 1, 0), at(b, 0, 1)]},
            {'line': [at(b, 0, 1), at(a, 0, 1)]}, {'arc': [at(a, 0, 1), at(a, -1, 0), at(a, 0, -1)]}]


def points(look: dict) -> dict:
    """The places that a case or a cable needs, by name: ``corner`` is the lower left corner of the lower side, ``hole_1`` and so
    on are the middles of the screw holes on the upper side, the widest first, where the head of a screw sits. ``under_hole_1`` is the
    same hole on the lower side, where the board stands on a post. ``at_j1`` is the middle of the connector J1
    on the side of the board on which it stands. A case that is built from the numbers finds the same names here."""
    thick = look['thickness']
    screws = [h['at'] for h in _holes(look) if not h['plated'] and 'to' not in h][:MOST_POINTS]
    out = {'corner': [0, 0, 0], **{f'hole_{i}': [*at, thick] for i, at in enumerate(screws, 1)},
           **{f'under_hole_{i}': [*at, 0] for i, at in enumerate(screws, 1)}}
    names = set(out)
    for p in [p for p in look['parts'] if CONNECTOR.match(p['name']) or CONNECTOR.match(p.get('footprint') or '')][:MOST_POINTS]:
        c = p['corners']
        out[word(f'at_{p["name"]}', names, 'at')] = [*((c[0][k] + c[2][k]) / 2 for k in (0, 1)), 0 if p['back'] else thick]
    return out


def _holes(look: dict) -> list:
    # The screws first, then the widest.
    return sorted((h for h in look['holes'] if not h['via']), key=lambda h: (h['plated'], -h['width']))


def _plate(name: str, look: dict, notes: list) -> str:
    outer = [w['pieces'] for w in look['outline'] if not w['opening']]
    if len(outer) != 1:
        raise CircuitError('The board has no closed outline, so it has no solid' if not outer else
                           f'The file holds {len(outer)} boards beside each other. A solid is made of one')
    ways = [w['pieces'] for w in look['outline'] if w['opening']]
    if max(map(len, [*outer, *ways])) > MOST_CORNERS:
        raise CircuitError(f'The outline of the board has more than {MOST_CORNERS} lines and bows, too many for a solid')
    holes = _holes(look)
    if len(holes) > MOST_HOLES:
        notes.append(f'The solid has the {MOST_HOLES} widest of its {len(holes)} holes, and no vias.')
    lines = ['language mirum "0.5";', '// color #1f6b3a', f'// The bare board: {mm(look["thickness"])} thick.', f'part {name}',
             *[f'  export {n} = [{", ".join(map(mm, at))}];' for n, at in points(look).items()], '{', f'  let thickness = {mm(look["thickness"])};']

    def cut(step: str, way: list, distance='thickness'):
        lines.extend([f'  sketch {step}_outline {{', '    plane = "XY";', '    offset = 0 mm;', f'    profile = [{", ".join(_way(way))}];', '  }',
                      f'  extrude {step} {{', f'    profile = {step}_outline;', f'    distance = {distance};', '  }'])
    cut('blank', outer[0])
    last = 'blank'
    ways += [_slot(h['at'], h['to'], h['width']) if 'to' in h else [{'circle': {'at': h['at'], 'radius': h['width'] / 2}}]
             for h in holes[:MOST_HOLES]]
    for i, way in enumerate(ways, 1):
        cut(f'cut_{i}', way)
        lines.extend([f'  boolean cut_out_{i} {{', '    operation = "subtract";', f'    target = {last};', f'    tool = cut_{i};', '  }'])
        last = f'cut_out_{i}'
    return '\n'.join([*lines, '}', ''])


class _Place:
    """Where a part stands on the board: turned around, for the lower side, then turned and moved."""

    def __init__(self, p: dict, thick: float):
        c = p['corners']
        turn = math.degrees(math.atan2(c[1][1] - c[0][1], c[1][0] - c[0][0]))
        if p['back']:  # seen from above its corners run the other way
            turn = math.degrees(math.atan2(c[0][1] - c[1][1], c[0][0] - c[1][0])) + 180
        turn %= 360
        quarter = round(turn / 90) * 90
        self.angle = quarter % 360 if abs(turn - quarter) < 1e-3 else round(turn, 4)
        self.back, self.middle, self.z = p['back'], [(c[0][k] + c[2][k]) / 2 for k in (0, 1)], 0 if p['back'] else thick
        a = math.radians(self.angle)
        self.cos, self.sin = (round(math.cos(a), 12), round(math.sin(a), 12))

    def turn(self, own: float = 0) -> str:
        turns = [t for t in ((f'["Z", {num(own)} deg]', own), ('["X", 180 deg]', self.back), (f'["Z", {num(self.angle)} deg]', self.angle)) if t[1]]
        return f'turn = [{", ".join(t for t, _ in turns)}]; ' if turns else ''

    def move(self, spot) -> str:
        x, y, z = spot
        if self.back:
            y, z = -y, -z
        return f'[{mm(self.middle[0] + self.cos * x - self.sin * y)}, {mm(self.middle[1] + self.sin * x + self.cos * y)}, {mm(self.z + z)}]'

    def there(self, spot, turned: bool = False) -> tuple:
        """The same for numbers: a place, or with ``turned`` only a direction."""
        x, y, z = spot
        if self.back:
            y, z = -y, -z
        x, y = self.cos * x - self.sin * y, self.sin * x + self.cos * y
        return (x, y, z) if turned else (self.middle[0] + x, self.middle[1] + y, self.z + z)

    def own(self, x: float, y: float) -> tuple:
        """A place of the board as the part sees it."""
        x, y = x - self.middle[0], y - self.middle[1]
        x, y = self.cos * x + self.sin * y, self.cos * y - self.sin * x
        return x, -y if self.back else y


def _seen(p: dict, w: float, d: float, height: float, at: _Place, look: dict) -> forms.Body:
    """What a part looks like by itself: its body, its pads and its holes, from its own middle."""
    pads, layer = [], look['copper'][-1 if p['back'] else 0] if look.get('copper') else {'pieces': ()}
    holes = [(*(round(v, 3) + 0.0 for v in at.own(*h['at'])), h['width']) for h in look['holes'] if h.get('part') == p['name'] and h['plated'] and not h['via'] and 'to' not in h]
    for piece in layer['pieces'] if not holes else ():
        if piece.get('of') == 'pad' and piece.get('pad', '').startswith(f'{p["name"]} pin '):
            spots, r = [at.own(*c) for c in piece['corners']], piece['radius']
            (x0, x1), (y0, y1) = ((min(s[k] for s in spots) - r, max(s[k] for s in spots) + r) for k in (0, 1))
            pads.append(tuple(round(v, 3) + 0.0 for v in ((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0)))
    says = (p.get('footprint') or '').rpartition(':')[2]
    kind = KINDS.get(re.match(r'[A-Za-z]*', p['name'])[0].upper(), '')
    if p['name'][:1].upper() == 'D' and re.fullmatch(r'(LED_)?\d{4}.*', says):  # a diode of that size is one that shines
        kind = 'led'
    return forms.Body(round(w, 3), round(d, 3), round(height, 3), bool(p['round']), tuple(sorted(pads)), tuple(sorted(holes)), says, kind, round(look['thickness'] + REACH, 3))


def sockets(look: dict) -> dict:
    """{J1.1: {at, way}}: where a wire goes on at each pin of a connector, from the lower left corner of the board's lower side, and which way it leaves."""
    out = {}
    pads = {piece['pad']: [sum(c[k] for c in piece['corners']) / len(piece['corners']) for k in (0, 1)]
            for layer in look.get('copper') or () for piece in layer['pieces'] if piece.get('of') == 'pad' and piece.get('pad')}
    for p in look['parts']:
        if not (CONNECTOR.match(p['name']) or CONNECTOR.match(p.get('footprint') or '')) or not p['height']:
            continue
        c, at = p['corners'], _Place(p, look['thickness'])
        d, screws = math.dist(c[1], c[2]), 'screw' in (p.get('footprint') or '').lower()
        for pad, spot in pads.items():
            name, _, number = pad.partition(' pin ')
            if name != p['name']:
                continue
            x, y = at.own(*spot)
            own, way = ((x, d * 0.05, p['height'] * 0.30), (0, -1, 0)) if screws else ((x, y, p['height']), (0, 0, 1))
            out[f'{name}.{number}'] = {'at': [round(v, 4) for v in at.there(own)], 'way': [round(v, 9) + 0.0 for v in at.there(way, turned=True)]}
    return out


def _called(b: forms.Body) -> str:
    return f'{b.kind}_{b.says}' if b.kind and b.kind not in b.says.lower() else b.says or 'body'


def _plain(name: str, b: forms.Body) -> forms.Piece:
    """A box or a cylinder with the size of the package."""
    p = forms.Piece(name, forms.MOLD)
    return p.add(p.rod('Z', 0, 0, b.wide / 2, 0, b.high) if b.round else p.prism('XY', 0, b.high, forms.middle(0, 0, b.wide, b.deep)))


def word(text: str, taken: set, first: str) -> str:
    """A name for the language: R1 is r1, and what nobody could read back gets a number."""
    out = re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')[:40]
    if not re.match(r'[a-z]', out):
        out = f'{first}_{out}'.strip('_')
    name, n = out, 1
    while name in taken:
        n += 1
        name = f'{out}_{n}'
    taken.add(name)
    return name


def model(title: str, look: dict) -> tuple[Model, list]:
    """(the assembly, notes). Every place counts from the lower left corner of the board, with its lower side at zero."""
    notes: list = []
    reserved = {'part', 'design', 'assembly', 'component', 'use', 'let', 'name', 'export', 'place', 'array', 'check', 'require', 'ensures',
                'measured', 'sketch', 'extrude', 'plate', 'language', 'true', 'false', 'and', 'or'}
    names = set(reserved)
    root = word(title, names, 'board')
    plate = word(f'{root}_plate', names, 'board')
    alike: dict = {}  # what a part looks like -> [(part, its place)]
    assumed = []
    for p in look['parts']:
        c = p['corners']
        w, d = math.dist(c[0], c[1]), math.dist(c[1], c[2])
        if min(w, d) < 0.05 or p['height'] == 0:  # a test point, a mounting hole or a logo
            continue
        height = p['height']
        if height is None:
            assumed.append(p['name'])
            height = ASSUMED
        at = _Place(p, look['thickness'])
        alike.setdefault(_seen(p, w, d, height, at, look), []).append((p, at))
    # The largest first: what is left out of a crowded board should be what nobody would miss.
    order = sorted(alike, key=lambda b: (-b.wide * b.deep * b.high, repr(b)))
    lines = ['language mirum "0.5";', f'assembly {root} {{', f'  use part {plate} = {plate};']
    sources, placed, rows = [_plate(plate, look, notes)], [f'  place board = {plate};'], []
    items, left = set(reserved) | {'board', plate}, []
    designs, room = MAX_DESIGNS - 2, MAX_PLACED - 1
    for k, body in enumerate(order):
        here, after = alike[body], len(order) - k - 1
        pieces = forms.dress(name := word(_called(body), names, 'body'), body)
        each = sum(sum(len(spots) for _, spots in q.spots) if q.spots else 1 for _, q in pieces)
        if len(pieces) > designs - after or each * len(here) > room - sum(len(alike[b]) for b in order[k + 1:]):  # no room for all this: a plain body
            pieces, each = [('', _plain(name, body))], 1
        if designs < 1 or room < 1:
            left += [p for p, _ in here]
            continue
        designs -= len(pieces)
        items |= {q.name for _, q in pieces}
        for _, q in pieces:
            names.add(q.name)
            sources.append(q.source())
            lines.append(f'  use part {q.name} = {q.name};')
        left += [p for p, _ in here[room // each:]]
        for p, at in here[:room // each]:
            room -= each
            called = word(p['name'], items, 'part')
            for said, q in pieces:
                item = word(f'{called}_{said}', items, 'part') if said else called
                if q.spots is None:
                    placed.append(f'  place {item} = {q.name} {{ {at.turn()}move = {at.move((0, 0, q.rise))}; }}')
                for n, (turn, spots) in enumerate(q.spots or (), 1):
                    rows.append(f'  array {item}_{n} = {q.name} {{ {at.turn(turn)}at = [{", ".join(map(at.move, spots))}]; }}')
    if left:
        notes.append(f'{len(left)} small parts are left out of the solid: it takes {MAX_DESIGNS} different bodies and {MAX_PLACED:,} parts.')
    if assumed:
        few = ', '.join(assumed[:8]) + (f' and {len(assumed) - 8} more' if len(assumed) > 8 else '')
        notes.append(f'Nothing says how high these parts are, so they are {ASSUMED:g} mm in the solid: {few}.')
    # The whole board has the points of its plate, so a case can hold it with all its parts on it.
    given = [f'  export {n} = board.{n};' for n in points(look)]
    return make_model([t.encode() for t in ['\n'.join([*lines, *placed, *rows, *given, '}', '']), *sources]]), notes
