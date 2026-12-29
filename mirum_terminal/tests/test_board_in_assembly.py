"""Circuit boards inside assemblies: how they are found, kept, counted, made again and checked. The circuit engine is a stand-in
that draws LOOK; the last tests build bodies, and with MIRUM_CIRCUIT_ENGINE set the example runs the real one."""
import csv
import json
import re
import shutil
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import adding, assembly, build, circuits, cli, editor, placing, reverie, shapes
from mirum_terminal.assembly import BoardRecord, Model
from mirum_terminal.circuits import board, mount, solid
from mirum_terminal.shapes import SizeError
from mirum_terminal.steps import EditError
from mirum_terminal.tests import test_assembly
from mirum_terminal.tests.test_assembly import placed
from mirum_terminal.tests.test_assembly_cad import _measured, failed, make
from mirum_terminal.tests.test_board import LIGHT, Pretend, made, report, signals
from mirum_terminal.tests.test_board_logic import LOOK
from mirum_terminal.tests.test_circuits import real

EXAMPLES = Path(circuits.__file__).parents[2] / 'examples'
CASE = EXAMPLES / 'assemblies' / 'lamp-case' / 'lamp-case.mir'
# LOOK has one plain round hole that is a slot; a board that is screwed down has a round one
SCREWED = {**LOOK, 'holes': [*LOOK['holes'], {'at': [35, 15], 'width': 3.2, 'plated': False, 'via': False}], 'origin': [100, 120]}


def block(name, **more) -> str:
    return test_assembly.block(name, **more).decode()


def top(*items, light=False, **more) -> str:
    """``light``: the board is among the things that can be placed."""
    return test_assembly.top(*items, **more).decode().replace('{', '{\n  use assembly light = light;' if light else '{', 1)


def at(model, name) -> tuple:
    return tuple(float(v) for v in placed(model, name))


@pytest.fixture
def engine(monkeypatch):
    """The stand-in, which counts how often it is asked for a board."""
    pretend = Pretend(make=made(), board=report(look=SCREWED), circuit=signals({'x': [0], 'I(D1)': [0.011], 'V(A)-V(GND)': [1.5]}))
    monkeypatch.setattr(board, 'find_engine', lambda say: b'')
    monkeypatch.setattr(board, 'Engine', lambda module: pretend)
    pretend.looks = lambda: sum(a.get('look', False) for a in pretend.asked)
    return pretend


def holder(*more) -> str:
    """The text of an assembly with a block and the board on top of it."""
    return top('place foot = block_shape;', 'place light_board = light { attach = [under_hole_1, foot.top]; }', *more, light=True)


@pytest.fixture
def folder(tmp_path):
    """An assembly written by hand, with a part and the source of its board beside it."""
    (tmp_path / 'stack.mir').write_bytes(holder().encode())
    (tmp_path / 'block.mir').write_bytes(block('block').encode())
    (tmp_path / 'light.mir').write_bytes(LIGHT.encode())
    return tmp_path


def save(model, into: Path, stem='stack') -> Path:
    for path, text in assembly.files(assembly.compile_model(model), stem).items():
        (into / path).parent.mkdir(parents=True, exist_ok=True)
        (into / path).write_bytes(text)
    return into / f'{stem}.mir'


def alone(name='light', look=SCREWED, checks=(('rules', 'passed', 'no fault'),)) -> Model:
    """The solid of a board with a record, made without any engine."""
    model, notes = solid.model(name, look)
    record = {'title': name, 'engine': '1', 'source': None, 'file': None, 'sha256': '0' * 64, 'size': [*look['size'], look['thickness']], 'parts': len(look['parts']),
              'checks': [{'text': t, 'verdict': v, 'says': s} for t, v, s in checks], 'notes': notes}
    return Model(model.units, ((model.root, BoardRecord.of(record)),))


def with_boards(source: str, *boards, parts=()) -> Model:
    units = {assembly.head(s.encode())[1]: s.encode() for s in (source, *parts)}
    for b in boards:
        units |= dict(b.units)
    return Model(tuple(units.items()), tuple(r for b in boards for r in b.boards))


