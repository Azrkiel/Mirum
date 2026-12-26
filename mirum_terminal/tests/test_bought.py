"""Bought parts: STEP files of motors, bearings and the like in an assembly. The files are written by the CAD kernel here."""
import csv
import hashlib
import itertools
import json
import math
import os
import random
from concurrent.futures import ThreadPoolExecutor

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import adding, assembly, build, editor, solids
from mirum_terminal.assembly import Model, make_model
from mirum_terminal.shapes import SizeError
from mirum_terminal.tests.test_assembly import block

cq = pytest.importorskip('cadquery')
from mirum_terminal.tests import step_files  # noqa: E402


@pytest.fixture(autouse=True)
def kept(tmp_path, monkeypatch):
    """The copies of the files, away from those of the person who runs the tests."""
    monkeypatch.setenv('MIRUM_SOLIDS', str(tmp_path / 'kept'))
    return tmp_path / 'kept'


@pytest.fixture(scope='module')
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp('files')
    step_files.write(step_files.stepper(), folder / 'NEMA 17 stepper.step')
    return folder


@pytest.fixture
def engine(kept):
    made = editor.Engine()
    yield made
    made.close()


PLATE = b'''language mirum "0.5";
part plate
  export seat = [0 mm, 0 mm, 0 mm];
{
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", -30 mm, -30 mm], ["line", "u", 30 mm, "horizontal"], ["line", "vertical", "v", 30 mm], ["line", "u", -30 mm, "horizontal"], ["close"]]; }
  sketch h { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 11.1 mm]]; }
  extrude a { profile = s; distance = 5 mm; }
  extrude b { profile = h; distance = 5 mm; }
  boolean c { operation = "subtract"; target = a; tool = b; }
}
'''


def motor_source(path, name='motor', points='export face = [0 mm, 0 mm, 40 mm];') -> bytes:
    return f'language mirum "0.7";\nsolid {name}\n  {points}\n{{\n  file = sha256:{solids.keep(path.read_bytes())};\n  maker = "Some maker";\n  number = "17HS4401";\n}}\n'.encode()


def rig(path, places='place mount = plate;\n  place drive = motor { attach = [face, mount.seat]; }') -> Model:
    root = f'language mirum "0.7";\nassembly rig {{\n  use part plate = plate;\n  use part motor = motor;\n  {places}\n}}\n'.encode()
    return make_model([PLATE, motor_source(path), root])


def make(model, root, name='rig', **more):
    return build.run({'title': 'Rig', 'shape': name, 'name': name, 'model': model.record(), **more}, name=name, timeout_s=600, root=root)


# ------------------------------------------------------------------ adding one, and changing what is ours of it

def test_a_step_file_becomes_a_part_that_other_parts_sit_on(engine, files, tmp_path):
    path = files / 'NEMA 17 stepper.step'
    root = b'language mirum "0.5";\nassembly rig {\n  use part plate = plate;\n  place mount = plate;\n}\n'
    s = editor.Session(editor.Opened(make_model([PLATE, root]), 'Rig', 'rig'), tmp_path, engine=engine)

    def edit(**asked):
        answer = s.edit({'number': s.number, **asked})
        assert 'refused' not in answer, answer
        return answer['state']
    added = s.add({'number': s.number, 'path': str(path), 'spot': [0, 0, 5]})
    assert 'refused' not in added, added
    name = 'nema_17_stepper'
    assert [d['name'] for d in added['state']['model']['designs'] if d['bought']] == [name] and s.progress == ''
    assert [p['bought'] for p in added['state']['assembly']['placed']] == [False, True]
    state = edit(do='open', design=name)
    assert state['design']['bought'] == {'maker': '', 'number': '', 'bodies': 3, 'size': '42.3 x 42.3 x 64 mm'}
    assert state['design']['points'] == [] and state['design']['steps'] == {}
    seen = s.look({})
    assert seen['failed'] is None and seen['model']['high'] == pytest.approx([21.15, 21.15, 64])
    flat = [m for m, f in zip(seen['model']['middle'], seen['model']['flat']) if f and m == pytest.approx([0, 0, 64])]
    assert flat and [0, 0, 42] in [[round(v, 6) for v in m] for m in seen['model']['round'] if m]  # where the shaft ends, and an edge of the boss
    edit(do='point', at=[0, 0, 40])
    edit(do='point', name='point_1', to='face')
    edit(do='said', what='maker', text='Some  "maker"\n& co')
    state = edit(do='said', what='number', text='17HS4401')
    assert state['design']['bought']['maker'] == 'Some "maker" & co' and state['design']['points'][0]['name'] == 'face'
    assert 'maker' not in edit(do='said', what='maker', text=' ')['design']['source']
    for wrong in ({'do': 'set', 'step': 'a', 'field': 'distance', 'text': '3'}, {'do': 'add', 'kind': 'hole'}, {'do': 'said', 'what': 'price', 'text': '9'},
                  {'do': 'said', 'what': 'number', 'text': 'x' * 201}, {'do': 'code', 'text': PLATE.decode()}):
        assert 'refused' in s.edit({'number': s.number, **wrong})
    edit(do='open', design='rig')
    edit(do='attach', name=name, mine='face', to='mount.seat')
    assert s.look({})['model']['low'] == pytest.approx([-30, -30, -40])
    measured = s.measure({'number': s.number})['measured']
    assert measured['done'] and measured['overlaps'] == [] and measured['loose'] == []
    edit(do='attach', name=name, to=None)
    edit(do='move', name=name, along=2, text='-39 mm')
    assert s.measure({'number': s.number})['measured']['overlaps'][0]['volume'] == pytest.approx(0, abs=1e4)
    assert assembly.split(s.kept) and assembly.make_model(assembly.split(s.kept)) == s.source


