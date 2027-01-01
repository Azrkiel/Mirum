"""Reverie 0.11 in the terminal: lines with names, tables of answers, components, and two builds compared. No CAD kernel."""
import copy
import json
import re

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, build, cli, reverie, steps, worker
from mirum_terminal.shapes import SizeError
from mirum_terminal.steps import Design, EditError, change

TRAY = (reverie.DESIGNS.parents[1] / 'examples/shapes/cable-tray.mir').read_bytes()
NAMED = re.sub(rb'component hole.*?\n}\n', b'', re.sub(rb'  use hole.*?}\n', b'', TRAY), flags=re.S)  # the same without components
LIP = b'''language mirum "0.5";
design lip {
  let wall = 1 mm;
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "u", 40 mm, "horizontal"], ["line", "vertical", "v", 20 mm],
    ["line", "horizontal", "u", 0 mm], ["close"]]; }
  extrude plate { profile = s; distance = 10 mm; }
  shell cup { target = plate; remove = plate.side_3; thickness = wall; }
  fillet round { target = cup; edges = plate.side_edge_3; radius = 0.2 mm; }
}
'''


@pytest.fixture(autouse=True)
def own_table(monkeypatch):
    monkeypatch.setattr(reverie, '_given', None)
    monkeypatch.setattr(reverie, '_told', False)


def rows(source, name='s'):
    return next(f for f in Design(source).record()['steps'][name]['fields'] if f['type'] == 'outline')['rows']


def ends(source, sketch='s') -> dict:
    """{step: where the line of its numbered face ends, or where its corner is}."""
    lines = next(s for s in Design(source).ir.construction.steps if s.id == sketch).model_dump()['args']['segments']['items']
    out = {}
    for step in Design(source).ir.construction.steps:
        for field in ('remove', 'edges'):
            for ref in step.model_dump()['args'].get(field, {}).get('items', ()):
                if found := re.search(r'(side|edge)_(\d+)$', ref['target']):
                    place = slice(1, 3) if 'side_edge' in ref['target'] else slice(3, 5)
                    out[step.id] = tuple(round(v['value'], 6) for v in lines[int(found[2]) - 1]['items'][place])
    return out


def halved(all_rows, k):
    """What the page sends for "Split" on the first line."""
    return [*all_rows[:k], {'kind': 'line', 'u': {'how': 'to', 'text': '20 mm'}, 'v': {'how': 'to', 'text': '0 mm'}}, *all_rows[k:]]


# ------------------------------------------------------------------ the editor

def test_splitting_a_line_leaves_the_opening_and_the_rounding_where_they_were():
    """Before, the shell went from the back to the right side, and nothing said so."""
    made = change(LIP, {'do': 'outline', 'step': 's', 'rows': halved(rows(LIP), 1)}).source
    assert b'plate.side_4' in made and b'plate.side_edge_4' in made
    assert ends(made)['cup'] == ends(LIP)['cup'] == (0.0, 20.0) and ends(made)['round'] == ends(LIP)['round'] == (40.0, 20.0)
    # the corner is where the third line starts, so a split of that line leaves its number alone and moves the one of the face
    third = [*rows(LIP)[:3], {'kind': 'line', 'u': {'how': 'to', 'text': '20 mm'}, 'v': {'how': 'to', 'text': '20 mm'}}, *rows(LIP)[3:]]
    made = change(LIP, {'do': 'outline', 'step': 's', 'rows': third}).source
    assert b'plate.side_4' in made and b'plate.side_edge_3' in made and ends(made) == ends(LIP)


