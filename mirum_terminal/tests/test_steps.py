"""A design read as steps, and every change to them. No CAD kernel: what comes out has to compile, not to look good."""
import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import describe, reverie, steps
from mirum_terminal.steps import Design, EditError, change

MANIFOLD, HOUSING = ((reverie.DESIGNS / f'{n}.mir').read_bytes() for n in ('valve-manifold', 'motor-housing'))
PLATE = b'''language mirum "0.3";
design plate {
  let width = 40 mm; // across
  let height = 10 mm;
  // The body.
  sketch outline { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "u", width, "horizontal"],
    ["line", "vertical", "dv", 30 mm], ["line", "u", 0 mm, "horizontal"], ["close"]]; }
  extrude body { profile = outline; distance = height; }
  fillet corners { target = body; edges = body.side_edges; radius = 3 mm; }
  sketch bore_outline { plane = "XY"; offset = 0 mm; profile = [["circle", 20 mm, 15 mm, 4 mm]]; }
  extrude bore { profile = bore_outline; distance = height; }
  boolean drilled { operation = "subtract"; target = corners; tool = bore; }
}
'''
TOP = {'at': [10.2, 14.7, 10.0], 'normal': [0, 0, 1], 'size': 50.0, 'through': 10.0}


def do(source, **edit):
    made = change(source, edit)
    Design(made.source)
    return made.source


def refused(source, says, **edit):
    with pytest.raises(EditError, match=says):
        change(source, edit)


def order(source):
    return [name for name, _ in Design(source).tree()[0]]


def test_the_tree_is_the_order_of_work_with_tools_and_sketches_inside():
    tree, unused = Design(PLATE).tree()
    assert tree == [['body', [['outline', []]]], ['corners', []], ['drilled', [['bore', [['bore_outline', []]]]]]] and not unused
    names = [n for n, _ in Design(MANIFOLD).tree()[0]]
    assert names == ['raw_block', 'block', 'with_pressure', 'with_galleries', 'drilled_a', 'drilled_b', 'seated', 'plumbed', 'manifold']
    assert dict(Design(MANIFOLD).tree()[0])['seated'] == [['seat', [['seat_outline', []]]], ['seats', []]]


def test_every_step_of_a_design_is_in_its_tree_once_or_named_as_unused():
    source = do(PLATE, do='code', text=PLATE.decode().replace('  extrude body', '  sketch spare { plane = "YZ"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 1 mm]]; }\n  extrude body'))
    for each in (PLATE, MANIFOLD, HOUSING, source):
        design = Design(each)
        tree, unused = design.tree()
        seen = []

        def walk(nodes):
            for name, inside in nodes:
                seen.append(name)
                walk(inside)
        walk(tree)
        assert sorted([*seen, *unused]) == sorted(design.steps)
    assert unused == ['spare']


def test_a_field_knows_its_worth_its_formula_and_the_size_behind_it():
    record = Design(PLATE).record()
    distance = record['steps']['body']['fields'][1]
    assert (distance['text'], distance['worth'], distance['let']) == ('10 mm', '10 mm', 'height')
    rows = record['steps']['outline']['fields'][2]['rows']
    assert [r['kind'] for r in rows] == ['start', 'line', 'line', 'line', 'close'] and rows[1]['u']['let'] == 'width'
    assert rows[2]['v'] == {'how': 'by', 'text': '30 mm', 'worth': '30 mm', 'let': None, 'reads': []} and rows[2]['u'] == {'how': 'same'}
    seat = Design(MANIFOLD).record()['steps']['seat_outline']['fields'][1]
    assert (seat['text'], seat['worth'], seat['let']) == ('block_height - port_seat_depth', '48 mm', None)
    assert record['steps']['outline']['note'] == 'The body.'


