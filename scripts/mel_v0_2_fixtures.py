"""Write the MEL 0.2 step-kind fixtures (gate G5): >= 10 positive and >= 10 negative per step kind.

    python scripts/mel_v0_2_fixtures.py OUT_DIR

A negative fixture is written by hand below with the expected diagnostic code and a marker ``@@`` placed
where the diagnostic must start. The script removes the marker and records its line and column (1-based,
column in characters) in expected.json, so the expected span is the author's choice, not a snapshot of the
compiler's output.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HEAD = 'language mirum "0.2";\ndesign fixture {\n'
TAIL = '}\n'


def rect(name='s', plane='XY', offset='0 mm', a='40 mm', b='20 mm'):
    return (f'  sketch {name} {{\n    plane = "{plane}";\n    offset = {offset};\n'
            f'    profile = [["start", 0 mm, 0 mm], ["line", "du", {a}, "horizontal"], '
            f'["line", "vertical", "dv", {b}], ["line", "horizontal", "u", 0 mm], ["close"]];\n  }}\n')


def circle(name='c', plane='XY', offset='0 mm', cu='20 mm', cv='10 mm', r='4 mm'):
    return (f'  sketch {name} {{\n    plane = "{plane}";\n    offset = {offset};\n'
            f'    profile = [["circle", {cu}, {cv}, {r}]];\n  }}\n')


def step(kind, name, **fields):
    body = ''.join(f'    {k} = {v};\n' for k, v in fields.items())
    return f'  {kind} {name} {{\n{body}  }}\n'


def box(name='block', h='10 mm', **kw):
    return rect(**kw) + step('extrude', name, profile=kw.get('name', 's'), distance=h)


def path_line(name='path', length='30 mm'):
    return (f'  sketch {name} {{\n    plane = "XZ";\n    offset = 0 mm;\n'
            f'    profile = [["start", 0 mm, 0 mm], ["line", "u", 0 mm, "v", {length}]];\n  }}\n')


def prog(body: str) -> str:
    return HEAD + body + TAIL


POS: dict[str, list[str]] = {}
NEG: dict[str, list[tuple[str, str]]] = {}


def pos(kind, body):
    POS.setdefault(kind, []).append(prog(body))


def neg(kind, code, body):
    NEG.setdefault(kind, []).append((code, prog(body)))


def build():
    dims = [('10 mm', '5 mm'), ('40 mm', '20 mm'), ('1 in', '2 in'), ('3 cm', '4 cm'), ('0.5 mm', '0.25 mm'),
            ('100 mm', '1 mm'), ('7.5 mm', '7.5 mm'), ('2 m', '0.1 m'), ('12 mm', '30 mm'), ('250 um', '500 um')]
    planes = ['XY', 'YZ', 'XZ', 'XY', 'YZ', 'XZ', 'XY', 'XZ', 'YZ', 'XY']
    # ---------------- sketch (as the profile of an extrude, the last step must be a solid)
    for i, ((a, b), plane) in enumerate(zip(dims, planes)):
        pos('sketch', rect(plane=plane, a=a, b=b, offset=f'{i} mm') + step('extrude', 'body', profile='s',
                                                                             distance='1 mm'))
    neg('sketch', 'MEL-C013', rect(plane='XW').replace('plane = "XW"', 'plane = @@"XW"')
        + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C010', rect(offset='@@0') + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C014', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], ["line", "du", 5 mm, "horizontal"], ["line", "horizontal"], @@["line", "vertical", "u", 0 mm], '
        '["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C015', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], @@["line", "du", 5 mm, "horizontal", "dv", 0 mm], ["line", "vertical", "dv", 5 mm], '
        '["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C015', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], @@["line", "du", 5 mm, "horizontal", "dv", 2 mm], ["line", "vertical", "dv", 5 mm], '
        '["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C016', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [@@["line", "du", '
        '5 mm, "dv", 0 mm], ["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C016', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], ["line", "du", 5 mm, "dv", 0 mm], @@["line", "du", 0 mm, "dv", 0 mm], ["line", "u", 0 mm, "v", '
        '5 mm], ["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C016', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], ["line", "du", 5 mm, "dv", 0 mm], ["line", "du", 0 mm, "dv", 5 mm], ["close"], @@["line", "du", '
        '1 mm, "dv", 1 mm]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C011', rect(a='@@5 qq') + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C004', '  sketch @@s {\n    plane = "XY";\n    profile = [["circle", 0 mm, 0 mm, 1 mm]];\n  }\n'
        + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C003', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    @@color = "red";\n'
        '    profile = [["circle", 0 mm, 0 mm, 1 mm]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C016', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], @@["arc", "via", 1 mm, 1 mm, "du", 2 mm, "dv", 2 mm], ["line", "u", 0 mm, "v", 5 mm], '
        '["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C016', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", 0 mm, '
        '0 mm], ["line", "u", 10 mm, "v", 10 mm], ["line", "u", 10 mm, "v", 0 mm], @@["line", "u", 0 mm, '
        '"v", 10 mm], ["close"]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    neg('sketch', 'MEL-C012', '  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["circle", 0 mm, '
        '0 mm, @@0 mm]];\n  }\n' + step('extrude', 'b', profile='s', distance='1 mm'))
    # ---------------- extrude
    for i, (a, b) in enumerate(dims):
        pos('extrude', rect(a=a, b=b, plane=planes[i]) + step('extrude', 'body', profile='s',
                                                              distance=f'{i + 1} mm'))
    pos('extrude', circle() + step('extrude', 'body', profile='c', distance='2 mm'))
    ex = lambda d: rect() + step('extrude', 'b', profile='s', distance=d)  # noqa: E731
    neg('extrude', 'MEL-C012', ex('@@0 mm'))
    neg('extrude', 'MEL-C010', ex('@@5'))
    neg('extrude', 'MEL-C012', ex('@@-5 mm'))
    neg('extrude', 'MEL-C010', ex('@@90 deg'))
    neg('extrude', 'MEL-C007', path_line() + step('extrude', 'b', profile='@@path', distance='1 mm'))
    neg('extrude', 'MEL-C007', box() + step('extrude', 'b', profile='@@block', distance='1 mm'))
    neg('extrude', 'MEL-C006', step('extrude', 'b', profile='@@nothing', distance='1 mm'))
    neg('extrude', 'MEL-C006', step('extrude', 'b', profile='@@s', distance='1 mm') + rect())
    neg('extrude', 'MEL-C009', rect() + step('extrude', 'b', profile='@@"s"', distance='1 mm'))
    neg('extrude', 'MEL-C004', rect() + '  extrude @@b {\n    profile = s;\n  }\n')
    neg('extrude', 'MEL-C003', rect() + '  extrude b {\n    profile = s;\n    distance = 1 mm;\n    @@twist = 5 deg;\n  }\n')
    # ---------------- revolve
    for i, (ri, ro, h, ang) in enumerate(((0, 10, 20, 360), (5, 10, 2, 180), (1, 2, 3, 90), (0, 1, 1, 360),
                                          (3, 30, 5, 45), (0, 4, 4, 1), (2, 3, 10, 359), (8, 9, 1, 360),
                                          (0, 50, 1, 120), (1, 6, 6, 270))):
        pos('revolve', '  sketch s {\n    plane = "XZ";\n    offset = 0 mm;\n    profile = [["start", '
            f'{ri} mm, 0 mm], ["line", "du", {ro - ri} mm, "horizontal"], ["line", "vertical", "dv", {h} mm], '
            f'["line", "horizontal", "u", {ri} mm], ["close"]];\n  }}\n'
            + step('revolve', 'body', profile='s', axis='"Z"', angle=f'{ang} deg'))
    rv = '  sketch s {\n    plane = "XZ";\n    offset = 0 mm;\n    profile = [["start", 2 mm, 0 mm], ["line", "du", ' \
         '3 mm, "horizontal"], ["line", "vertical", "dv", 4 mm], ["line", "horizontal", "u", 2 mm], ["close"]];\n  }\n'
    neg('revolve', 'MEL-C012', rv + step('revolve', 'b', profile='s', axis='"Z"', angle='@@0 deg'))
    neg('revolve', 'MEL-C012', rv + step('revolve', 'b', profile='s', axis='"Z"', angle='@@400 deg'))
    neg('revolve', 'MEL-C010', rv + step('revolve', 'b', profile='s', axis='"Z"', angle='@@90'))
    neg('revolve', 'MEL-C011', rv + step('revolve', 'b', profile='s', axis='"Z"', angle='@@1 rad'))
    neg('revolve', 'MEL-C013', rv + step('revolve', 'b', profile='s', axis='@@"W"', angle='90 deg'))
    neg('revolve', 'MEL-C017', rv + step('revolve', 'b', profile='s', axis='@@"Y"', angle='90 deg'))
    neg('revolve', 'MEL-C017', '  sketch s {\n    plane = "XZ";\n    offset = 0 mm;\n    profile = [["start", -2 mm, '
        '0 mm], ["line", "du", 4 mm, "horizontal"], ["line", "vertical", "dv", 4 mm], ["line", "horizontal", '
        '"u", -2 mm], ["close"]];\n  }\n' + '  revolve b {\n    @@profile = s;\n    axis = "Z";\n    angle = '
        '90 deg;\n  }\n')
    neg('revolve', 'MEL-C017', rv.replace('offset = 0 mm', 'offset = 1 mm')
        + step('revolve', 'b', profile='s', axis='@@"Z"', angle='90 deg'))
    neg('revolve', 'MEL-C007', path_line() + step('revolve', 'b', profile='@@path', axis='"Z"', angle='90 deg'))
    neg('revolve', 'MEL-C004', rv + '  revolve @@b {\n    profile = s;\n    axis = "Z";\n  }\n')
    neg('revolve', 'MEL-C010', rv + step('revolve', 'b', profile='s', axis='"Z"', angle='@@5 mm'))
    # ---------------- boolean
    two = box('one') + rect('t', a='10 mm', b='10 mm') + step('extrude', 'two', profile='t', distance='20 mm')
    for i, op in enumerate(['union', 'subtract', 'intersect'] * 3 + ['union']):
        pos('boolean', box('one', h=f'{i + 5} mm') + rect('t', a=f'{i + 2} mm', b='10 mm')
            + step('extrude', 'two', profile='t', distance='20 mm')
            + step('boolean', 'body', operation=f'"{op}"', target='one', tool='two'))
    bo = lambda **f: two + step('boolean', 'b', **f)  # noqa: E731
    neg('boolean', 'MEL-C013', bo(operation='@@"merge"', target='one', tool='two'))
    neg('boolean', 'MEL-C009', bo(operation='@@5', target='one', tool='two'))
    neg('boolean', 'MEL-C007', bo(operation='"union"', target='@@s', tool='two'))
    neg('boolean', 'MEL-C007', bo(operation='"union"', target='one', tool='@@t'))
    neg('boolean', 'MEL-C007', bo(operation='"union"', target='@@one.end_cap', tool='two'))
    neg('boolean', 'MEL-C006', bo(operation='"union"', target='@@three', tool='two'))
    neg('boolean', 'MEL-C012', two + '  boolean b {\n    operation = "union";\n    target = one;\n    @@tool = one;\n'
        '  }\n')
    neg('boolean', 'MEL-C004', two + '  boolean @@b {\n    operation = "union";\n    target = one;\n  }\n')
    neg('boolean', 'MEL-C003', two + '  boolean b {\n    operation = "union";\n    target = one;\n    tool = two;\n'
        '    @@keep = "yes";\n  }\n')
    neg('boolean', 'MEL-C007', two + step('pattern', 'many', target='two', arrangement='"linear"', count='2',
                                          direction='"X"', spacing='15 mm')
        + step('boolean', 'b', operation='"union"', target='@@many', tool='one'))
    neg('boolean', 'MEL-C020', two + step('pattern', 'many', target='two', arrangement='"linear"', count='2',
                                          direction='"X"', spacing='15 mm').replace('  pattern many', '  @@pattern many'))
    # ---------------- fillet / chamfer
    for kind, size in (('fillet', 'radius'), ('chamfer', 'distance')):
        sels = ['block.side_edges', 'block.side_edge_1', '[block.side_edge_1, block.side_edge_3]', 'block.end_edges',
                'block.end_edge_2', 'block.start_edges', 'block.side_edge_4', '[block.end_edge_1, block.end_edge_3]',
                'block.start_edge_2', 'block.side_edge_2']
        for i, sel in enumerate(sels):
            pos(kind, box() + step(kind, 'body', target='block', edges=sel, **{size: f'{(i % 3) + 1} mm'}))
        ed = lambda **f: box() + step(kind, 'b', **f)  # noqa: E731,B023
        neg(kind, 'MEL-C012', ed(target='block', edges='block.side_edges', **{size: '@@0 mm'}))
        neg(kind, 'MEL-C010', ed(target='block', edges='block.side_edges', **{size: '@@2'}))
        neg(kind, 'MEL-C007', ed(target='block', edges='@@block.end_cap', **{size: '1 mm'}))
        neg(kind, 'MEL-C008', ed(target='block', edges='@@block.side_edge_9', **{size: '1 mm'}))
        neg(kind, 'MEL-C005', ed(target='block', edges='[block.side_edge_1, @@block.side_edge_1]', **{size: '1 mm'}))
        neg(kind, 'MEL-C012', ed(target='block', edges='@@[]', **{size: '1 mm'}))
        neg(kind, 'MEL-C007', ed(target='@@s', edges='block.side_edges', **{size: '1 mm'}))
        neg(kind, 'MEL-C009', ed(target='block', edges='@@"block.side_edges"', **{size: '1 mm'}))
        neg(kind, 'MEL-C007', ed(target='block', edges='@@block', **{size: '1 mm'}))
        neg(kind, 'MEL-C004', box() + f'  {kind} @@b {{\n    target = block;\n    edges = block.side_edges;\n  }}\n')
        neg(kind, 'MEL-C008', box() + rect('t') + step('extrude', 'two', profile='t', distance='1 mm')
            + step('boolean', 'cut', operation='"union"', target='block', tool='two')
            + step(kind, 'b', target='cut', edges='@@cut.side_edges', **{size: '1 mm'}))
    # ---------------- shell
    faces = ['block.end_cap', 'block.start_cap', 'block.side_1', '[block.end_cap, block.side_2]', 'block.side_3',
             'block.side_4', '[block.end_cap, block.start_cap]', 'block.side_2', '[block.side_1, block.side_3]',
             'block.end_cap']
    for i, sel in enumerate(faces):
        pos('shell', box(h=f'{10 + i} mm') + step('shell', 'body', target='block', remove=sel,
                                                  thickness=f'{1 + (i % 3) * 0.5} mm'))
    sh = lambda **f: box() + step('shell', 'b', **f)  # noqa: E731
    neg('shell', 'MEL-C012', sh(target='block', remove='block.end_cap', thickness='@@0 mm'))
    neg('shell', 'MEL-C010', sh(target='block', remove='block.end_cap', thickness='@@1 deg'))
    neg('shell', 'MEL-C007', sh(target='block', remove='@@block.side_edge_1', thickness='1 mm'))
    neg('shell', 'MEL-C008', sh(target='block', remove='@@block.top', thickness='1 mm'))
    neg('shell', 'MEL-C009', sh(target='block', remove='@@"top"', thickness='1 mm'))
    neg('shell', 'MEL-C012', sh(target='block', remove='@@[]', thickness='1 mm'))
    neg('shell', 'MEL-C005', sh(target='block', remove='[block.end_cap, @@block.end_cap]', thickness='1 mm'))
    neg('shell', 'MEL-C004', box() + '  shell @@b {\n    target = block;\n    thickness = 1 mm;\n  }\n')
    neg('shell', 'MEL-C003', box() + '  shell b {\n    target = block;\n    remove = block.end_cap;\n    thickness = '
        '1 mm;\n    @@inward = "yes";\n  }\n')
    neg('shell', 'MEL-C007', box() + step('shell', 'b', target='@@s', remove='block.end_cap', thickness='1 mm'))
    # ---------------- pattern (followed by a union so the design ends in a solid)
    tail = step('boolean', 'body', operation='"union"', target='plate', tool='copies')
    plate = rect('p', a='200 mm', b='200 mm') + step('extrude', 'plate', profile='p', distance='5 mm') \
        + circle('c', offset='5 mm', cu='10 mm', cv='10 mm', r='2 mm') + step('extrude', 'boss', profile='c',
                                                                            distance='3 mm')
    for i in range(5):
        pos('pattern', plate + step('pattern', 'copies', target='boss', arrangement='"linear"', count=str(i + 2),
                                    direction=f'"{"XY"[i % 2]}"', spacing=f'{10 + i} mm') + tail)
    disc = circle('p', cu='0 mm', cv='0 mm', r='200 mm') + step('extrude', 'plate', profile='p', distance='5 mm') \
        + circle('c', offset='5 mm', cu='150 mm', cv='0 mm', r='2 mm') + step('extrude', 'boss', profile='c',
                                                                             distance='3 mm')
    for i in range(5):
        pos('pattern', disc + step('pattern', 'copies', target='boss', arrangement='"polar"', count=str(i + 2),
                                   axis='"Z"', step=f'{10 + 5 * i} deg') + tail)
    pl = lambda **f: plate + step('pattern', 'copies', **f) + tail  # noqa: E731
    neg('pattern', 'MEL-C012', pl(target='boss', arrangement='"linear"', count='@@1', direction='"X"',
                                  spacing='10 mm'))
    neg('pattern', 'MEL-C012', pl(target='boss', arrangement='"linear"', count='@@2.5', direction='"X"',
                                  spacing='10 mm'))
    neg('pattern', 'MEL-C010', pl(target='boss', arrangement='"linear"', count='@@3 mm', direction='"X"',
                                  spacing='10 mm'))
    neg('pattern', 'MEL-C012', pl(target='boss', arrangement='"linear"', count='@@300', direction='"X"',
                                  spacing='10 mm'))
    neg('pattern', 'MEL-C013', pl(target='boss', arrangement='@@"grid"', count='2', direction='"X"',
                                  spacing='10 mm'))
    neg('pattern', 'MEL-C003', plate + '  pattern copies {\n    target = boss;\n    arrangement = "linear";\n'
        '    count = 2;\n    direction = "X";\n    spacing = 10 mm;\n    @@axis = "Z";\n  }\n' + tail)
    neg('pattern', 'MEL-C012', pl(target='boss', arrangement='"polar"', count='2', axis='"Z"', step='@@200 deg'))
    neg('pattern', 'MEL-C013', pl(target='boss', arrangement='"linear"', count='2', direction='@@"Q"',
                                  spacing='10 mm'))
    neg('pattern', 'MEL-C004', plate + '  pattern @@copies {\n    target = boss;\n    arrangement = "linear";\n'
        '    count = 2;\n    direction = "X";\n  }\n' + tail)
    neg('pattern', 'MEL-C010', pl(target='boss', arrangement='"linear"', count='2', direction='"X"', spacing='@@10'))
    neg('pattern', 'MEL-R002', plate + step('pattern', 'many', target='boss', arrangement='"linear"', count='200',
                                            direction='"X"', spacing='1 mm')
        + step('pattern', 'copies', target='boss', arrangement='"linear"', count='@@100', direction='"Y"',
               spacing='1 mm') + tail)
    neg('pattern', 'MEL-C007', pl(target='@@c', arrangement='"linear"', count='2', direction='"X"', spacing='10 mm'))
    # ---------------- sweep
    for i in range(5):
        pos('sweep', circle('c', cu='0 mm', cv='0 mm', r=f'{i + 1} mm') + path_line(length=f'{10 * (i + 1)} mm')
            + step('sweep', 'body', profile='c', path='path'))
    for i, k in enumerate((1, 2, 3, 4, 0.5)):
        pos('sweep', circle('c', cu='0 mm', cv='0 mm', r=f'{0.5 * k} mm')
            + '  sketch path {\n    plane = "XZ";\n    offset = 0 mm;\n    profile = [["start", 0 mm, 0 mm], '
            f'["arc", "via", {2 * k} mm, {4 * k} mm, "u", {5 * k} mm, "v", {5 * k} mm]];\n  }}\n'
            + step('sweep', 'body', profile='c', path='path'))
    base = circle('c', cu='0 mm', cv='0 mm', r='1 mm') + path_line()
    sw = lambda **f: base + step('sweep', 'b', **f)  # noqa: E731
    neg('sweep', 'MEL-C007', sw(profile='@@path', path='path'))
    neg('sweep', 'MEL-C007', sw(profile='c', path='@@c'))
    neg('sweep', 'MEL-C017', circle('c', plane='YZ', cu='0 mm', cv='0 mm', r='1 mm') + path_line()
        + '  sweep b {\n    @@profile = c;\n    path = path;\n  }\n')
    neg('sweep', 'MEL-C017', circle('c', cu='0 mm', cv='0 mm', offset='3 mm', r='1 mm') + path_line()
        + '  sweep b {\n    @@profile = c;\n    path = path;\n  }\n')
    neg('sweep', 'MEL-C006', sw(profile='c', path='@@route'))
    neg('sweep', 'MEL-C004', base + '  sweep @@b {\n    profile = c;\n  }\n')
    neg('sweep', 'MEL-C007', base + step('extrude', 'rod', profile='c', distance='5 mm')
        + step('sweep', 'b', profile='c', path='@@rod'))
    neg('sweep', 'MEL-C003', base + '  sweep b {\n    profile = c;\n    path = path;\n    @@twist = 0 deg;\n  }\n')
    neg('sweep', 'MEL-C009', sw(profile='@@"c"', path='path'))
    neg('sweep', 'MEL-C006', circle('c', cu='0 mm', cv='0 mm', r='1 mm') + step('sweep', 'b', profile='c',
                                                                                path='@@path') + path_line())
    neg('sweep', 'MEL-C016', circle('c', cu='0 mm', cv='0 mm', r='1 mm')
        + '  sketch path {\n    plane = "XZ";\n    offset = 0 mm;\n    profile = [["start", 0 mm, 0 mm], '
        '["line", "u", 0 mm, "v", 5 mm], ["line", "u", 5 mm, "v", 5 mm], @@["line", "u", 0 mm, "v", 0 mm]];\n  }\n'
        + step('sweep', 'b', profile='c', path='path'))
    # ---------------- loft
    for i in range(10):
        s1, s2, h = 10 + i, 5 + i, 4 + i
        pos('loft', rect('a', a=f'{s1} mm', b=f'{s1} mm') + rect('b', offset=f'{h} mm', a=f'{s2} mm', b=f'{s2} mm')
            + step('loft', 'body', profiles='[a, b]', mode='"ruled"' if i % 2 == 0 else '"smooth"'))
    two_l = rect('a') + rect('b', offset='5 mm')
    lo = lambda **f: two_l + step('loft', 'body', **f)  # noqa: E731
    neg('loft', 'MEL-C012', lo(profiles='@@[a]', mode='"ruled"'))
    neg('loft', 'MEL-C017', rect('a', offset='5 mm') + rect('b') + step('loft', 'body', profiles='[a, @@b]',
                                                                       mode='"ruled"'))
    neg('loft', 'MEL-C017', rect('a') + rect('b', plane='YZ', offset='5 mm')
        + step('loft', 'body', profiles='[a, @@b]', mode='"ruled"'))
    neg('loft', 'MEL-C017', rect('a') + circle('b', offset='5 mm') + step('loft', 'body', profiles='[a, @@b]',
                                                                         mode='"ruled"'))
    neg('loft', 'MEL-C013', lo(profiles='[a, b]', mode='@@"spline"'))
    neg('loft', 'MEL-C007', two_l + path_line() + step('loft', 'body', profiles='[a, @@path]', mode='"ruled"'))
    neg('loft', 'MEL-C005', two_l + step('loft', 'body', profiles='[a, b, @@a]', mode='"ruled"'))
    neg('loft', 'MEL-C009', lo(profiles='@@a', mode='"ruled"'))
    neg('loft', 'MEL-C004', two_l + '  loft @@body {\n    profiles = [a, b];\n  }\n')
    neg('loft', 'MEL-C007', two_l + step('extrude', 'e', profile='a', distance='1 mm')
        + step('loft', 'body', profiles='[a, @@e]', mode='"ruled"'))


def main(out: Path) -> int:
    build()
    expected = {}
    for kind in sorted(set(POS) | set(NEG)):
        d = out / kind
        d.mkdir(parents=True, exist_ok=True)
        for i, text in enumerate(POS.get(kind, []), 1):
            assert '@@' not in text
            (d / f'pos_{i:02d}.mir').write_text(text, encoding='utf-8')
            expected[f'{kind}/pos_{i:02d}.mir'] = {'ok': True}
        for i, (code, text) in enumerate(NEG.get(kind, []), 1):
            assert text.count('@@') == 1, (kind, i)
            at = text.index('@@')
            before = text[:at]
            line = before.count('\n') + 1
            column = at - (before.rfind('\n') + 1) + 1
            (d / f'neg_{i:02d}.mir').write_text(text.replace('@@', ''), encoding='utf-8')
            expected[f'{kind}/neg_{i:02d}.mir'] = {'ok': False, 'code': code, 'line': line, 'column': column}
    (out / 'expected.json').write_text(json.dumps(expected, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    counts = {k: (len(POS.get(k, [])), len(NEG.get(k, []))) for k in sorted(set(POS) | set(NEG))}
    print(json.dumps(counts))
    return 0


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
