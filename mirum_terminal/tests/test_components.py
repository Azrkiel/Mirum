"""Electrical components: their names, their designs built and measured, and, with MIRUM_CIRCUIT_ENGINE set, their models in the real engine."""
import json
import math
import os
import re
from pathlib import Path

import pytest
from hypothesis import assume, given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import adding, assembly, cli, describe, shapes, use_backend
from mirum_terminal.electrical import component, packages
from mirum_terminal.electrical.boxes import BOXES
from mirum_terminal.shapes import SizeError

use_backend()
FAMILIES = component.families()
IDS = sorted(FAMILIES)
real = pytest.mark.skipif(not os.environ.get('MIRUM_CIRCUIT_ENGINE'), reason='needs the circuit engine')


@st.composite
def sized(draw, id):
    """A component in sizes that someone could ask for."""
    out = {}
    for s in FAMILIES[id].sizes:
        low, high = FAMILIES[id].ranges.get(s.key, (None, None))
        if s.choices:
            out[s.key] = draw(st.sampled_from(s.choices))
        elif isinstance(s.default, int):
            out[s.key] = draw(st.integers(math.ceil(low), math.floor(high)))
        else:  # many of them reach over thousands, and people ask for small ones as often as for large ones
            a, b = math.log(max(low, 1e-3)), math.log(high)
            out[s.key] = draw(st.sampled_from([s.default])) if draw(st.booleans()) else float(f'{math.exp(draw(st.floats(a, b))):.3g}')
    try:
        return component.make(id, out)
    except SizeError:
        assume(False)


# ------------------------------------------------------------------ names and records

@pytest.mark.parametrize('id', IDS)
def test_a_component_is_offered_like_a_shape(id):
    found = shapes.get(id)
    assert found.about and all(s.label for s in found.sizes)
    for s in found.sizes:
        assert s.parse(str(s.default)) == s.default
    c = component.make(id)
    assert c.name == id.replace('-', '_')
    assert set(c.pins) <= set(c.terminals) and c.basis and c.facts
    json.dumps(component.record(c), allow_nan=False)


@settings(max_examples=examples(150))
@given(data=st.data())
def test_a_name_says_which_component_it_is(data):
    c = data.draw(sized(data.draw(st.sampled_from(IDS))))
    again = component.by_name(c.name)
    assert re.fullmatch(r'[a-z][a-z0-9_]*', c.name) and '__' not in c.name
    assert (again.id, again.values, again.sources) == (c.id, c.values, c.sources)


@pytest.mark.parametrize('id', IDS)
def test_two_choices_never_have_one_word(id):
    for s in FAMILIES[id].sizes:
        words = [component._word(c) for c in s.choices]
        assert all(words) and len(set(words)) == len(words)


@settings(max_examples=examples(60))
@given(data=st.data())
def test_a_design_leads_back_to_its_component_until_someone_changes_it(data):
    c = data.draw(sized(data.draw(st.sampled_from(IDS))))
    sources = [s.encode() for s in c.sources]
    design = sources[0] if len(sources) == 1 else assembly.make_model(sources)
    assert component.of_design(design).values == c.values
    root = sources[0].replace(b'language mirum', b' language mirum', 1)
    changed = root if len(sources) == 1 else assembly.make_model([root, *sources[1:]])
    assert component.of_design(changed) is None


@pytest.mark.parametrize('id, values, says', [
    ('fan', {'frame': '55'}, 'choose one of'), ('fan', {'volts': '2'}, '3 V or more'), ('fan', {'color': 'red'}, 'no size called color'),
    ('resistor-axial', {'ohms': '0'}, 'is from'), ('battery-pack', {'series': '2.5'}, 'whole number'), ('warp-core', {}, 'no component called warp-core')])
def test_what_does_not_exist_is_said(id, values, says):
    with pytest.raises(SizeError, match=says):
        component.make(id, values)


@pytest.mark.parametrize('name', ['fan_55', 'fan_x', 'fan_80_0_0_1', 'fans', 'battery', 'resistor_axial_1p', ''])
def test_a_name_that_is_no_component_stays_unknown(name):
    assert component.designs(name) == ()


def test_the_commands_list_them_and_give_their_sizes(capsys):
    assert cli.main(['list', 'components']) == 0
    said = capsys.readouterr().out
    assert all(re.search(rf'(?m)^{id} ', said) for id in IDS) and 'Batteries' in said
    assert cli.main(['list']) == 0  # scripts read this one, a shape on every line
    assert [line.split()[0] for line in capsys.readouterr().out.splitlines()] == [s.id for s in shapes.catalog()]
    assert cli.main(['sizes', 'fan']) == 0 and 'Side of the frame' in capsys.readouterr().out


