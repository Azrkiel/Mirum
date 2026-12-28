"""The arithmetic of the circuit page: numbers, scales, curves, decks and pictures. Node runs it, as the page's script does."""
import csv
import io
import json
import math
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import circuits
from mirum_terminal.circuits import project, simulate

LOGIC = Path(circuits.__file__).with_name('logic.js')
CALLER = Path(__file__).with_name('circuit_logic.js')
numbers = st.floats(1e-14, 1e13).flatmap(lambda v: st.sampled_from([v, -v]))


def ask(*calls):
    node = shutil.which('node')
    assert node, 'these tests need Node, which runs the page\'s script'
    out = subprocess.run([node, str(CALLER), str(LOGIC)], input=json.dumps(calls).encode(), capture_output=True, check=True).stdout
    return json.loads(out)


# ------------------------------------------------------------------ numbers

def test_numbers_are_written_with_a_prefix():
    cases = [(0.0047, 'A', '4.7 mA'), (0.99996, 'V', '1 V'), (-12.3456, 'V', '-12.35 V'), (0, 'V', '0 V'), (1e-18, 'A', '0 A'),
             (4700, 'ohm', '4.7 kΩ'), (0.25, 'place', '0.25'), (-3.0103, 'dB', '-3.01 dB'), (999.96, '', '1 k'), (2.2e-6, 'F', '2.2 µF')]
    assert ask(*(['show', [v, u]] for v, u, _ in cases)) == [t for *_, t in cases]


@settings(max_examples=examples(25))
@given(st.lists(numbers, min_size=40, max_size=40))
def test_a_number_is_read_back_as_it_was_written_and_the_terminal_writes_it_the_same_way(values):
    shown = ask(*(['show', [v, 'V']] for v in values))
    assert shown == [simulate.show(v, 'V') for v in values]
    for v, back in zip(values, ask(*(['read', [t]] for t in shown))):
        assert back == pytest.approx(v, rel=6e-4)


def test_values_are_read_as_people_write_them():
    cases = {'4k7': 4700, '4.7k': 4700, '10u': 1e-5, '1meg': 1e6, '2.2 MΩ': 2.2e6, '5m': 5e-3, '1e-6': 1e-6, '0R1': 0.1, '100nF': 1e-7,
             '-3 V': -3, '3 kohm': 3000, '1 kHz': 1000}
    assert ask(*(['read', [t]] for t in cases)) == list(cases.values())
    assert ask(*(['read', [t]] for t in ('', 'x', '4q7', '1,5', '1k2k'))) == ['NaN'] * 5


def test_several_values():
    assert ask(['readMany', ['1k, 2k2  10k']], ['readMany', ['0 to 10 in 4 steps']]) == [[1000, 2200, 10000], [0, 2.5, 5, 7.5, 10]]
    [even] = ask(['readMany', ['1k to 100k in 2 steps']])
    assert even == pytest.approx([1e3, 1e4, 1e5])
    for text in ('', '1k, x', '1 to 2 in 0 steps', '1 to 2 in 50 steps', '1 2 3 4 5 6 7 8 9'):
        assert 'error' in ask(['readMany', [text]])[0], text


def test_the_series_of_iec_60063():
    e12, e24, e48, e96, e192 = ask(*(['series', [n]] for n in ('E12', 'E24', 'E48', 'E96', 'E192')))
    assert e12 == [100, 120, 150, 180, 220, 270, 330, 390, 470, 560, 680, 820]
    assert set(e12) < set(e24) and set(e48) < set(e96) < set(e192)
    assert (len(e24), len(e48), len(e96), len(e192)) == (24, 48, 96, 192)
    assert e48[:9] == [100, 105, 110, 115, 121, 127, 133, 140, 147] and e96[-4:] == [909, 931, 953, 976]
    assert 920 in e192 and 919 not in e192  # the one value of the standard that is not the rounded power


@settings(max_examples=examples(25))
@given(st.lists(st.floats(1e-12, 1e9), min_size=40, max_size=40), st.sampled_from(project.SERIES[1:]))
def test_a_snapped_value_is_in_the_series_and_none_of_it_is_nearer(values, name):
    [allowed] = ask(['series', [name]])
    for v, got in zip(values, ask(*(['snap', [v, name]] for v in values))):
        decade = 10 ** (math.floor(math.log10(got) + 1e-9) - 2)
        assert round(got / decade) in allowed and got == pytest.approx(round(got / decade) * decade, rel=1e-9)
        near = min(abs(math.log(a * decade * d / v)) for a in allowed for d in (0.1, 1, 10))
        assert abs(math.log(got / v)) <= near + 1e-9