# ------------------------------------------------------------------ finding and keeping them

def test_a_board_that_an_assembly_names_is_made_from_the_source_beside_it(engine, folder):
    model, notes = assembly.load(folder / 'stack.mir')
    assert engine.looks() == 1 and not notes
    assert [n for n, _ in model.boards] == ['light'] and [n for n, _ in model.own] == ['stack', 'block']
    record = model.boards[0][1].record()
    assert model.boards[0][1].good and record['source'] == LIGHT and record['size'] == [40, 20, 1.6]
    assert record['file'].endswith('light.mir') and [c['says'] for c in record['checks']] == ['11 mA', '1.5 V', 'no fault', 'It works.']
    compiled = assembly.compile_model(model)
    assert assembly.parts_list(compiled) == [('light', 1), ('block', 1)] and compiled.things == 2 and compiled.placed == 4
    # its hole stands on the block, which is 10 mm high
    assert at(model, 'light_board') == (-35, -15, 10)


@pytest.mark.parametrize('where', ['light.kicad_pcb', 'light/light.kicad_pcb', 'boards/light.kicad_pcb', 'boards/light/light.mir', 'light/light.mir'])
def test_a_board_is_found_in_a_folder_of_its_own_and_from_kicad(engine, folder, where):
    (folder / 'light.mir').unlink()
    (folder / where).parent.mkdir(parents=True, exist_ok=True)
    (folder / where).write_bytes((LIGHT if where.endswith('.mir') else '(kicad_pcb)').encode())
    (folder / where).with_suffix('.kicad_sch').write_text('(kicad_sch)')
    model, _ = assembly.load(folder / 'stack.mir')
    assert model.boards[0][0] == 'light' and model.boards[0][1].record()['file'].endswith(where.rpartition('/')[2])


def test_a_saved_assembly_keeps_its_boards_and_needs_no_engine_again(engine, folder, tmp_path_factory):
    model, _ = assembly.load(folder / 'stack.mir')
    first = save(model, tmp_path_factory.mktemp('one'))
    assert sorted(p.name for p in (first.parent / 'boards' / 'light').iterdir())[:2] == ['board.json', 'capacitor-x.mir']
    moved = tmp_path_factory.mktemp('two') / 'elsewhere'
    shutil.move(first.parent, moved)
    shutil.rmtree(folder)
    again, notes = assembly.load(moved / 'stack.mir')
    assert engine.looks() == 1 and not notes
    assert assembly.compile_model(again).hashes == assembly.compile_model(model).hashes and again.boards == model.boards
    one = tmp_path_factory.mktemp('three') / 'kept.mir'
    one.write_bytes(assembly.one_file(model))
    kept, notes = assembly.load(one)
    assert engine.looks() == 1 and not notes and kept.boards == model.boards and sorted(kept.units) == sorted(again.units)


def test_line_ends_of_windows_change_nothing_about_a_board(engine, folder, tmp_path):
    for name in ('stack', 'block', 'light'):
        file = folder / f'{name}.mir'
        file.write_bytes(file.read_bytes().replace(b'\n', b'\r\n'))
    model, _ = assembly.load(folder / 'stack.mir')
    one = tmp_path / 'kept.mir'
    one.write_bytes(assembly.one_file(model))
    kept, notes = assembly.load(one)
    assert engine.looks() == 1 and not notes and kept.boards == model.boards and assembly.compile_model(kept).placed == assembly.compile_model(model).placed
    assert [(n, s.split()) for n, s in sorted(kept.units)] == [(n, s.split()) for n, s in sorted(model.units)]


def test_a_board_is_made_again_when_its_saved_source_was_changed(engine, folder, tmp_path_factory):
    into = save(assembly.load(folder / 'stack.mir')[0], tmp_path_factory.mktemp('one'))
    source = into.parent / 'boards' / 'light' / 'light-source.mir'
    source.write_text(LIGHT.replace('\n', '\r\n'), encoding='utf-8', newline='')  # an editor that only changes the line ends
    assembly.load(into)
    assert engine.looks() == 1
    engine.answers['board'] = report(look={**SCREWED, 'thickness': 2.0})
    source.write_bytes((f'// thicker\n{LIGHT}').encode())
    model, notes = assembly.load(into)
    assert engine.looks() == 2 and any('was changed after Mirum saved it' in n for n in notes)
    assert model.boards[0][1].record()['size'][2] == 2.0 and model.boards[0][1].record()['source'].startswith('// thicker')


