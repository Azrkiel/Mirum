"""Reverie 0.6: boards (LANGUAGE-0.6.md). The gate of section 11, but for what needs KiCad: that runs beside the engine."""
from __future__ import annotations

import json
import random
import sys
import time
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import board_cases as C  # noqa: E402
from engineering.language.board import FIELDS, KINDS, UNITS, _convert, _engineering, compile_board  # noqa: E402
from engineering.language.diagnostics import ReverieError  # noqa: E402
from engineering.language.formatter import format_source  # noqa: E402
from engineering.language.parser import parse_v0_6  # noqa: E402

BOARDS = sorted((Path(__file__).parent / 'fixtures' / 'boards').glob('*.mir'))
FROZEN = '923b325fba50af5694513b7e114c25d1f984280e34e844c11888266dc05976e2'
FROZEN_AREAS = 'b5434a0856265874b45db3a6d379633ef4c11c617567f6b53ccf4dce70f7528f'
FROZEN_LOADS = 'ac4a67f2e08bb2ae46d97a082260adfd83ab1dfa01b30957c5337eea42778ef7'
FROZEN_RESISTANCES = '1fc21a168bfd7456bb39d7e8a60aea8e7bc2cb9bd2486163e87d12a96214d5c3'
RIGHT = [(word, text) for word, texts in [*C.right().items(), ('area', C.right_areas()), ('load', C.right_loads()), ('load', C.right_resistances()), *C.right_moving().items()] for text in texts]
WRONG = [(word, *case) for word, cases in [*C.wrong().items(), ('area', C.wrong_areas()), ('load', C.wrong_loads()), ('load', C.wrong_resistances()), *C.wrong_moving().items()] for case in cases]


def test_the_cases_are_the_frozen_ones():
    assert C.digest() == FROZEN and C.digest_of_areas() == FROZEN_AREAS
    assert C.digest_of_loads_and_moving() == FROZEN_LOADS and C.digest_of_resistances() == FROZEN_RESISTANCES
    assert min(len(C.right_resistances()), len(C.wrong_resistances())) >= 10
    assert min(len(C.right_areas()), len(C.wrong_areas()), len(C.right_loads()), len(C.wrong_loads())) >= 10
    assert all(len(v) >= 10 for v in [*C.right_moving().values(), *C.wrong_moving().values()])
    assert set(C.right()) - {'_'} == set(C.wrong()) and len(C.wrong()) == 17
    assert all(len(v) >= 10 for k, v in [*C.right().items(), *C.wrong().items()] if k != '_')


def test_right_boards_compile_and_keep_their_record_through_the_formatter():
    for word, text in RIGHT:
        board = compile_board(text)
        tidy = format_source(text)
        again = compile_board(tidy)
        assert again.record['board'] == board.record['board'] and format_source(tidy) == tidy, (word, text)
        assert [{**c, 'text': ''} for c in again.checks] == [{**c, 'text': ''} for c in board.checks]
        assert compile_board(text).ir_bytes == board.ir_bytes


def test_wrong_boards_are_refused_at_their_place():
    for word, text, code, at in WRONG:
        with pytest.raises(ReverieError) as err:
            compile_board(text)
        d = err.value.diagnostic
        assert (d.code, text.encode()[d.span.start.offset:].decode()[:len(at)]) == (code, at), (word, text, d)
        assert d.hint and len(d.message) < 400