def test_a_shared_size_changes_everywhere_unless_only_here_is_asked_for():
    both = do(PLATE, do='set', step='bore', field='distance', text='12')
    assert b'let height = 12 mm;' in both and both.count(b'distance = height;') == 2
    here = do(PLATE, do='set', step='bore', field='distance', text='12', own=True)
    assert b'let height = 10 mm;' in here and b'distance = 12 mm;' in here
    assert b'let width = 40 mm; // across' in both and b'// The body.' in both  # comments stay


@pytest.mark.parametrize('typed, written', [('5', '5 mm'), ('5mm', '5 mm'), (' 0.5  in ', '0.5 in'), ('.5', '0.5 mm'), ('width / 4', 'width / 4'),
                                            ('2*height', '2 * height'), ('sqrt(width * height)', 'sqrt(width * height)')])
def test_numbers_and_formulas_as_people_type_them(typed, written):
    assert f'radius = {written};'.encode() in do(PLATE, do='set', step='corners', field='radius', text=typed)


@pytest.mark.parametrize('typed, says', [('', 'Type a number'), ('5 kg', 'length'), ('nope', 'no size called nope'), ('-3', 'Radius|radius'), ('0', 'Radius|radius'),
                                         ('5 mm; } fillet x {', 'Type a number'), ('"5"', 'Type a number'), ('5 mm // x', 'Type a number'), ('body', 'no size called body'),
                                         ('5 5', 'Type one value'), ('9' * 500, 'Type a number'), ('width * width', 'length')])
def test_what_makes_no_sense_changes_nothing(typed, says):
    refused(PLATE, says, do='set', step='corners', field='radius', text=typed)


@pytest.mark.parametrize('edit', [{}, {'do': 'nope'}, {'do': 'set'}, {'do': 'set', 'step': 'corners', 'field': 'nope', 'text': '1'}, {'do': 'set', 'step': 'corners', 'field': 'radius', 'text': 5},
                                  {'do': 'outline', 'step': 'outline', 'rows': 'x'}, {'do': 'outline', 'step': 'outline', 'rows': [{'kind': 'line'}]}, {'do': 'outline', 'step': 'body', 'rows': []},
                                  {'do': 'add'}, {'do': 'add', 'kind': 'nope', **TOP}, {'do': 'add', 'kind': 'hole'}, {'do': 'add', 'kind': 'hole', 'at': [0, 0, float('nan')], 'normal': [0, 0, 1]},
                                  {'do': 'add', 'kind': 'fillet', 'edges': ['body.side_edge_1; }']}, {'do': 'add', 'kind': 'fillet', 'edges': []}, {'do': 'delete', 'name': None},
                                  {'do': 'move', 'name': 'corners', 'after': 'bore'}, {'do': 'rename', 'name': 'body', 'to': '9'}, {'do': 'rename', 'name': 'body', 'to': 'let'}, {'do': 'code', 'text': 3}])
def test_an_edit_that_is_not_one_is_refused_in_words(edit):
    with pytest.raises(EditError) as said:
        change(PLATE, edit)
    assert 'Traceback' not in str(said.value) and len(str(said.value)) > 10


def test_code_that_does_not_compile_is_refused_with_its_line():
    with pytest.raises(EditError) as said:
        change(PLATE, {'do': 'code', 'text': PLATE.decode().replace('= height;', '= heihgt;', 1)})
    assert said.value.at == '8' and 'line 8' in str(said.value)


def test_deleting_takes_what_only_that_step_used():
    gone = do(PLATE, do='delete', name='drilled')
    assert order(gone) == ['body', 'corners'] and b'bore' not in gone
    assert do(PLATE, do='delete', name='bore') == gone  # the hole's own shape goes with its cut
    assert order(do(PLATE, do='delete', name='corners')) == ['body', 'drilled']
    fewer = do(MANIFOLD, do='delete', name='seated')
    assert b'port_seat' not in fewer  # nor do its sizes stay behind
    assert b'tool = port_a;' in do(MANIFOLD, do='delete', name='ports_a')
    refused(PLATE, 'Every other step builds on Body', do='delete', name='body')
    refused(PLATE, 'made from this sketch', do='delete', name='outline')
    refused(PLATE, 'still used', do='delete', name='width')
    rim = do(PLATE, do='add', kind='chamfer', edges=['bore.end_edge_1'], size=50)
    refused(rim, 'Chamfer 1 uses edges or faces of Bore', do='delete', name='drilled')