def test_what_was_found_out_counts_for_that_solid_only(folder, tmp_path):
    into = save(with_boards(holder(), alone(), parts=[block('block')]), tmp_path / 'saved')
    solid_ = into.parent / 'boards' / 'light' / 'light-plate.mir'
    solid_.write_text(solid_.read_text().replace('1.6 mm', '1.7 mm'))
    model, notes = assembly.load(into)
    assert not model.boards and any('its checks no longer count' in n for n in notes)
    (into.parent / 'boards' / 'light' / 'board.json').write_text('[1, 2')
    model, notes = assembly.load(into)
    assert not model.boards and any('cannot be read' in n for n in notes)


def test_without_the_engine_one_line_says_what_is_missing(folder, monkeypatch, capsys):
    def gone(say):
        raise build.BuildError('The circuit engine cannot be downloaded, because there is no network')
    monkeypatch.setattr(board, 'find_engine', gone)
    with pytest.raises(SizeError, match='there is no network'):
        assembly.load(folder / 'stack.mir')
    assert cli.main(['build', str(folder / 'stack.mir'), '--no-view', '--out', str(folder / 'out')]) != 0
    said = capsys.readouterr()
    assert 'there is no network' in said.out + said.err and 'Traceback' not in said.err and not (folder / 'out').exists()


def test_a_slip_in_a_board_is_told_with_its_line(folder, engine):
    (folder / 'light.mir').write_text(LIGHT.replace('resistor', 'resistr', 1), encoding='utf-8')
    with pytest.raises(SizeError, match=r'line \d+'):
        assembly.load(folder / 'stack.mir')
    assert not engine.asked


def test_boards_share_no_sizes_with_the_case_and_do_not_fill_it_up(monkeypatch):
    source = holder('place second = light { move = [0 mm, 0 mm, 50 mm]; }')
    model = with_boards(source, alone(), parts=[block('block', extra='let thickness = 3 mm;')])
    assert not any('light' in s.key for s in assembly.sizes(model)) and not assembly.disagreements(model)
    assembly.compile_model.cache_clear()
    monkeypatch.setattr(assembly, 'MAX_DESIGNS', 3)
    monkeypatch.setattr(assembly, 'MAX_PLACED', 3)
    assert assembly.compile_model(model).things == 3 and assembly.compile_model(model).placed == 7
    monkeypatch.setattr(assembly, 'MAX_BUILT', (400, 6))
    assembly.compile_model.cache_clear()
    with pytest.raises(SizeError, match='with everything on its circuit boards'):
        assembly.compile_model(model)


# ------------------------------------------------------------------ designs under one roof

@settings(max_examples=examples(40), deadline=None)
@given(st.lists(st.tuples(st.sampled_from(['block', 'post', 'lid']), st.integers(1, 3)), min_size=1, max_size=5), st.booleans())
def test_joining_keeps_every_design_and_never_two_under_one_name(others, twice):
    here = with_boards(holder(), alone(), parts=[block('block')])
    for name, size in others * (1 + twice):
        other = with_boards(top(f'place it = {name}_shape;', uses=(name,), name='pair'), parts=[block(name, size=size)])
        before = here
        here, root = assembly.joined(here, other)
        assert dict(before.units).items() <= dict(here.units).items() and len({n for n, _ in here.units}) == len(here.units)
        inside = here.sources[assembly._imports(assembly._parse(here.sources[root]))[0].target]
        same = lambda s: b' '.join(s.split()).split(b'{', 1)[1]
        assert same(inside) == same(block(name, size=size).encode())
        assert len(here.boards) == 1
    assert len(here.units) == len(alone().units) + 2 + 2 * len(set(others))  # and nothing is there twice