def test_the_same_file_twice_is_the_same_part(engine, files, tmp_path):
    root = b'language mirum "0.5";\nassembly rig {\n  use part plate = plate;\n  place mount = plate;\n}\n'
    s = editor.Session(editor.Opened(make_model([PLATE, root]), 'Rig', 'rig'), tmp_path, engine=engine)
    for _ in range(2):
        state = s.add({'number': s.number, 'path': str(files / 'NEMA 17 stepper.step')})['state']
    assert [d['count'] for d in state['model']['designs'] if d['bought']] == [2]


@pytest.mark.parametrize('stem, name', [('NEMA 17 stepper', 'nema_17_stepper'), ('608-2RS', 'part_608_2rs'), ('part', 'part_part'), ('Größe__9', 'gr_e_9'),
                                        ('电机', 'bought_part'), ('x' * 90, 'x' * 40), ('Joint', 'part_joint')])
def test_a_part_is_called_after_its_file(stem, name):
    assert solids.name_for(stem) == name
    assert assembly.head(solids.source(name, 'ab' * 32)) == ('solid', name)


# ------------------------------------------------------------------ what is saved

@pytest.fixture(scope='module')
def saved(files, tmp_path_factory):
    folder = tmp_path_factory.mktemp('saved')
    before, os.environ['MIRUM_SOLIDS'] = os.environ.get('MIRUM_SOLIDS'), str(folder / 'kept')
    try:
        return make(rig(files / 'NEMA 17 stepper.step'), folder)
    finally:
        os.environ.pop('MIRUM_SOLIDS') if before is None else os.environ.update(MIRUM_SOLIDS=before)


def test_a_saved_assembly_has_the_file_as_it_came(saved, files):
    folder, result = saved
    assert [c['name'] for c in result['checks'] if not c['passed']] == []
    assert (folder / 'parts/motor.step').read_bytes() == (files / 'NEMA 17 stepper.step').read_bytes()
    assert len(cq.importers.importStep(str(folder / 'rig.step')).solids().vals()) == 4
    assert any('Bought, not made: Motor' in n for n in result['notes'])
    with open(folder / 'parts-list.csv', encoding='utf-8', newline='') as handle:
        rows = {r['part']: r for r in csv.DictReader(handle)}
    assert (rows['Motor']['bought'], rows['Motor']['maker'], rows['Motor']['number']) == ('yes', 'Some maker', '17HS4401')
    assert (rows['Plate']['bought'], rows['Plate']['maker'], rows['Motor']['height z (mm)']) == ('no', '', '64.00')
    report = json.loads((folder / 'report.json').read_text())['certificates']
    assert report['motor']['level'] == {'reported': 'L1', 'blocked_by': 'no_requirements', 'gates': False}
    assert report['motor']['measured']['bodies'] == 3 and report['rig']['level']['reported'] == 'L1'


def test_the_drawing_lists_it_as_bought_and_does_not_draw_it(saved):
    folder, result = saved
    assert {p['name']: p['board'] for p in result['parts']} == {'Plate': False, 'Motor': True}  # nobody is asked for its material
    assert (folder / 'parts/plate-drawing.dxf').is_file() and not (folder / 'parts/motor-drawing.dxf').exists()


