"""Reverie 0.7: right and wrong examples of joints and ``check moves``, written before the first scored run (LANGUAGE-0.7.md section 9).

Each is (what it is about, its name, the text of the assembly after its parts, 'ok' or the code of the refusal, what stands where the refusal
points).
"""
from __future__ import annotations

import hashlib


def part(name: str = 'block', side: int = 10) -> bytes:
    return f'''language mirum "0.5";
part {name}
  export top = [0 mm, 0 mm, {side} mm];
  export line = [0 mm, {side} mm, {side} mm];
  export lid = b.end_cap;
  export under = b.start_cap;
{{
  sketch s {{ plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", {side} mm, "horizontal"], ["line", "vertical", "dv", {side} mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }}
  extrude b {{ profile = s; distance = {side} mm; }}
}}
'''.encode()


BLOCK = part()
HASH = hashlib.sha256(BLOCK).hexdigest()
ITEMS = '''  place base = block;
  place door = block { attach = [top, base.top]; }
  place knob = block { attach = [top, door.top]; }
  place free = block { move = [50 mm, 0 mm, 0 mm]; }
  array row = block { move = [100 mm, 0 mm, 0 mm]; grid = [[15 mm, 0 mm, 0 mm, 3]]; }
  place askew = block { turn = [["Z", 30 deg]]; move = [0 mm, 80 mm, 0 mm]; }
'''


def source(body: str, items: str = ITEMS, version: str = '0.7') -> bytes:
    return f'language mirum "{version}";\nassembly a {{\n  use part block = sha256:{HASH};\n{items}  {body}\n}}\n'.encode()


H = 'joint h = hinge {{ moves = [{moves}]; axis = {axis}; through = {through}; from = {low}; to = {high};{more} }}'
S = 'joint s = slide {{ moves = [{moves}]; axis = {axis}; from = {low}; to = {high};{more} }}'


def hinge(moves='door', axis='"X"', through='base.line', low='0 deg', high='110 deg', more='') -> str:
    return H.format(moves=moves, axis=axis, through=through, low=low, high=high, more=more)


def slide(moves='free', axis='"X"', low='0 mm', high='20 mm', more='') -> str:
    return S.format(moves=moves, axis=axis, low=low, high=high, more=more)