def test_an_assembly_takes_them_by_name(tmp_path):
    (tmp_path / 'kit.mir').write_text('language mirum "0.5";\nassembly kit {\n  use assembly big = fan;\n  use assembly small = fan_40;\n  use assembly cell = battery_cylindrical_21700;\n'
                                      '  place a = big;\n  place b = small { move = [0 mm, 0 mm, 60 mm]; }\n  place c = cell { move = [0 mm, 90 mm, 0 mm]; }\n}\n')
    model, notes = assembly.load(tmp_path / 'kit.mir')
    names = [n for n, _ in model.units]
    assert {'kit', 'fan', 'fan_40', 'fan_rotor', 'fan_40_rotor', 'battery_cylindrical_21700'} <= set(names) and not notes
    assembly.compile_model(model)
    whole = assembly.make_model([(tmp_path / 'kit.mir').read_bytes()])  # as a reply that only names them
    assert dict(whole.units) == dict(model.units)


def test_a_design_of_their_own_comes_before_one_of_mirum(tmp_path):
    own = b'language mirum "0.5";\npart led {\n  sketch s { plane = "XY"; offset = 0 mm; profile = ["circle", 0 mm, 0 mm, 4 mm]; }\n  extrude body { profile = s; distance = 9 mm; }\n}\n'
    (tmp_path / 'led.mir').write_bytes(own)
    (tmp_path / 'kit.mir').write_text('language mirum "0.5";\nassembly kit {\n  use part led = led;\n  place a = led;\n}\n')
    assert dict(assembly.load(tmp_path / 'kit.mir')[0].units)['led'] == own


def test_a_mistake_in_their_own_is_said_and_not_covered_by_the_one_of_mirum(tmp_path):
    (tmp_path / 'mine.mir').write_text('language mirum "0.5";\npart led {\n  extrude body { profile = nothing; distance = 9 mm; }\n')
    (tmp_path / 'kit.mir').write_text('language mirum "0.5";\nassembly kit {\n  use part led = led;\n  place a = led;\n}\n')
    with pytest.raises(SizeError, match='Led|led'):
        assembly.load(tmp_path / 'kit.mir')


def test_one_can_be_added_in_the_editor(tmp_path):
    assert adding.find('screen', tmp_path).root == 'screen'
    assert {'path': 'fan', 'title': 'Axial fan', 'kind': 'component', 'when': None} in adding.offers(tmp_path)


def reply(**said):
    return json.dumps({'title': 'Kit', 'assumed': [], **said})


def test_chatgpt_may_name_one_in_an_assembly_and_is_told_so():
    said = describe.instructions()
    assert all(f'{"assembly" if len(component.make(id).sources) > 1 else "part"} {id.replace("-", "_")}: ' in said for id in IDS)
    kit = 'language mirum "0.5";\nassembly kit {\n  use assembly blower = fan_40;\n  use part plate = plate;\n  place cooler = blower { move = [0 mm, 0 mm, 3 mm]; }\n  place base = plate;\n}\n'
    plate = 'language mirum "0.5";\npart plate {\n  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 15 mm]]; }\n  extrude body { profile = s; distance = 3 mm; }\n}\n'
    drafted = describe._read(reply(kind='assembly', parts=[plate], assembly=kit), {})
    assert {'fan_40', 'fan_40_rotor', 'plate'} <= {n for n, _ in drafted.model.units}
    assert drafted.reply['parts'] == [plate]  # what goes back for a change leaves out what Mirum wrote


def test_the_guide_says_where_each_one_lies():
    assert sorted(BOXES) == IDS


# ------------------------------------------------------------------ built and measured

def built(c, folder: Path) -> dict:
    """What the worker finds out about a component, with the shape of each of its pieces where it stands."""
    pytest.importorskip('cadquery')
    from mirum_terminal import worker
    folder = Path(folder) / 'made'
    folder.mkdir()
    sources = [s.encode() for s in c.sources]
    if len(sources) == 1:
        return worker._reverie(sources[0], c.id, folder, lambda text: None)
    return worker._assembly(assembly.make_model(sources), c.id, folder, lambda text: None)