def test_a_saved_assembly_opens_on_another_computer(saved, kept):
    folder, _ = saved
    assert not kept.exists()
    model, notes = assembly.load(folder / 'rig.mir')
    compiled = assembly.compile_model(model)
    assert notes == () and solids.file(compiled.bought['motor'].file_sha256).read_bytes() == (folder / 'parts/motor.step').read_bytes()
    assert assembly.as_made(model, folder)


def test_a_file_that_was_changed_is_used_as_it_is_now(saved, tmp_path):
    import shutil
    folder = tmp_path / 'copy'
    shutil.copytree(saved[0], folder)
    step_files.write(step_files.stepper(tall=50), folder / 'parts/motor.step')
    model, notes = assembly.load(folder / 'rig.mir')
    assert len(notes) == 1 and 'motor.step was changed after Mirum saved it' in notes[0]
    assert assembly.compile_model(model).bought['motor'].file_sha256 == hashlib.sha256((folder / 'parts/motor.step').read_bytes()).hexdigest()
    assert not assembly.as_made(model, folder)
    (folder / 'parts/motor.step').unlink()
    shutil.copy(saved[0] / 'parts/motor.step', folder / 'as it was called.STP')
    model, notes = assembly.load(folder / 'rig.mir')
    assert notes == () and assembly.as_made(model, folder)  # one of another name is it
    (folder / 'as it was called.STP').unlink()
    assert assembly.load(folder / 'rig.mir') == (model, ())  # and by now Mirum has a copy
    shutil.rmtree(solids.folder())
    with pytest.raises(SizeError, match='STEP file of motor is not there'):
        assembly.load(folder / 'rig.mir')


def test_a_missing_copy_is_said_plainly(files, tmp_path, engine):
    model = rig(files / 'NEMA 17 stepper.step')
    solids.file(assembly.compile_model(model).bought['motor'].file_sha256).unlink()
    assert engine.assembly(model, 'rig')['failed']['message'].startswith('Motor: its STEP file is not there any more')
    with pytest.raises(build.BuildError, match='Motor: its STEP file is not there any more'):
        make(model, tmp_path)
    with pytest.raises(SizeError, match='not there any more'):
        assembly.files(assembly.compile_model(model), 'rig')


# ------------------------------------------------------------------ gate E: files of three kinds, in every place

def three_kinds(folder) -> list:
    """Thirty files: one body, several, and parts inside parts, in millimetres and in inches."""
    dice, out = random.Random(17), []
    for k in range(30):
        a, b, c, r = (round(dice.uniform(3, 60), dice.randrange(4)) for _ in range(4))
        unit = step_files.INCH if k // 3 % 2 else 1

        def shape(u):
            if k % 3 == 2:
                return step_files.stepper(round(30 + a, 2), b + 10, 4 + r / 20, c, unit=u)
            made = cq.Workplane().box(a, b, c).faces('>Z').workplane(offset=-c / 3).circle(min(a, b) / 4).cutThruAll().val() if k % 3 == 0 else cq.Compound.makeCompound(
                [cq.Solid.makeCylinder(r, a), cq.Solid.makeSphere(r, cq.Vector(3 * r, 0, 0)), cq.Solid.makeBox(a, b, c, cq.Vector(-a - 2 * r, 0, 0))])
            return made.scale(1 / u)
        whole = shape(1)
        out.append((step_files.write(shape(unit), folder / f'file-{k}.step', unit), whole.toCompound() if isinstance(whole, cq.Assembly) else whole))
    return out


