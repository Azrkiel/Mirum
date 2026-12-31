"""Reverie 0.10: right and wrong examples of the new shapes, written before the first scored run (LANGUAGE-0.10.md section 10).

Each is (what it is about, its name, the text of the design, 'ok' or the code of the refusal, what stands where the refusal points).
"""
from __future__ import annotations

BAR = 'sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 5 mm]]; } extrude bar { profile = s; distance = 20 mm; } '
BOX = ('sketch q { plane = "XY"; offset = 0 mm; profile = [["start", 20 mm, 0 mm], ["line", "du", 8 mm, "horizontal"], ["line", "vertical", "dv", 6 mm], '
       '["line", "du", -8 mm, "horizontal"], ["close"]]; } extrude box { profile = q; distance = 4 mm; } ')
TOOTH = ('sketch tooth { plane = "XZ"; offset = 0 mm; profile = [["start", 3 mm, 0 mm], ["line", "u", 4 mm, "v", 0.3 mm], ["line", "u", 3 mm, "v", 0.6 mm], '
         '["close"]]; } ')


def move(turn='["Z", 30 deg]', by='1 mm, 0 mm, 0 mm', target='bar', more='') -> str:
    return f'move m {{ target = {target}; turn = [{turn}]; by = [{by}]; {more}}}'


def coil(profile='tooth', axis='"Z"', pitch='1 mm', turns='3', hand='"right"', more='') -> str:
    return f'coil c {{ profile = {profile}; axis = {axis}; pitch = {pitch}; turns = {turns}; hand = {hand}; {more}}}'


def pipe(points='[0 mm, 0 mm, 0 mm], [0 mm, 0 mm, 40 mm], [40 mm, 0 mm, 40 mm]', bend='12 mm', radius='4 mm', hole='3 mm') -> str:
    return f'pipe p {{ points = [{points}]; bend = {bend}; radius = {radius}; hole = {hole}; }}'


def path(entries: str, more: str = ' extrude e { profile = k; distance = 3 mm; }') -> str:
    return f'sketch k {{ plane = "XY"; offset = 0 mm; profile = [{entries}]; }}{more}'