def test_two_boards_of_one_shape_that_do_different_things_stay_two():
    here = with_boards(holder(), alone(), parts=[block('block')])
    same, name = assembly.joined(here, alone())
    assert name == 'light' and same == here
    other, name = assembly.joined(here, alone(checks=[('rules', 'failed', '1 fault')]))
    assert name == 'light_2' and [b.good for _, b in other.boards] == [True, False]
    assert len(other.units) == len(here.units) + 1  # only the board itself; what lies on it is the same


# ------------------------------------------------------------------ adding and changing in the editor

@pytest.fixture
def session(engine, folder):
    (folder / 'made').mkdir()
    s = editor.Session(editor.open_design(str(folder / 'stack.mir'), folder / 'made'), folder / 'made')
    yield s
    s.engine.close()


def add(s, path, **more):
    return s.add({'number': s.number, 'path': str(path), 'spot': [0, 0, 20], **more})


def test_the_editor_shows_a_board_as_one_thing_with_its_checks(session):
    state = session.state()
    light = {d['name']: d for d in state['model']['designs']}
    assert list(light) == ['stack', 'light', 'block'] and light['light']['count'] == 1 and light['block']['board'] is None
    assert light['light']['board']['good'] and light['light']['board']['source'] == LIGHT and state['model']['things'] == 2
    refused = session.edit({'number': session.number, 'do': 'open', 'design': 'light'})
    assert 'made from its own file' in refused['refused'] and session.unit == 'stack'
    with pytest.raises(EditError, match='made from its own file'):
        placing.change(session.source, 'light_plate', {'do': 'code', 'text': ''})
    with pytest.raises(EditError, match='Place the board'):
        placing.change(session.source, 'stack', {'do': 'place', 'design': 'light_plate'})


def test_parts_assemblies_and_boards_come_in_from_files(session, engine, folder, tmp_path_factory):
    away = tmp_path_factory.mktemp('away')
    (away / 'plane.kicad_pcb').write_text('(kicad_pcb)')
    (away / 'block.mir').write_text(block('block', size=5))
    save(with_boards(top('place a = block_shape;', name='inner'), parts=[block('block')]), away / 'inner', 'inner')
    for path, unit in ((away / 'plane.kicad_pcb', 'plane'), (away / 'block.mir', 'block_2'), (away / 'inner', 'inner'), ('motor-housing', 'motor_housing')):
        reply = add(session, path)
        assert 'refused' not in reply, reply
        assert reply['state']['undo'].startswith('Added ') and unit in session.source.sources
        now = placing.Placing(session.source, 'stack')
        assert now.design_of(reply['state']['show']) == unit and at(session.source, reply['state']['show']) == (0, 0, 20)
    assert [n for n, _ in session.source.boards] == ['light', 'plane']
    count = len(session.source.units)
    assert 'refused' not in add(session, away / 'block.mir') and len(session.source.units) == count  # the same part, placed once more
    assert len(session.edit({'number': session.number, 'do': 'undo'})['state']['assembly']['placed']) == 6


@pytest.mark.parametrize('path, says', [
    ('', 'Say which file'), ('/nowhere/at/all.mir', 'no file or folder'), ('by code', 'fixed code'), ('gear.stl', 'cannot be placed'), ('gear.step', 'end of the file is missing'), ('empty', 'no design in'),
    ('needs.mir', '"require" block'), ('two', '2 designs'), ('broken.mir', 'line')])
