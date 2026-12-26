"""Changes to where the parts of an assembly are. Every one gives an assembly that compiles, or a reason and no change."""
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, placing, shapes
from mirum_terminal.assembly import make_model
from mirum_terminal.placing import Placing, change
from mirum_terminal.steps import EditError
from mirum_terminal.tests.test_assembly import block, box, placed, top


def laptop():
    return shapes.get('laptop-enclosure').spec({})


def edit(model, unit=None, **asked):
    return change(model, unit or model.root, asked).model


def item(model, name, unit=None):
    return next(p for p in Placing(model, unit or model.root).record()['placed'] if p['name'] == name)


# ------------------------------------------------------------------ where it is

def test_a_part_moves_by_one_number_and_everything_attached_goes_along():
    model = make_model([top('place low = block_shape;', 'place high = block_shape { attach = [bottom, low.top]; }'),
                        block('block', exports='export top = [0 mm, 0 mm, height]; export bottom = [0 mm, 0 mm, 0 mm];')])
    assert placed(model, 'high') == [0, 0, 10]
    moved = edit(model, do='move', name='low', along=2, text='2.5')
    assert placed(moved, 'low') == [0, 0, Fraction('2.5')] and placed(moved, 'high') == [0, 0, Fraction('12.5')]
    with pytest.raises(EditError, match='attached to another part'):
        edit(model, do='move', name='high', along=0, text='5')


def test_a_number_that_a_size_gives_changes_the_size_or_only_here():
    model = box()
    everywhere = change(model, model.root, {'do': 'move', 'name': 'screws', 'along': 0, 'text': '9'})
    assert set(everywhere.also) == {'box', 'lid'} and placed(everywhere.model, 'screws')[:2] == [9, 9]
    here = change(model, model.root, {'do': 'move', 'name': 'screws', 'along': 0, 'text': '9', 'own': True})
    assert here.also == () and placed(here.model, 'screws')[:2] == [9, 7]
    assert here.model.sources['box'] == model.sources['box']


def test_letting_a_part_go_leaves_it_where_it_was():
    model = box()
    free = edit(model, do='attach', name='cover', to=None)
    assert item(free, 'cover')['attach'] is None and placed(free, 'cover') == placed(model, 'cover')
    back = edit(free, do='attach', name='cover', mine='under', to='body.rim')
    assert item(back, 'cover')['attach'] == ['under', 'body.rim'] and placed(back, 'cover') == placed(model, 'cover')


def test_a_part_turned_by_an_odd_angle_cannot_be_attached():
    free = edit(box(), do='attach', name='cover', to=None)
    free = edit(free, do='turn', name='cover', k=0, axis='Z')
    free = edit(free, do='turn', name='cover', k=0, text='30')
    with pytest.raises(EditError, match='no quarter turn'):
        edit(free, do='attach', name='cover', mine='under', to='body.rim')
    assert item(edit(free, do='turn', name='cover', k=0, drop=True), 'cover')['turn'] == []


# ------------------------------------------------------------------ how often

def test_one_part_becomes_a_grid_a_ring_and_one_again():
    model = make_model([top('place one = block_shape;'), block('block')])
    grid = edit(model, do='pattern', name='one', layout='grid', size=10)
    grid = edit(grid, do='pattern', name='one', row=0, at=3, text='5')
    grid = edit(grid, do='pattern', name='one', add=True, size=10)
    assert item(grid, 'one')['count'] == 10
    assert item(edit(grid, do='pattern', name='one', drop=1), 'one')['count'] == 5
    ring = edit(grid, do='pattern', name='one', layout='ring', size=10)
    with pytest.raises(EditError, match='go around more than once'):
        edit(ring, do='pattern', name='one', row=0, at=2, text='6')
    ring = edit(edit(ring, do='pattern', name='one', row=0, at=1, text='60'), do='pattern', name='one', row=0, at=2, text='6')
    assert item(ring, 'one')['pattern']['kind'] == 'ring' and item(ring, 'one')['count'] == 6
    single = edit(ring, do='pattern', name='one', layout='single')
    assert item(single, 'one')['kind'] == 'place' and assembly.compile_model(single).placed == 1


# ------------------------------------------------------------------ more parts and fewer

def test_a_new_part_can_be_placed_changed_and_taken_away_again():
    model = box()
    made = change(model, model.root, {'do': 'new part', 'size': 100, 'spot': [50, 35, 45]})
    assert made.show == 'part_1' and placed(made.model, 'part_1') == [50, 35, 45]
    twice = edit(made.model, do='place', design='part_1', spot=[0, 0, 60])
    assert dict(assembly.parts_list(assembly.compile_model(twice)))['part_1'] == 2
    taller = change(twice, 'part_1', {'do': 'size', 'name': 'part_1_height', 'text': '33'})
    assert b'33 mm' in taller.model.sources['part_1']
    for name in [p['name'] for p in Placing(twice, twice.root).record()['placed'] if p['design'] == 'part_1']:
        twice = edit(twice, do='delete', name=name)
    assert 'part_1' not in twice.sources and twice.sources.keys() == model.sources.keys()


def test_what_others_are_attached_to_stays():
    with pytest.raises(EditError, match='Cover is attached to it'):
        edit(box(), do='delete', name='body')
    alone = make_model([top('place one = block_shape;'), block('block')])
    with pytest.raises(EditError, match='at least one part'):
        edit(alone, do='delete', name='one')


