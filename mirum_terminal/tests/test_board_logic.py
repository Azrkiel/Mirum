"""The picture of a board and what stands beside it on its page. Node runs it, as the page's script does."""
import json
import math
import re
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import circuits
from mirum_terminal.tests import test_circuit_logic

places = st.tuples(st.floats(-90, 90).map(lambda v: round(v, 3)), st.floats(-90, 90).map(lambda v: round(v, 3)))
LOOK = {'size': [40, 20], 'thickness': 1.6, 'nets': ['', 'A', 'B'], 'holes': [{'at': [3, 4], 'width': 1, 'plated': True, 'via': False}, {'at': [10, 5], 'to': [12, 5], 'width': 2, 'plated': False, 'via': False}],
        'outline': [{'opening': False, 'pieces': [{'line': [[0, 0], [40, 0]]}, {'line': [[40, 0], [40, 20]]}, {'line': [[40, 20], [0, 20]]}, {'line': [[0, 20], [0, 0]]}]},
                    {'opening': True, 'pieces': [{'circle': {'at': [30, 10], 'radius': 2}}]}],
        'parts': [{'name': 'R1', 'value': '1k', 'footprint': 'x', 'at': [5, 5], 'turn': 0, 'back': False, 'corners': [[4, 4], [6, 4], [6, 5], [4, 5]], 'round': False, 'height': 1},
                  {'name': 'C1', 'value': '', 'footprint': 'x', 'at': [9, 9], 'turn': 0, 'back': True, 'corners': [[8, 8], [10, 8], [10, 10], [8, 10]], 'round': True, 'height': None}],
        'copper': [{'name': 'F.Cu', 'pieces': [{'net': 1, 'of': 'track', 'corners': [[1, 1], [2, 1]], 'radius': .1}, {'net': 1, 'of': 'track', 'corners': [[2, 1], [2, 3]], 'radius': .1},
                                               {'net': 2, 'of': 'pad', 'corners': [[3, 4]], 'radius': .8}, {'net': 2, 'of': 'fill', 'corners': [[0, 0], [9, 0], [9, 9]], 'radius': 0}]},
                   {'name': 'B.Cu', 'pieces': [{'net': 2, 'of': 'pad', 'corners': [[3, 4]], 'radius': .8}]}]}


def ask(*calls, monkeypatch=pytest.MonkeyPatch()):
    with monkeypatch.context() as patch:
        patch.setattr(test_circuit_logic, 'LOGIC', Path(circuits.__file__).with_name('board_logic.js'))
        return test_circuit_logic.ask(*calls)


def walk(tree):
    for tag, attributes, *inner in tree:
        yield tag, attributes, inner[0] if inner and not isinstance(inner[0], list) else None
        if inner and isinstance(inner[0], list):
            yield from walk(inner[0])


def circle_of(a, b, r, large, sweep):
    """The middle of an SVG bow, by the formulas of SVG 1.1, F.6.5, for a round bow."""
    hx, hy = (a[0] - b[0]) / 2, (a[1] - b[1]) / 2
    h = hx * hx + hy * hy
    k = math.sqrt(max(r * r - h, 0) / h) * (-1 if large == sweep else 1)
    return (a[0] + b[0]) / 2 + k * hy, (a[1] + b[1]) / 2 - k * hx


squares = st.integers(1, 9).flatmap(lambda wide: st.lists(st.lists(st.one_of(st.none(), st.floats(0, 2)), min_size=wide, max_size=wide), min_size=1, max_size=7))


@settings(max_examples=examples(60), deadline=None)
@given(st.lists(st.tuples(squares, st.booleans()), min_size=5, max_size=5))
def test_every_square_of_copper_has_the_color_of_its_value(boards):
    calls = []
    for rows, back in boards:
        flat = [v for r in rows for v in r]
        fills = [{'net': 'A', 'layer': 0, 'map': {'from': [5, 15], 'step': 0.5, 'columns': len(rows[0]), 'below': flat, 'amps_per_mm': flat}}]
        calls.append(['heat', [LOOK, fills, 'below', {'back': back}]])
    for (rows, back), said in zip(boards, ask(*calls)):
        got = {}
        for tag, attributes, _ in walk(said['tree']):
            for x1, y1, x2, y2 in re.findall(r'M(\S+?) (\S+?)L(\S+?) ([^M]+)', attributes.get('d', '')) if tag == 'path' else ():
                left, right = sorted((float(x1), float(x2)))
                assert y1 == y2
                for i in range(round((right - left) / 0.5)):
                    place = (round(left + (i + 0.5) * 0.5, 3), round(float(y1), 3))
                    assert place not in got
                    got[place] = said['steps'].index(attributes['stroke'])
        top = max([v for r in rows for v in r if v is not None], default=0) or 1
        want = {}
        for j, r in enumerate(rows):
            for i, v in enumerate(r):
                if v is not None:
                    x = 5 + (i + 0.5) * 0.5
                    want[(round(40 - x if back else x, 3), round(20 - 15 + (j + 0.5) * 0.5, 3))] = min(int(v / top * len(said['steps'])), len(said['steps']) - 1)
        assert got == want


