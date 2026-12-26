"""The solid of a board, as a Reverie assembly: the plate with its holes, and a plain body for every part on it.

The engine says what the board looks like (``look`` in ``morpheus_board_v1``). This writes it down as designs that Mirum
builds, shows, saves as STEP and places in other assemblies like any other. Pure: no CAD kernel.
"""
from __future__ import annotations

import math
import re

from ..assembly import MAX_DESIGNS, MAX_PLACED, Model, make_model
from .engine import CircuitError

ASSUMED = 1.0  # mm that a part stands up where nothing says how high it is
MOST_HOLES = 120  # a design file has room for about this many
MOST_POINTS = 32  # of each kind that the board names for others to attach to
CONNECTOR = re.compile(r'(J|P|X|CN|CON|USB)\d+$|.*(connector|header|terminal|usb|jst|jack|socket)', re.I)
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
    lines = ['language mirum "0.5";', f'// The bare board: {mm(look["thickness"])} thick.', f'part {name}',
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


def _body(name: str, size: tuple, round_: bool) -> str:
    w, d, h = size
    c = [[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2], [-w / 2, d / 2]]
    way = [{'circle': {'at': [0, 0], 'radius': w / 2}}] if round_ else [{'line': [c[i - 1], c[i]]} for i in range(4)]
    return '\n'.join(['language mirum "0.5";', f'part {name} {{', '  sketch outline {', '    plane = "XY";', '    offset = 0 mm;',
                      f'    profile = [{", ".join(_way(way))}];', '  }', '  extrude body {', '    profile = outline;', f'    distance = {mm(h)};', '  }', '}', ''])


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
    bodies: dict = {}  # (width, depth, height, round) -> [(part, x, y, turn)]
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
        turn = math.degrees(math.atan2(c[1][1] - c[0][1], c[1][0] - c[0][0])) % 180
        quarter = round(turn / 90) * 90
        turn = quarter % 180 if abs(turn - quarter) < 1e-3 else round(turn, 4)
        if turn == 90 and not p['round']:
            w, d, turn = d, w, 0
        size = (round(w, 3), round(w if p['round'] else d, 3), round(height, 3), p['round'])
        x, y = ((c[0][k] + c[2][k]) / 2 for k in (0, 1))
        bodies.setdefault(size, []).append((p, x, y, 0 if p['round'] else turn))
    # The largest first: what is left out of a crowded board should be what nobody would miss.
    order = sorted(bodies, key=lambda s: (-s[0] * s[1] * s[2], s))
    left = [p for size in order[MAX_DESIGNS - 2:] for p in bodies[size]]
    order = order[:MAX_DESIGNS - 2]
    room = MAX_PLACED - 1
    lines = ['language mirum "0.5";', f'assembly {root} {{', f'  use part {plate} = {plate};']
    sources, placed = [_plate(plate, look, notes)], [f'  place board = {plate};']
    items = set(reserved) | {'board', plate}
    for size in order:
        kind = 'cylinder' if size[3] else 'box'
        text = '_'.join(f'{v:g}'.replace('.', 'p') for v in (size[0::2] if size[3] else size[:3])[:3] if not isinstance(v, bool))
        name = word(f'{kind}_{text}', names, 'body')
        items.add(name)
        here, room = bodies[size][:room], room - min(room, len(bodies[size]))
        left += bodies[size][len(here):]
        if not here:
            continue
        sources.append(_body(name, size[:3], size[3]))
        lines.append(f'  use part {name} = {name};')
        for p, x, y, turn in here:
            turns = ([['"X"', 180]] if p['back'] else []) + ([['"Z"', turn]] if turn else [])
            text = f'turn = [{", ".join(f"[{a}, {v:g} deg]" for a, v in turns)}]; ' if turns else ''
            z = 0 if p['back'] else look['thickness']
            placed.append(f'  place {word(p["name"], items, "part")} = {name} {{ {text}move = [{mm(x)}, {mm(y)}, {mm(z)}]; }}')
    if left:
        notes.append(f'{len(left)} small parts are left out of the solid: it takes {MAX_DESIGNS} different bodies and {MAX_PLACED:,} parts.')
    if assumed:
        few = ', '.join(assumed[:8]) + (f' and {len(assumed) - 8} more' if len(assumed) > 8 else '')
        notes.append(f'Nothing says how high these parts are, so they are {ASSUMED:g} mm in the solid: {few}.')
    # The whole board has the points of its plate, so a case can hold it with all its parts on it.
    given = [f'  export {n} = board.{n};' for n in points(look)]
    return make_model([t.encode() for t in ['\n'.join([*lines, *placed, *given, '}', '']), *sources]]), notes
