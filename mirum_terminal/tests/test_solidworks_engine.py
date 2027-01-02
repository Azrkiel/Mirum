"""The shapes of Reverie 0.10 in SolidWorks, and the macro that makes many parts and puts them together.

Everything runs on the stand-in of ``pretend_solidworks.py``, with bodies as sample points: no SolidWorks and no CAD kernel.
"""
import json
import math
import re

import numpy as np
import pytest
from basic import Array, BasicError, Program
from engines.complete.mir import Group, Part, at, turn
from hypothesis import assume, given, settings, strategies as st
from hypothesis_profiles import examples
from pretend_solidworks import Gone, ProgressBar, Samples, SolidWorks, Thing, mimic
from test_solidworks import OTHER_WAYS, RIGHT, Ran

from mirum_terminal import reverie
from mirum_terminal.solidworks import curves, engine

HERE = 'C:\\Engine\\'
SMOOTH = [(10, 0), (7, 8), (0, 9), (-8, 5), (-9, -3), (-2, -8), (6, -6)]


def part(name, draw, material='steel'):
    made = Part(name, material, 'loads', 'for a test')
    draw(made)
    return made


def bracket(p):
    """Turned, moved, grouped and repeated bodies."""
    arm = p.box((0, 30), (0, 10), (-3, 3))
    pegs = p.round(p.cyl(2, -6, 12, at(20, 15, 0)), 3, 8)
    tilted = p.move(arm, at(4, 2, 1) @ turn('Z', 30) @ turn('X', 20))
    row = p.row(p.group(tilted, pegs), 2, 18)
    p.join(p.cyl(12, -5, 45), row)


def screw(p):
    thread = p.coil([(3.9, -.4), (5, -.1), (5, .1), (3.9, .4)], 1.5, 6)
    p.join(p.cyl(4, -2, 12), thread)


def hose(p):
    p.pipe([(0, 0, 0), (40, 0, 0), (40, 30, 0), (40, 30, 35)], 8, 4, 2.5)


def lobe(p):
    p.extrude(p.outline([('loop', SMOOTH)]), 12)


def machine():
    a, b, c, d = (part(name, draw) for name, draw in (('bracket', bracket), ('screw', screw), ('hose', hose), ('lobe', lobe)))
    pair = Group('pair')
    pair.put(a)
    pair.put(b, at(50, 0, 0) @ turn('X', 90))
    pair.put(b, at(0, 50, 7) @ turn('Y', 35))
    top = Group('whole')
    top.put(pair)
    top.put(pair, at(0, 0, 200) @ turn('Z', 120) @ turn('X', 15))
    top.put(c, at(5, 6, 7))
    top.put(d, turn('Y', 90))
    return top


class Made:
    """A folder of steps, and runs of its macro on one disk."""

    def __init__(self, tree, kernel=None, measured=None):
        self.tree = tree
        irs = {n: reverie.compile_design(p.text().encode()).ir.model_dump(mode='json', exclude_none=True) for n, p in tree.parts().items()}
        self.kernel = kernel or Samples(np.concatenate([mimic(ir)[0].points for ir in irs.values()]))
        self.measured = measured or {n: mimic(ir, kernel=self.kernel)[1] for n, ir in irs.items()}
        self.files: dict = {}
        self.disk: dict = {}
        self.write()

    def write(self):
        self.folder = engine.whole(self.tree, 'Test', self.measured)
        return self

    def at(self, path):
        """The folder on the disk of the pretend computer, as ``write`` leaves it."""
        macro = self.folder.write(path)
        self.text = macro.read_text()
        for f in (path / 'steps').iterdir():
            self.files[f'{HERE}steps\\{f.name}'] = f.read_text().splitlines()
        return self

    def run(self, *, macro=HERE + 'Test.swb', chosen='', asked=None, answer=6, **pretend):
        program, self.app = Program(self.text), SolidWorks(self.kernel, **pretend)
        program.answer = answer
        program.files = self.app.files = self.files
        self.app.disk, self.app.macro, self.app.chosen = self.disk, macro, chosen
        was = self.files.get(HERE + 'report.txt', [])
        many = len(was)
        program.run(self.app)
        start, *questions, self.said = program.said
        self.question = ''.join(questions)
        assert asked is None or len(questions) == asked
        assert start.startswith('Test starts when you press OK')
        self.new = self.files.get(HERE + 'report.txt', [])[many:]
        return self.said

    def built(self):
        """The parts that this run made, and not the ones that it found done."""
        return [line.split(' ')[0] for line in self.new if line.endswith(' ...') and line.split(' ')[0] in self.folder.parts]

    def where(self):
        """Where each piece of the last assembly is, and where the tree has it."""
        return sorted((n[:-7], *(np.round([*a.T.ravel(), *m], 4) + 0.0).tolist()) for n, a, m in self.disk[HERE + 'SolidWorks\\Test.SLDASM'].leaves())

    def belongs(self):
        return sorted((p.name, *(np.round([*f[:3, :3].ravel(), *f[:3, 3]], 4) + 0.0).tolist()) for _, p, f in self.tree.leaves())

    def rows(self, text):
        self.files[HERE + 'progress.txt'] = text


@pytest.fixture
def made(tmp_path):
    return Made(machine()).at(tmp_path / 'out')


ALL = 'Test: 4 of 4 parts came out like in Mirum, and 8 of 8 pieces are in place.'


# ------------------------------------------------------------------ the new shapes, in a macro of one part

@pytest.mark.parametrize('draw, kinds', [(bracket, {'MoveCopyBody', 'LPattern', 'CirPattern'}), (screw, {'Helix', 'Sweep'}),
                                         (hose, {'3DProfileFeature', 'Sweep', 'CombineBodies'}), (lobe, {'Extrusion'})])
@pytest.mark.parametrize('ways', [{}, OTHER_WAYS, dict(refuse={'CreateFillet', 'CreateSpline2'})])
def test_each_new_shape_comes_back_whichever_way_solidworks_goes(draw, kinds, ways):
    ran = Ran(part('shape', draw).text().encode(), **ways)
    assert RIGHT in ran.said and not ran.script.left_out and ran.script.stops_at is None, ran.said
    assert kinds <= {f.kind for f in ran.doc.features} and len(ran.doc.bodies()) == 1