def test_what_cannot_be_added_is_refused_in_words(session, tmp_path_factory, path, says):
    away = tmp_path_factory.mktemp('away')
    (away / 'gear.stl').write_text('solid gear')
    (away / 'gear.step').write_text('ISO-10303-21;')  # as a download that stopped leaves it
    (away / 'empty').mkdir()
    (away / 'two').mkdir()
    for n in ('a', 'b'):
        (away / 'two' / f'{n}.mir').write_text(block(n))
    old = reverie.DESIGNS.joinpath('motor-housing.mir').read_text(encoding='utf-8')
    at = old.index('{', old.index('design ')) + 1
    (away / 'needs.mir').write_text(old[:at] + '\n  require { mass_max = 5 kg; density = 2700 kg_per_m3; }\n' + old[at:], encoding='utf-8')
    (away / 'broken.mir').write_text(block('block').replace('extrude', 'extrud'))
    before = session.source
    if path == 'by code':
        path = next(c.id for c in shapes.catalog() if not isinstance(c.spec({}), (bytes, Model)))
    elif path and not path.startswith('/'):
        path = away / path
    with pytest.raises(SizeError, match=says):
        add(session, path)
    assert session.source is before and session.progress == ''


def test_an_edit_from_the_page_never_brings_a_file_in(session):
    for asked in ({'do': 'add', 'found': '/etc/hostname'}, {'do': 'add', 'path': 'x'}, {'do': 'make again', 'board': 'light', 'found': ['x']}):
        assert session.edit({'number': session.number, **asked})['refused']


def test_a_board_is_made_again_from_its_file(session, engine, folder):
    again = lambda: session.add({'number': session.number, 'board': 'light'})
    before = session.source
    assert 'refused' not in again() and session.source == before and not session.unsaved  # nothing changed in the file
    engine.answers['board'] = report(look={**SCREWED, 'thickness': 2.4, 'parts': LOOK['parts'][:1]})
    reply = again()
    assert reply['state']['undo'] == 'Made Light again'
    light = next(d for d in reply['state']['model']['designs'] if d['name'] == 'light')
    assert light['board']['size'][2] == 2.4 and len(session.source.on_board) < len(before.on_board)
    assert at(session.source, 'light_board') == (-35, -15, 10)  # and it stands where it stood
    # A board whose hole is gone cannot take the place of one that stands on it.
    engine.answers['board'] = report(look={**SCREWED, 'holes': []})
    kept = session.source
    assert again()['refused'] and session.source == kept
    (folder / 'light.mir').unlink()
    with pytest.raises(SizeError, match='not there any more'):
        again()
    assert session.add({'number': session.number, 'board': 'block'})['refused']
    assert 'another window' in session.add({'number': -1, 'path': 'x'})['refused']


def test_the_list_of_what_can_be_added(tmp_path):
    save(with_boards(top('place a = block_shape;'), parts=[block('block')]), tmp_path / 'stack-2026-01-01-000000')
    (tmp_path / 'lamp-2026-01-01-000000').mkdir()
    (tmp_path / 'lamp-2026-01-01-000000' / 'light.mir').write_bytes(LIGHT.encode())
    (tmp_path / 'one-2026-01-01-000000').mkdir()
    (tmp_path / 'one-2026-01-01-000000' / 'one.mir').write_text(block('one'))
    (tmp_path / '.half').mkdir()
    (tmp_path / '.half' / 'x.mir').write_text(block('x'))
    found = [(o['title'], o['kind']) for o in adding.offers(tmp_path) if o['when'] is not None]
    assert sorted(found) == [('Light', 'circuit board'), ('One', 'part'), ('Stack', 'assembly')]
    ready = [o['path'] for o in adding.offers(tmp_path / 'not there')]
    assert 'motor-housing' in ready and 'laptop-enclosure' in ready


def test_every_ready_made_part_with_steps_can_be_added(tmp_path):
    for offer in adding.offers(tmp_path):
        model = adding.find(offer['path'], tmp_path)
        if offer['kind'] == 'part':
            (name, source), = model.units
            assert assembly.head(source) == ('part', name)


# ------------------------------------------------------------------ built for real