def test_the_record_says_what_the_source_says():
    light = compile_board((Path(__file__).parent / 'fixtures' / 'boards' / 'light.mir').read_bytes())
    d = light.description
    assert d['name'] == 'light' and d['outline'] == {'size': [30, 20], 'corner': 2} and d['stack']['copper'] == 0.035
    assert d['parts'][1] == {'name': 'R1', 'kind': 'resistor', 'package': '0603', 'at': [14, 14], 'value': '680'}
    assert d['nets'] == {'VCC': ['J1.1', 'R1.1'], 'A': ['R1.2', 'D1.anode'], 'GND': ['J1.2', 'D1.cathode']}
    assert d['sources'] == [{'name': 'V1', 'plus': 'VCC', 'minus': 'GND', 'dc': 9}] and d['analyses'] == ['.op']
    assert d['tracks'][2]['points'] == ['J1.2', [5, 4], [22, 4], 'D1.cathode']
    assert light.checks[0] == {'id': 'check.1', 'kind': 'current', 'text': 'check current(D1) <= 20 mA;', 'subjects': ['D1'], 'op': '<=',
                               'limit': 0.02}
    assert [light.places[k].start.line for k in (('part', 'D1'), ('net', 'GND'), ('track', 'A', 'bend'), ('check', 'check.4'))] == [14, 18, 23, 31]


def test_an_area_is_in_the_record_only_where_the_source_has_one():
    assert 'areas' not in compile_board(C.text()).description
    board = compile_board(C.text(track=['area GND { layer = "bottom"; clearance = 0.3 mm; }', 'area OUT { points = [[1 mm, 1 mm], [9 mm, 1 mm], [1 mm, 9 mm]]; pads = "solid"; }']))
    assert board.description['areas'] == [{'net': 'GND', 'layer': 'bottom', 'clearance': 0.3},
                                          {'net': 'OUT', 'points': [[1, 1], [9, 1], [1, 9]], 'pads': 'solid'}]
    # The one layer of a board with one is where the legs of the parts come out, for areas as for tracks.
    assert compile_board(C.one('track', 'area GND { }', stack=['stack { layers = 1; }'])).description['areas'] == [{'net': 'GND', 'layer': 'bottom'}]


def test_a_load_says_which_way_its_current_takes():
    assert 'loads' not in compile_board(C.text()).record and compile_board(C.text()).loads == []
    *_, named, _, _, _, _ = C.right_loads()
    board = compile_board(named)
    assert board.loads == [{'from': 'J1', 'current': 1, 'on': 'J2', 'flows': [
        {'from': 'J1.1', 'to': 'J2.2', 'amps': 1}, {'from': 'J2.3', 'to': 'J1.2', 'amps': 1}]}]  # pins by their numbers, as the engine has them
    assert 'loads' not in board.description  # the engine makes the same board with and without it


def test_electric_arithmetic_is_exact():
    def limit(text):
        return compile_board(C.one('check', f'check {text};')).checks[0]['limit']
    assert limit('current(R1) <= 9 V / (3 kohm)') == 0.003
    assert limit('current(R1) <= 100 nF * 5 V / (1 us)') == 0.5
    assert limit('voltage(OUT) <= 20 mA * 250 ohm') == 5 and limit('voltage(OUT) <= 10 mH * 2 A / (4 ms)') == 5
    assert limit('power(R1) <= 3 V * 3 V / (1.8 ohm)') == 5 and limit('voltage(OUT) <= 0.1 V + 0.2 V') == 0.3
    assert limit('power(R1) <= 2 A * 2 A * 0.25 ohm') == 1 and limit('voltage(OUT) <= sqrt(16 V * 1 V)') == 4
    # Every unit is a power of ten of another of its dimension, however it is written.
    rng = random.Random(6)
    for unit, (dim, _) in UNITS.items():
        for other, (same, _) in UNITS.items():
            if same == dim:
                n = rng.randint(1, 9999)
                ratio = _convert('1', unit)[1] / _convert('1', other)[1]
                assert _convert(str(n), unit)[1] == ratio * _convert(str(n), other)[1]
                assert Fraction(10) ** 18 % ratio == 0 or Fraction(10) ** 18 % (1 / ratio) == 0


