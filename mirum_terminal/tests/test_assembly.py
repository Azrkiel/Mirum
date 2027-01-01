"""Assemblies as data: finding the designs of one, linking them, their sizes, and what is refused. No CAD kernel."""
import hashlib
import re
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, cli, reverie, shapes
from mirum_terminal.assembly import Model, make_model
from mirum_terminal.shapes import SizeError

BOX = reverie.DESIGNS / 'box-with-lid'


def block(name, *, size=10, height=10, extra='', exports='export top = [0 mm, 0 mm, height];'):
    """A block that stands on XY with its middle at the origin."""
    return f'''language mirum "0.5";
part {name} {exports} {{
  let size = {size} mm;
  let height = {height} mm;{extra}
  sketch outline {{ plane = "XY"; offset = 0 mm; profile = [["start", 0 mm - size / 2, 0 mm - size / 2],
    ["line", "u", size / 2, "horizontal"], ["line", "vertical", "v", size / 2], ["line", "u", 0 mm - size / 2, "horizontal"], ["close"]]; }}
  extrude body {{ profile = outline; distance = height; }}
}}
'''.encode()


def top(*items, name='stack', uses=('block',)):
    lines = [f'  use part {u}_shape = {u};' for u in uses] + [f'  {i}' for i in items]
    return ('language mirum "0.5";\nassembly ' + name + ' {\n' + '\n'.join(lines) + '\n}\n').encode()


def box() -> Model:
    return assembly.load(BOX / 'box-with-lid.mir')[0]


def placed(model, name):
    """Where something is, exactly."""
    record = assembly.compile_model(model).unit(model.root).record
    found = next(p for p in record['placements'] + record['arrays'] if p['name'] == name)
    return [Fraction(v) for v in found['transform']['move']]


# ------------------------------------------------------------------ what belongs together

def test_the_designs_of_an_assembly_are_found_beside_it():
    model = box()
    assert [n for n, _ in model.units] == ['box_with_lid', 'box', 'lid', 'screw']
    compiled = assembly.compile_model(model)
    assert assembly.parts_list(compiled) == [('box', 1), ('lid', 1), ('screw', 4)] and compiled.placed == 6
    assert Model.of(model.record()) == model


def test_the_order_of_the_designs_does_not_matter():
    model = box()
    assert make_model([s for _, s in reversed(model.units)]) == model


@pytest.mark.parametrize('sources, says', [
    ([block('a')], 'no assembly'),
    ([top('place one = block_shape;')], 'no design called block'),
    ([top('place one = block_shape;'), block('block'), block('other')], 'does not use other'),
    ([top('place one = block_shape;'), top('place one = block_shape;', name='second'), block('block')], 'more than one assembly at the top'),
    ([top('place one = block_shape;'), block('block'), block('block', size=11)], 'Two of the designs are called block'),
    ([top('place one = block_shape;'), block('block').replace(b'body {', b'body [')], r'^Block: .*line 7'),
    ([top('place one = block_shape;'), block('block', extra='\n  use part more = stack;')], 'part'),
    ([top('place one = block_shape;'), block('block').replace(b'0.5', b'0.3').replace(b'part block export top = [0 mm, 0 mm, height];', b'design block')], '0.5'),
    ([top('place one = block_shape;', 'place one = block_shape;'), block('block')], r'^Stack: '),
], ids=['no assembly', 'a missing part', 'an unused part', 'two tops', 'one name twice', 'an error in a part', 'a part that uses another', 'an old version', 'one place twice'])
def test_what_cannot_be_put_together_is_refused_in_words(sources, says):
    with pytest.raises(SizeError, match=says):
        assembly.compile_model(make_model(sources))


def test_an_assembly_inside_itself_is_refused():
    inner = b'language mirum "0.5";\nassembly inner {\n  use assembly stack = stack;\n  place one = stack;\n}\n'
    outer = b'language mirum "0.5";\nassembly stack {\n  use assembly inner = inner;\n  place two = inner;\n}\n'
    with pytest.raises(SizeError, match='is inside'):
        assembly.compile_model(Model((('stack', outer), ('inner', inner))))