def test_the_picture_shows_the_nearest_filled_layer():
    one = lambda layer, most: {'net': 'A', 'layer': layer, 'map': {'from': [0, 20], 'step': 1, 'columns': 1, 'below': [most], 'amps_per_mm': [most]}}
    fills = [one(1, 3.0), one(0, 7.0), {'net': 'B', 'layer': 0, 'map': None}]
    above, below, off, none = ask(*(['heat', [LOOK, fills, 'below', o]] for o in ({}, {'back': True}, {'layers': [False, True]}, {'layers': [False, False]})))
    assert [(s['layer'], s['top']) for s in (above, below, off, none)] == [(0, 7.0), (1, 3.0), (1, 3.0), (None, 1)]
    # One square in a thousand is far above the others and does not leave them dark.
    crowd = [{'net': 'A', 'layer': 0, 'map': {'from': [0, 0], 'step': 1, 'columns': 1000, 'below': [1.0] * 1000, 'amps_per_mm': [1.0] * 999 + [90.0]}}]
    assert [s['top'] for s in ask(['heat', [LOOK, crowd, 'amps_per_mm']], ['heat', [LOOK, crowd, 'below']])] == [1.0, 1.0]


@settings(max_examples=examples(60), deadline=None)
@given(st.lists(st.tuples(places, places, places), min_size=8, max_size=8))
def test_a_bow_on_the_page_goes_through_its_three_points(bows):
    """The path says a radius and two flags. The bow that they stand for has to pass the middle point, on the way from end to end."""
    def flat(a, m, b):
        sides = [math.dist(a, m), math.dist(m, b), math.dist(a, b)]
        return abs((m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0])) < 0.02 * max(sides) ** 2 or min(sides) < 1
    bows = [b for b in bows if not flat(*b)]
    looks = [{'size': [100, 100], 'outline': [{'opening': False, 'pieces': [{'arc': [list(p) for p in b]}, {'line': [list(b[2]), list(b[0])]}]}], 'copper': [], 'holes': [], 'parts': []} for b in bows]
    for back in (False, True):
        for b, said in zip(bows, ask(*(['picture', [k, {'back': back}]] for k in looks))):
            to = lambda p: (100 - p[0] if back else p[0], 100 - p[1])
            a, m, e = map(to, b)
            found = re.fullmatch(r'M(\S+) (\S+)A(\S+) \3 0 ([01]) ([01]) (\S+) (\S+)L(\S+) (\S+)Z', said['tree'][0][1]['d'])
            r, large, sweep = float(found[3]), int(found[4]), int(found[5])
            assert math.dist((float(found[1]), float(found[2])), a) < 1e-3 and math.dist((float(found[6]), float(found[7])), e) < 1e-3
            c = circle_of(a, e, r, large, sweep)
            turn = lambda p: math.atan2(p[1] - c[1], p[0] - c[0])
            whole, part = ((turn(q) - turn(a)) * (1 if sweep else -1) % math.tau for q in (e, m))
            assert part < whole and (whole > math.pi) == bool(large)
            assert abs(math.dist(c, m) - r) < 0.01 * r