def test_taking_a_line_away_moves_the_numbers_back_or_names_what_uses_it():
    longer = change(LIP, {'do': 'outline', 'step': 's', 'rows': halved(rows(LIP), 1)}).source
    back = [r for k, r in enumerate(rows(longer)) if k != 1]
    assert ends(change(longer, {'do': 'outline', 'step': 's', 'rows': back}).source) == ends(LIP)
    for gone, user in ((3, 'Cup'), (2, 'Round')):
        with pytest.raises(EditError, match=f'^{user} uses a face or an edge'):
            change(LIP, {'do': 'outline', 'step': 's', 'rows': [r for k, r in enumerate(rows(LIP)) if k != gone]})
    with pytest.raises(EditError, match='uses a face or an edge'):
        change(LIP, {'do': 'outline', 'step': 's', 'rows': [{'kind': 'circle', 'u': {'text': '0'}, 'v': {'text': '0'}, 'r': {'text': '9'}}]})


@settings(max_examples=examples(60))
@given(st.data())
def test_whatever_is_put_in_or_taken_out_every_face_that_is_used_ends_where_it_did(data):
    source = LIP.replace(b'"u", 40 mm, "horizontal"', b'"u", 40 mm, "v", 0 mm').replace(b'"vertical", "v", 20 mm', b'"u", 40 mm, "v", 20 mm').replace(
        b'"horizontal", "u", 0 mm', b'"u", 0 mm, "v", 20 mm')  # places of their own, as the page writes them before it splits a line
    where = ends(source)
    for _ in range(4):
        now = rows(source)
        k = data.draw(st.integers(1, len(now) - 1))
        if data.draw(st.booleans()):
            u, v = data.draw(st.integers(41, 60)), data.draw(st.integers(1, 19))
            now.insert(k, {'kind': 'line', 'u': {'how': 'to', 'text': str(u)}, 'v': {'how': 'to', 'text': str(v)}})
        else:
            del now[k]
        try:
            made = change(source, {'do': 'outline', 'step': 's', 'rows': now}).source
        except EditError as exc:
            assert str(exc)
            continue
        assert ends(made) == where
        source = made


def test_a_line_keeps_its_name_and_a_picked_face_is_written_by_it():
    fields = Design(NAMED).record()['steps']['tray']['fields']
    assert fields[1]['refs'] == ['block.end_cap', 'block.side_3']  # what the page and the kernel know
    picked = change(NAMED, {'do': 'set', 'step': 'tray', 'field': 'remove', 'text': ['block.end_cap', 'block.side_4']}).source
    assert b'remove = [block.end_cap, block.side.left];' in picked
    split = change(NAMED, {'do': 'outline', 'step': 'outline', 'rows': halved(rows(NAMED, 'outline'), 1)}).source
    assert b'back: ["line"' in split and b'block.side.back' in split and ends(split, 'outline')['tray'] == ends(NAMED, 'outline')['tray']
    with pytest.raises(EditError, match='^Tray uses'):
        change(NAMED, {'do': 'outline', 'step': 'outline', 'rows': [r for r in rows(NAMED, 'outline') if r['name'] != 'back']})
    assert change(NAMED, {'do': 'outline', 'step': 'outline', 'rows': rows(NAMED, 'outline')}).source == NAMED


@pytest.mark.parametrize('was', [[0, 1, 1, 3, 4], [0, 1, 9, 3, 4], [0, 1, -1, 3, 4], [0, 1, '2', 3, 4], [0, 1, True, 3, 4]], ids=range(5))
def test_a_page_that_says_nonsense_about_its_lines_changes_nothing(was):
    now = [{**r, 'was': w} for r, w in zip(copy.deepcopy(rows(LIP)), was)]
    with pytest.raises(EditError):
        change(LIP, {'do': 'outline', 'step': 's', 'rows': now})


def test_a_question_can_stand_in_a_formula_and_new_sizes_go_below_it():
    asked = NAMED.replace(b'ask plastic', b'ask gap: length = "gap";\n  ask plastic')
    reverie.use_answers({'schema': 'mirum_answers_v0_1', 'name': 't', 'answers': {'length': {'gap': '3 mm'}, 'density': {'petg': '1270 kg_per_m3'}}})
    made = change(asked, {'do': 'set', 'step': 'block', 'field': 'distance', 'text': 'gap * 10', 'own': True}).source
    assert next(f for f in Design(made).record()['steps']['block']['fields'] if f['name'] == 'distance')['worth'] == '30 mm'
    assert Design(change(made, {'do': 'new size', 'name': 'twice', 'text': 'gap * 2'}).source).record()['sizes'][-1]['worth'] == '6 mm'
    with pytest.raises(EditError, match='means something'):
        change(made, {'do': 'rename', 'name': 'wall', 'to': 'ask'})