def test_a_board_and_its_case_are_built_checked_and_saved_together(tmp_path):
    model = with_boards(holder('check no_interference;'), alone(), parts=[block('block')])
    folder, result = make(model, tmp_path, 'stack')
    names = [c['name'] for c in result['checks']]
    assert not failed(result) and 'Light circuit board: no fault' in names and 'All 2 parts are in the file, each where the design puts it' in names
    import cadquery as cq
    assert len(cq.importers.importStep(str(folder / 'stack.step')).solids().vals()) == 4
    whole = cq.importers.importStep(str(folder / 'parts' / 'light.step'))
    with open(folder / 'parts-list.csv', encoding='utf-8', newline='') as handle:
        rows = list(csv.DictReader(handle))
    assert [r['part'] for r in rows] == ['Block', 'Light circuit board'] and rows[1]['quantity'] == '1'
    box = whole.val().BoundingBox()
    assert [float(rows[1][k]) for k in ('length x (mm)', 'width y (mm)', 'height z (mm)')] == pytest.approx([box.xlen, box.ylen, box.zlen], abs=0.006)
    assert float(rows[1]['volume of one (cm3)']) == pytest.approx(sum(s.Volume() for s in whole.solids().vals()) / 1000, abs=6e-4)
    view = json.JSONDecoder().raw_decode((page := (folder / 'view.html').read_text(encoding='utf-8')), page.index('const data = ') + len('const data = '))[0]
    assert [p['name'] for p in view['placed']] == ['Foot', 'Light board', 'Light board', 'Light board']
    assert [p.get('board', False) for p in view['placed']] == [False, True, True, True]
    assert assembly.load(folder / 'stack.mir')[0].boards == model.boards


@pytest.mark.parametrize('checks, says', [
    ([('rules', 'failed', '2 faults')], 'Light circuit board: rules does not hold (2 faults)'),
    ([('rules', 'passed', 'no fault'), ('works', 'undecided', 'its circuit was not simulated')], 'Light circuit board: works could not be decided (its circuit was not simulated)')])
def test_a_board_that_does_not_hold_fails_the_assembly(tmp_path, checks, says):
    _, result = make(with_boards(holder(), alone(checks=checks), parts=[block('block')]), tmp_path, 'stack')
    assert failed(result) == [says]


CROWDED = {**SCREWED, 'parts': [LOOK['parts'][0], {**LOOK['parts'][0], 'name': 'R2', 'at': [6, 5], 'corners': [[5, 4], [7, 4], [7, 5], [5, 5]]}]}


@pytest.mark.parametrize('asked', [True, False])
def test_blocks_that_overlap_on_one_board_count_only_when_asked(tmp_path, asked):
    model = with_boards(holder(*(['check no_interference;'] if asked else [])), alone(look=CROWDED), parts=[block('block')])
    _, result = make(model, tmp_path, 'stack')
    assert bool(failed(result)) == asked
    said = failed(result) if asked else [n for n in result['notes'] if 'overlap' in n]
    assert 'Light board: R1 and Light board: R2' in said[0].replace(' overlap', '')


@pytest.fixture(scope='module')
def measuring():
    made = editor.Engine()
    yield made
    made.close()


