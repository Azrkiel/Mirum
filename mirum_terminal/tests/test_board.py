"""`mirum board`: finding a board, what the engine is asked, how the checks of the source are decided, and what is saved. The engine
is a stand-in; with MIRUM_CIRCUIT_ENGINE set, the last tests run the real one."""
import json
import math
import re
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import circuits, cli, reverie
from mirum_terminal.assembly import make_model
from mirum_terminal.circuits import board, page, solid
from mirum_terminal.circuits.engine import CircuitError, Engine
from mirum_terminal.tests.test_assembly import placed
from mirum_terminal.tests.test_board_logic import LOOK
from mirum_terminal.tests.test_circuits import real

BOARDS = Path(circuits.__file__).parents[2] / 'backend' / 'tests' / 'fixtures' / 'boards'
LIGHT = (BOARDS / 'light.mir').read_text(encoding='utf-8')


class Pretend:
    """An engine that answers each kind of request with what it was given, and keeps what it was asked."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def run(self, request):
        self.asked.append(json.loads(json.dumps(request)))
        kind = {'morpheus_make_v1': 'make', 'morpheus_board_v1': 'board'}.get(request.get('protocol'), 'circuit')
        if kind == 'board' and 'schematic' not in request and 'bare' in self.answers:
            kind = 'bare'
        answer = self.answers[kind]
        return answer(request) if callable(answer) else answer


def report(**more):
    look = {**LOOK, 'origin': [100, 120]}
    return {'status': 'pass', 'look': look, 'checked': {'board': [], 'drawing': []}, 'notes': [], 'answer': 'works', 'text': 'It works.', 'nets': [], 'faults': [], 'rests_on': [], **more}


def made(**more):
    return {'status': 'pass', 'files': {'light.kicad_pcb': 'b', 'light.kicad_sch': 's', 'light.kicad_pro': '{}', 'light.pretty/R.kicad_mod': 'm'}, 'notes': [], **more}


def signals(values):
    """What a simulation answers: every signal that is watched, at the same times."""
    return lambda request: {'status': 'pass', 'results': [{'x': {'values': values.get('x')}, 'signals': [{'name': w, 'values': values[w]} for w in request['watch']]}]}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Runs the command on a text of Reverie or on a path, with an engine that answers what it is told."""
    def go(source, *more, **answers):
        path = source
        if isinstance(source, str):
            path = tmp_path / 'light.mir'
            path.write_text(source, encoding='utf-8')
        answers = {'make': made(), 'board': report(), 'circuit': signals({'x': [0], 'I(D1)': [0.011], 'V(A)-V(GND)': [1.5]}), **answers}
        engine = Pretend(**answers)
        monkeypatch.setattr(board, 'find_engine', lambda say: b'')
        monkeypatch.setattr(board, 'Engine', lambda module: engine)
        code = cli.main(['board', str(path), '--no-solid', '--no-view', '--out', str(tmp_path / 'out'), *more])
        folders = sorted((tmp_path / 'out').iterdir()) if (tmp_path / 'out').is_dir() else []
        said = capsys.readouterr()
        return code, said.out + said.err, folders[-1] if folders else None, engine
    return go


def data_of(folder):
    text = (folder / 'board.html').read_text(encoding='utf-8')
    return json.JSONDecoder().raw_decode(text, text.index('const data = ') + len('const data = '))[0]


# ------------------------------------------------------------------ the command

def test_a_board_in_reverie_is_made_checked_and_saved(run):
    code, said, folder, engine = run(LIGHT)
    assert code == 0, said
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()) == [
        'board.html', 'kicad/light.kicad_pcb', 'kicad/light.kicad_pro', 'kicad/light.kicad_sch', 'kicad/light.pretty/R.kicad_mod', 'light.mir']
    assert (folder / 'light.mir').read_text(encoding='utf-8') == LIGHT
    make, look, *simulated = engine.asked
    assert make['board']['name'] == 'light' and look['check'] and look['look'] and (look['schematic'], look['project']) == ('light.kicad_sch', 'light.kicad_pro')
    assert [s['watch'] for s in simulated] == [['I(D1)', 'V(A)-V(GND)']]
    assert [(c['verdict'], c['says']) for c in data_of(folder)['checks']] == [('passed', '11 mA'), ('passed', '1.5 V'), ('passed', 'no fault'), ('passed', 'It works.')]
    assert 'current(D1) <= 20 mA' in said and '11 mA' in said