def test_thirty_files_keep_their_volume_and_place_at_every_quarter_turn(tmp_path):
    from engineering.language.units import compile_units
    from engineering.program import assembly_build, solid_build
    turns = sorted({tuple(t) for n in range(3) for t in itertools.product([(a, q) for a in 'XYZ' for q in (90, 180, 270)], repeat=n)}, key=len)
    dice = random.Random(5)

    def one(row):
        (path, shape), some = row
        read, found = solid_build.read(path)
        wanted = [cq.Shape(s) for s in assembly_build.bodies(read)]
        assert sum(s.Volume() for s in shape.Solids()) == pytest.approx(found['volume'], rel=1e-9) and len(wanted) == len(shape.Solids())
        source = f'language mirum "0.7";\nsolid thing {{\n  file = sha256:{found["file_sha256"]};\n}}\n'.encode()
        h = hashlib.sha256(source).hexdigest()
        lines, places = [], []
        for n, turn in enumerate(some):
            move = [round(dice.uniform(-900, 900), 3) for _ in range(3)]
            lines.append(f'place p{n} = thing {{ ' + (f'turn = [{", ".join(f"[{chr(34)}{a}{chr(34)}, {q} deg]" for a, q in turn)}]; ' if turn else '') + f'move = [{", ".join(f"{v:.3f} mm" for v in move)}]; }}')
            places.append((turn, move))
        text = f'language mirum "0.7";\nassembly all {{\n  use part thing = sha256:{h};\n  {" ".join(lines)}\n}}\n'.encode()
        done = assembly_build.run(compile_units(text, {h: source}.get), shapes={h: read}, step_path=path.with_suffix('.whole.step'))['step']
        assert done['matches'] and done['brep']['solids'] == len(wanted) * len(some) and done['brep']['max_placement_error_mm'] <= 1e-6
        back = cq.importers.importStep(str(path.with_suffix('.whole.step'))).solids().vals()
        there = []
        for turn, move in places:
            for s in wanted:
                for a, q in turn:
                    s = s.rotate(cq.Vector(), cq.Vector(*(float(a == x) for x in 'XYZ')), q)
                there.append((s.translate(cq.Vector(*move)), s.Volume()))
        assert len(back) == len(there)
        back = [(v.Center(), v.Volume()) for v in back]
        for body, volume in there:
            at = body.Center()
            same, held = min(back, key=lambda v: (v[0] - at).Length + abs(v[1] - volume))
            assert held == pytest.approx(volume, rel=1e-9) and (same - at).Length <= 1e-6
    distinct = {}
    for t in turns:  # one way of writing each of the 24
        v = cq.Workplane().box(1, 2, 3).translate((5, 7, 11)).val()
        for a, q in t:
            v = v.rotate(cq.Vector(), cq.Vector(*(float(a == x) for x in 'XYZ')), q)
        distinct.setdefault((tuple(round(c) for c in v.Center().toTuple())), t)
    assert len(distinct) == 24
    made = three_kinds(tmp_path)
    for k, row in enumerate(made):
        one((row, list(distinct.values())[k % 4::4] if k % 3 else list(distinct.values())))


def test_every_damaged_file_gives_one_plain_sentence(tmp_path, kept):
    wrong = step_files.damaged(tmp_path)
    assert len(wrong) >= 20

    def said(path) -> str:
        with pytest.raises(SizeError) as err:
            solids.from_file(path)
        return str(err.value)
    with ThreadPoolExecutor(3) as pool:
        reasons = dict(zip(wrong, pool.map(said, wrong.values())))
    for what, reason in reasons.items():
        assert reason.startswith(f'{wrong[what].name} cannot be used. ') and len(reason) < 200 and 'Error' not in reason and '\n' not in reason and str(tmp_path) not in reason, what
    assert not list(kept.glob('*.json')) and not list(kept.glob('.new-*'))
    assert 'mesh' in str(pytest.raises(SizeError, adding.find, str(_named(tmp_path / 'part.stl')), tmp_path).value)


def _named(path):
    path.write_text('solid x\nendsolid x\n')
    return path


def test_a_file_that_never_ends_is_given_up(files, monkeypatch):
    monkeypatch.setattr(solids, 'LOOK_S', .2)
    with pytest.raises(SizeError, match='took too long to read'):
        solids.from_file(files / 'NEMA 17 stepper.step')


def test_a_damaged_copy_is_not_used(files, engine):
    model = rig(files / 'NEMA 17 stepper.step')
    solids.file(assembly.compile_model(model).bought['motor'].file_sha256).write_bytes(b'ISO-10303-21; something else')
    assert 'not the file that the design names' in engine.assembly(model, 'rig')['failed']['message']


# ------------------------------------------------------------------ the same answers as for a part made of steps

def test_overlaps_and_ways_are_those_of_the_same_part_from_steps(tmp_path):
    """The door of a box, once built from its steps and once read from the STEP file of it."""
    side = {'hinge': 'joint h = hinge { moves = [door]; axis = "Z"; through = [10 mm, 5 mm, 0 mm]; from = 0 deg; to = 180 deg; }', 'slide': 'joint h = slide { moves = [door]; axis = "Y"; from = 0 mm; to = 30 mm; }'}
    door = block('door', size=20)
    folder, _ = make(make_model([door, b'language mirum "0.5";\nassembly only {\n  use part door = door;\n  place door_1 = door;\n}\n']), tmp_path, 'only')
    bought = f'language mirum "0.7";\nsolid door {{\n  file = sha256:{solids.keep((folder / "parts/door.step").read_bytes())};\n}}\n'.encode()
    for kind, joint in side.items():
        found = []
        for source in (door, bought):
            root = f'''language mirum "0.7";
assembly case {{
  use part leaf = door;
  use part post = post;
  place frame = post;
  place stop = post {{ move = [0 mm, 45 mm, 5 mm]; }}
  place door = leaf {{ move = [0 mm, 15 mm, 0 mm]; }}
  {joint}
  check moves(h);
}}
'''.encode()
            _, result = make(make_model([source, block('post'), root]), tmp_path, kind)
            found.append([(c['name'], c['passed']) for c in result['checks'] if 'different parts' not in c['name']])
        assert found[0] == found[1] and any(not ok for _, ok in found[0])