def holds(c, folder: Path) -> None:
    import cadquery as cq
    found = built(c, folder)
    assert [x['name'] for x in found['checks'] if not x['passed']] == []  # closed valid solids, and no two share space
    assert not [n for n in found['notes'] if n.startswith('Not touching')], found['notes']
    whole = cq.importers.importStep(str(Path(folder) / 'made' / f'{c.id}.step')).val()
    box = whole.BoundingBox(tolerance=1e-4)
    assert (box.xlen, box.ylen, box.zlen) == pytest.approx(c.size, abs=0.01)
    if c.values == component.make(c.id).values:
        assert (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax) == pytest.approx(BOXES[c.id], abs=0.06)
    boxes = [(s, s.BoundingBox()) for s in whole.Solids()]

    def far(at):
        """How far a point is from the nearest metal or plastic, up to 1 mm."""
        near = [s for s, b in boxes if all(low - 1 <= v <= high + 1 for v, low, high in zip(at, (b.xmin, b.ymin, b.zmin), (b.xmax, b.ymax, b.zmax)))]
        return min((s.distance(cq.Vertex.makeVertex(*at)) for s in near), default=1.0)
    for name, t in c.terminals.items():
        assert far(t.at) <= 0.01, name
        assert math.hypot(*t.way) == 1
        assert far([a + 0.5 * w for a, w in zip(t.at, t.way)]) > 0.05, f'a wire cannot leave {name} that way'


@pytest.mark.parametrize('id', IDS)
def test_a_component_is_whole_in_its_usual_sizes(id, tmp_path):
    holds(component.make(id), tmp_path)


@pytest.mark.parametrize('id', IDS)
def test_a_component_is_whole_in_other_sizes(id, tmp_path_factory):
    @settings(max_examples=examples(3))
    @given(sized(id))
    def each(c):
        holds(c, tmp_path_factory.mktemp('c'))
    each()


@pytest.mark.parametrize('package', ['SOIC-8', 'SOIC-28', 'TSSOP-20', 'LQFP-48', 'QFN-24', 'SOT-23', 'SOT-223'])
def test_every_lead_stands_on_its_own_pad(package, tmp_path):
    c = component.make('transistor' if package.startswith('SOT') else 'chip', {'package': package})
    body = packages.THREE.get(package) or packages.PACKAGES[package]
    built(c, tmp_path)
    import cadquery as cq
    solids = cq.importers.importStep(str(tmp_path / 'made' / f'{c.id}.step')).solids().vals()
    feet = [f.BoundingBox() for s in solids for f in s.Faces() if f.BoundingBox().zmax < 1e-6]  # what lies on the board
    assert len(feet) == len(body.pads)
    left = list(body.pads)
    for f in feet:
        x, y = (f.xmin + f.xmax) / 2, (f.ymin + f.ymax) / 2
        pad = min(left, key=lambda p: math.dist(p[:2], (x, y)))
        left.remove(pad)  # one each
        assert pad[0] - pad[2] / 2 - 1e-3 <= f.xmin and f.xmax <= pad[0] + pad[2] / 2 + 1e-3
        assert pad[1] - pad[3] / 2 - 1e-3 <= f.ymin and f.ymax <= pad[1] + pad[3] / 2 + 1e-3


# ------------------------------------------------------------------ in the simulation

@pytest.fixture(scope='module')
def engine():
    from mirum_terminal.circuits.engine import Engine
    return Engine(Path(os.environ['MIRUM_CIRCUIT_ENGINE']).read_bytes())


def at_rest(engine, lines: str) -> dict:
    said = engine.run({'deck': f'one component\n{lines}.op\n.end\n'})
    assert said['status'] == 'pass', said
    return {x['name'].lower(): x['values'][0] for x in said['results'][0]['signals']}


@real
@settings(max_examples=examples(60))
@given(data=st.data())
def test_a_model_takes_the_current_that_the_component_says(engine, data):
    id = data.draw(st.sampled_from([i for i in IDS if component.make(i).rated]))
    c = data.draw(sized(id))
    a, b = (c.pins[0], c.pins[-1])
    pins = ' '.join('x' if p == a else '0' if p == b else p for p in c.pins)
    if 'open' in c.rated:
        volts, amps = c.rated['open'], 0.0
        said = at_rest(engine, f'{c.lines("thing")}X1 {pins} thing\nR1 x 0 1e9\n')
        assert said['v(x)'] == pytest.approx(volts, rel=0.01)
        return
    volts, amps = c.rated['volts'], c.rated['amps']
    said = at_rest(engine, f'{c.lines("thing")}X1 {pins} thing\nV1 x 0 {volts:.9g}\n')
    assert -said['i(v1)'] == pytest.approx(amps, rel=0.01)