def test_a_body_that_moves_keeps_the_names_of_its_turns_and_is_not_copied_unless_it_is_used_again():
    def once(p):
        p.move(p.box((0, 9), (0, 5), (0, 3)), at(1, 2, 3) @ turn('Z', 30) @ turn('X', 20))

    def twice(p):
        a = p.box((0, 9), (0, 5), (0, 3))
        p.join(Part._step(p, 'copy', f'source = {a};'), p.move(a, turn('Z', 20)))
    ran = Ran(part('a', once).text().encode())
    assert ran.names('MoveCopyBody') == ['mo1_turn_1', 'mo1_turn_2', 'mo1'] and len(ran.doc.bodies()) == 1
    ran = Ran(part('a', twice).text().encode())
    assert ran.names('MoveCopyBody') == ['mo1'] and RIGHT in ran.said and len(ran.doc.bodies()) == 1


@pytest.mark.parametrize('hand', ['right', 'left'])
@pytest.mark.parametrize('rounds', [1, 2.3, 5])
def test_a_thread_goes_round_the_way_it_should(hand, rounds):
    """A thread the wrong way round has the same volume, and after whole turns the same centre."""
    source = part('s', lambda p: p.coil([(4, -.3), (5, 0), (4, .3)], 2, rounds, hand)).text().encode()
    for ways in ({}, dict(contrary=True)):
        ran = Ran(source, **ways)
        helix, = (f.specific() for f in ran.doc.features if f.kind == 'Helix')
        assert RIGHT in ran.said and helix['right'] is (hand == 'right') and helix['along'][2] == pytest.approx(1)


def test_an_outline_of_many_sides_or_with_a_curve_is_fixed_where_it_is():
    gear = [(r * math.cos(t), r * math.sin(t)) for k in range(40) for r, t in [(20 + k % 2, math.tau * k / 40)]]
    ran = Ran(part('g', lambda p: p.extrude(p.outline(gear), 5)).text().encode())
    sketch, = (f.specific for f in ran.doc.features if f.kind == 'ProfileFeature')
    assert RIGHT in ran.said and all(s.fixed for s in sketch.segments) and not sketch.feature.dimensions


@pytest.mark.parametrize('points', [
    [(29, 0), ('arc', 0, 29, -29, 0), (-27, 0), ('arc', 0, 27, 27, 0)],  # half of a bearing shell
    [(20, 0), ('arc', 20 * math.cos(.5), 20 * math.sin(.5), 20 * math.cos(1), 20 * math.sin(1)),  # a slot bent round the middle
     (14 * math.cos(1), 14 * math.sin(1)), ('arc', 14 * math.cos(.5), 14 * math.sin(.5), 14, 0)],
    [(5, 0), ('arc', 5 * math.cos(.4), 5 * math.sin(.4), 5 * math.cos(.8), 5 * math.sin(.8)),  # an arc in two, and another
     ('arc', 5 * math.cos(1.2), 5 * math.sin(1.2), 0, 5), (0, 9), ('arc', 9 * math.cos(.8), 9 * math.sin(.8), 9, 0)]])
@pytest.mark.parametrize('ways', [{}, dict(contrary=True)])
def test_arcs_round_one_place_are_set_fully_and_once(points, ways):
    """SolidWorks gives such arcs one centre. Each then holds its ends at one distance from it, so a size for every end is one
    too many, and it showed a warning on the half shell of a rod."""
    ran = Ran(part('a', lambda p: p.extrude(p.outline(points), 5)).text().encode(), **ways)
    assert RIGHT in ran.said and not ran.loose(), (ran.said, ran.loose())


def test_a_smooth_loft_and_what_is_made_from_it_may_be_a_little_off():
    def draw(p):
        p.join(p.cyl(3, -2, 32), p.loft([(0, [(-9, -9), (9, -9), (9, 9), (-9, 9)]), (15, [(-5, -5), (5, -5), (5, 5), (-5, 5)]),
                                         (30, [(-9, -9), (9, -9), (9, 9), (-9, 9)])], 'smooth'))
    source = part('l', draw).text().encode()
    ir = reverie.compile_design(source).ir.model_dump(mode='json', exclude_none=True)
    lines = [line.split('\t') for line in engine.steps(ir, source, mimic(ir)[1])[1]]
    slack = {w[1]: float(w[-2]) / float(w[-6]) for w in lines if w[0] in ('Loft', 'Combine', 'Extrude')}
    assert slack == {'ex1': pytest.approx(1e-4, rel=.1), 'lo1': pytest.approx(2e-3, rel=.01), 'bo1': pytest.approx(2e-3, rel=.01)}


@pytest.mark.parametrize('draw, wide', [(screw, {'Coil': 5e-4, 'Extrude': 1e-4, 'Combine': 5e-4}), (lobe, {'Extrude': 3e-4}), (hose, {'Combine': 1e-4})])
def test_how_far_off_a_step_may_be_goes_by_its_shape(draw, wide):
    source = part('l', draw).text().encode()
    ir = reverie.compile_design(source).ir.model_dump(mode='json', exclude_none=True)
    lines = [line.split('\t') for line in engine.steps(ir, source, mimic(ir)[1])[1]]
    assert {w[0]: pytest.approx(float(w[-2]) / float(w[-6]), rel=.01) for w in lines if w[0] in wide} == wide


def test_a_long_thread_has_more_room_along_its_axis_and_only_there():
    """A thread of 26 turns was 0.006 mm off along its axis in SolidWorks, with 0.014 % more volume at one end."""
    def lines(turns):
        source = part('s', lambda p: p.move(p.coil([(3, -.4), (4, -.1), (4, .1), (3, .4)], 1, turns), at(9, 0, 0))).text().encode()
        ir = reverie.compile_design(source).ir.model_dump(mode='json', exclude_none=True)
        return {w[0]: w for w in (line.split('\t') for line in engine.steps(ir, source, mimic(ir)[1])[1])}
    short, long = lines(2), lines(26)
    size = float(long['Coil'][-6]) ** (1 / 3)
    assert float(long['Coil'][-1]) == pytest.approx(1e-4 + 5e-4 * size, rel=.01)  # the macro adds to it along the axis
    assert float(long['ShiftBody'][-1]) == pytest.approx(1e-4 + 5e-4 * max(size, 26), rel=.01)
    assert float(short['ShiftBody'][-1]) < float(long['ShiftBody'][-1])