def test_too_much_is_refused_before_it_is_built():
    many = top('array all = block_shape { grid = [[20 mm, 0 mm, 0 mm, 80], [0 mm, 20 mm, 0 mm, 80]]; }')
    with pytest.raises(SizeError, match='6,400 parts'):
        assembly.compile_model(make_model([many, block('block')]))


def test_a_machine_of_many_different_parts_goes_through():
    """A whole engine has about 300 different parts and 3,400 placed ones."""
    names = [f'plate_{k}' for k in range(130)]
    whole = top('array all = plate_0_shape { grid = [[20 mm, 0 mm, 0 mm, 60], [0 mm, 20 mm, 0 mm, 55]]; }',
                *[f'place {n} = {n}_shape {{ move = [0 mm, 0 mm, {20 * k} mm]; }}' for k, n in enumerate(names) if k], uses=names)
    compiled = assembly.compile_model(make_model([whole, *(block(n, height=10 + k / 10) for k, n in enumerate(names))]))
    assert compiled.placed == 3300 + 129 and len(assembly.parts_list(compiled)) == 130


# ------------------------------------------------------------------ saved and opened again

def _save(model, folder, stem='thing'):
    (folder / assembly.PARTS).mkdir(parents=True, exist_ok=True)
    for path, text in assembly.files(assembly.compile_model(model), stem).items():
        (folder / path).write_bytes(text)
    return folder / f'{stem}.mir'


def _same(a, b):
    """The same designs, whatever their imports are written as."""
    return assembly.compile_model(a).hashes == assembly.compile_model(b).hashes


def test_a_saved_assembly_names_its_parts_by_what_is_in_them(tmp_path):
    """What is in the folder is Reverie 0.5 as the language has it, so any Mirum tool can read it."""
    from engineering.language.units import compile_units
    main = _save(box(), tmp_path)
    store = {hashlib.sha256(p.read_bytes()).hexdigest(): p.read_bytes() for p in (tmp_path / 'parts').glob('*.mir')}
    graph = compile_units(main.read_bytes(), store.get)
    assert graph.units[graph.root].compiled.leaves == 6
    model, notes = assembly.load(main)
    assert notes == () and _same(model, box())


def test_a_part_changed_by_hand_is_used_and_said(tmp_path):
    main = _save(box(), tmp_path)
    screw = tmp_path / 'parts' / 'screw.mir'
    screw.write_bytes(reverie.with_values(screw.read_bytes(), {'length': 9}) if b'let length' in screw.read_bytes()
                      else re.sub(rb'(let \w+ = )(\d+)', lambda m: m[1] + b'9', screw.read_bytes(), count=1))
    model, notes = assembly.load(main)
    assert notes == ('screw.mir was changed after Mirum saved it, and is used as it is now.',)
    assert model.sources['screw'] == screw.read_bytes()


def test_a_missing_part_is_named(tmp_path):
    main = _save(box(), tmp_path)
    (tmp_path / 'parts' / 'lid.mir').unlink()
    with pytest.raises(SizeError, match='called lid.*Keep the whole folder together'):
        assembly.load(main)


def test_an_assembly_in_one_file_opens_again(tmp_path):
    kept = tmp_path / 'kept.mir'
    kept.write_bytes(assembly.one_file(box()))
    model, _ = assembly.load(kept)
    assert _same(model, box()) and len(assembly.split(kept.read_bytes())) == 4


NAMES = st.lists(st.from_regex(r'[a-z][a-z0-9_]{0,12}', fullmatch=True), min_size=1, max_size=5, unique=True)