# ------------------------------------------------------------------ tables of answers

def table(folder, density='1000 kg_per_m3', name='answers.json'):
    (folder / name).write_text(json.dumps({'schema': 'mirum_answers_v0_1', 'name': 'Mine', 'answers': {'density': {'petg': density}}}))
    return folder / name


def test_mirum_answers_with_its_own_densities_and_never_guesses():
    assert reverie.compile_design(TRAY).asked == ({'name': 'plastic', 'type': 'density', 'what': 'petg', 'answer': '1270 kg_per_m3'},)
    for what, answer in ((b'stainless steel', '7900 kg_per_m3'), (b'stainless_steel', '7900 kg_per_m3'), (b'aluminium', '2700 kg_per_m3')):
        assert reverie.compile_design(TRAY.replace(b'"petg"', b'"' + what + b'"')).asked[0]['answer'] == answer
    with pytest.raises(reverie.DesignError, match='unobtainium.*MEL-C047'):  # the older table behind this takes aluminium for it
        reverie.compile_design(TRAY.replace(b'"petg"', b'"unobtainium"'))


def test_a_table_that_was_given_answers_and_goes_along_with_the_build(monkeypatch, tmp_path, capsys):
    jobs = []
    monkeypatch.setattr(build, 'converse', lambda worker, job, **_: (jobs.append(job), ({'failed': 'enough'}, False))[1])
    (tmp_path / 'tray.mir').write_bytes(TRAY)
    assert cli.main(['build', str(tmp_path / 'tray.mir'), '--answers', str(table(tmp_path, name='mine.json')), '--out', str(tmp_path / 'out'), '--no-view']) == 1
    assert jobs[0]['answers']['answers'] == {'density': {'petg': '1000 kg_per_m3'}}
    monkeypatch.setattr(worker, '_reverie', lambda *_: (_ for _ in ()).throw(RuntimeError(reverie.answers().name)))  # the worker takes it from the job
    reverie.use_answers(None)
    with pytest.raises(RuntimeError, match='Mine'):
        worker.run({**jobs[0], 'out': str(tmp_path)}, lambda text: None)
    capsys.readouterr()
    for wrong, says in (('missing.json', 'Cannot read'), ('tray.mir', 'is a JSON file')):
        assert cli.main(['build', str(tmp_path / 'tray.mir'), '--answers', str(tmp_path / wrong)]) == 1
        assert says in capsys.readouterr().err


def test_a_part_keeps_its_table_and_another_part_does_not_get_it(tmp_path):
    for name in ('one', 'two'):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'tray.mir').write_bytes(TRAY)
    table(tmp_path / 'one')

    def answered(name):
        shape = reverie.from_file(tmp_path / name / 'tray.mir')
        return shape, reverie.compile_design(TRAY).asked[0]['answer']
    first, said = answered('one')
    assert said == '1000 kg_per_m3' and answered('two')[1] == '1270 kg_per_m3'
    first.spec({'wall': 4.0})  # built later, after the other one was opened
    assert reverie.answers().name == 'Mine'
    reverie.read_answers(table(tmp_path, '5 g_per_cm3', 'named.json'))
    assert answered('one')[1] == answered('two')[1] == '5 g_per_cm3'  # the one that the person names comes first


# ------------------------------------------------------------------ components

def test_a_design_with_components_can_be_built_but_not_opened_in_the_editor():
    assert len(reverie.compile_design(TRAY).ir.construction.steps) == 18
    assert steps.listed(TRAY)[-1] == [0, 'Right screw', 'Hole', ''] and len(steps.listed(TRAY)) == 6
    with pytest.raises(SizeError, match='uses components'):
        Design(TRAY)