def test_moving_keeps_each_step_with_its_own_tools():
    moved = do(PLATE, do='move', name='drilled', after='body')
    assert order(moved) == ['body', 'drilled', 'corners'] and moved.index(b'extrude bore ') < moved.index(b'boolean drilled') < moved.index(b'fillet corners')
    assert do(moved, do='move', name='drilled', after='corners') == do(PLATE, do='size', name='width', text='40 mm')
    refused(PLATE, 'stays first', do='move', name='body', after='corners')
    rim = do(PLATE, do='add', kind='chamfer', edges=['bore.end_edge_1'], size=50)
    early = do(rim, do='move', name='chamfer_1', after='body')  # reads well; building it says the rim is not there yet
    assert order(early) == ['body', 'chamfer_1', 'corners', 'drilled']


def test_new_steps_go_where_the_part_is_being_looked_at():
    middle = do(PLATE, do='add', kind='hole', after='body', **TOP)
    assert order(middle) == ['body', 'hole_1', 'corners', 'drilled']
    end = do(middle, do='add', kind='extrude', **TOP)
    assert order(end) == ['body', 'hole_1', 'corners', 'drilled', 'boss_1']
    refused(PLATE, 'part itself', do='add', kind='hole', after='bore', **TOP)
    refused(PLATE, 'flat face', do='add', kind='hole', at=[0, 0, 0], normal=[1, 1, 0])


def test_a_hole_keeps_its_face_when_its_depth_changes():
    deeper = do(do(PLATE, do='add', kind='cut', **TOP), do='set', step='cut_1_shape', field='distance', text='7')
    design = Design(deeper)
    assert design.measure('cut_1_sketch', 'offset') + design.measure('cut_1_shape', 'distance') == pytest.approx(10)


def test_repeating_a_hole_and_laying_the_copies_out_another_way():
    row = do(PLATE, do='add', kind='pattern', of='bore_outline', size=50)
    assert b'tool = drilled_pattern;' in row and Design(row).record()['steps']['drilled_pattern']['about'] == '2 copies'
    refused(row, 'repeated already', do='add', kind='pattern', of='drilled')
    refused(PLATE, 'joined to the part or cut from it', do='add', kind='pattern', of='corners')
    ring = do(row, do='set', step='drilled_pattern', field='arrangement', text='polar')
    assert [f['name'] for f in Design(ring).record()['steps']['drilled_pattern']['fields']] == ['target', 'arrangement', 'count', 'axis', 'step']
    assert b'spacing' in do(ring, do='set', step='drilled_pattern', field='arrangement', text='linear')


def test_names_are_made_from_what_people_type():
    named = do(PLATE, do='rename', name='drilled', to='Pivot hole #2')
    assert b'boolean pivot_hole_2 {' in named
    refused(PLATE, 'called Bore already', do='rename', name='drilled', to='bore')
    assert b'let rib_width = 4 mm;\n  // The body.' in do(PLATE, do='new size', name='Rib width', text='4 mm')


def test_a_requirement_is_changed_in_the_code_only():
    limited = PLATE.replace(b'  // The body.', b'  require { envelope = [width, 60 mm, 60 mm]; }\n  // The body.')
    refused(limited, 'change it in the code', do='size', name='width', text='30 mm')


def test_the_body_after_a_step_is_a_design_of_its_own():
    design = Design(MANIFOLD)
    for name in design.steps:
        if design.steps[name].kind not in ('sketch', 'pattern'):
            assert Design(design.upto(name)).last == name