# ------------------------------------------------------------------ curves

curve = st.integers(2, 60).flatmap(lambda n: st.tuples(
    st.lists(st.floats(1e-3, 1), min_size=n, max_size=n), st.lists(st.floats(-100, 100), min_size=n, max_size=n)))


@settings(max_examples=examples(25))
@given(curve, st.floats(0, 1), st.floats(0, 1))
def test_what_is_measured_on_a_part_of_a_curve(points, a, b):
    x, y = np.cumsum(points[0]), np.array(points[1])
    a, b = sorted(x[0] + (x[-1] - x[0]) * v for v in (a, b))
    if b - a < 1e-6:
        return
    [m] = ask(['measure', [x.tolist(), y.tolist(), a, b]])
    # Between its corners the curve is straight, so Simpson's rule gives the area under its square exactly.
    t = np.concatenate([[a], x[(x > a) & (x < b)], [b]])
    v, middle, wide = np.interp(t, x, y), np.interp((t[1:] + t[:-1]) / 2, x, y), np.diff(t)
    assert (m['min'], m['max']) == pytest.approx((v.min(), v.max()), abs=1e-9)
    assert np.interp([m['minAt'], m['maxAt']], x, y) == pytest.approx([m['min'], m['max']], abs=1e-9)
    assert m['mean'] == pytest.approx(np.sum(wide * middle) / (b - a), abs=1e-9)
    assert m['rms'] == pytest.approx(math.sqrt(np.sum(wide * (v[1:]**2 + 4 * middle**2 + v[:-1]**2)) / 6 / (b - a)), abs=1e-6)
    assert m['area'] == pytest.approx(m['mean'] * (b - a))


@settings(max_examples=examples(25))
@given(st.integers(0, 2**32 - 1), st.integers(2, 5000), st.integers(10, 400), st.booleans())
def test_a_thinned_curve_keeps_every_peak_and_stays_small(seed, n, wide, log):
    dice = np.random.default_rng(seed)
    x, y = np.cumsum(dice.uniform(1e-3, 1, n)), dice.normal(size=n)
    [thin] = ask(['thin', [x.tolist(), y.tolist(), x[0], x[-1], wide, log]])
    kept = np.array(thin)
    assert len(kept) <= 4 * (wide + 1) and (np.diff(kept[:, 0]) >= 0).all()
    assert (kept[:, 1].min(), kept[:, 1].max()) == (y.min(), y.max())
    assert set(map(tuple, thin)) <= set(zip(x.tolist(), y.tolist()))


@settings(max_examples=examples(25))
@given(st.floats(-1e6, 1e6), st.floats(1e-9, 1e6), st.integers(2, 12))
def test_marks_lie_on_the_axis_and_are_even(low, height, wanted):
    high = low + height
    if high - low < 1e-9 * abs(low):
        return
    [marks] = ask(['ticks', [low, high, wanted]])
    assert 1 <= len(marks) <= 2 * wanted + 2
    assert all(low - 1e-6 * height <= m <= high + 1e-6 * height for m in marks)
    if len(marks) > 2:
        assert np.diff(marks) == pytest.approx(marks[1] - marks[0], rel=1e-3)


def test_over_frequency_a_signal_becomes_its_size_and_its_angle():
    turn = [-10.0 - 25 * i for i in range(20)]  # past -360 degrees without a jump
    values = [10 * np.exp(1j * math.radians(a)) for a in turn]
    result = {'analysis': 'ac', 'x': {'name': 'frequency', 'unit': 'Hz', 'values': [10.0 ** (i / 4) for i in range(20)]},
              'signals': [{'name': 'V(out)', 'unit': 'V', 'values': [v.real for v in values], 'imaginary': [v.imag for v in values]}]}
    [got] = ask(['curves', [result]])
    size, angle = got['panels']
    assert (size['unit'], angle['unit'], got['x']['log']) == ('dB', '°', True)
    assert size['curves'][0]['y'] == pytest.approx([20.0] * 20) and angle['curves'][0]['y'] == pytest.approx(turn)