@given(NAMES, st.data())
@settings(max_examples=examples(25), deadline=None)
def test_saving_and_opening_gives_the_same_assembly_back(tmp_path_factory, names, data):
    """Whatever the parts are called: names that Windows keeps, names that differ by a dash, any size."""
    names = [f'{n}_p' for n in names]
    parts = [block(n, size=data.draw(st.integers(1, 90)), height=data.draw(st.integers(1, 90))) for n in names]
    model = make_model([top(*[f'place at_{k} = {n}_shape {{ move = [{100 * k} mm, 0 mm, 0 mm]; }}' for k, n in enumerate(names)], uses=names), *parts])
    folder = tmp_path_factory.mktemp('saved')
    again, notes = assembly.load(_save(model, folder))
    assert not notes and _same(again, model)
    (folder / 'one.mir').write_bytes(assembly.one_file(model))
    assert _same(assembly.load(folder / 'one.mir')[0], model)


@pytest.mark.parametrize('name', ['aux', 'con', 'a_b', 'nul'])
def test_every_design_has_a_file_name_of_its_own(name):
    assert re.fullmatch(r'[a-z0-9-]+', assembly.file_name(name)) and assembly.file_name(name) not in ('aux', 'con', 'nul')


# ------------------------------------------------------------------ its sizes

def test_a_size_that_parts_share_is_one_size():
    shape = shapes.get('laptop-enclosure')
    found = {s.key: s for s in shape.sizes}
    assert found['width'].default == 320 and 'base.width' not in found
    wide = shape.spec({'width': 340})
    assert all(b'let width = 340 mm;' in s for _, s in wide.units if b'let width =' in s)
    assert sum(b'let width = 340 mm;' in s for _, s in wide.units) == 7


def test_a_size_that_parts_disagree_about_is_one_for_each():
    model = make_model([top('place a = one_shape;', 'place b = two_shape { move = [50 mm, 0 mm, 0 mm]; }', uses=('one', 'two')),
                        block('one', size=10, height=7), block('two', size=12, height=7)])
    assert [s.key for s in assembly.sizes(model)] == ['one.size', 'height', 'two.size']
    assert assembly.disagreements(model) == [('size', ['one', 'two'])]
    changed = assembly.with_values(model, {'two.size': 15, 'height': 8})
    assert b'let size = 10 mm;' in changed.sources['one'] and b'let size = 15 mm;' in changed.sources['two']
    assert all(b'let height = 8 mm;' in changed.sources[n] for n in ('one', 'two'))


@given(st.integers(60, 300), st.integers(60, 300), st.integers(20, 90), st.integers(2, 6))
@settings(max_examples=examples(25), deadline=None)
def test_the_parts_of_a_box_follow_its_sizes(length, width, height, lid):
    """The lid stays on the rim and the screws in the corners, at every size, exactly."""
    model = assembly.with_values(box(), {'length': length, 'width': width, 'height': height, 'lid_thickness': lid})
    assert placed(model, 'cover') == [0, 0, height]
    assert placed(model, 'screws') == [7, 7, height + lid]


# ------------------------------------------------------------------ the commands around it

def test_without_all_that_mirum_made_only_a_part_of_an_assembly_is_drawn(tmp_path, capsys):
    _save(box(), tmp_path)
    for name in ('box', 'lid', 'screw'):
        (tmp_path / 'parts' / f'{name}.step').write_text('x')
    assert cli.main(['drawing', str(tmp_path)]) == 1
    said = ' '.join(capsys.readouterr().err.split())
    assert 'holds an assembly' in said and all(f'{n}.step' in said for n in ('box', 'lid', 'screw'))


def test_a_solidworks_script_of_a_whole_assembly_is_refused(tmp_path, capsys):
    main = _save(box(), tmp_path)
    assert cli.main(['solidworks', str(main)]) == 1
    assert 'is an assembly' in capsys.readouterr().err
    assert not list(tmp_path.glob('**/*.swb'))


def test_the_ready_made_assembly_is_listed(capsys):
    assert cli.main(['list']) == 0
    assert 'laptop-enclosure' in capsys.readouterr().out