@pytest.mark.parametrize('ways', [{}, dict(contrary=True)])
def test_a_volume_that_is_off_never_moves_a_body_that_is_where_it_should_be(tmp_path, ways):
    """In the first real run each volume of a thread was a little over its limit. The macro then tried every step the other
    way round as well, and kept that: a spring ended a metre away."""
    made = Made(machine()).at(tmp_path / 'out')
    made.run(**ways)
    right = {path: [made.kernel.measure(b.shape) for b in doc.bodies()] for path, doc in made.disk.items() if path.endswith('PRT')}
    made.disk.clear(), made.files.pop(HERE + 'progress.txt')
    made.run(swollen=1.02, **ways)
    assert made.said.startswith('Test: 0 of 4 parts came out like in Mirum, and 8 of 8 pieces are in place. 8 of those pieces are of a part that did not')
    for path, bodies in right.items():
        now = [made.kernel.measure(b.shape) for b in made.disk[path].bodies()]
        assert [v for v, _ in now] == [v for v, _ in bodies] and np.allclose([c for _, c in now], [c for _, c in bodies], atol=1e-6)


def test_what_passed_on_the_wider_limit_and_what_solidworks_warns_about_is_in_the_report(made):
    assert made.run(swollen=1.0002, faults={'co1': (51, True)}).startswith('Test: 1 of 4 parts')
    assert any(line.endswith('1 within the wider limit, 0 with a warning in SolidWorks') for line in made.new), made.new
    assert 'SolidWorks says 51 about co1 (Sweep), only a warning: True' in '\n'.join(made.new)


# ------------------------------------------------------------------ the whole folder

def test_the_macro_makes_every_part_and_puts_every_piece_in_its_place(made):
    assert made.run().startswith(ALL) and 'Every step of every part' in made.said
    assert made.built() == list(made.folder.parts) and len(made.said) < 1000
    assert {p.rsplit('\\', 1)[-1] for p in made.disk} == {'bracket.SLDPRT', 'screw.SLDPRT', 'hose.SLDPRT', 'lobe.SLDPRT',
                                                         'pair.SLDASM', 'Test.SLDASM'}
    got = sorted((n[:-7], *np.round([*a.T.ravel(), *m], 5) + 0.0) for n, a, m in made.disk[HERE + 'SolidWorks\\Test.SLDASM'].leaves())
    want = sorted((p.name, *np.round([*f[:3, :3].ravel(), *f[:3, 3]], 5) + 0.0) for _, p, f in made.tree.leaves())
    assert [g[0] for g in got] == [w[0] for w in want] and np.allclose([g[1:] for g in got], [w[1:] for w in want], atol=1e-4)
    for doc in made.disk.values():
        if hasattr(doc, 'components'):
            assert doc.fixed == doc.components  # nothing moves by a pull with the mouse
    # It leaves SolidWorks as it was, with only the whole thing open.
    assert made.app.opened == {HERE + 'SolidWorks\\Test.SLDASM'} and made.app.toggles == {10: True, 100: True}
    assert made.app.shown and len(made.disk[HERE + 'SolidWorks\\hose.SLDPRT'].MaterialPropertyValues) == 9


@pytest.mark.parametrize('ways', [OTHER_WAYS, dict(same_names=True), dict(refuse={'AddComponents3'}), dict(refuse={'AddComponents3'}, contrary=True),
                                  dict(silent={'Body-Move/Copy', 'Combine', 'Sweep', 'LPattern'})])
def test_it_gets_there_the_other_ways_too(made, ways):
    """With bodies that all have one name it has to fall back on measuring them."""
    assert made.run(**ways).startswith(ALL + '\r\n\r\nEvery step')
    assert made.where() == made.belongs()


def test_a_piece_that_stays_in_the_wrong_place_is_not_counted(made):
    """It used to say that all were in place, and only further down that some were not."""
    made.run(refuse={'AddComponents3', 'MathUtility'})
    assert made.where() != made.belongs()
    assert '1 of 8 pieces are in place' in made.said and 'pair: 2 of 3 pieces are not where they belong' in made.said


def test_a_rough_measurement_is_made_again_finely(made):
    """SolidWorks said 0.03 % too much of a turned curve, and put its centre off its own axis. The shape was right."""
    assert made.run(rough=lambda *_: (4e-4, (.004, 0, 0))).startswith(ALL + '\r\n\r\nEvery step')
    assert 'measured finely: volume' in '\n'.join(made.new)
    made.disk.clear(), made.rows([])
    made.run(rough=lambda *_: (4e-4, (1e-4, 0, 0)), refuse={'GetMassProperties2'})
    assert 'bracket: 11 of 11' in made.said and 'lobe:' not in made.said and made.where() == made.belongs()  # a curve has room for that


def test_a_step_that_solidworks_measures_roughly_is_judged_by_the_finished_part(tmp_path):
    """It measured a camshaft 0.06 % out and its centre 0.6 mm off, beside other bodies. The finished one was right."""
    def draw(p):
        last = p.cyl(7, 20, 24)
        p.join(p.join(p.cyl(5, 0, 30), p.cyl(8, 10, 14)), last)
    top = Group('whole')
    top.put(part('shaft', draw))
    made = Made(top).at(tmp_path / 'out')
    halfway = made.measured['shaft']['bo1'][0]

    def rough(share, way):
        return lambda kernel, shape, volume, middle: (share, (way, 0, 0)) if volume == halfway else (0.0, (0.0, 0.0, 0.0))
    made.run(rough=rough(6e-4, .6), refuse={'UseSelected'})
    assert made.said.startswith('Test: 1 of 1 parts'), made.said
    assert 'step bo1 is a little off, so the finished part decides' in '\n'.join(made.new)
    # Not for a step that is further off than a measurement can be, and not when the finished part is off as well.
    for ways in (dict(rough=rough(.02, 0)), dict(rough=lambda *_: (6e-4, (0.0, 0.0, 0.0)))):
        made.disk.clear(), made.rows([])
        assert made.run(**ways, refuse={'UseSelected', 'GetMassProperties2'}).startswith('Test: 0 of 1 parts')