def test_signals_of_different_kinds_get_their_own_axis():
    x = {'name': 'time', 'unit': 's', 'values': [0, 1]}
    signals = [{'name': n, 'unit': u, 'values': [0, 1]} for n, u in (('V(a)', 'V'), ('I(R1)', 'A'), ('V(b)', 'V'), ('V(a)*2', ''))]
    [got] = ask(['curves', [{'analysis': 'tran', 'x': x, 'signals': signals}]])
    assert [(p['title'], [c['name'] for c in p['curves']]) for p in got['panels']] == [
        ('Voltage', ['V(a)', 'V(b)']), ('Current', ['I(R1)']), ('Formulas', ['V(a)*2'])]


def test_the_page_and_the_terminal_write_the_same_table(tmp_path):
    result = {'x': {'name': 'frequency', 'unit': 'Hz', 'values': [1.0, 10.5]}, 'signals': [
        {'name': 'V(a, "b")', 'unit': 'V', 'values': [0.1, 1e-300], 'imaginary': [0.5, -2.0]}, {'name': 'V(a)/2', 'unit': '', 'values': [3.0, 4.0]}]}
    simulate.tables(tmp_path, result, {})
    [text] = ask(['csv', [result]])
    ours = list(csv.reader((tmp_path / 'signals.csv').open(encoding='utf-8', newline='')))
    page = list(csv.reader(io.StringIO(text)))
    assert ours[0] == page[0] == ['frequency (Hz)', 'V(a, "b") real (V)', 'V(a, "b") imaginary (V)', 'V(a)/2']
    assert [[float(c) for c in r] for r in ours[1:]] == [[float(c) for c in r] for r in page[1:]] == [[1.0, 0.1, 0.5, 3.0], [10.5, 1e-300, -2.0, 4.0]]


# ------------------------------------------------------------------ decks

def test_poles_and_zeros_are_one_table_too(tmp_path):
    result = {'analysis': 'pz', 'poles': [[-100.0, 0.0], [-5.0, 300.0], [-5.0, -300.0], [2.0, 0.0]], 'zeros': [[0.0, 0.0]]}
    simulate.tables(tmp_path, result, {})
    [text], [rows] = ask(['csv', [result]]), ask(['roots', [result]])
    page = list(csv.reader(io.StringIO(text)))
    ours = list(csv.reader((tmp_path / 'poles.csv').open(encoding='utf-8', newline='')))
    assert page[0] == ours[0] and [[r[0], *map(float, r[1:])] for r in page[1:]] == [[r[0], *map(float, r[1:])] for r in ours[1:]] and len(page) == 6
    # A pair is one row, and what grows is named.
    assert [(r['what'], r['means'].partition(':')[0].partition(',')[0]) for r in rows] == [('Pole', 'grows'), ('Pole', 'fades in 10 ms'), ('Pole', 'swings'), ('Zero', '')]
    assert rows[1]['frequency'] == '15.92 Hz'


def test_noise_shows_the_parts_that_give_the_most():
    names = ['onoise', 'inoise', *(f'onoise(R{i})' for i in range(9))]
    result = {'analysis': 'noise', 'x': {'name': 'frequency', 'unit': 'Hz', 'values': [1, 10]}, 'signals': [{'name': n, 'unit': 'V/√Hz', 'values': [1e-9, 1e-10]} for n in names],
              'totals': [{'name': n, 'unit': 'V', 'value': 1.0 if n[0] == 'i' or n == 'onoise' else float(n[8])} for n in names]}
    [got] = ask(['curves', [result]])
    out, back = got['panels']
    assert [c['name'] for c in out['curves']] == ['all parts', 'R8', 'R7', 'R6', 'R5', 'R4'] and [c['name'] for c in back['curves']] == ['all parts']
    assert got['x']['log'] and out['log'] and out['unit'] == 'V/√Hz'


X = {'name': 'frequency', 'unit': 'Hz', 'values': [10.0, 1000.0]}
SLOPES = [('R1', 1000.0, [-2e-3, 1e-3], [0.0, 1e-3]), ('C1', 1e-6, [5e4, 0.0], [0.0, -9e4]), ('V1', 0.0, [0.5, 0.5], [0.0, 0.0]), ('Q1:bf', 100.0, [1e-9, 0.0], [0.0, 0.0])]


def rows_of(text):
    head, *rows = csv.reader(io.StringIO(text))
    return [[c if h == 'value' else float(c) for h, c in zip(head, r)] for r in rows]