def cases() -> list[tuple]:
    out = []

    def add(what, good, bad):
        out.extend((what, f'{what}.right.{k}', text, 'ok', '') for k, text in enumerate(good, 1))
        out.extend((what, f'{what}.wrong.{k}', text, code, at) for k, (text, code, at) in enumerate(bad, 1))
    add('move', [
        BAR + move(), BAR + move(turn=''), BAR + move(turn='["X", 90 deg], ["Y", 90 deg], ["Z", 90 deg]', by='0 mm, 0 mm, 0 mm'),
        BAR + move(turn='["X", -12.5 deg]', by='0 mm, 0 mm, 0 mm'), BAR + move() + ' fillet f { target = m; edges = m.end_edges; radius = 1 mm; }',
        BAR + move(turn='["Y", 180 deg]') + ' shell f { target = m; remove = [m.end_cap]; thickness = 1 mm; }',
        BAR + 'copy other { source = bar; } ' + move() + ' boolean b { operation = "union"; target = other; tool = m; }',
        BAR + 'copy a { source = bar; } copy d { source = bar; } group r { solids = [a, d]; } ' + move(target='r', by='6 mm, 0 mm, 0 mm')
        + ' boolean b { operation = "union"; target = bar; tool = m; }',
        BAR + 'let lean = 9.5 deg; ' + move(turn='["Z", lean / 2], ["X", lean]'), BAR + move(turn='["Z", 360 deg]'),
        BOX + move(target='box') + ' chamfer f { target = m; edges = [m.side_edge_1, m.start_edge_2]; distance = 1 mm; }',
    ], [
        (BAR + move(turn='', by='0 mm, 0 mm, 0 mm'), 'MEL-C012', 'm {'), (BAR + move(turn='["Z", 720 deg]', by='0 mm, 0 mm, 0 mm'), 'MEL-C012', 'm {'),
        (BAR + move(turn='["W", 3 deg]'), 'MEL-C009', '["W"'), (BAR + move(turn='["Z", 3 mm]'), 'MEL-C010', '3 mm]'),
        (BAR + move(turn='["X", 1 deg], ["Y", 1 deg], ["Z", 1 deg], ["X", 1 deg]'), 'MEL-C009', '[["X"'), (BAR + move(by='1 mm, 2 mm'), 'MEL-C009', '[1 mm, 2 mm]'),
        (BAR + move(by='1 mm, 2 mm, 3 deg'), 'MEL-C010', '3 deg'), (BAR + move(target='s'), 'MEL-C007', 's; turn'), (BAR + move(target='bar.end_cap'), 'MEL-C007', 'bar.end_cap'),
        (BAR + move(more='about = 1 mm; '), 'MEL-C003', 'about'), (BAR + 'move m { target = bar; turn = []; }', 'MEL-C004', 'm {'),
        (BAR + move() + ' shell f { target = m; remove = [m.side_1]; thickness = 1 mm; }', 'MEL-C033', 'm.side_1'),
        (BAR + move() + ' move n { target = bar; turn = []; by = [1 mm, 0 mm, 0 mm]; }', 'MEL-C022', 'bar; turn = []'),
        (BAR + move() + ' fillet f { target = m; edges = m.nose; radius = 1 mm; }', 'MEL-C008', 'm.nose'),
    ])
    wire = 'sketch w { plane = "XZ"; offset = 0 mm; profile = [["circle", 10 mm, 0 mm, 1 mm]]; } '
    add('coil', [
        TOOTH + coil(), TOOTH + coil(hand='"left"'), TOOTH + coil(turns='0.25'), TOOTH + coil(turns='12.5'), wire + coil('w', pitch='3 mm'), wire + coil('w', pitch='2.01 mm'),
        wire.replace('10 mm', '-10 mm') + coil('w', pitch='5 mm'), wire + coil('w', pitch='0.5 mm', turns='1'), wire.replace('XZ', 'YZ') + coil('w', pitch='3 mm'),
        wire.replace('10 mm, 0 mm', '0 mm, 10 mm') + coil('w', '"X"', '4 mm', '2'),
        BAR.replace('5 mm', '3.2 mm') + TOOTH + coil(turns='4') + ' boolean b { operation = "union"; target = bar; tool = c; }',
        TOOTH.replace('"u", 4 mm, "v", 0.3 mm], ["line", ', '"u", 4 mm, "v", 0.3 mm], ["curve", [3.5 mm, 0.5 mm], [3.3 mm, 0.55 mm]], ["line", ') + coil(),
    ], [
        (TOOTH + coil(turns='0'), 'MEL-C012', '0; hand'), (TOOTH + coil(turns='201'), 'MEL-C012', '201'), (TOOTH + coil(turns='3 mm'), 'MEL-C010', '3 mm; hand'),
        (TOOTH + coil(pitch='0 mm'), 'MEL-C012', '0 mm; turns'), (TOOTH + coil(hand='"up"'), 'MEL-C013', '"up"'), (TOOTH + coil(axis='"Y"'), 'MEL-C017', 'axis = "Y"'),
        (TOOTH + coil(pitch='0.6 mm'), 'MEL-C017', 'pitch = 0.6 mm'), (wire.replace('10 mm', '1 mm') + coil('w', pitch='3 mm'), 'MEL-C017', 'profile = w'),
        (wire.replace('10 mm', '0.5 mm') + coil('w', pitch='3 mm'), 'MEL-C017', 'profile = w'), (wire.replace('offset = 0 mm', 'offset = 1 mm') + coil('w', pitch='3 mm'), 'MEL-C017', 'axis = "Z"'),
        (BAR + coil('bar'), 'MEL-C007', 'bar; axis'), (TOOTH + coil() + ' fillet f { target = c; edges = c.side_edges; radius = 0.1 mm; }', 'MEL-C008', 'c.side_edges'),
    ])
    add('pipe', [
        pipe(), pipe(hole='0 mm'), pipe('[0 mm, 0 mm, 0 mm], [10 mm, 20 mm, 30 mm]'), pipe(bend='40 mm'), pipe(bend='4.01 mm'),
        pipe('[0 mm, 0 mm, 0 mm], [30 mm, 0 mm, 0 mm], [30 mm, 30 mm, 0 mm], [30 mm, 30 mm, 30 mm]'),
        pipe('[0 mm, 0 mm, 0 mm], [30 mm, 0 mm, 0 mm], [60 mm, 0 mm, 0 mm]'), pipe('[0 mm, 0 mm, 0 mm], [30 mm, 0 mm, 0 mm], [60 mm, 0.1 mm, 0 mm], [90 mm, 30 mm, 5 mm]'),
        'let r = 4 mm; ' + pipe(radius='r', hole='r - 0.5 mm', bend='r * 3'), pipe('[1 cm, 0 mm, 0 mm], [1 cm, 5 cm, 0 mm], [-1 cm, 9 cm, 0.2 mm]'),
        BAR + pipe('[-20 mm, 0 mm, 10 mm], [20 mm, 0 mm, 10 mm]', hole='0 mm') + ' boolean b { operation = "subtract"; target = bar; tool = p; }',
    ], [
        (pipe('[0 mm, 0 mm, 0 mm]'), 'MEL-C009', '[[0 mm'), (pipe('[0 mm, 0 mm, 0 mm], [0 mm, 0 mm, 0 mm]'), 'MEL-C017', '[0 mm, 0 mm, 0 mm]]'),
        (pipe('[0 mm, 0 mm, 0 mm], [0 mm, 0 mm]'), 'MEL-C009', '[0 mm, 0 mm]]'), (pipe('[0 mm, 0 mm, 0 mm], [0 mm, 1 kg, 0 mm]'), 'MEL-C010', '1 kg'),
        (pipe(bend='40.1 mm'), 'MEL-C017', '[0 mm, 0 mm, 40 mm], [40'), (pipe(bend='4 mm'), 'MEL-C012', 'bend = 4 mm'), (pipe(hole='4 mm'), 'MEL-C012', '4 mm; }'),
        (pipe(hole='-1 mm'), 'MEL-C012', '-1 mm'), (pipe(radius='0 mm'), 'MEL-C012', '0 mm; hole'),
        (pipe('[0 mm, 0 mm, 0 mm], [30 mm, 0 mm, 0 mm], [0 mm, 0 mm, 0 mm]'), 'MEL-C017', '[30 mm'),
        (pipe('[0 mm, 0 mm, 0 mm], [20 mm, 0 mm, 0 mm], [20 mm, 20 mm, 0 mm], [40 mm, 20 mm, 0 mm]'), 'MEL-C017', '[20 mm, 20 mm'),
        (pipe('3 mm, 4 mm'), 'MEL-C009', '3 mm, 4'),
    ])
    two = BAR + BOX
    many = 'pattern row { target = box; arrangement = "linear"; count = %s; direction = "X"; spacing = 10 mm; } '
    ring = 'pattern ring { target = %s; arrangement = "polar"; count = %s; axis = "Z"; step = %s; } '
    cut = ' boolean b { operation = "subtract"; target = bar; tool = g; }'
    plate = ('sketch o { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 60 mm]]; } extrude bar { profile = o; distance = 3 mm; } ')
    wide = plate + BOX
    add('group', [
        wide + 'copy d { source = box; } move e { target = d; turn = [["Z", 90 deg]]; by = [0 mm, 0 mm, 0 mm]; } group g { solids = [box, e]; }' + cut,
        wide + many % 3 + ring % ('row', 4, '90 deg') + ' boolean b { operation = "subtract"; target = bar; tool = ring; }',
        wide + ring % ('box', 7, '360 deg / 7') + ' boolean b { operation = "union"; target = bar; tool = ring; }',
        wide + ring % ('box', 11, '360 deg / 11') + ' boolean b { operation = "subtract"; target = bar; tool = ring; }',
        wide + 'copy d { source = box; } copy e { source = box; } group g { solids = [d, e, box]; }' + cut,
        wide + many % 2 + 'copy d { source = row; } group g { solids = [row, d]; }' + cut,
        wide + 'copy d { source = box; } group i { solids = [box, d]; } copy k { source = i; } group g { solids = [i, k]; }' + cut,
        wide + 'copy d { source = box; } group g { solids = [box, d]; } move m { target = g; turn = [["Z", 45 deg]]; by = [0 mm, 0 mm, 1 mm]; } boolean b { operation = "union"; target = bar; tool = m; }',
        wide + 'copy d { source = box; } group i { solids = [box, d]; } pattern g { target = i; arrangement = "linear"; count = 5; direction = "Y"; spacing = 7 mm; }' + cut,
        wide + 'pattern g { target = box; arrangement = "linear"; count = 6; direction = "Y"; spacing = 1 mm; }' + cut,
        plate.replace('60 mm', '900 mm') + BOX.replace('20 mm', '800 mm').replace('8 mm', '1 mm').replace('6 mm', '1 mm') + 'pattern g { target = box; arrangement = "polar"; count = 300; axis = "Z"; step = 1.2 deg; }' + cut,
    ], [
        (two + 'group g { solids = [box]; }' + cut, 'MEL-C009', '[box]'), (two + 'group g { solids = box; }' + cut, 'MEL-C009', 'box; }'),
        (two + 'group g { solids = [box, q]; }' + cut, 'MEL-C007', 'q]'), (two + 'group g { solids = [box, box]; }' + cut, 'MEL-C022', 'box]; }'),
        (two + 'group g { solids = [box, bar]; }' + cut, 'MEL-C022', 'bar; tool'), (two + 'group g { solids = [box, nothing]; }' + cut, 'MEL-C006', 'nothing'),
        (two + 'group g { solids = [box, bar.end_cap]; }' + cut, 'MEL-C007', 'bar.end_cap'), (two + 'group g { solids = [bar, box]; }', 'MEL-C020', 'group g'),
        (two + many % 1001 + ' boolean b { operation = "subtract"; target = bar; tool = row; }', 'MEL-C012', '1001'),
        (two + many % 40 + ring % ('row', 25, '10 deg') + ' boolean b { operation = "subtract"; target = bar; tool = ring; }', 'MEL-R002', '25; axis'),
        (two + ring % ('box', 7, '51.5 deg') + ' boolean b { operation = "subtract"; target = bar; tool = ring; }', 'MEL-C012', '51.5 deg'),
        (two + many % 2.5 + ' boolean b { operation = "subtract"; target = bar; tool = row; }', 'MEL-C012', '2.5'),
        (two + many % 3 + ' boolean b { operation = "subtract"; target = row; tool = bar; }', 'MEL-C007', 'row; tool'),
    ])
    add('curve', [
        path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["close"]'),
        path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["line", "vertical", "dv", -5 mm], ["close"]'),
        path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["curve", [5 mm, -2 mm], [0 mm, 0 mm]], ["close"]'),
        path('["start", 0 mm, 0 mm], ["line", "u", 0 mm, "dv", 8 mm], ["curve", [2 mm, 7 mm], [4 mm, 7.5 mm], [10 mm, 0 mm]], ["close"]'),
        path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["arc", "via", -5 mm, -5 mm, "u", 0 mm, "v", 0 mm], ["close"]'),
        path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["close"]', ' extrude e { profile = k; distance = 3 mm; } fillet f { target = e; edges = e.end_edge_1; radius = 0.2 mm; }'),
        path('["start", 5 mm, 0 mm], ["curve", [6 mm, 5 mm], [5 mm, 10 mm]], ["line", "u", 0 mm, "horizontal"], ["line", "vertical", "v", 0 mm], ["close"]',
             ' revolve e { profile = k; axis = "Y"; angle = 360 deg; }'),
        path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["close"]',
             ' sketch k2 { plane = "XY"; offset = 9 mm; profile = [["start", 1 mm, 0 mm], ["curve", [5 mm, 1 mm], [9 mm, 0 mm]], ["close"]]; } loft e { profiles = [k, k2]; mode = "ruled"; }'),
        'let x = 5 mm; ' + path('["start", 0 mm, 0 mm], ["curve", [x, x / 2], [x * 2, 0 mm]], ["close"]'),
        path('["start", 0 mm, 0 mm], ["curve", [1 mm, 2 mm], [2 mm, 0 mm], [3 mm, 2 mm], [4 mm, 0 mm]], ["line", "dv", -1 mm, "vertical"], ["line", "u", 0 mm, "horizontal"], ["close"]'),
    ], [
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm]], ["close"]'), 'MEL-C016', '["curve"'), (path('["start", 0 mm, 0 mm], ["curve"], ["close"]'), 'MEL-C016', '["curve"'),
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm], [10 mm, 0 mm]], ["close"]'), 'MEL-C016', '[5 mm]'),
        (path('["start", 0 mm, 0 mm], ["curve", 5 mm, 10 mm], ["close"]'), 'MEL-C016', '5 mm, 10'),
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 deg], [10 mm, 0 mm]], ["close"]'), 'MEL-C010', '2 deg'),
        (path('["start", 0 mm, 0 mm], ["curve", [0 mm, 0 mm], [10 mm, 0 mm]], ["close"]'), 'MEL-C016', '["curve"'),
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm], [5 mm, -2 mm], [5 mm, 5 mm]], ["close"]'), 'MEL-C016', '["curve"'),
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["line", "u", 2 mm, "v", 3 mm], ["close"]'), 'MEL-C016', '["line"'),
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["line", "vertical", "dv", -5 mm], ["close"]', ' extrude e { profile = k; distance = 3 mm; } fillet f { target = e; edges = e.side_edges; radius = 0.2 mm; }'),
         'MEL-C033', 'e.side_edges'),
        (path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]], ["close"]', ' extrude e { profile = k; distance = 3 mm; } shell f { target = e; remove = [e.side_1]; thickness = 0.2 mm; }'), 'MEL-C033', 'e.side_1'),
        ('sketch r { plane = "YZ"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 1 mm]]; } ' + path('["start", 0 mm, 0 mm], ["curve", [5 mm, 2 mm], [10 mm, 0 mm]]', ' sweep e { profile = r; path = k; }'), 'MEL-C017', 'path = k'),
    ])
    square = '[5 mm, 0 mm], [0 mm, 5 mm], [-5 mm, 0 mm], [0 mm, -5 mm]'
    add('loop', [
        path(f'["loop", {square}]'), path('["loop", [5 mm, 0 mm], [3 mm, 4 mm], [0 mm, 6 mm], [-5 mm, 0 mm], [0 mm, -5 mm]]'), path(f'["loop", {square}]', ' extrude e { profile = k; distance = 3 mm; } fillet f { target = e; edges = e.end_edges; radius = 0.5 mm; }'),
        path(f'["loop", {square}]', ' extrude e { profile = k; distance = 3 mm; } shell f { target = e; remove = [e.end_cap]; thickness = 0.5 mm; }'),
        path(f'["loop", {square}]', ' sketch k2 { plane = "XY"; offset = 9 mm; profile = [["loop", [3 mm, 0 mm], [0 mm, 3 mm], [-3 mm, 0 mm], [0 mm, -3 mm]]]; } loft e { profiles = [k, k2]; mode = "smooth"; }'),
        path('["loop", [15 mm, 0 mm], [12 mm, 5 mm], [8 mm, 0 mm], [12 mm, -4 mm]]', ' revolve e { profile = k; axis = "Y"; angle = 360 deg; }'),
        path('["loop", [15 mm, 0 mm], [12 mm, 5 mm], [8 mm, 0 mm], [12 mm, -4 mm]]', ' coil c { profile = k; axis = "Y"; pitch = 12 mm; turns = 2; hand = "right"; }'),
        path(f'["loop", {square}]', ' sketch t { plane = "XZ"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "vertical", "dv", 20 mm]]; } sweep e { profile = k; path = t; }'),
        path('["loop", [5 mm, 0 mm], [0 mm, 5 mm], [-5 mm, 0 mm], [-1 mm, 1 mm], [0 mm, -5 mm]]'), 'let r = 5 mm; ' + path('["loop", [r, 0 mm], [0 mm, r], [-r, 0 mm], [0 mm, -r]]'),
    ], [
        (path('["loop", [5 mm, 0 mm], [0 mm, 5 mm], [-5 mm, 0 mm]]'), 'MEL-C016', '["loop"'), (path(f'["loop", {square}, [5 mm, 0 mm]]'), 'MEL-C016', '[5 mm, 0 mm]]'),
        (path(f'["loop", {square}], ["close"]'), 'MEL-C016', '["close"'), (path('["loop", [5 mm, 0 mm], [-5 mm, 0 mm], [0 mm, 5 mm], [0 mm, -5 mm]]'), 'MEL-C016', '["loop"'),
        (path('["loop", [5 mm, 0 mm], [5 mm, 0 mm], [0 mm, 5 mm], [0 mm, -5 mm]]'), 'MEL-C016', '["loop"'), (path('["loop", [5 mm, 0 mm, 1 mm], [0 mm, 5 mm], [-5 mm, 0 mm], [0 mm, -5 mm]]'), 'MEL-C016', '[5 mm, 0 mm, 1'),
        (path(f'["loop", {square}]'.replace('-5 mm]', '-5 kg]')), 'MEL-C010', '-5 kg'), (path(f'["loop", {square}]', ' extrude e { profile = k; distance = 3 mm; } fillet f { target = e; edges = e.side_edges; radius = 0.5 mm; }'), 'MEL-C008', 'e.side_edges'),
        (path(f'["loop", {square}]', ' extrude e { profile = k; distance = 3 mm; } shell f { target = e; remove = [e.side_1]; thickness = 0.5 mm; }'), 'MEL-C033', 'e.side_1'),
        (path(f'["loop", {square}]', ' sketch k2 { plane = "XY"; offset = 9 mm; profile = [["loop", [3 mm, 0 mm], [0 mm, 3 mm], [-3 mm, 0 mm], [0 mm, -3 mm]]]; } loft e { profiles = [k, k2]; mode = "fair"; }'), 'MEL-C017', 'mode = "fair"'),
    ])
    return out


def source(body: str, version: str = '0.10') -> bytes:
    return f'language mirum "{version}";\ndesign a {{\n  {body}\n}}\n'.encode()