def test_basic_locks_an_array_while_an_element_of_it_is_handed_on():
    """Error 10 stopped the last Combine of fifteen parts of the W18."""
    text = """Option Explicit
Dim rows() As Variant
Sub Longer(ByVal one As Variant)
    ReDim Preserve rows(5)
End Sub
Sub main()
    Dim held As Variant
    ReDim rows(2)
    held = rows(1)
    Longer held
    MsgBox "a copy may"
    Longer rows(1)
End Sub
"""
    program = Program(text)
    with pytest.raises(BasicError, match='fixed or temporarily locked'):
        program.run(None)
    assert program.said == ['a copy may']


def test_a_stop_between_the_assemblies_leaves_no_old_count(made):
    made.run(refuse={'Sweep'})
    assert '7 of 8 pieces' in made.said
    old = [r for r in made.files[HERE + 'progress.txt'] if r.split('\t')[1] == 'Test']
    made.files[HERE + 'steps\\parts.txt'][0] = made.files[HERE + 'steps\\parts.txt'][0].replace('engine\t', 'engine\tnew')
    assert made.run().startswith(ALL)
    # As if it had stopped after the last part and before the last assembly.
    made.rows([r for r in made.files[HERE + 'progress.txt'] if r.split('\t')[1] != 'Test'] + old)
    assert made.run().startswith(ALL) and made.built() == [] and 'Test ...' in made.new and 'pair ...' not in made.new


def test_a_new_macro_in_the_same_folder_keeps_what_is_good(made, tmp_path):
    """Its zip is taken out over the old folder. What matched stays, what did not is made again, and so are the assemblies."""
    made.run(refuse={'Sweep'})
    good = {n for n in ('bracket', 'lobe') if f'{n}:' not in made.said}
    again = Made(made.tree, made.kernel)
    again.files, again.disk = made.files, made.disk
    was = dict(made.disk)
    again.at(tmp_path / 'next')
    again.files[HERE + 'steps\\parts.txt'][0] = again.files[HERE + 'steps\\parts.txt'][0].replace('engine\t', 'engine\tnew')
    assert again.run().startswith(ALL) and set(again.built()) == {'screw', 'hose'} and len(good) == 2
    assert all(again.disk[f'{HERE}SolidWorks\\{n}.SLDPRT'] is was[f'{HERE}SolidWorks\\{n}.SLDPRT'] for n in good)
    assert all(again.disk[f'{HERE}SolidWorks\\{n}.SLDASM'] is not was.get(f'{HERE}SolidWorks\\{n}.SLDASM') for n in ('pair', 'Test'))
    assert again.where() == again.belongs()


def test_a_few_parts_with_every_kind_of_step_come_first_and_it_asks_when_they_are_wrong(tmp_path):
    top = Group('whole')
    for k in range(4):
        top.put(part(f'peg_{k}', lambda p: p.cyl(3 + k, 0, 9)), at(20 * k, 0, 0))
    top.put(part('screw', screw), at(0, 50, 0))
    top.put(part('bracket', bracket), at(0, 100, 0))
    made = Made(top).at(tmp_path / 'out')
    kinds = {name: {line.split('\t')[0] for line in lines} for name, (_, lines, _) in made.folder.parts.items()}
    first, rest = list(kinds)[:made.folder.early], list(kinds)[made.folder.early:]
    assert set().union(*(kinds[n] for n in first)) == set().union(*kinds.values()) and rest
    assert [made.folder.parts[n][0] for n in rest] == sorted(made.folder.parts[n][0] for n in rest)
    made.run(refuse={'Sweep'}, asked=1)
    assert 'of the first' in made.question and 'screw' in made.question and made.built() == first
    assert 'Running the macro again goes on' in made.said
    made.run(refuse={'Sweep'}, asked=0)  # running it again is to go on
    assert made.built() == rest and '6 of 6 pieces' in made.said
    made.rows([])
    assert made.run(refuse={'Sweep'}, asked=1, answer=7).startswith('Test: 5 of 6 parts') and len(made.built()) == 6


def test_a_second_run_makes_nothing_again(made):
    made.run()
    assert made.run().startswith(ALL) and made.built() == []


def test_a_run_that_was_broken_off_goes_on_where_it_was(made):
    made.run()
    del made.disk[HERE + 'SolidWorks\\hose.SLDPRT'], made.files[HERE + 'SolidWorks\\hose.SLDPRT']
    rows = [r for r in made.files[HERE + 'progress.txt'] if '\those\t' not in r]
    begun = next(r for r in made.files[HERE + 'progress.txt'] if r.startswith('start\those\t'))
    made.rows([*rows, begun])
    assert made.run().startswith(ALL) and made.built() == ['hose']
    assert '  pi1' in made.new  # each step is written down before it is made
    made.rows([*rows, begun, begun])
    assert made.run().startswith(ALL) and made.built() == ['hose']  # twice can be chance
    made.rows([*rows, begun, begun, begun])
    assert 'hose: left out, because SolidWorks stopped three times' in made.run() and made.built() == []
    assert '3 of 4 parts' in made.said and '7 of 8 pieces' in made.said


def pegs(many):
    """Many small parts, and an assembly in an assembly."""
    low, top = Group('low'), Group('whole')
    for k in range(many):
        (low if k % 2 else top).put(part(f'peg_{k}', lambda p: p.cyl(3 + k / 50, 0, 9)), at(20 * k, 0, 0))
    top.put(low)
    return top


def sooner(made, parts, assemblies):
    """The macro rests after fewer parts, so that a test needs fewer."""
    first, mark, second = made.text.partition('NeedsRest(200)')
    assert mark and second.count(mark) == 1
    made.text = f'{first}NeedsRest({parts}){second.replace(mark, f"NeedsRest({assemblies})")}'
    return made