def test_the_values_that_move_the_output_most_come_first(tmp_path):
    rest = {'analysis': 'sens', 'output': 'v(out)', 'unit': 'V', 'value': 1.0, 'slopes': [{'name': n, 'part': n[:2], 'value': v, 'slopes': s[:1]} for n, v, s, _ in SLOPES]}
    wave = {'analysis': 'sens', 'output': 'v(out)', 'unit': 'V', 'x': X, 'slopes': [{'name': n, 'part': n[:2], 'value': v, 'slopes': s, 'imaginary': i} for n, v, s, i in SLOPES]}
    [first, over, plot, table, wide] = ask(['weights', [rest]], ['weights', [wave]], ['curves', [wave]], ['csv', [rest]], ['csv', [wave]])
    assert [(w['name'], pytest.approx(w['percent'])) for w in first] == [('R1', -0.02), ('C1', 5e-4), ('Q1:bf', 1e-9), ('V1', 0)]
    assert [(w['name'], pytest.approx(w['percent'])) for w in over] == [('R1', 0.02), ('C1', 9e-4), ('Q1:bf', 1e-9), ('V1', 0)]
    # The terminal says the same in the same order.
    for result, page in ((rest, first), (wave, over)):
        assert simulate.weights(result) == [(w['name'], pytest.approx(w['percent'])) for w in page]
    [panel] = plot['panels']
    assert panel['log'] and [c['name'] for c in panel['curves']] == ['R1', 'C1', 'Q1:bf'] and panel['curves'][1]['y'] == pytest.approx([5e-4, 9e-4])
    # And both write the same tables.
    for result, text in ((rest, table), (wave, wide)):
        simulate.tables(tmp_path, result, {})
        ours = (tmp_path / 'slopes.csv').read_bytes().decode()
        assert ours.splitlines()[0] == text.splitlines()[0] and rows_of(ours) == rows_of(text)


@pytest.mark.parametrize('seen, shown', [(1500.0, '1.5 kΩ'), (None, 'no current')])
def test_the_gain_and_the_resistances(tmp_path, seen, shown):
    result = {'analysis': 'tf', 'output': 'v(out)', 'input': 'V1', 'gain': 0.25, 'unit': '', 'input_ohms': seen, 'output_ohms': 750.0}
    simulate.tables(tmp_path, result, {})
    [text] = ask(['csv', [result]])
    ours, page = [list(csv.reader(io.StringIO(t))) for t in ((tmp_path / 'transfer.csv').read_text(encoding='utf-8'), text)]
    number = lambda t: float(t) if t else None
    assert [(r[0], number(r[1]), r[2]) for r in ours[1:]] == [(r[0], number(r[1]), r[2]) for r in page[1:]] == simulate.transfer(result)
    said = []
    simulate.tell(SimpleNamespace(line=lambda t='': said.append(t), dim=str), project.Setup('.tf v(out) V1'), {'results': [{'signals': []}]}, {'results': [result]})
    assert any('Resistance at V1' in t and t.endswith(shown.replace('Ω', 'ohm')) for t in said) and any(t.endswith('250 m') for t in said)


def test_distortion_is_told_against_the_first_wave(tmp_path):
    wave = lambda name, re_, im: {'name': name, 'unit': 'V', 'values': re_, 'imaginary': im}
    result = {'analysis': 'disto', 'x': X, 'products': [
        {'name': 'f1', 'signals': [wave('v(out)', [3.0, 0.0], [4.0, 2.0]), wave('v(gone)', [0.0, 0.0], [0.0, 0.0])]},
        {'name': '2f1', 'signals': [wave('v(out)', [0.05, 0.0], [0.0, 0.002]), wave('v(gone)', [0.0, 0.0], [0.0, 0.0])]},
        {'name': '3f1', 'signals': [wave('v(out)', [0.0, 0.0], [0.0, 0.0]), wave('v(gone)', [0.0, 0.0], [0.0, 0.0])]}]}
    simulate.tables(tmp_path, result, {})
    [got, text] = ask(['curves', [result]], ['csv', [result]])
    assert [p['title'] for p in got['panels']] == ['Second harmonic', 'Third harmonic'] and got['x']['log']
    second, third = got['panels']
    assert second['curves'][0]['y'] == pytest.approx([-40, -60]) and third['curves'][0]['y'] == [-300, -300]
    # A net without the first wave has no share of it. Beside a signal that has some, one to which nothing is added is left out.
    assert [c['name'] for c in second['curves']] == ['v(out)'] and third['curves'][1]['y'] == [None, None]
    ours = (tmp_path / 'distortion.csv').read_bytes().decode()
    assert ours.splitlines()[0] == text.splitlines()[0] and 'v(out) 2f1 imaginary (V)' in text and rows_of(ours) == rows_of(text)
    said = []
    simulate.tell(SimpleNamespace(line=lambda t='': said.append(t), dim=str), project.Setup('.disto dec 1 10 1k'), {'results': [{'signals': []}]}, {'results': [result]})
    assert any('second harmonic at most 1 % of f1' in t for t in said) and not any('gone' in t for t in said)