@settings(max_examples=examples(15), deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(which=st.sampled_from(['Board', 'R1', 'C1']), quarter=st.integers(0, 3), into=st.floats(.05, .3))
def test_a_part_that_reaches_into_a_board_is_found_and_named(measuring, which, quarter, into):
    """A pin put into something on the board is found with the names of both and the room that they share. Lifted off, it is not."""
    # the middle of each body, from the corner of the board: C1 is round and lies under it
    x, y, z = {'Board': (20, 15, 1.6), 'R1': (5, 4.5, 2.6), 'C1': (9, 9, -1)}[which]
    if which == 'C1':
        z = -min(1.0, solid.ASSUMED)
    x, y = [(x, y), (-y, x), (-x, -y), (y, -x)][quarter]
    side, high = .5, 30
    model = lambda start: with_boards(top(  # noqa: E731
        f'place light_board = light {{ turn = [["Z", {90 * quarter} deg]]; }}', f'place pin_1 = pin_shape {{ move = [{x} mm, {y} mm, {start:.9f} mm]; }}',
        uses=('pin',), light=True), alone(), parts=[block('pin', size=side, height=high)])

    def overlaps(start):
        while not (found := measuring.assembly(model(start), 'stack', measure=True)['measured'])['done']:
            pass
        return found['overlaps']
    reaches, off = (z - into, z + .1) if which != 'C1' else (z + into - high, z - .1 - high)
    found, = overlaps(reaches)
    assert sorted(found['parts']) == [f'Light board: {which}', 'Pin 1'] and sorted(found['placed']) == ['light_board', 'pin_1']
    assert found['volume'] == pytest.approx(side * side * into, rel=1e-6)
    assert overlaps(off) == []


@settings(max_examples=examples(10), deadline=None)
@given(hole=st.tuples(st.integers(4, 36), st.integers(4, 16)), quarter=st.integers(0, 3), foot=st.tuples(st.integers(-50, 50), st.integers(-50, 50)), high=st.integers(1, 40))
def test_a_board_stands_with_its_hole_on_the_post(hole, quarter, foot, high):
    look = {**SCREWED, 'holes': [{'at': list(hole), 'width': 3, 'plated': False, 'via': False}]}
    source = top(f'place foot = block_shape {{ move = [{foot[0]} mm, {foot[1]} mm, 0 mm]; }}',
                 f'place light_board = light {{ turn = [["Z", {90 * quarter} deg]]; attach = [under_hole_1, foot.top]; }}', light=True)
    model = with_boards(source, alone(look=look), parts=[block('block', height=high)])
    x, y = hole
    turned = [(x, y), (-y, x), (-x, -y), (y, -x)][quarter]
    assert at(model, 'light_board') == pytest.approx((foot[0] - turned[0], foot[1] - turned[1], high), abs=1e-6)


@pytest.mark.parametrize('kind', ['.mir', '.kicad_pcb'])
def test_the_folder_of_a_finished_board_is_added_without_the_engine(engine, folder, monkeypatch, capsys, kind):
    if kind == '.kicad_pcb':
        (folder / 'light.mir').unlink()
        (folder / 'light.kicad_pcb').write_text('(kicad_pcb)')
    assert cli.main(['board', str(folder / f'light{kind}'), '--no-view', '--out', str(folder / 'made')]) == 0, capsys.readouterr()
    monkeypatch.setattr(board, 'find_engine', lambda say: pytest.fail('it was asked for again'))
    made_, = (folder / 'made').iterdir()
    assert (made_ / 'board.json').is_file()
    model = adding.find(str(made_), folder)
    assert model.root == 'light' and model.boards[0][1].good and model.boards[0][1].record()['file'].endswith(f'light{kind}')
    assert (model.boards[0][1].record()['source'] == LIGHT) == (kind == '.mir')
    assert [o['kind'] for o in adding.offers(folder / 'made') if o['when']] == ['circuit board']


def test_the_editor_draws_a_board_in_its_case(session):
    session.source  # noqa: B018 - opened by the fixture
    look = session.look({})
    assert look['failed'] is None and len(look['model']['made_by']) == 4
    assert [m[0] for m in look['model']['made_by']] == ['foot', 'light_board', 'light_board', 'light_board']
    found = _measured(session)
    assert found['count'] == 0 and found['loose'] == []


@real
def test_the_lamp_in_its_case_is_right(tmp_path, capsys):
    assert (CASE.parent / 'lamp.mir').read_bytes() == (EXAMPLES / 'boards' / 'lamp.mir').read_bytes()
    assert cli.main(['build', str(CASE), '--no-view', '--out', str(tmp_path)]) == 0, capsys.readouterr()
    folder, = tmp_path.iterdir()
    assert 'Lamp circuit board: its 5 checks hold' in (folder / 'view.html').read_text(encoding='utf-8')
    assert adding.find(str(folder), tmp_path).boards


@pytest.mark.parametrize('page', ['editor.html', 'view.html'])
def test_no_two_things_on_a_page_have_the_same_id(page):
    text = (Path(cli.__file__).parent / page).read_text(encoding='utf-8')
    body, _, script = text.partition('<script')
    ids = re.findall(r'\bid="([^"]+)"', body)
    assert len(ids) == len(set(ids)), {i for i in ids if ids.count(i) > 1}
    made = set(re.findall(r'\bid: "([^"]+)"', script))
    assert not set(re.findall(r'\$\("([\w-]+)"\)', script)) - set(ids) - made