def rests(made, **pretend):
    """Runs it, each time in a fresh SolidWorks, until it says that it is done. Gives how many parts each run made."""
    counts = []
    while len(counts) < 9:
        said = made.run(**pretend)
        counts.append(len(made.built()))
        if 'needs a fresh start' not in said:
            return counts
        assert 'close SolidWorks, open it again and run this again' in said and 'report.txt' not in said
    raise AssertionError(counts)


def test_it_stops_for_a_fresh_solidworks_before_that_closes_by_itself(tmp_path):
    """SolidWorks 2027 closed by itself with the 150th new file since it was opened, and another time it made 213 and did not."""
    made = sooner(Made(pegs(200)).at(tmp_path / 'out'), 90, 60)
    assert rests(made, patience=100) == [90, 90, 20]
    assert made.said.startswith('Test: 200 of 200 parts came out like in Mirum, and 200 of 200 pieces') and made.where() == made.belongs()
    assert '  new file 20, Windows handles 900 and 1200' in made.new


def test_it_rests_before_the_assemblies_too_and_after_files_of_another_run(tmp_path):
    made = sooner(Made(pegs(70)).at(tmp_path / 'out'), 90, 60)
    assert rests(made) == [70, 0] and made.said.startswith('Test: 70 of 70 parts') and '70 of 70 pieces' in made.said
    made.disk.clear(), made.rows([])
    made.run(made=60)
    assert len(made.built()) == 40 and '40 of 70 parts are done' in made.said  # some parts every time, whatever the number says
    made.run(made=100)
    assert made.said.startswith('Test: 70 of 70 parts') and '70 of 70 pieces' in made.said


def test_it_rests_when_solidworks_holds_too_much_of_windows(tmp_path):
    made = Made(pegs(30)).at(tmp_path / 'out')
    assert rests(made, leak=600) == [12, 12, 6]
    assert made.said.startswith('Test: 30 of 30 parts') and made.where() == made.belongs()


def test_assemblies_from_before_a_part_was_made_again_are_put_together_again(tmp_path):
    made = sooner(Made(pegs(70)).at(tmp_path / 'out'), 90, 60)
    rests(made)
    was = made.disk[HERE + 'SolidWorks\\low.SLDASM']
    made.rows([r.replace('good\t', 'odd\t') if '\tpeg_' in r else r for r in made.files[HERE + 'progress.txt']])
    made.files[HERE + 'steps\\parts.txt'][0] = made.files[HERE + 'steps\\parts.txt'][0].replace('engine\t', 'engine\tnew')
    assert rests(made) == [70, 0] and made.disk[HERE + 'SolidWorks\\low.SLDASM'] is not was
    assert made.run().startswith('Test: 70 of 70') and 'low ...' not in made.new  # and once that is done, nothing more


def test_when_solidworks_closes_the_report_ends_with_the_step_that_it_was_at(made):
    with pytest.raises(Gone):
        made.run(patience=2)
    lines = made.files[HERE + 'report.txt']
    name = list(made.folder.parts)[2]
    assert lines[-1] == f'{name} ...' and made.files[HERE + 'progress.txt'][-1].startswith(f'start\t{name}\t')
    assert made.run().startswith(ALL) and len(made.built()) == 2 and '  co1' in made.files[HERE + 'report.txt']


def test_solidworks_draws_nothing_while_a_part_is_made_and_draws_again_after(made):
    program, app, seen, after = Program(made.text), SolidWorks(made.kernel), set(), []
    program.files = app.files = made.files
    on = lambda doc: (app.CommandInProgress, doc.FeatureManager.EnableFeatureTree, doc.SketchManager.DisplayWhenAdded, doc.ActiveView().EnableGraphicsUpdate)

    def drew(doc):
        seen.add(on(doc))

    def closing(title):
        after.extend(on(app.disk[p]) for p in app.opened if title.endswith('.SLDPRT') and p.endswith('\\' + title))
    app.macro, app.drew, app.closing = HERE + 'Test.swb', drew, closing
    program.run(app)
    assert program.said[-1].startswith(ALL)
    assert seen == {(True, False, False, False)} and len(after) >= 4 and set(after) == {(False, True, True, True)}


def test_nothing_of_a_part_is_held_when_it_is_closed(made):
    """SolidWorks cannot clear away what the macro still has. It used to keep the features and bodies of the part before."""
    program, app, held = Program(made.text), SolidWorks(made.kernel), []
    program.files = app.files = made.files

    def closing(title):
        if title.endswith('.SLDPRT'):
            values = [v for c in program.fixed.values() for v in (c.value.items or [] if isinstance(c.value, Array) else [c.value])]
            held.append([v for v in values if isinstance(v, Thing) and not isinstance(v, (SolidWorks, ProgressBar))])
    app.macro, app.closing = HERE + 'Test.swb', closing
    program.run(app)
    assert program.said[-1].startswith(ALL) and len(held) >= 4 and not any(held[:4]), held  # after the parts, the open assembly is right to be there


def test_only_what_changed_is_made_again(made, tmp_path):
    made.run()
    made.tree.parts()['lobe'].steps[-1] = made.tree.parts()['lobe'].steps[-1].replace('12 mm', '13 mm')
    again = Made(made.tree, made.kernel)
    again.files, again.disk = made.files, made.disk
    again.at(tmp_path / 'next')
    assert again.run().startswith(ALL) and again.built() == ['lobe']


def test_a_step_that_fails_costs_what_is_made_from_it_and_no_more(made):
    """The thread does not come, so the screw is made without it, is named, and still goes in."""
    made.run(refuse={'Sweep'})
    assert '2 of 4 parts' in made.said and 'screw: 3 of 5 steps were made. Step "co1" is missing' in made.said
    assert 'hose: none of its steps worked' in made.said and '7 of 8 pieces' in made.said and 'report.txt' in made.said
    assert len(made.disk[HERE + 'SolidWorks\\screw.SLDPRT'].bodies()) == 1
    # A new script, and only the two that did not come out are made again.
    made.files[HERE + 'steps\\parts.txt'][0] = made.files[HERE + 'steps\\parts.txt'][0].replace('engine\t', 'engine\tnew')
    assert made.run().startswith(ALL) and set(made.built()) == {'screw', 'hose'}