@pytest.mark.parametrize('answers, verdicts', [
    ({'circuit': signals({'x': [0], 'I(D1)': [0.021], 'V(A)-V(GND)': [1.5]})}, ['failed', 'passed', 'passed', 'passed']),
    ({'circuit': {'status': 'refused', 'refusal': {'message': 'no way to solve this'}}}, ['undecided', 'undecided', 'passed', 'passed']),
    ({'board': report(answer='fails')}, ['passed', 'passed', 'passed', 'failed']),
    ({'board': report(answer='needs_an_expert')}, ['passed', 'passed', 'passed', 'undecided']),
    ({'board': report(checked={'board': [{'text': 'Too near', 'at': [101.5, 118]}], 'drawing': []})}, ['passed', 'passed', 'failed', 'passed']),
    ({'board': {'status': 'refused', 'refusal': {'message': 'no model'}}, 'bare': report()}, ['passed', 'passed', 'passed', 'undecided']),
])
def test_a_check_that_does_not_hold_is_a_failure(run, answers, verdicts):
    code, said, folder, _ = run(LIGHT, **answers)
    assert code == 1 and [c['verdict'] for c in data_of(folder)['checks']] == verdicts, said


def test_a_fault_counts_also_where_the_source_asks_for_no_rule_check(run):
    broken = report(checked={'board': [{'text': 'Too near', 'at': [101.5, 118]}], 'drawing': []})
    code, said, folder, _ = run(LIGHT.replace('  check rules;\n', ''), board=broken)
    assert code == 1 and [c['verdict'] for c in data_of(folder)['checks']] == ['passed', 'passed', 'passed', 'failed']


def test_faults_are_where_the_board_has_them(run):
    """The file counts from its own corner with y downwards; the page counts from the lower left corner of the board."""
    faults = {'checked': {'board': [{'text': 'Too near', 'at': [101.5, 118]}], 'drawing': [{'text': 'A loose pin'}]}, 'faults': [{'text': 'Too hot', 'at': [100, 100]}, {'text': 'Too much'}]}
    _, said, folder, _ = run(LIGHT, board=report(**faults))
    assert data_of(folder)['faults'] == [{'text': 'Too near', 'at': [1.5, 2]}, {'text': 'In the drawing: A loose pin', 'at': None}, {'text': 'Too hot', 'at': [0, 20]}, {'text': 'Too much', 'at': None}]
    assert 'Too near' in said and '2 faults' in said


def test_what_the_engine_refuses_is_said_with_its_line(run):
    code, said, folder, _ = run(LIGHT, make={'status': 'refused', 'refusal': {'message': 'R1: there is no package 0603'}})
    line = LIGHT.splitlines().index(next(t for t in LIGHT.splitlines() if 'part R1' in t)) + 1
    assert code != 0 and folder is None and f'line {line}, MEL-X006' in said and 'there is no package 0603' in said