def test_a_spectrum_leaves_out_what_stands_still():
    result = {'analysis': 'tran', 'x': {'name': 'time', 'unit': 's', 'values': [0, 1]}, 'signals': [],
              'spectrum': {'x': {'name': 'frequency', 'unit': 'Hz', 'values': [0, 1, 2]}, 'signals': [{'name': 'v(a)', 'unit': 'V', 'values': [5, 0.6, 0], 'imaginary': [0, 0.8, 0.1]}]}}
    [got] = ask(['curves', [result, True]])
    assert got['x']['values'] == [1, 2] and got['panels'][0]['curves'][0]['y'] == pytest.approx([0, -20])


# ------------------------------------------------------------------ digital nets

STATES = [f'{level}{hold}' for level in '01U' for hold in 'sruz']


def test_the_page_and_the_terminal_call_a_level_the_same():
    assert ask(*(['level', [s]] for s in STATES)) == [simulate.level(s) for s in STATES]
    assert [simulate.level(s) for s in ('0s', '1r', 'Us', '1z')] == ['low', 'high', 'unknown', 'not driven']


@settings(max_examples=examples(40), deadline=None)
@given(st.lists(st.lists(st.tuples(st.floats(0.01, 1), st.sampled_from(STATES)), min_size=1, max_size=30), min_size=6, max_size=6), st.floats(0, 0.4), st.floats(0.6, 1))
def test_a_lane_shows_the_level_of_every_moment(nets, low, high):
    x = {'name': 'time', 'unit': 's', 'values': [0, 1]}
    calls, all_changes = [], []
    for steps in nets:
        whole, now, changes = sum(s for s, _ in steps), 0.0, [[0.0, '0s']]
        for wait, state in steps:
            now += wait / whole
            changes.append([now, state])
        all_changes.append(changes)
        calls.append(['lanes', [[{'name': 'q', 'changes': changes, 'color': '#fff'}], x, [low, high], {'width': 100_000}]])
    for changes, p in zip(all_changes, ask(*calls)):
        left, wide, top = p['edge']['left'], p['w'], p['edge']['top']
        boxes = [(t[1]['x'], t[1]['x'] + t[1]['width']) for t in p['tree'] if t[1].get('class') == 'unknown']
        d = ''.join(t[1]['d'] for t in p['tree'] if t[0] == 'path')
        lines = [[tuple(map(float, q.split())) for q in piece.split('L')] for piece in d.split('M')[1:]]
        ends = [max(low, a[0]) for a in changes] + [high]
        for (_, state), a, b in zip(changes, ends, [min(e, high) for e in ends[1:]]):
            if b - a < 3e-5:
                continue  # narrower than three points of this wide screen
            at = left + ((a + b) / 2 - low) / (high - low) * wide
            level = simulate.level(state)
            if level == 'unknown':
                assert any(s <= at <= e for s, e in boxes)
                continue
            heights = {p[1] for line in lines for p, q in zip(line, line[1:]) if p[0] <= at <= q[0] and p[1] == q[1]}
            assert heights == {top + 26 * {'high': 0.2, 'low': 0.8, 'not driven': 0.5}[level]}, (level, heights)


def test_changes_that_are_too_near_become_a_block():
    changes = [[i / 10_000, '01'[i % 2] + 's'] for i in range(5000)] + [[0.6, '0s']]
    [p] = ask(['lanes', [[{'name': 'q', 'changes': changes, 'color': '#fff'}], {'name': 'time', 'unit': 's', 'values': [0, 1]}, [0, 1], {'width': 608}]])
    [block] = [t[1] for t in p['tree'] if t[1].get('class') == 'busy']
    assert block['x'] == pytest.approx(p['edge']['left'], abs=1.5) and block['width'] == pytest.approx(0.5 * p['w'], abs=1.5)
    assert len(json.dumps(p['tree'])) < 6000


# ------------------------------------------------------------------ decks

line = st.sampled_from(['R1 a 0 1k', '.four 1k V(a)', '.FFT V(a)', '.noise V(a) V1 dec 5 1 1k', '.pz a 0 b 0 vol pz', '.tran 1u 1m', '+ 0 1u', '.AC dec 10 1 1k', '  .op', '* .tran in a comment', '.end', '.model d D', '+ IS=1f', '', '.options reltol=1e-4'])