@settings(max_examples=examples(12), deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(shapes=st.lists(st.tuples(*[st.integers(-12, 12)] * 3, *[st.integers(2, 10)] * 3), min_size=1, max_size=4), move=st.tuples(*[st.integers(-24, 24)] * 3))
def test_the_distance_and_overlap_of_many_bodies_are_those_of_each(shapes, move):
    """Boxes with whole numbers, whose shared volume and distance have formulas."""
    from fractions import Fraction
    from engineering.program import assembly_build, assembly_tree
    boxes = []
    for x, y, z, a, b, c in shapes:  # apart from each other, as the bodies of a file are
        if all(any(v + s <= w or w + t <= v for v, s, w, t in zip((x, y, z), (a, b, c), o[:3], o[3:])) for o in boxes):
            boxes.append((x, y, z, a, b, c))
    many = cq.Compound.makeCompound([cq.Solid.makeBox(a, b, c, cq.Vector(x, y, z)) for x, y, z, a, b, c in boxes]).wrapped
    other = cq.Solid.makeBox(9, 7, 5).wrapped
    rel = (assembly_tree.IDENTITY[0], tuple(map(Fraction, move)))
    shared = sum(math.prod(max(0, min(v + s, m + t) - max(v, m)) for v, s, m, t in zip(b[:3], b[3:], move, (9, 7, 5))) for b in boxes)
    apart = min(math.dist((0, 0, 0), [max(0, v - m - t, m - v - s) for v, s, m, t in zip(b[:3], b[3:], move, (9, 7, 5))]) for b in boxes)
    assert assembly_build.distance(many, other, rel) == pytest.approx(apart, abs=1e-6)
    assert assembly_build.overlap(many, other, rel) == pytest.approx(shared, abs=1e-6)


# ------------------------------------------------------------------ in words

BRACKET = b'''language mirum "0.5";
assembly bracket {
  use part bought_1 = bought_1;
  use part plate = plate;
  place mount = plate { move = [0 mm, 0 mm, 40 mm]; }
  place drive = bought_1;
  check no_interference;
}
'''


def test_chatgpt_places_the_file_as_it_is_and_gets_its_sizes_only(files, tmp_path, monkeypatch, capsys):
    from mirum_terminal import cli
    from mirum_terminal.tests.test_cli import _chatgpt
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cli, 'login', lambda screen, store: None)
    drawn = json.dumps({'kind': 'assembly', 'title': 'Bracket', 'parts': [PLATE.decode(), solids.source('bought_1', 'ab' * 32).decode()], 'assembly': BRACKET.decode()})
    good = json.dumps({'kind': 'assembly', 'title': 'Bracket', 'parts': [PLATE.decode()], 'assembly': BRACKET.decode()})
    account = _chatgpt(monkeypatch, drawn, good)
    assert cli.main(['describe', 'a plate for', str(files / 'NEMA 17 stepper.step'), '--as', 'fit', '--yes', '--no-view', '--out', str(tmp_path / 'made')]) == 0
    first, second = (asked for _, asked in account.asked)
    assert 'use part bought_1 = bought_1;' in first and '42.3 x 42.3 x 64 mm' in first and 'NEMA' not in str(account.asked) and 'sha256' not in first
    assert 'a solid cannot be written here' in second
    assert 'Bought 1 is NEMA 17 stepper.step, placed as it is' in capsys.readouterr().out
    made, = (tmp_path / 'made').iterdir()
    assert (made / 'parts/bought-1.step').read_bytes() == (files / 'NEMA 17 stepper.step').read_bytes()


def test_a_file_that_is_no_part_is_only_read(tmp_path):
    from types import SimpleNamespace as Some
    from mirum_terminal.files import ROLES, Brief
    path = step_files.damaged(tmp_path)['a surface beside a body']

    def brief(role, format='step'):
        return Brief([Some(role=ROLES[role], index=1, name='x', read=Some(opened=Some(format=format, data=path.read_bytes())))])
    assert brief('fit').bought() == brief('make').bought() == brief('fit', 'stl').bought() == {}
    path = step_files.write(step_files.box(), tmp_path / 'good.step')
    assert list(brief('fit').bought()) == ['bought_1'] and brief('change').bought() == {}