def test_a_number_that_grows_inside_components_is_refused_before_it_is_worked_out():
    square = 'component COMPONENT(base: solid, by: number) {{ let a = by * by; let b = a * a; let c = b * b; let d = c * c; {} }}\n'
    deep = ''.join(square.format(body).replace('COMPONENT', f'grow_{k}') for k, body in enumerate(
        ['name body = base;', 'use grow_0 g { base = base; by = d; } name body = g.body;', 'use grow_1 g { base = base; by = d; } name body = g.body;']))
    source = ('language mirum "0.11";\n' + deep + 'design d { sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 5 mm]]; } '
              'extrude e { profile = s; distance = 1 mm; } use grow_2 g { base = e; by = 1.0000001; } }').encode()
    with pytest.raises(SizeError, match='too long to work out'):
        reverie.compile_design(source)


def test_an_assembly_places_a_part_with_named_lines_and_no_part_asks():
    part = re.sub(rb'  ask .*?\n|  require .*?\n', b'', NAMED).replace(b'design cable_tray {', b'part cable_tray {')
    whole = b'language mirum "0.5";\nassembly two { use part cable_tray = cable_tray; place one = cable_tray; place other = cable_tray { move = [0 mm, 0 mm, 100 mm]; } }\n'
    assert assembly.compile_model(assembly.make_model([whole, part])).placed == 2
    with pytest.raises(SizeError, match='MEL-C048'):
        assembly.compile_model(assembly.make_model([whole, NAMED.replace(b'design cable_tray {', b'part cable_tray {')]))


# ------------------------------------------------------------------ two builds compared

def saved(folder, source, volume, step):
    reverie.use_backend()
    from engineering.program.run_record import run_record
    folder.mkdir()
    made = reverie.compile_design(source)
    record = run_record(made, source, measured={'volume': volume, 'bbox': [0, 0, 0, 80, 50, 30]}, step_sha256=step, environment={'mirum': 'mirum 0.1.0'},
                        predicates=[{'id': 'require.mass_max', 'state': 'passed' if volume < 30000 else 'failed', 'value': volume * 1.27e-6}])
    worker._write_json(folder / 'run.json', record)
    return str(folder)


def test_compare_names_the_size_that_was_changed_and_what_it_did(tmp_path, capsys):
    a, b = saved(tmp_path / 'a', TRAY, 26000.0, 'a'), saved(tmp_path / 'b', TRAY.replace(b'wall = 3 mm', b'wall = 4 mm'), 33800.0, 'b')
    c = saved(tmp_path / 'c', TRAY, 26001.0, 'c')
    assert cli.main(['compare', a, b]) == 1
    said = capsys.readouterr().out
    assert 'volume: 26,000 -> 33,800  (30%)' in said and 'require.mass_max: passed -> failed' in said and 'size wall: 3 mm -> 4 mm' in said
    assert 'step tray.thickness: 3 mm -> 4 mm' in said and 'not in these records' not in said
    assert cli.main(['compare', a, a]) == 0 and 'byte for byte' in capsys.readouterr().out
    assert cli.main(['compare', a, c]) == 1 and 'not in these records' in capsys.readouterr().out
    assert cli.main(['compare', a, f'{c}/run.json', '--accept', '0.1%']) == 0 and 'No result moved by more than 0.1%' in capsys.readouterr().out


def test_what_cannot_be_compared_gets_one_plain_line(tmp_path, capsys):
    a = saved(tmp_path / 'a', TRAY, 26000.0, 'a')
    (tmp_path / 'bad').mkdir()
    (tmp_path / 'bad' / 'run.json').write_text('{}')
    for argv, says in (([a, str(tmp_path / 'none')], 'There is no run.json'), ([a, str(tmp_path / 'bad')], 'cannot be used'), ([a, a, '--accept', 'much'], 'percentage'),
                       ([a, a, '--accept', '101%'], 'percentage')):
        assert cli.main(['compare', *argv]) == 1
        err = capsys.readouterr().err
        assert says in err and err.count('\n') == 1