def test_values_read_as_on_a_drawing():
    for x, text in ((680, '680'), (4700, '4.7k'), (1e6, '1M'), (1e-7, '100n'), (2.2e-5, '22u'), (0.01, '10m'), (3.3e-12, '3.3p'), (1.5e9, '1.5G'),
                    (999.5, '999.5'), (1000, '1k'), (1e-15, '0.001p'), (0.1, '100m')):
        assert _engineering(x) == text
    power = {'p': -12, 'n': -9, 'u': -6, 'm': -3, 'k': 3, 'M': 6, 'G': 9}
    rng = random.Random(1)
    for _ in range(2000):
        x = float(f'{rng.uniform(1, 10):.{rng.randint(0, 8)}f}e{rng.randint(-14, 11)}')
        t = _engineering(x)
        assert float(f'{t[:-1]}e{power[t[-1]]}' if t[-1] in power else t) == x


def test_damaged_boards_give_a_record_or_one_diagnostic():
    """2,000 boards with a word changed, moved, doubled or lost."""
    rng = random.Random(20261226)
    sources = [p.read_text() for p in BOARDS]
    words = [w for s in sources for w in s.replace(';', ' ; ').split()]
    kept = refused = 0
    for _ in range(2000):
        text = rng.choice(sources)
        for _ in range(rng.randint(1, 3)):
            i = rng.randrange(len(text))
            j = min(len(text), i + rng.randint(0, 12))
            text = rng.choice([text[:i] + text[j:], text[:j] + text[i:], text[:i] + ' ' + rng.choice(words) + ' ' + text[j:],
                               text[:i] + rng.choice('{}[]();=.,"-*/<>\\\n0ü') + text[j:]])
        try:
            board = compile_board(text)
            json.loads(board.ir_bytes)
            kept += 1
        except ReverieError as err:
            d = err.diagnostic
            assert 0 <= d.span.start.offset <= len(text.encode()) and d.code.startswith('MEL-')
            refused += 1
    assert kept > 50 and refused > 1000


def test_the_words_of_a_board_stay_names_in_older_versions():
    from engineering.language.semantic import compile_construction
    source = ('language mirum "0.5";\npart p {\n  let net = 5 mm;\n  let track = 2 * net;\n  sketch via { plane = "XY"; offset = 0 mm; profile = '
              '[["circle", 0 mm, 0 mm, net]]; }\n  extrude hole { profile = via; distance = track; }\n}\n')
    assert compile_construction(source).unit_kind == 'part'
    with pytest.raises(ReverieError) as err:
        compile_construction(source.replace('5 mm', '5 V'))
    assert err.value.diagnostic.code == 'MEL-C011'
    with pytest.raises(ReverieError) as err:  # a board goes to the circuit engine, not to a backend for shapes
        compile_construction(BOARDS[0].read_text())
    assert err.value.diagnostic.code == 'MEL-X001'


def test_a_full_file_compiles_fast():
    parts = [f'part R{k} = resistor {{ package = "0603"; at = [{k % 20 * 5} mm, {k // 20 * 5} mm]; value = 1 kohm; }}' for k in range(1, 221)]
    nets = [f'net N{k} = [R{k}.2, R{k + 1}.1];' for k in range(1, 220)]
    text = C.text(outline=['outline { size = [100 mm, 100 mm]; }'], part=parts, net=nets, source=[], simulate=[], check=['check rules;'])
    best = 9.0
    for _ in range(3):
        start = time.perf_counter()
        assert len(compile_board(text).description['parts']) == 220
        best = min(best, time.perf_counter() - start)
    assert best < 0.5, best


def test_every_kind_and_field_is_in_the_cases():
    """No field of the language is left without a right example."""
    seen, kinds = set(), set()
    for _, text in RIGHT:
        for item in parse_v0_6(text).items:
            table = getattr(item, 'kind', None) if getattr(item, 'item', '') in ('source', 'simulate') else getattr(item, 'item', None)
            seen |= {(table, f.name) for f in getattr(item, 'fields', ())}
            kinds |= {item.kind} if table == 'part' else set()
    assert kinds == set(KINDS)
    assert {(t, f) for t, (known, _) in FIELDS.items() for f in known} <= seen