def test_one_body_that_does_not_combine_is_left_out_and_named(tmp_path):
    def draw(p):
        p.cut(p.box((0, 80), (0, 20), (0, 10)), *(p.cyl(2 + k / 4, -1, 11, at(8 + 15 * k, 10, 0)) for k in range(5)))
    top = Group('whole')
    top.put(part('plate', draw))
    made = Made(top).at(tmp_path / 'out')
    bad = made.measured['plate']['ex4']
    assert made.run(awkward=bad[0]).startswith('Test: 0 of 1 parts') and 'without one piece' in made.said
    assert f'{round(bad[1][0], 1):g}, ' in made.said and '1 of 1 pieces' in made.said
    body, = made.disk[HERE + 'SolidWorks\\plate.SLDPRT'].bodies()
    assert made.kernel.measure(body.shape)[0] > made.measured['plate']['bo1'][0]
    made.files.pop(HERE + 'progress.txt')
    assert made.run(most=2).startswith('Test: 1 of 1 parts')  # too many at a time, but not one too many


def test_without_its_folder_it_says_what_to_do(made):
    assert 'Take everything out of the zip first' in made.run(macro='C:\\Temp\\Test.swb')
    assert made.run(macro='C:\\Temp\\Test.swb', chosen=HERE + 'steps\\parts.txt').startswith(ALL)


def test_it_asks_to_close_what_is_still_open_from_an_earlier_run(made):
    """SolidWorks cannot save a part under the name of another one that is open, in whatever folder that is."""
    made.run()
    before, old = dict(made.disk), made.app
    made.files.pop(HERE + 'progress.txt')
    program = Program(made.text)
    program.files = made.files
    old.opened = {HERE + 'SolidWorks\\hose.SLDPRT'}
    program.run(old)
    assert 'hose.SLDPRT is still open' in program.said[-1] and 'Close All' in program.said[-1] and made.disk == before


def test_a_part_that_cannot_be_saved_is_named_and_the_rest_goes_on(made):
    made.run(refuse={HERE + 'SolidWorks\\screw.SLDPRT'})
    assert 'screw: SolidWorks did not save this part' in made.said and '3 of 4 parts' in made.said and '4 of 8 pieces' in made.said


def test_the_files_are_what_windows_and_basic_expect(tmp_path):
    made = Made(machine())
    made.folder.write(tmp_path / 'out')
    for path in (tmp_path / 'out').rglob('*.*'):
        data = path.read_bytes()
        assert data.isascii() and data.count(b'\n') == data.count(b'\r\n')
    assert made.folder.pieces() == 8 and sorted(p.name for p in (tmp_path / 'out/steps').iterdir()) == [
        'bracket.txt', 'hose.txt', 'lobe.txt', 'parts.txt', 'screw.txt']
    with pytest.raises(ValueError):
        engine._line('Note', 'a\tb')
    assert engine.colour('gear steel') != engine.colour('viton') and engine.colour('unheard of') == engine.PLAIN


# ------------------------------------------------------------------ any shape

def on_a_curve(ran):
    """Whether one of the sample points is so near a free curve that it says nothing. SolidWorks and Mirum may differ there by
    less than a thousandth of a millimetre, and one of 700 points is already more than a volume may be off."""
    return any(mimic(ran.ir, kernel=ran.kernel, aside=by)[1] != ran.measured for by in (-.003, .003))


@settings(max_examples=examples(40))
@given(st.data())
def test_any_part_of_moved_bent_and_wound_bodies_comes_back(data):
    def num(low, high):
        return data.draw(st.integers(low, high))

    def place():
        m = at(num(-30, 30), num(-30, 30), num(-30, 30))
        for _ in range(num(0, 3)):
            m = m @ turn(data.draw(st.sampled_from('XYZ')), num(-170, 170))
        return m

    def draw(p):
        made = []
        for _ in range(num(2, 4)):
            kind = data.draw(st.sampled_from(['box', 'coil', 'pipe', 'curve', 'ring']))
            if kind == 'box':
                s = p.box((0, num(5, 20)), (0, num(5, 20)), (0, num(5, 20)))
            elif kind == 'coil':
                s = p.coil([(6, -1), (9, 0), (6, 1)], num(3, 6), num(1, 9) / 2, data.draw(st.sampled_from(['left', 'right'])))
            elif kind == 'pipe':
                s = p.pipe([(0, 0, 0), (num(20, 40), 0, 0), (num(20, 40), num(20, 40), num(-20, 20))], 6, 4, num(0, 1) * 2)
            elif kind == 'curve':
                s = p.extrude(p.outline([(0, 0), (20, 0), ('curve', [(num(15, 25), 8), (num(5, 15), 14), (0, 10)])]), num(4, 15))
            else:
                s = p.round(p.cyl(3, 0, 10, at(12, 0, 0)), num(2, 5))
            made.append(p.move(s, place()))
        base = p.cyl(num(8, 20), -15, 15)
        (p.join if data.draw(st.booleans()) else p.cut)(base, *made)
    ran = Ran(part('any', draw).text().encode(), contrary=data.draw(st.booleans()), shy=data.draw(st.booleans()),
              refuse=data.draw(st.sampled_from([(), {'CreateFillet'}])))
    assume(RIGHT in ran.said or not on_a_curve(ran))
    assert RIGHT in ran.said and not ran.script.left_out and len(ran.doc.bodies()) == 1, ran.said


def test_a_sample_point_on_a_curve_is_told_from_a_wrong_body():
    """The case that the property above found on Linux: one point of 707 is within a thousandth of a millimetre of the curve.
    Only a step on the way was off by it, so now the finished part decides, and that one is right."""
    def draw(p):
        curved = p.extrude(p.outline([(0, 0), (20, 0), ('curve', [(23, 8), (13, 14), (0, 10)])]), 4)
        p.cut(p.cyl(8, -15, 15), p.move(curved, at(0, 0, 0)), p.move(p.box((0, 5), (0, 5), (0, 5)), at(0, 0, 0)))
    ran = Ran(part('any', draw).text().encode())
    assert RIGHT in ran.said and on_a_curve(ran)
    straight = Ran(part('any', bracket).text().encode(), swollen=1.01)
    assert RIGHT not in straight.said and not on_a_curve(straight)