def test_an_older_design_gets_formulas_when_that_changes_nothing():
    older = PLATE.replace(b'"0.3"', b'"0.2"')
    assert steps.newest(older) == PLATE and steps.newest(PLATE) == PLATE and steps.newest(b'nonsense') == b'nonsense'


def test_the_design_that_chatgpt_is_shown_can_be_edited():
    assert 'design motor_housing' in describe.instructions() and order(HOUSING)[0] == 'body'


# ------------------------------------------------------------------ what always holds

def _rows(source, name):
    return next(f for f in Design(source).record()['steps'][name]['fields'] if f['type'] == 'outline')['rows']


@pytest.mark.parametrize('source', [PLATE, MANIFOLD, HOUSING], ids=['plate', 'manifold', 'housing'])
def test_an_outline_sent_back_as_it_came_changes_nothing(source):
    for name, step in Design(source).steps.items():
        if step.kind == 'sketch':
            assert change(source, {'do': 'outline', 'step': name, 'rows': _rows(source, name)}).source == source


@settings(max_examples=examples(25))
@given(st.data())
def test_any_run_of_edits_gives_designs_that_compile_or_a_reason(data):
    """Whatever is done, in whatever order: the next design compiles and still has every body in its tree, or the edit
    is refused and there is no next design. ``change()`` compiles what it gives back, so this looks for anything that
    is neither."""
    source = data.draw(st.sampled_from([PLATE, MANIFOLD]))
    for _ in range(6):
        design = Design(source)
        name, other = (data.draw(st.sampled_from(sorted(design.steps))) for _ in range(2))
        amount = data.draw(st.sampled_from(['3', '12 mm', 'nope', '0.1 in', '2 * 3 mm', '90 deg']))
        fields = [f['name'] for f in design.record()['steps'][name]['fields']]
        edit = data.draw(st.sampled_from([
            {'do': 'delete', 'name': name}, {'do': 'move', 'name': name, 'after': other}, {'do': 'rename', 'name': name, 'to': 'renamed'},
            {'do': 'set', 'step': name, 'field': data.draw(st.sampled_from(fields)), 'text': amount},
            {'do': 'add', 'kind': data.draw(st.sampled_from(['hole', 'extrude', 'cut', 'loft', 'sweep', 'revolve'])), 'after': other, 'top': 10.0, **TOP},
            {'do': 'add', 'kind': 'pattern', 'of': name}]))
        try:
            source = change(source, edit).source
        except EditError as exc:
            assert str(exc)
            continue
        tree, _ = Design(source).tree()
        assert tree and reverie.compile_design(source)


@settings(max_examples=examples(12))
@given(st.permutations(['with_pressure', 'with_galleries', 'drilled_a', 'seated', 'manifold']), st.data())
def test_steps_can_be_put_in_any_order_and_back(wanted, data):
    source = MANIFOLD
    for before, name in zip(['block', *wanted], wanted):
        source = change(source, {'do': 'move', 'name': name, 'after': before}).source
    assert [n for n in order(source) if n in wanted] == wanted
    assert sorted(Design(source).steps) == sorted(Design(MANIFOLD).steps)
    back = ['raw_block', 'block', 'with_pressure', 'with_galleries', 'drilled_a', 'drilled_b', 'seated', 'plumbed', 'manifold']
    for before, name in zip(back[1:], back[2:]):
        source = change(source, {'do': 'move', 'name': name, 'after': before}).source
    assert order(source) == back and source == change(MANIFOLD, {'do': 'size', 'name': 'mid', 'text': 'block_width / 2'}).source


@settings(max_examples=examples(200))
@given(st.floats(min_value=1e-4, max_value=1e6))
def test_a_first_size_is_round_and_never_bigger_than_asked(value):
    size = steps.nice(value)
    assert value / 2.5 * (1 - 1e-9) <= size <= value * (1 + 1e-8) and steps.number(size) != '0'