@settings(max_examples=examples(50))
@given(st.lists(st.lists(line, max_size=12), min_size=8, max_size=8), st.sampled_from(['\n', '\r\n']))
def test_other_analyses_take_the_place_of_those_in_a_deck(bodies, newline):
    decks = [newline.join(['.tran is only the title', *b]) for b in bodies]
    wanted = ['.op', '.dc V1 0 5 0.1', '.tran 1u 1m .four 1k V(a) .fft V(b)', '.sp dec 5 1 1k']
    for deck, page in zip(decks, ask(*(['withAnalyses', [d, wanted]] for d in decks))):
        assert page == project.with_analyses(deck, wanted)
        assert page.split('\n')[0] == '.tran is only the title' and project.analyses_in(page) == wanted
        if '.end' in page.split('\n'):
            assert page.split('\n').index('.end') > page.split('\n').index('.op')


# ------------------------------------------------------------------ pictures

SHEET = {'name': '/', 'bounds': [0, 0, 40, 20], 'wires': [{'points': [[0, 0], [20, 0]], 'net': 0}, {'points': [[20, 0], [20, 5]], 'net': 0}, {'points': [[0, 9], [5, 9]]}],
         'buses': [], 'dots': [[20, 0]], 'crosses': [], 'labels': [{'text': '<b>&~{RST}', 'at': [1, 0], 'anchor': -1, 'rise': 1, 'size': 1.27, 'kind': 'local'}],
         'parts': [{'reference': 'R1', 'value': '1k', 'lines': [{'points': [[0, 0], [1, 1]], 'fill': 'none'}], 'texts': [], 'simulated': True,
                    'pins': [{'number': '1', 'at': [20, 5], 'net': 0}, {'number': '2', 'at': [20, 9], 'net': 1}]},
                   {'reference': 'J1', 'value': '', 'lines': [], 'texts': [], 'simulated': False, 'pins': []}],
         'boxes': [], 'texts': []}


def test_the_drawing_can_be_clicked_and_carries_its_text_as_text():
    [plain] = ask(['drawing', [SHEET]])
    [shown] = ask(['markup', [plain['tree']]])
    assert shown.count('data-net="0"') == 4 and shown.count('data-part="R1"') == 1 and 'data-part="J1"' not in shown
    assert '&lt;b&gt;&amp;' in shown and '<b>' not in shown and 'text-decoration="overline">RST<' in shown
    assert plain['box'] == [-6, -6, 52, 32]


def test_a_plot_of_powers_of_ten_gives_each_the_same_height():
    x = {'name': 'frequency', 'unit': 'Hz', 'values': [1.0, 10.0, 100.0], 'log': True}
    panel = {'title': 'Noise', 'unit': 'V/√Hz', 'log': True, 'named': True, 'curves': [{'name': 'all parts', 'y': [1e-6, 1e-8, 1e-10], 'color': '#fff'}]}
    [p] = ask(['plot', [panel, x, [1, 100], {'width': 600, 'height': 300}]])
    heights = [float(q.split(',')[1]) for q in next(t for t in p['tree'] if t[0] == 'g')[2][0][2][0][1]['points'].split()]
    assert heights[1] - heights[0] == pytest.approx(heights[2] - heights[1], abs=0.2) and heights[2] > heights[0]
    words = [t[2] for t in p['tree'] if t[0] == 'text']
    assert {'1 µ', '10 n', '100 p', 'all parts', 'Noise (V/√Hz)'} <= set(words)


def test_a_plot_keeps_its_curve_inside_and_finds_the_place_under_the_pointer():
    x = {'name': 'frequency', 'unit': 'Hz', 'values': [10.0, 100.0, 1000.0], 'log': True}
    panel = {'title': 'Size', 'unit': 'dB', 'curves': [{'name': 'V(a)', 'y': [0, -20, -40], 'color': '#fff'}]}
    [p] = ask(['plot', [panel, x, [10, 1000], {'width': 600, 'height': 200}]])
    points = [tuple(map(float, q.split(','))) for q in next(t for t in p['tree'] if t[0] == 'g')[2][0][2][0][1]['points'].split()]
    assert points[1][0] - points[0][0] == pytest.approx(points[2][0] - points[1][0], abs=0.2)  # even on this axis
    left, top = p['edge']['left'], p['edge']['top']
    assert all(left - 0.1 <= a <= left + p['w'] + 0.1 and top <= b <= top + p['h'] for a, b in points)