@settings(max_examples=examples(25))
@given(st.lists(st.integers(20, 40), min_size=3, max_size=9), st.booleans())
def test_a_curve_gets_enough_points_that_any_spline_through_them_is_the_same(far, closed):
    points = [(r * math.cos(math.tau * k / len(far)), r * math.sin(math.tau * k / len(far))) for k, r in enumerate(far)]
    curve, stretches = curves.Curve(points, closed), curves.through(points, closed)
    assert len(stretches) == (2 if closed else 1) and stretches[0][0] == pytest.approx(points[0])
    assert stretches[-1][-1] == pytest.approx(points[0] if closed else points[-1])
    close = curves.CLOSE + curves.WIDE * 80
    mine = curve.at(np.linspace(0, curve.t[-1], 2001))
    for row in stretches:
        for other in (curves.Curve(row, natural=True), curves.Curve(row)):
            spots = other.at(np.linspace(0, other.t[-1], 200))
            off = np.sqrt(((spots[:, None] - mine[None]) ** 2).sum(-1)).min(1)
            assert off.max() < 2 * close + curve.t[-1] / 2000


# ------------------------------------------------------------------ a long part that is saved on the way

def rack(p):
    """More than a hundred steps, with turned, moved, grouped and repeated bodies that wait for the last ones."""
    plate = p.box((0, 60), (0, 40), (0, 6))
    pegs = [p.cyl(1.5 + k / 40, 0, 12, at(4 + 5 * (k % 11), 4 + 7 * (k // 11), 0)) for k in range(50)]
    arm = p.move(p.box((0, 30), (0, 10), (-3, 3)), at(4, 2, 1) @ turn('Z', 30) @ turn('X', 20))
    row = p.row(p.cyl(2, 0, 20, at(5, 38, 0)), 4, 12)
    p.cut(p.join(plate, p.group(arm, row)), p.group(*pegs))


@pytest.fixture(scope='module')
def long(tmp_path_factory):
    tree = Group('whole')
    tree.put(part('rack', rack), at(0, 0, 0))
    tree.put(part('lobe', lobe), at(90, 0, 0))
    made = Made(tree).at(tmp_path_factory.mktemp('long') / 'out')
    assert made.folder.parts['rack'][0] > 100 and made.run().startswith('Test: 2 of 2') and len([line for line in made.new if 'saved after' in line]) >= 2
    return made, ends(made)


def ends(made):
    """What the finished part is: every feature with its sizes, and the bodies that are left."""
    doc = made.disk[HERE + 'SolidWorks\\rack.SLDPRT']
    return ([(f.Name, f.kind, [(d.Name, d.SystemValue) for d in f.dimensions]) for f in doc.features],
            [made.kernel.measure(b.shape) for b in doc.bodies()])


def afresh(made):
    made.files = {k: v for k, v in made.files.items() if '\\steps\\' in k}
    made.disk = {}


def stops(made, fuse, **more):
    """One run that SolidWorks breaks off after so many calls. False when it got to the end before."""
    was = len(made.files.get(HERE + 'report.txt', []))
    try:
        made.run(fuse=fuse, **more)
    except Gone:
        made.new = made.files.get(HERE + 'report.txt', [])[was:]
        return True
    return False


@pytest.mark.parametrize('renames', [False, True])
def test_wherever_solidworks_closes_in_a_long_part_it_ends_as_in_one_go(long, renames):
    made, whole = long
    for at_ in range(renames * 17, 400, 31):
        afresh(made)
        broken = stops(made, at_)
        assert made.run(renames=renames).startswith('Test: 2 of 2'), (at_, made.said)
        assert ends(made) == whole, at_
        assert not any('partway' in f for f in made.files)
        if not broken:
            break
        saved = [r.split('\t') for r in made.files[HERE + 'progress.txt'] if r.startswith('saved\track')]
        assert at_ < 150 or saved
    assert not broken


def test_it_goes_on_from_the_last_save_through_many_stops(long):
    made, whole = long
    afresh(made)
    said = []
    while stops(made, 90, renames=True):
        said += [line for line in made.new if 'goes on after' in line]
        assert len(said) < 9
    assert len(said) >= 2 and made.said.startswith('Test: 2 of 2') and ends(made) == whole


def saved_twice(made):
    afresh(made)
    for fuse in range(120, 400, 7):
        afresh(made)
        assert stops(made, fuse)
        rows = [r.split('\t') for r in made.files[HERE + 'progress.txt'] if r.startswith('saved')]
        if len(rows) == 2:
            return [HERE + f'partway\\rack_partway_{r[5]}' for r in rows]
    raise AssertionError('never saved twice')


@pytest.mark.parametrize('harm, says', [('text', 'the text beside it is not whole'), ('part', 'did not open it'), ('both', None), ('bodies', 'bodies and not')])
def test_a_save_that_is_not_whole_is_left_alone(long, harm, says):
    made, whole = long
    older, newest = saved_twice(made)
    back = made.files[older + '.txt'][0].split('\t')[1]
    if harm == 'text':
        del made.files[newest + '.txt'][-1]
    elif harm == 'part':
        made.disk[newest + '.SLDPRT'] = None
    elif harm == 'both':
        for f in (older, newest):
            del made.files[f + '.SLDPRT'], made.disk[f + '.SLDPRT']
    else:
        text = made.files[newest + '.txt']
        text[0] = '\t'.join([*text[0].split('\t')[:3], '99', *text[0].split('\t')[4:]])
    assert made.run().startswith('Test: 2 of 2') and ends(made) == whole
    report = '\n'.join(made.new)
    assert (says is None) == ('is left alone' not in report) and (says is None or says in report)
    assert (f'goes on after the {back} steps' in report) == (harm != 'both') and ('goes on' in report) == (harm != 'both')


def test_a_step_that_is_gone_from_what_was_saved_matters_only_when_it_is_still_needed(long):
    made, whole = long
    older, newest = saved_twice(made)
    names = [r.split('\t')[1] for r in made.files[newest + '.txt'] if r.startswith('feature')]
    assert made.run(loses={names[1]}).startswith('Test: 2 of 2') and 'is left alone' not in '\n'.join(made.new) and ends(made) == whole


def test_stops_count_against_a_part_only_where_it_got_no_further(long):
    made, whole = long
    afresh(made)
    for _ in range(3):
        assert stops(made, 20)
    assert 'rack: left out, because SolidWorks stopped three times at the same place in it' in made.run()
    saved_twice(made)
    assert stops(made, 9) and stops(made, 9)
    assert made.run().startswith('Test: 2 of 2') and ends(made) == whole


def test_it_asks_to_close_a_part_that_was_saved_on_the_way(long):
    made, _ = long
    saved_twice(made)
    program, app = Program(made.text), SolidWorks(made.kernel)
    program.files = app.files = made.files
    app.disk, app.macro = made.disk, HERE + 'Test.swb'
    app.opened = {f for f in made.files if f.endswith('.SLDPRT') and 'partway' in f}
    program.run(app)
    assert 'is still open in SolidWorks from an earlier run' in program.said[-1]


def test_wherever_solidworks_closes_while_it_puts_together_it_ends_as_in_one_go(made):
    made.run()
    rows = [r for r in made.files[HERE + 'progress.txt'] if r.split('\t')[1] in made.folder.parts]
    parts = dict(made.files), dict(made.disk)
    for fuse in range(200):
        made.files, made.disk = ({k: v for k, v in kept.items() if not k.endswith('.SLDASM')} for kept in parts)
        made.files[HERE + 'report.txt'] = []
        made.rows(list(rows))
        broken = stops(made, fuse)
        assert made.run().startswith(ALL) and made.built() == [] and made.where() == made.belongs(), fuse
        if not broken:
            break
    assert fuse > 12


# ------------------------------------------------------------------ the command

@pytest.fixture(scope='module')
def small():
    """The numbers of an engine with six cylinders that is made up on the spot, and the engine as Mirum saves one."""
    from engines import engine as judging
    from engines.complete import sizes
    from engines.layout import Layout
    q, brief = Layout(3, 2, gap=80), judging.Brief(power=6e5)
    v = judging.decode(np.full((1, len(judging.OPEN[q.kind])), .45), q, brief, True)
    found = judging.judge(v, q, True, brief, detail=True)
    return sizes.given(q, found, rpm_top=float(found['rpm'][0]) * 1.05), {**judging.record(v, 0, q, True, brief, 0), 'engines': 1}, found


def test_the_command_makes_the_folder_of_a_whole_engine(made, small, tmp_path, monkeypatch, capsys):
    from engines import prove
    from engines.complete import whole

    from mirum_terminal import cli
    given_, saved, found = small
    drawn = []

    class Few:
        """In place of hundreds of parts, four."""

        def __init__(self, S):
            drawn.append(S.g)

        def put(self, angle):
            assert angle == 0
            return made.tree
    monkeypatch.setattr(whole, 'Engine', Few)
    monkeypatch.setattr(engine, 'measure', lambda tree, *, workers, say: made.measured)
    monkeypatch.setattr(prove, 'strict', lambda *a, **k: (found, None))
    (tmp_path / 'mine').mkdir()
    (tmp_path / 'mine' / 'engine.json').write_text(json.dumps(saved))
    assert cli.main(['solidworks', str(tmp_path / 'mine'), '--out', str(tmp_path / 'saved')]) == 0
    folder, = (tmp_path / 'saved').iterdir()
    assert folder.name.startswith('W6-solidworks-') and {f.name for f in folder.iterdir()} == {'W6.swb', 'steps', 'sizes.json'}
    said = capsys.readouterr().out
    assert '4 parts in' in said and '8 pieces to put together' in said and 'W6.swb' in said
    # The sizes beside it give the same engine again, without proving it.
    monkeypatch.setattr(prove, 'strict', None)
    assert cli.main(['solidworks', str(folder / 'sizes.json'), '--out', str(tmp_path / 'again')]) == 0
    again, = (tmp_path / 'again').iterdir()
    assert all((again / 'steps' / f.name).read_bytes() == f.read_bytes() for f in (folder / 'steps').iterdir())
    assert (again / 'sizes.json').read_text() == (folder / 'sizes.json').read_text() and drawn[0] == drawn[1] == json.loads(json.dumps(given_))
    made.text = (folder / 'W6.swb').read_text()
    made.files = {f'{HERE}steps\\{f.name}': f.read_text().splitlines() for f in (folder / 'steps').iterdir()}
    program, app = Program(made.text), SolidWorks(made.kernel)
    program.files, app.files, app.macro = made.files, made.files, HERE + 'W6.swb'
    program.run(app)
    assert program.said[-1].startswith('W6: 4 of 4 parts came out like in Mirum, and 8 of 8 pieces are in place.')


@pytest.mark.parametrize('text, says', [('{}', 'not an engine that Mirum saved|Not an engine that Mirum saved'), ('no', 'not an engine that Mirum saved'),
                                        ('{"bore": 80, "layout": {"rows": 2, "spokes": 3}}', 'does not hold the sizes of an engine'),
                                        (None, 'three banks')])
def test_the_command_says_in_words_what_it_cannot_make(small, text, says, tmp_path, capsys):
    from mirum_terminal import cli
    given_, _, _ = small
    (tmp_path / 'sizes.json').write_text(text or json.dumps({**given_, 'layout': {'kind': 'crank', 'shafts': 1, 'rows': 6, 'spokes': 2, 'gap': 180.0}}))
    assert cli.main(['solidworks', str(tmp_path / 'sizes.json'), '--out', str(tmp_path / 'out')]) == 1
    out = capsys.readouterr()
    assert re.search(says, out.out + out.err) and not (tmp_path / 'out').exists()