def cases() -> list[tuple]:
    out = []

    def add(what, good, bad):
        out.extend((what, f'{what}.right.{k}', text, 'ok', '') for k, text in enumerate(good, 1))
        out.extend((what, f'{what}.wrong.{k}', text, code, at) for k, (text, code, at) in enumerate(bad, 1))
    add('joint', [
        hinge(), hinge() + ' ' + slide(), hinge(moves='door, free'), hinge(moves='row'), hinge(moves='askew'), hinge(moves='knob'),
        hinge() + ' ' + slide(moves='knob', more=' on = door;'), hinge() + ' ' + slide(more=' on = knob;'),
        hinge() + ' ' + slide(moves='free', more=' on = base;'), slide(moves='door') + ' ' + hinge(moves='knob', through='door.line'),
        hinge() + ' export p = base.top; check no_interference;', hinge(moves='base, door, knob'),
    ], [
        (hinge(moves='wheel'), 'MEL-C006', 'wheel'), (hinge(moves='door, door'), 'MEL-C041', 'door]'),
        (hinge() + ' ' + slide(moves='door'), 'MEL-C041', 'door]; axis = "X"; from = 0 mm'), (hinge(moves=''), 'MEL-C009', '[]'),
        (hinge(more=' speed = 3 mm;'), 'MEL-C003', 'speed'), (hinge(more=' axis = "Y";'), 'MEL-C005', 'axis = "Y"'),
        ('joint h = turn { moves = [door]; }', 'MEL-C041', 'turn'), ('joint door = slide { moves = [free]; axis = "X"; from = 0 mm; to = 1 mm; }', 'MEL-C005', 'door ='),
        (slide(more=' on = free;'), 'MEL-C041', 'free; }'), (hinge(moves='base') + ' ' + slide(moves='door'), 'MEL-C041', 'door]'),
        (slide(moves='door', more=' on = free;') + ' ' + hinge(moves='free', more=' on = door;'), 'MEL-C041', 's = slide'),
        ('check no_interference; ' + hinge(), 'MEL-C035', 'joint'), ('export p = base.top; ' + hinge(), 'MEL-C035', 'joint'),
        (hinge() + ' export p = door.top;', 'MEL-C041', 'door.top'), (hinge() + ' export p = knob.top;', 'MEL-C041', 'knob.top'),
        (hinge(moves='door.top'), 'MEL-C009', '[door.top]'),
    ])
    add('hinge', [
        hinge(axis='"Y"'), hinge(axis='"Z"'), hinge(through='[0 mm, 1 cm, 10 mm]'), hinge(low='-20 deg', high='20 deg'), hinge(low='10 deg', high='20 deg'),
        hinge(low='-360 deg', high='0 deg'), hinge(low='0 deg', high='0.5 deg'), hinge(more=' at = 90 deg;'), hinge(more=' at = 33.5 deg;'),
        hinge(through='free.top'), hinge(through='door.line'),
    ], [
        (hinge(axis='"W"'), 'MEL-C009', '"W"'), (hinge(axis='X'), 'MEL-C009', 'X;'), (hinge(through='base.lid'), 'MEL-C033', 'base.lid'),
        (hinge(through='base.nothing'), 'MEL-C031', 'base.nothing'), (hinge(through='askew.line'), 'MEL-C034', 'askew.line'),
        (hinge(through='row.line'), 'MEL-C035', 'row.line'), (hinge(through='[0 mm, 0 mm]'), 'MEL-C009', '[0 mm, 0 mm]'),
        (hinge(low='110 deg', high='0 deg'), 'MEL-C041', '0 deg; }'), (hinge(low='-200 deg', high='200 deg'), 'MEL-C041', '200 deg; }'),
        (hinge(high='20 mm'), 'MEL-C010', '20 mm'), (hinge(high='400 deg'), 'MEL-C012', '400 deg'), (hinge(more=' at = 120 deg;'), 'MEL-C041', '120 deg'),
        ('joint h = hinge { moves = [door]; axis = "X"; from = 0 deg; to = 9 deg; }', 'MEL-C004', 'h = hinge'),
    ])
    add('slide', [
        slide(axis='"Y"'), slide(axis='"Z"'), slide(low='-60 mm', high='0 mm'), slide(low='-1 cm', high='1 cm'), slide(low='5 mm', high='6 mm'),
        slide(more=' at = 7.25 mm;'), slide(moves='row'), slide(moves='askew'), slide(low='-10000 mm', high='10000 mm'), slide(moves='free, row'),
        slide(high='2 * 5 mm + 1 mm'),
    ], [
        (slide(more=' through = base.top;'), 'MEL-C003', 'through'), (slide(low='5 mm', high='5 mm'), 'MEL-C041', '5 mm; }'),
        (slide(low='9 mm', high='5 mm'), 'MEL-C041', '5 mm; }'), (slide(high='5 deg'), 'MEL-C010', '5 deg'), (slide(high='5'), 'MEL-C010', '5; }'),
        (slide(high='10001 mm'), 'MEL-C012', '10001 mm'), (slide(more=' at = -1 mm;'), 'MEL-C041', '-1 mm'), (slide(axis='["X"]'), 'MEL-C009', '["X"]'),
        ('joint s = slide { moves = [free]; axis = "X"; from = 0 mm; }', 'MEL-C004', 's = slide'), (slide(more=' on = nobody;'), 'MEL-C006', 'nobody'),
        (slide(more=' on = [base];'), 'MEL-C009', '[base]'),
    ])
    both = hinge() + ' ' + slide() + ' '
    six = ' '.join(f'joint j{k} = slide {{ moves = [{m}]; axis = "X"; from = 0 mm; to = 1 mm; }}' for k, m in enumerate(('base', 'free', 'row', 'askew')))
    add('moves', [
        hinge() + ' check moves(h);', both + 'check moves(h);', both + 'check moves(s);', both + 'check moves(h, s);', both + 'check moves(s, h);',
        both + 'check moves(h); check moves(s);', both + 'check no_interference; check moves(h, s);', slide() + ' check moves(s); check clearance(base, free) >= 1 mm;',
        six + ' check moves(j0, j1, j2, j3);', hinge(more=' at = 45 deg;') + ' check moves(h);',
    ], [
        ('check moves(h);', 'MEL-C006', 'h);'), (hinge() + ' check moves(door);', 'MEL-C041', 'door);'), (both + 'check moves(h, h);', 'MEL-C041', 'moves(h, h)'),
        (hinge() + ' check moves(h, s);', 'MEL-C006', 's);'), (hinge() + ' check moves();', 'MEL-P004', ')'), (hinge() + ' check moves;', 'MEL-P004', ';'),
        (hinge() + ' check moves(h) >= 1 mm;', 'MEL-P005', ') >='), (hinge() + ' check moves("h");', 'MEL-P004', '"h"'),
        (hinge() + ' check moves(h.top);', 'MEL-P004', '.top'), (hinge() + ' check moves(h); ' + slide(), 'MEL-C035', 'joint'),
        (hinge() + ' check moving(h);', 'MEL-P004', 'moving'),
    ])
    return out