def test_a_slip_in_the_source_is_told_before_the_engine_is_fetched(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(board, 'find_engine', lambda say: pytest.fail('fetched'))
    (tmp_path / 'a.mir').write_text(LIGHT.replace('net A = [R1.2', 'net A = [R9.2'), encoding='utf-8')
    assert cli.main(['board', str(tmp_path / 'a.mir'), '--no-view']) != 0
    said = capsys.readouterr()
    assert 'R9' in said.out + said.err and 'line' in said.out + said.err


def test_places_that_were_found_are_kept(run):
    found = {'finished': False, 'open': 2, 'parts': {'R1': [1, 2]}, 'tracks': [], 'vias': [], 'narrow': {'VCC': 1.5}}
    code, said, folder, _ = run(LIGHT, make=made(automatic=found))
    assert '2 connections found no way' in said and 'VCC is narrower than you asked for 1.5 mm' in said
    assert json.loads((folder / 'automatic.json').read_text()) == {'parts': {'R1': [1, 2]}, 'tracks': [], 'vias': []}
    assert data_of(folder)['automatic'] == {'finished': False, 'open': 2, 'narrow': {'VCC': 1.5}}
    assert code == 1


def test_areas_are_told_with_their_size(run):
    areas = [{'net': 'GND', 'layer': 'bottom', 'square_mm': 1875.4, 'pieces': 1}, {'net': 'VCC', 'layer': 'inner1', 'square_mm': 12.0, 'pieces': 3}]
    source = LIGHT.replace('  simulate op;', '  area GND { layer = "bottom"; clearance = 0.4 mm; }\n  simulate op;')
    code, said, _, asked = run(source, make=made(areas=areas))
    assert code == 0 and 'GND covers 1,875 mm2 of the bottom.' in said and 'VCC covers 12 mm2 of the first inner layer, in 3 pieces.' in said


# ------------------------------------------------------------------ boards of KiCad

def lay(folder, *names):
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_text(n, encoding='utf-8')


def test_a_board_of_kicad_is_found_from_any_of_its_files(tmp_path):
    lay(tmp_path / 'a', 'top.kicad_pcb', 'top.kicad_pro', 'top.kicad_sch')
    for given_ in ('', 'top.kicad_pcb', 'top.kicad_pro', 'top.kicad_sch'):
        assert board.find(tmp_path / 'a' / given_).name == 'top.kicad_pcb'
    (tmp_path / 'b').mkdir()
    with pytest.raises(CircuitError, match='no board in'):
        board.find(tmp_path / 'b')
    (tmp_path / 'b' / 'x.mir').write_text('// a note\nlanguage mirum "0.6";\nboard x {}')
    (tmp_path / 'b' / 'y.mir').write_text('language mirum "0.5";\npart y {}')
    assert board.find(tmp_path / 'b').name == 'x.mir'
    lay(tmp_path / 'a', 'second.kicad_pcb', 'notes.txt')
    with pytest.raises(CircuitError, match='2 boards .* second.kicad_pcb, top.kicad_pcb'):
        board.find(tmp_path / 'a')
    with pytest.raises(CircuitError, match='notes.txt is not a board'):
        board.find(tmp_path / 'a' / 'notes.txt')
    with pytest.raises(CircuitError, match='is not there'):
        board.find(tmp_path / 'a' / 'third.kicad_pcb')


def test_files_that_a_board_asks_for_come_from_its_own_folder_only(tmp_path, run):
    lay(tmp_path / 'a', 'top.kicad_pcb', 'top.kicad_sch', 'sub.kicad_sch')
    lay(tmp_path, 'secret.txt')

    def wanting(name):
        return lambda request: report() if name in request['files'] else {'status': 'refused', 'refusal': {'message': 'a file is missing', 'file_wanted': name}}
    code, said, folder, engine = run(tmp_path / 'a', board=wanting('sub.kicad_sch'))
    assert code == 0 and sorted(engine.asked[-1]['files']) == ['sub.kicad_sch', 'top.kicad_pcb', 'top.kicad_sch']
    assert [p.name for p in folder.iterdir()] == ['board.html']  # its own files stay where they are
    code, said, _, engine = run(tmp_path / 'a', board=wanting(str(tmp_path / 'secret.txt')))
    assert code != 0 and all('secret.txt' not in ' '.join(a['files']) for a in engine.asked)


def test_a_board_without_a_drawing_is_still_looked_at(tmp_path, run):
    lay(tmp_path / 'a', 'top.kicad_pcb')
    code, said, folder, engine = run(tmp_path / 'a')
    assert code == 0 and len(engine.asked) == 1 and 'schematic' not in engine.asked[0]
    assert 'no top.kicad_sch beside it' in said and data_of(folder)['tested'] is False


# ------------------------------------------------------------------ how a check is decided

waves = st.integers(2, 12).flatmap(lambda n: st.tuples(st.lists(st.floats(1e-6, 1), min_size=n - 1, max_size=n - 1), st.lists(st.floats(-5, 5), min_size=n, max_size=n)))


@settings(max_examples=examples(200), deadline=None)
@given(st.lists(waves, min_size=1, max_size=3), st.sampled_from(['voltage', 'current', 'power']), st.sampled_from(['<=', '>=']))
def test_a_check_holds_for_the_worst_moment_of_every_simulation(runs, kind, op):
    """The answer is the largest or the smallest that a simulation, straight between its points, ever reaches; of power it is the mean."""
    runs = [([0.0, *np.cumsum(steps).tolist()], y) for steps, y in runs]
    said = board._worst({'kind': kind, 'op': op}, runs)
    if kind == 'power':
        assert said == pytest.approx(max(np.trapezoid(y, x) / x[-1] for x, y in runs), rel=1e-9, abs=1e-12)
        return
    fine = [np.concatenate([np.interp(np.linspace(x[0], x[-1], 500), x, y), y]) for x, y in runs]
    if kind == 'current':
        fine = [np.abs(np.append(f, 0) if f.min() < 0 < f.max() else f) for f in fine]
    worst = max(f.max() for f in fine) if op == '<=' else min(f.min() for f in fine)
    assert said == pytest.approx(worst, abs=1e-12)


def test_a_limit_that_is_met_exactly_holds(run):
    for amps, verdict in ((0.02, 'passed'), (0.02 * (1 + 1e-12), 'passed'), (0.02 * (1 + 1e-6), 'failed')):
        _, _, folder, _ = run(LIGHT, circuit=signals({'x': [0], 'I(D1)': [amps], 'V(A)-V(GND)': [1]}))
        assert data_of(folder)['checks'][0]['verdict'] == verdict


# ------------------------------------------------------------------ the page and the solid

def test_nothing_on_a_board_can_leave_its_place_in_the_page(tmp_path):
    evil = '</script><script>alert(1)</script>\u2028' + page.LOGIC_MARK + '/*MIRUM_BOARD_LOGIC*/"MIRUM_BOARD_DATA"'
    page.write_board(tmp_path / 'p.html', {'title': evil})
    text = (tmp_path / 'p.html').read_text(encoding='utf-8')
    assert text.count('</script>') == 3 and 'alert(1)<' not in text
    assert data_of_text(text)['title'] == evil
    source = page.TEMPLATE.with_name('board.html').read_text(encoding='utf-8') + page.TEMPLATE.with_name('board_logic.js').read_text(encoding='utf-8')
    assert "default-src 'none'" in source and 'connect-src' not in source and 'innerHTML' not in source
    assert not [w for w in ('http://', 'https://') if w in source.replace('http://www.w3.org/2000/svg', '')]


def data_of_text(text):
    return json.JSONDecoder().raw_decode(text, text.index('const data = ') + len('const data = '))[0]


def test_a_board_is_not_a_part(tmp_path):
    with pytest.raises(reverie.SizeError, match='mirum board'):
        reverie.compile_design(LIGHT.encode())


sizes = st.floats(0.3, 30).map(lambda v: round(v, 2))


@st.composite
def looks(draw):
    parts = []
    for i in range(draw(st.integers(0, 160))):
        w, d, x, y, a = draw(sizes), draw(sizes), draw(st.floats(0, 90)), draw(st.floats(0, 90)), math.radians(draw(st.sampled_from([0, 90, 180, 270, 45, 12.5])))
        corners = [[x + u * math.cos(a) - v * math.sin(a), y + u * math.sin(a) + v * math.cos(a)] for u, v in ((-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2))]
        parts.append({'name': draw(st.sampled_from(['R1', 'r1', 'U$2', 'µ', '3', 'part', 'board', 'Q-1'])) + (str(i) if draw(st.booleans()) else ''), 'corners': corners, 'round': False,
                      'height': draw(st.sampled_from([None, 0, 0.5, 3.0])), 'back': draw(st.booleans())})
    return {**LOOK, 'parts': parts}


@settings(max_examples=examples(12), deadline=None)
@given(looks())
def test_every_part_of_a_board_gets_one_body_or_a_note(look):
    model, notes = solid.model('My board', look)
    placed = re.findall(r'  place (\w+) = (\w+)', model.sources[model.root].decode())
    solid_parts = [p for p in look['parts'] if p['height'] != 0]
    left = next((int(re.match(r'\d+', n)[0]) for n in notes if 'left out' in n), 0)
    assert len(placed) == len({n for n, _ in placed}) == 1 + len(solid_parts) - left
    assert len(model.units) <= solid.MAX_DESIGNS and (not left or len(model.units) == solid.MAX_DESIGNS)


POST = b'''language mirum "0.5";
part post export seat = [0 mm, 0 mm, 5 mm]; {
  sketch outline { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 3 mm]]; }
  extrude body { profile = outline; distance = 5 mm; }
}
'''


def test_a_case_can_be_built_around_a_board():
    """The plate has its screw holes as points, on top of the board, and the whole board goes into another assembly."""
    model, _ = solid.model('x', {**LOOK, 'holes': [{'at': [4, 4], 'width': 3.2, 'plated': False, 'via': False}]})
    around = lambda uses, item, *sources: make_model([f'language mirum "0.5";\nassembly case {{ use part post = post; {uses} {item} }}'.encode(), POST, *sources])
    held = around('use part plate = x_plate;', 'place board = plate { move = [10 mm, 10 mm, 5 mm]; } place leg = post { attach = [seat, board.hole_1]; }', model.sources['x_plate'])
    assert placed(held, 'leg') == [14, 14, Fraction('1.6')]  # its seat is 5 mm up, and the board 1.6 mm thick
    whole = around('use assembly pcb = x;', 'place leg = post; place board = pcb { move = [10 mm, 10 mm, 5 mm]; }', *(s for _, s in model.units))
    assert placed(whole, 'board') == [10, 10, 5]
    # The whole board has the same points. By the lower side of a hole it stands on a post, with all its parts on it.
    whole = around('use assembly pcb = x;', 'place leg = post; place board = pcb { attach = [under_hole_1, leg.seat]; }', *(s for _, s in model.units))
    assert placed(whole, 'board') == [-4, -4, 5]


def test_the_points_of_a_board_name_its_holes_and_connectors():
    part = lambda name, x, back=False, footprint='': {'name': name, 'footprint': footprint, 'corners': [[x - 1, 4], [x + 1, 4], [x + 1, 6], [x - 1, 6]], 'round': False, 'back': back, 'height': 3}
    look = {**LOOK, 'holes': [{'at': [1, 1], 'width': 1, 'plated': True, 'via': False}, {'at': [2, 2], 'width': 2, 'plated': False, 'via': False}, {'at': [8, 2], 'width': 3.2, 'plated': False, 'via': False}],
            'parts': [part('R1', 2), part('J1', 5), part('J2', 9, True), part('K1', 14, footprint='Connector_JST:JST_PH')]}
    assert solid.points(look) == {'corner': [0, 0, 0], 'hole_1': [8, 2, 1.6], 'hole_2': [2, 2, 1.6], 'under_hole_1': [8, 2, 0], 'under_hole_2': [2, 2, 0], 'at_j1': [5, 5, 1.6], 'at_j2': [9, 5, 0], 'at_k1': [14, 5, 1.6]}
    model, _ = solid.model('x', look)
    held = make_model([b'language mirum "0.5";\nassembly case { use part post = post; use assembly pcb = x; place board = pcb; place plug = post { attach = [seat, board.at_j1]; } }',
                       POST, *(s for _, s in model.units)])
    assert placed(held, 'plug') == [5, 5, Fraction('1.6') - 5]


def test_a_board_of_many_connectors_names_some_of_them():
    parts = [{'name': f'J{i}', 'footprint': '', 'corners': [[i / 10, 4], [i / 10 + 0.05, 4], [i / 10 + 0.05, 6], [i / 10, 6]], 'round': False, 'back': False, 'height': 3} for i in range(60)]
    holes = [{'at': [i / 4, 1], 'width': 0.1, 'plated': False, 'via': False} for i in range(1, 60)]
    look = {**LOOK, 'parts': parts, 'holes': holes}
    assert len(solid.points(look)) == 97
    solid.model('x', look)


def test_a_board_that_has_no_solid_says_why():
    square = LOOK['outline'][0]
    for outline, words in (([], 'no closed outline'), ([square, square], '2 boards beside each other'), ([{'opening': False, 'pieces': [{'line': [[0, 0], [1, 1]]}] * 46}], 'too many for a solid')):
        with pytest.raises(CircuitError, match=words):
            solid.model('x', {**LOOK, 'outline': outline})


# ------------------------------------------------------------------ with the real engine

@real
def test_the_example_with_planes_shows_where_the_voltage_goes(tmp_path, capsys):
    plane = BOARDS.parents[3] / 'examples' / 'boards' / 'plane'
    assert cli.main(['board', str(plane), '--no-view', '--no-solid', '--out', str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert 'Filled copper:' in said and 'GND on B.Cu' in said and 'VCC on F.Cu' in said
    text = next(tmp_path.glob('*/board.html')).read_text(encoding='utf-8')
    data = data_of_text(text)
    ground = next(f for f in data['fills'] if f['net'] == 'GND')
    # 7.5 A come out of two resistors at the right and leave at the left, through a neck 8 mm wide at x = 25.5 mm.
    assert data['look']['copper'][ground['layer']]['name'] == 'B.Cu'
    map_ = ground['map']
    x = lambda i: map_['from'][0] + (i + 0.5) * map_['step']
    y = lambda j: map_['from'][1] - (j + 0.5) * map_['step']
    rows = [map_['below'][k:k + map_['columns']] for k in range(0, len(map_['below']), map_['columns'])]
    at = lambda px, py: rows[min(range(len(rows)), key=lambda j: abs(y(j) - py))][min(range(map_['columns']), key=lambda i: abs(x(i) - px))]
    assert at(25.5, 20) is None and at(25.5, 5) is not None
    assert at(54, 12) < at(30, 5) < at(20, 5) < at(6, 10)
    through = [map_['amps_per_mm'][j * map_['columns'] + min(range(map_['columns']), key=lambda i: abs(x(i) - 25.5))] for j in range(len(rows))]
    # The picture has the size of the current, and some of it flows round the end of the slot.
    assert 7.4 < sum(v for v in through if v) * map_['step'] < 8.6
    assert 0 < data['warmest']['kelvin'] < 10 and data['warmest']['watts'] < 0.5


@real
def test_the_example_lamp_finds_its_own_places(tmp_path, capsys):
    lamp = BOARDS.parents[3] / 'examples' / 'boards' / 'lamp.mir'
    assert cli.main(['board', str(lamp), '--no-solid', '--no-view', '--out', str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert 'every pin is joined' in said and '19.23 mA' in said


@real
def test_the_example_heater_carries_its_current_in_areas(tmp_path, capsys):
    heater = BOARDS.parents[3] / 'examples' / 'boards' / 'heater.mir'
    assert cli.main(['board', str(heater), '--no-solid', '--no-view', '--out', str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert 'every pin is joined' in said and 'VCC covers' in said and 'GND on B.Cu' in said and '1.212 A' in said
    [folder] = tmp_path.iterdir()
    copper = data_of(folder)['look']['copper']
    assert all(any(p['of'] == 'fill' for p in layer['pieces']) for layer in copper)


@real
@pytest.mark.parametrize('name', ['light', 'filter', 'regulator', 'dimmer'])
def test_a_board_and_the_kicad_files_made_of_it_are_the_same_board(tmp_path, capsys, name):
    assert cli.main(['board', str(BOARDS / f'{name}.mir'), '--no-solid', '--no-view', '--out', str(tmp_path / 'a')]) == 0
    [first] = (tmp_path / 'a').iterdir()
    assert cli.main(['board', str(first / 'kicad'), '--no-solid', '--no-view', '--out', str(tmp_path / 'b')]) == 0, capsys.readouterr().out
    [second] = (tmp_path / 'b').iterdir()
    one, two = data_of(first), data_of(second)
    assert one['look'] == two['look'] and not one['faults'] and not two['faults']
    assert {n['name']: n['volts'] for n in one['nets'] if 'volts' in n} == {n['name']: n['volts'] for n in two['nets'] if 'volts' in n} if one['tested'] and two['tested'] else True