def test_a_copy_goes_beside_the_first():
    again = change(laptop(), 'laptop_enclosure', {'do': 'again', 'name': 'battery_pack', 'size': 20})
    first, second = placed(again.model, 'battery_pack'), placed(again.model, again.show)
    assert second[0] > first[0] and second[1:] == first[1:]


def test_a_new_name_is_new_everywhere():
    model = edit(box(), do='rename', name='body', to='Bottom half')
    assert item(model, 'cover')['attach'] == ['under', 'bottom_half.rim']


# ------------------------------------------------------------------ inside a part of it

def test_a_shared_size_changes_in_every_part_that_has_it():
    model = laptop()
    made = change(model, 'base', {'do': 'size', 'name': 'width', 'text': '330'})
    assert {'laptop_enclosure', 'frame', 'deck', 'lid_cover', 'screen', 'bezel'} == set(made.also)
    assert all(b'let width = 330 mm;' in s for s in made.model.sources.values() if b'let width =' in s)


def test_a_part_that_is_changed_so_that_the_assembly_breaks_is_refused():
    model = box()
    with pytest.raises(EditError, match='rim'):  # the lid is attached to that point
        edit(model, 'box', do='code', text=model.sources['box'].decode().replace('export rim', 'export edge'))


def test_a_mistake_in_the_code_says_where():
    model = box()
    text = model.sources[model.root].decode().replace('height + lid_thickness', 'height + lidd')
    with pytest.raises(EditError) as error:
        edit(model, do='code', text=text)
    assert error.value.at and 'lidd' in text.splitlines()[int(error.value.at) - 1]


@pytest.mark.parametrize('asked', [{}, {'do': None}, {'do': 'move'}, {'do': 'move', 'name': 'screws'}, {'do': 'move', 'name': 'screws', 'along': 7, 'text': '1'},
                                   {'do': 'turn', 'name': 'screws', 'k': 9, 'axis': 'Z'}, {'do': 'turn', 'name': 'screws', 'k': 0, 'axis': 'Q'},
                                   {'do': 'pattern', 'name': 'screws', 'row': 5, 'at': 0, 'text': '1'}, {'do': 'pattern', 'name': 'screws', 'layout': 'spiral'},
                                   {'do': 'place', 'design': 'nothing'}, {'do': 'place', 'design': 'box_with_lid'}, {'do': 'attach', 'name': 'cover', 'mine': 1, 'to': 2},
                                   {'do': 'delete', 'name': 'nobody'}, {'do': 'move', 'name': 'screws', 'along': 0, 'text': '1; } place x = box; {'}])
def test_nonsense_is_refused_and_changes_nothing(asked):
    with pytest.raises(EditError):
        change(box(), 'box_with_lid', asked)


NAMES = ['body', 'cover', 'screws']
WHO = st.sampled_from(NAMES)
MM = st.decimals(-200, 200, places=2).map(str)
CHANGES = st.lists(st.one_of(
    st.fixed_dictionaries({'do': st.just('move'), 'name': WHO, 'along': st.integers(0, 2), 'text': MM, 'own': st.booleans()}),
    st.fixed_dictionaries({'do': st.just('turn'), 'name': WHO, 'k': st.integers(0, 2), 'axis': st.sampled_from('XYZ')}),
    st.fixed_dictionaries({'do': st.just('turn'), 'name': WHO, 'k': st.integers(0, 2), 'text': st.integers(-720, 720).map(str)}),
    st.fixed_dictionaries({'do': st.just('pattern'), 'name': WHO, 'layout': st.sampled_from(['single', 'grid', 'ring', 'at']), 'size': st.integers(1, 50)}),
    st.fixed_dictionaries({'do': st.just('again'), 'name': WHO, 'size': st.integers(1, 50)}),
    st.fixed_dictionaries({'do': st.just('attach'), 'name': WHO, 'to': st.none()}),
    st.fixed_dictionaries({'do': st.just('new part'), 'size': st.integers(1, 500), 'spot': st.just([1, 2, 3.5])}),
    st.fixed_dictionaries({'do': st.just('delete'), 'name': WHO}),
    st.fixed_dictionaries({'do': st.just('size'), 'name': st.sampled_from(['length', 'height']), 'text': st.integers(40, 200).map(str)})), max_size=6)


@given(CHANGES)
@settings(max_examples=examples(40), deadline=None)
def test_any_run_of_changes_leaves_an_assembly_that_compiles(asked):
    """Either the change is made and nothing else moved, or there is a reason and nothing changed. What is left is
    written as the language writes it, so it opens again as the same thing."""
    model = box()
    for one in asked:
        before = {n: placed(model, n) for n in Placing(model, model.root).placed}
        try:
            made = change(model, model.root, one)
        except EditError as exc:
            assert str(exc)
            continue
        model = made.model
        after = {n: placed(model, n) for n in Placing(model, model.root).placed}
        if one['do'] in ('turn', 'attach'):  # neither moves a part's own origin
            still = [n for n in before if item(model, n)['attach'] is None]
            assert {n: after[n] for n in still} == {n: before[n] for n in still}
        if one['do'] == 'again':
            assert {n: after[n] for n in before} == before and len(after) == len(before) + 1
    assert assembly.compile_model(make_model(assembly.split(assembly.one_file(model)))).hashes == assembly.compile_model(model).hashes
    assert {n for n, _ in model.units if n != model.root} == {placing.Placing(model, model.root).design_of(n) for n in placing.Placing(model, model.root).placed}