def test_the_picture_holds_every_piece_with_its_net():
    top, below = ask(['picture', [LOOK]], ['picture', [LOOK, {'back': True}]])
    copper = [(a['class'], a['data-net'], a['d'], a['stroke-width']) for t, a, _ in walk(top['tree']) if 'data-net' in a]
    assert copper == [('copper pad', 2, 'M3 16h0', '1.6'), ('copper fill filled', 2, 'M0 20L9 20L9 11Z', '0'), ('copper track', 1, 'M1 19L2 19M2 19L2 17', '0.2'),
                      ('copper pad', 2, 'M3 16h0', '1.6')]  # the bottom first, and pads over tracks over planes
    layers = lambda said: [a['class'] for _, a, _ in walk(said['tree']) if a.get('class', '').startswith('layer')]
    assert layers(top) == ['layer bottom', 'layer top'] and layers(below) == ['layer top', 'layer bottom']
    holes = lambda said: [a['d'] for _, a, _ in walk(said['tree']) if a.get('class') == 'hole']
    assert holes(top) == ['M3 16h0', 'M10 15L12 15'] and holes(below) == ['M37 16h0', 'M30 15L28 15']
    # From each side only its own parts, a cylinder as a circle, and the name of a tall narrow part turned.
    assert [a['data-part'] for _, a, _ in walk(top['tree']) if 'data-part' in a] == ['R1']
    assert [(t, a['cx'], a['r']) for t, a, _ in walk(below['tree']) if t == 'circle'] == [('circle', '31', '1')]
    assert [text for t, _, text in walk(below['tree']) if t == 'text'] == ['C1']
    assert top['tree'][0][1]['d'].endswith('M28 10A2 2 0 1 0 32 10A2 2 0 1 0 28 10Z') and top['box'] == [-2, -2, 44, 24]


def test_layers_and_names_can_be_hidden():
    [said] = ask(['picture', [LOOK, {'layers': [True, False], 'names': False, 'bodies': False}]])
    classes = [a.get('class') for _, a, _ in walk(said['tree'])]
    assert 'layer top' in classes and 'layer bottom' not in classes and 'parts' not in classes


CHECK = {'id': 1, 'text': 'x', 'says': '', 'verdict': 'passed'}
CLEAN = {'checks': [], 'faults': [], 'tested': False, 'answer': None, 'says': None, 'automatic': None}


@pytest.mark.parametrize('data, good, text', [
    ({}, True, 'The rule check found no fault.'),
    ({'tested': True, 'answer': 'works', 'says': 's'}, True, 'No fault, and every net stands its voltage and current.'),
    ({'tested': True, 'answer': 'needs_an_expert', 'says': 'Ask one.'}, False, 'Ask one.'),
    ({'faults': [{}]}, False, '1 fault on this board.'),
    ({'faults': [{}, {}]}, False, '2 faults on this board.'),
    ({'checks': [CHECK]}, True, 'The check holds.'),
    ({'checks': [CHECK, {**CHECK, 'verdict': 'undecided'}]}, False, '1 of 2 checks could not be decided.'),
    ({'checks': [CHECK, {**CHECK, 'verdict': 'undecided'}, {**CHECK, 'verdict': 'failed'}]}, False, '1 of 3 checks does not hold.'),
    ({'checks': [CHECK, CHECK], 'automatic': {'open': 3}}, False, '3 connections found no way on this board.'),
])
def test_the_line_at_the_top_says_the_worst(data, good, text):
    assert ask(['verdict', [{**CLEAN, **data}]]) == [{'good': good, 'text': text}]


def test_nets_with_trouble_come_first():
    nets = [{'name': 'B', 'answer': 'works', 'volts': [0, 5], 'amps': .01, 'warmer': 0.01}, {'name': 'A', 'answer': 'works', 'volts': [5, 5], 'amps': 0, 'warmer': 12.34},
            {'name': 'Z', 'answer': 'fails', 'why': ['Too', 'hot.']}, {'name': 'Q', 'answer': 'cannot_be_told'}]
    code = Path(circuits.__file__).with_name('board_logic.js').read_text(encoding='utf-8')
    show = Path(circuits.__file__).with_name('logic.js').read_text(encoding='utf-8')
    import shutil
    import subprocess
    script = f'{show}\n{code}\nconsole.log(JSON.stringify(boardLogic.rows({json.dumps(nets)}, circuitLogic.show)))'
    rows = json.loads(subprocess.run([shutil.which('node'), '-'], input=script.encode(), capture_output=True, check=True).stdout)
    assert [(r['name'], r['answer'], r['volts'], r['amps'], r['warmer'], r['why'], r['bad']) for r in rows] == [
        ('Z', 'Fails', '', '', '', 'Too hot.', True), ('Q', 'Cannot be told', '', '', '', '', False),
        ('A', 'Works', '5 V', '0 A', '12 K', '', False), ('B', 'Works', '0 V to 5 V', '10 mA', '0 K', '', False)]
