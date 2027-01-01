"""Reverie 0.11: right and wrong examples of named lines, questions and components of one name (LANGUAGE-0.11.md section 10).

Each is (what it is about, its name, the text of the file, 'ok' or the code of the refusal, what stands where the refusal points).
"""
from __future__ import annotations

TABLE = {'schema': 'mirum_answers_v0_1', 'name': 'Workshop', 'answers': {
    'density': {'steel': '7850 kg_per_m3', 'oak': '0.7 g_per_cm3', 'wrong': '3 mm', 'odd': '3 bananas'},
    'length': {'clearance for M6': '6.6 mm', 'inch': '1 in', 'below': '-2 mm'}, 'angle': {'lean': '12.5 deg'}, 'count': {'ribs': '4', 'half': '2.5'},
    'number': {'share': '0.25'}, 'mass': {'carried': '2 kg'}, 'temperature': {'room': '20 degC'}}}

HEAD = 'language mirum "0.11";\n'
LINES = ('["start", 0 mm, 0 mm]', '["line", "du", 40 mm, "horizontal"]', '["line", "vertical", "dv", 20 mm]', '["line", "horizontal", "u", 0 mm]', '["close"]')


def outline(names: dict | None = None, lines=LINES) -> str:
    """A rectangle of 40 x 20 mm whose entries, counted from 0, have these names."""
    return ', '.join(f'{names[k]}: {line}' if names and k in names else line for k, line in enumerate(lines))


def plate(names: dict | None = None, more: str = '', lines=LINES, before: str = '') -> str:
    return (f'{HEAD}design d {{ {before}sketch s {{ plane = "XY"; offset = 0 mm; profile = [{outline(names, lines)}]; }} '
            f'extrude plate {{ profile = s; distance = 10 mm; }} {more}}}\n')


def cup(face: str) -> str:
    return f'shell cup {{ target = plate; remove = {face}; thickness = 1 mm; }} '


def asks(*questions: str, more: str = '') -> str:
    return plate(before=''.join(f'ask {q}; ' for q in questions) + more)


HOLE = '''component hole(base: solid, across: length, deep: length) {
  sketch c { plane = "XY"; offset = 0 mm; profile = [["circle", 20 mm, 10 mm, across / 2]]; }
  extrude tool { profile = c; distance = deep; }
  boolean body { operation = "subtract"; target = base; tool = tool; }
}
'''
BY_SHARE = '''component hole(base: solid, across: length, share: number) {
  use hole h { base = base; across = across; deep = 10 mm * share; }
  name body = h.body;
}
'''
TURNED = '''component hole(base: solid, across: angle, deep: length) {
  sketch c { plane = "XY"; offset = 0 mm; profile = [["circle", 20 mm, 10 mm, deep / 4]]; }
  extrude tool { profile = c; distance = deep; }
  boolean body { operation = "subtract"; target = base; tool = tool; }
}
'''


def with_components(components: str, more: str) -> str:
    return plate(more=more).replace(HEAD, HEAD + components)


def use(*args: str, name: str = 'a', component: str = 'hole') -> str:
    return f'use {component} {name} {{ {" ".join(f"{a};" for a in args)} }} '


DEEP, SHARE = ('base = plate', 'across = 5 mm', 'deep = 4 mm'), ('base = plate', 'across = 5 mm', 'share = 0.5')


def cases() -> list[tuple]:
    out = []

    def add(what, good, bad):
        out.extend((what, f'{what}.right.{k}', text, 'ok', '') for k, text in enumerate(good, 1))
        out.extend((what, f'{what}.wrong.{k}', text, code, at) for k, (text, code, at) in enumerate(bad, 1))
    names = {1: 'front', 2: 'right', 3: 'back', 4: 'left'}
    round_ = ('["circle", 0 mm, 0 mm, 8 mm]',)
    add('names', [
        plate(names, cup('plate.side.back')), plate({3: 'back'}, cup('[plate.side.back, plate.side_1]')), plate({4: 'left'}, cup('plate.side.left')),
        plate(names, 'fillet f { target = plate; edges = plate.start_edge.front; radius = 1 mm; }'),
        plate(names, 'fillet f { target = plate; edges = [plate.end_edge.front, plate.end_edge.left]; radius = 1 mm; }'),
        plate(names, 'chamfer f { target = plate; edges = plate.side_edge.right; distance = 1 mm; }'),
        plate(names, 'name top_side = plate.side.back; ' + cup('top_side')), plate({0: 'here', 1: 'front'}).replace('here: ', ''),
        plate({0: 'rim'}, 'fillet f { target = plate; edges = plate.end_edge.rim; radius = 1 mm; }', round_), plate({1: 'side'}, cup('plate.side.side')),
        plate(names, 'move m { target = plate; turn = []; by = [1 mm, 0 mm, 0 mm]; } ' + cup('m.side.back').replace('target = plate', 'target = m')),
        plate(names, 'copy other { source = plate; } shell cup { target = other; remove = other.side.back; thickness = 1 mm; } '
                     'move far { target = cup; turn = []; by = [0 mm, 60 mm, 0 mm]; } boolean b { operation = "union"; target = plate; tool = far; }'),
    ], [
        (plate({3: 'back'}, cup('plate.side.front')), 'MEL-C008', 'plate.side.front'), (plate(None, cup('plate.side.back')), 'MEL-C008', 'plate.side.back'),
        (plate({2: 'back', 3: 'back'}), 'MEL-C005', 'back: ["line", "horizontal"'), (plate({0: 'here'}), 'MEL-C046', 'here'),
        (plate({3: 'back'}, cup('plate.cap.back')), 'MEL-C008', 'plate.cap.back'), (plate({3: 'back'}, cup('s.side.back')), 'MEL-C008', 's.side.back'),
        (plate(None, cup('[back: [plate.side_1]]')), 'MEL-C046', 'back'), (plate(lines=('["start", 0 mm, 0 mm]', '["line", a: [1 mm], "horizontal"]', *LINES[2:])), 'MEL-C046', 'a: [1 mm]'),
        (plate({3: 'line'}).replace('line: ', '"line": '), 'MEL-P004', ': ['), (plate({3: 'back'}).replace('10 mm; } }', '10 mm; } sketch q { plane = "XY"; offset = [a: [1 mm]]; profile = [["circle", 0 mm, 0 mm, 1 mm]]; } }'), 'MEL-C046', 'a: [1 mm]'),
        (plate({3: 'back'}, 'name top_side = plate.side; ' + cup('top_side.back')), 'MEL-C008', 'plate.side;'),
        (plate({3: 'back'}, cup('plate.side.back.more')), 'MEL-C008', 'plate.side.back.more'),
    ])
    add('questions', [
        asks('metal: density = "steel"', more='require { mass_max = 2 kg; density = metal; } '), asks('wood: density = "oak"'), asks('c: length = "clearance for M6"', 'i: length = "inch"'),
        asks('lean: angle = "lean"'), asks('ribs: count = "ribs"'), asks('share: number = "share"'), asks('load: mass = "carried"'), asks('room: temperature = "room"'),
        asks('c: length = "clearance for M6"', more='let half = c / 2; ').replace('distance = 10 mm', 'distance = half * 2'), asks('down: length = "below"'),
        asks('a: density = "steel"', 'b: density = "steel"'),
    ], [
        (asks('metal: density = "unobtainium"'), 'MEL-C047', '"unobtainium"'), (asks('metal: density = "Steel"'), 'MEL-C047', '"Steel"'),
        (asks('metal: length = "steel"'), 'MEL-C047', '"steel"'), (asks('metal: density = "wrong"'), 'MEL-C047', '"wrong"'), (asks('metal: density = "odd"'), 'MEL-C047', '"odd"'),
        (asks('n: count = "half"'), 'MEL-C047', '"half"'), (asks('metal: solid = "steel"'), 'MEL-L008', 'solid'), (asks('metal: volume = "steel"'), 'MEL-C027', 'volume'),
        (asks('metal: density = "steel"', 'metal: density = "oak"'), 'MEL-C005', 'metal: density = "oak"'), (asks('metal: density = 7850 kg_per_m3'), 'MEL-P004', '7850'),
        (asks('metal = "steel"'), 'MEL-P004', '= "steel"'), (asks('metal: density = "steel"').replace('distance = 10 mm', 'distance = metal'), 'MEL-C010', '"steel"'),
        (asks('metal: density = "steel"').replace('design d {', 'part d {'), 'MEL-C048', 'ask metal'),
    ])
    both, three = HOLE + BY_SHARE, HOLE + BY_SHARE + TURNED
    add('components', [
        with_components(both, use(*DEEP)), with_components(both, use(*SHARE)), with_components(both, use(*reversed(SHARE))),
        with_components(three, use('base = plate', 'across = 5 deg', 'deep = 4 mm')), with_components(three, use(*DEEP)),
        with_components(both, use(*DEEP) + use('base = a.body', 'across = 3 mm', 'share = 1 / 2', name='b')),
        with_components(both, 'let d = 5 mm; ' + use('base = plate', 'across = -(-d)', 'deep = sqrt(d * d)')),
        with_components(both, use('base = plate', 'across = (2 * 5 mm) / 2', 'share = 5 mm / 10 mm')), with_components(HOLE, use(*DEEP)),
        with_components(both, 'name p = plate; ' + use('base = p', 'across = 5 mm', 'share = 1')),
    ], [
        (with_components(HOLE + HOLE, use(*DEEP)), 'MEL-C005', 'hole(base'), (with_components(both + BY_SHARE.replace('share: number', 'share: count'), use(*SHARE)), 'MEL-C005', 'hole(base'),
        (with_components(both, use('base = plate', 'across = 5 mm')), 'MEL-C049', 'hole a'), (with_components(both, use(*DEEP, 'share = 1')), 'MEL-C049', 'hole a'),
        (with_components(both, use('base = plate', 'across = 5 mm', 'deep = 4 deg')), 'MEL-C049', 'hole a'), (with_components(both, use('base = 1 mm', 'across = 5 mm', 'deep = 4 mm')), 'MEL-C049', 'hole a'),
        (with_components(both, use('base = plate', 'across = "5"', 'deep = 4 mm')), 'MEL-C049', 'hole a'), (with_components(both, use(*DEEP, component='slot')), 'MEL-C006', 'slot a'),
        (with_components(HOLE, use('base = plate', 'across = 5 mm')), 'MEL-C004', 'a {'), (with_components(HOLE, use('base = plate', 'across = 5 deg', 'deep = 4 mm')), 'MEL-C010', '5 deg'),
        (with_components(BY_SHARE + HOLE, use(*SHARE)), 'MEL-C006', 'hole h'), (with_components(both, use('base = plate', 'across = 5 mm', 'deep = nothing')), 'MEL-C006', 'nothing'),
    ])
    return out
