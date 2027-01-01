"""The SolidWorks macros, run on a stand-in for SolidWorks: no SolidWorks and no CAD kernel.

``basic.py`` runs the macro line by line and ``pretend_solidworks.py`` answers its calls. Bodies are sets of sample points
there, so "the same body" means that it holds exactly the same points as the one made from Mirum's own steps.
"""
import math
from pathlib import Path

import pytest
from basic import BasicError, Program
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples
from pretend_solidworks import EquationMgr, RefPlane, SolidWorks, mimic

from mirum_terminal import cli, reverie, solidworks, worker
from mirum_terminal.solidworks.formulas import PLAIN, Sizes, centre, constant, number

ROOT = Path(__file__).resolve().parents[2]
DESIGNS = {p.stem: p for p in (ROOT / 'mirum_terminal/designs').glob('*.mir')}
SAMPLES = ROOT / 'backend/tests/fixtures/mel_v0_2'
RIGHT = 'Every step has the volume and the place that it has in Mirum.'
OTHER_WAYS = dict(contrary=True, shy=True, casts=False, language='de', template=21)


class Ran:
    def __init__(self, source, **pretend):
        self.source = source
        compiled = reverie.compile_design(source)
        self.ir = compiled.ir.model_dump(mode='json', exclude_none=True)
        self.kernel, self.measured, _ = mimic(self.ir)
        self.script = solidworks.script(compiled, source, self.measured, title='Part')
        self.program, self.app = Program(self.script.text), SolidWorks(self.kernel, **pretend)
        self.program.run(self.app)
        self.said, = self.program.said
        self.doc = self.app.doc

    def names(self, *kinds):
        return [f.Name for f in self.doc.features if f.kind in kinds]

    def loose(self):
        return {f.Name: f.specific.free for f in self.doc.features if f.kind == 'ProfileFeature' and f.specific.free}

    def follows(self, name, value):
        """Whether the part becomes the one Mirum makes with that size, when it is changed in Tools > Equations."""
        changed = reverie.compile_design(reverie.with_values(self.source, {name: value}))
        ir = changed.ir.model_dump(mode='json', exclude_none=True)
        want = mimic(ir, kernel=self.kernel)[1][ir['output']]
        self.doc.equations.change(name, float(value))
        body, = self.doc.bodies()
        volume, middle = self.kernel.measure(body.shape)
        return volume == want[0] and middle == pytest.approx(want[1], abs=1e-9)


def design(body):
    return f'language mirum "0.3";\ndesign part {{\n{body}\n}}\n'.encode()


def box(name, u=0, v=0, w=40, h=30, d=20, plane='XY', offset=0):
    return (f'sketch {name}_s {{ plane = "{plane}"; offset = {offset} mm; profile = [["start", {u} mm, {v} mm], '
            f'["line", "du", {w} mm, "horizontal"], ["line", "vertical", "dv", {h} mm], ["line", "horizontal", "u", {u} mm], '
            f'["close"]]; }}\nextrude {name} {{ profile = {name}_s; distance = {d} mm; }}\n')


# ------------------------------------------------------------------ the parts people make

def test_the_motor_housing_keeps_every_step_its_name_and_its_order():
    ran = Ran(DESIGNS['motor-housing'].read_bytes())
    assert ran.said == f'Part: 19 of 19 steps rebuilt in SolidWorks.\r\n\r\n{RIGHT} Save the part to keep it.'
    made = [f.Name for f in ran.doc.features[4:] if not f.Name.endswith('_plane') and f.kind != 'RefAxis']
    assert made == [s['id'] for s in ran.ir['construction']['steps']]
    assert ran.names('Extrusion') == ['fin', 'pad', 'cable_hole', 'bolt_hole']
    assert ran.names('Revolution') == ['body', 'groove'] and ran.names('CirPattern') == ['fins', 'bolt_holes']
    assert ran.names('CombineBodies') == ['finned', 'padded', 'wired', 'drilled', 'housing']
    assert len(ran.doc.bodies()) == 1 and not ran.loose() and ran.script.left_out == ()
    # The sizes as Reverie has them, and the features' own sizes as formulas of them.
    held = dict(ran.doc.equations.held)
    assert held['wall'] == '6' and held['outer_r'] == '"bore_r" + "wall"' and held['bore_r'] == '"bore_diameter" / 2'
    assert held['D1@fin'] == '"body_length" - "flange_thickness" - 8' and held['D1@fins'] == '"fin_count"'
    assert ran.app.toggles == {10: True, 100: True}  # SolidWorks asks for values again, as it did before
    assert set(ran.doc.hidden) == {'axis_z', 'fin_outline_plane', 'pad_outline_plane', 'cable_outline_plane'}


@pytest.mark.parametrize('name', DESIGNS)
def test_a_size_changed_in_solidworks_gives_the_part_mirum_would_make(name):
    ran = Ran(DESIGNS[name].read_bytes())
    linked = dict(ran.doc.equations.held)
    for size in reverie.sizes(ran.source):
        assert size.key in linked
        if size.unit:
            assert ran.follows(size.key, round(size.default * 1.07, 3)), size.key
            ran.doc.equations.change(size.key, size.default)
    # The number of copies is the one that needs a hand, and the macro says so.
    assert {t.split('"')[1] for t in ran.script.tips} == {s['id'] for s in ran.ir['construction']['steps'] if s['operation'].endswith('pattern')
                                                          and dict(linked).get(f'D1@{s["id"]}')}
    assert all(tip in ran.script.text for tip in ran.script.tips)


GOOD = [p for p in sorted(SAMPLES.glob('steps/*/pos_*.mir')) + sorted(SAMPLES.glob('corpus/*.mir'))[::4]
        if p.parent.name not in ('sweep', 'shell') and b'shell ' not in p.read_bytes() and b'sweep ' not in p.read_bytes()]


@pytest.mark.parametrize('path', GOOD, ids=lambda p: f'{p.parent.name}-{p.stem}')
def test_every_kind_of_step_comes_back_whichever_way_solidworks_goes(path):
    """The help pages leave some directions open and list more than one way to select, so both have to end right."""
    try:
        reverie.compile_design(path.read_bytes())
    except reverie.SizeError:
        pytest.skip('not a design')
    for ways in ({}, OTHER_WAYS):
        ran = Ran(path.read_bytes(), **ways)
        assert RIGHT in ran.said and not ran.loose(), ran.said


# ------------------------------------------------------------------ what does not carry over is said

PATTERN = box('block', w=100) + box('peg', u=5, v=5, w=5, h=5) + '''
  pattern pegs { target = peg; arrangement = "linear"; count = 4; direction = "X"; spacing = 20 mm; }
'''


def test_a_step_solidworks_cannot_do_stops_the_macro_and_is_named():
    source = design(PATTERN + 'boolean kept { operation = "intersect"; target = block; tool = pegs; }\n' + box('more') +
                    'boolean all { operation = "union"; target = kept; tool = more; }')
    compiled = reverie.compile_design(source)
    ir = compiled.ir.model_dump(mode='json', exclude_none=True)
    made = solidworks.script(compiled, source, mimic(ir)[1], title='Part')
    line, = made.left_out
    assert made.stops_at == 'kept' and '"kept"' in line and 'the ones after it are not made' in line and line in made.text
    ran = Ran(source)
    assert 'Part: 5 of 9 steps' in ran.said and 'Stopped at step "kept"' in ran.said and RIGHT not in ran.said
    assert ran.names('LPattern') == ['pegs'] and 'more' not in ran.names('Extrusion')


def test_a_rounding_solidworks_refuses_is_left_out_and_the_rest_is_made():
    source = design(box('block') + 'fillet round { target = block; edges = block.side_edges; radius = 3 mm; }\n' +
                    box('cut', u=10, v=10, w=5, h=5) + 'boolean out { operation = "subtract"; target = round; tool = cut; }')
    fine = Ran(source)
    assert RIGHT in fine.said and fine.kernel.dressed == [(4, 3.0)] * len(fine.kernel.dressed)
    ran = Ran(source, refuse={'Fillet'})
    assert 'Part: 5 of 6 steps' in ran.said and 'did not make the fillet "round"' in ran.said and len(ran.doc.bodies()) == 1


@pytest.mark.parametrize('refuse, silent, steps, says', [
    ({'Boss-Extrude'}, (), 1, 'Stopped at step "block": SolidWorks did not make the extrude.'),
    ({'LPattern'}, (), 4, 'Stopped at step "pegs"'), ({'Combine'}, (), 5, 'did not combine the bodies'),
    ({'marks'}, (), 6, RIGHT), ((), {'Boss-Extrude', 'LPattern', 'Combine'}, 6, RIGHT),
    ({'Add2'}, (), 6, 'sizes do not follow')])
def test_a_call_that_fails_is_tried_the_other_way_or_named(refuse, silent, steps, says):
    source = design('let gap = 20 mm;\n' + PATTERN.replace('spacing = 20 mm', 'spacing = gap') +
                    'boolean out { operation = "subtract"; target = block; tool = pegs; }')
    ran = Ran(source, refuse=refuse, silent=silent)
    assert f'Part: {steps} of 6 steps' in ran.said and says in ran.said


def test_bevels_are_tried_in_each_documented_spelling():
    source = design(box('block') + 'chamfer out { target = block; edges = [block.start_edge_1, block.end_edges]; distance = 2 mm; }')
    for refuse in ((), {2}, {2, 16}):
        assert RIGHT in Ran(source, refuse=refuse).said
    assert 'did not make the chamfer' in Ran(source, refuse={1, 2, 16}).said


def test_without_a_part_template_it_says_what_to_set():
    source = design(box('block'))
    assert RIGHT in Ran(source, template=None).said  # the older call still opens a part
    ran = Ran(source, template=None, refuse={'NewPart'})
    assert 'Choose a default part template' in ran.said and ran.doc is None


def test_equations_that_change_the_part_are_taken_out_again(monkeypatch):
    real = EquationMgr._work
    monkeypatch.setattr(EquationMgr, '_work', lambda self: [(d, v * 1.01) for d, v in real(self)])  # such as in other units
    ran = Ran(design('let d = 20 mm;\n' + box('block').replace('distance = 20 mm', 'distance = d')))
    assert 'The equations changed the part, so they were taken out.' in ran.said and ran.doc.equations.held == []
    body, = ran.doc.bodies()
    assert ran.kernel.measure(body.shape) == ran.measured['block'] and '2 of 2 steps' in ran.said


def test_a_body_that_is_used_twice_is_copied_first():
    ran = Ran(design(box('post', w=10, h=10) + '''
      copy spare { source = post; }
      pattern row { target = post; arrangement = "linear"; count = 3; direction = "X"; spacing = 8 mm; }
      boolean out { operation = "union"; target = spare; tool = row; }'''))
    assert RIGHT in ran.said and ran.names('MoveCopyBody') == ['post_copy'] and len(ran.doc.bodies()) == 1


def test_bodies_the_design_leaves_over_are_mentioned():
    ran = Ran(design(box('spare') + box('part_', u=60)).replace(b'"0.3"', b'"0.2"'))  # 0.3 refuses it
    assert 'holds 2 bodies' in ran.said and '"part_"' in ran.said


def test_an_arc_with_its_centre_on_a_corner_is_drawn_without_sizes():
    source = design('''let r = 20 mm;
      sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "u", r, "horizontal"],
        ["arc", "via", -5.857864376269049 mm, 14.142135623730951 mm, "u", 0 mm, "v", r], ["close"]]; }
      extrude wedge { profile = s; distance = 5 mm; }''')
    ran = Ran(source)
    assert RIGHT in ran.said and ran.loose() == {'s': pytest.approx(ran.loose()['s'])}
    line, = ran.script.left_out
    assert '"s"' in line and 'without sizes' in line and line in ran.script.text


@pytest.mark.parametrize('mode, lofts, says', [('ruled', 2, None), ('smooth', 1, 'curves it in its own way'), ('fair', 1, 'curves it in its own way')])
def test_a_loft_through_three_outlines(mode, lofts, says):
    rings = ''.join(f'sketch c{k} {{ plane = "XY"; offset = {10 * k} mm; profile = [["circle", 0 mm, 0 mm, {r} mm]]; }}\n'
                    for k, r in enumerate((10, 4, 8)))
    ran = Ran(design(rings + f'loft horn {{ profiles = [c0, c1, c2]; mode = "{mode}"; }}'))
    assert len(ran.names('Blend')) == lofts and RIGHT in ran.said and '4 of 4' in ran.said
    assert (ran.script.left_out == ()) if says is None else says in ran.script.left_out[0]


# ------------------------------------------------------------------ any outline, any sizes

@settings(max_examples=examples(60))
@given(st.data())
def test_any_part_comes_back_and_follows_its_sizes(data):
    """An outline with slanted, level, upright and round sides on any plane, as a body with a row or ring of holes. The macro
    has to rebuild it, set every sketch fully and once, and turn into Mirum's part when one size changes."""
    def pick(low, high):
        return data.draw(st.integers(low, high))
    plane, side = data.draw(st.sampled_from(['XY', 'YZ', 'XZ'])), data.draw(st.sampled_from(['line', 'arc', 'half']))
    lets = {'w': pick(30, 60), 'h': pick(20, 50), 'lean': pick(1, 12), 'deep': pick(5, 40), 'up': pick(-30, 30), 'r': pick(1, 4),
            'gap': pick(9, 12)}
    shift = pick(-50, 50)
    top = {'line': '["line", "du", 0 mm - lean, "v", h]', 'arc': '["arc", "via", h / 9, h / 2, "vertical", "v", h]',
           'half': '["arc", "via", h / 2, h / 2, "vertical", "v", h]'}[side]
    body = ''.join(f'let {k} = {v} mm;\n' for k, v in lets.items()) + f'''let far = sqrt(w * w + h * h) / 2;
      sketch s {{ plane = "{plane}"; offset = up; profile = [["start", {shift} mm, 0 mm - lean], ["line", "du", w, "v", 0 mm],
        {top}, ["line", "horizontal", "u", {shift} mm + lean / 2], ["close"]]; }}
      extrude base {{ profile = s; distance = deep; }}
      sketch c {{ plane = "{plane}"; offset = up - 1 mm; profile = [["circle", {shift} mm + 9 mm, h / 2, r]]; }}
      extrude pin {{ profile = c; distance = deep + 2 mm; }}\n'''
    if plane != 'YZ' and data.draw(st.booleans()):
        body += 'pattern pins { target = pin; arrangement = "linear"; count = 3; direction = "X"; spacing = gap; }\n'
    else:
        axis = {'XY': 'Z', 'YZ': 'X', 'XZ': 'Y'}[plane]
        body += (f'pattern pins {{ target = pin; arrangement = "polar"; count = {pick(2, 5)}; axis = "{axis}"; '
                 f'step = {pick(5, 60)} deg; }}\n')
    body += 'boolean drilled { operation = "subtract"; target = base; tool = pins; }\n'
    body += f'''sketch ring {{ plane = "XZ"; offset = 0 mm; profile = [["start", far, 0 mm], ["line", "du", lean, "horizontal"],
        ["line", "vertical", "dv", lean], ["close"]]; }}
      revolve hoop {{ profile = ring; axis = "Z"; angle = {pick(10, 360)} deg; }}
      boolean out {{ operation = "union"; target = drilled; tool = hoop; }}'''
    source = design(body)
    ran = Ran(source, contrary=data.draw(st.booleans()), shy=data.draw(st.booleans()))
    assert RIGHT in ran.said and not ran.loose() and not ran.script.left_out, ran.said
    linked = [k for k in lets if k in dict(ran.doc.equations.held) and lets[k]]
    name = data.draw(st.sampled_from(linked))
    assert ran.follows(name, lets[name] + (0.25 if lets[name] > 0 else -0.25))


@settings(max_examples=examples(200))
@given(st.data())
def test_the_centre_of_an_arc_is_as_far_from_all_three_points(data):
    points = [tuple(constant(float(data.draw(st.integers(-20, 20)))) for _ in range(2)) for _ in range(3)]
    (ax, ay), (bx, by), (cx, cy) = [(u.value, v.value) for u, v in points]
    if (bx - ax) * (cy - ay) == (by - ay) * (cx - ax):
        return
    x, y = (f.value for f in centre(*points))
    assert math.hypot(ax - x, ay - y) == pytest.approx(math.hypot(bx - x, by - y)) == pytest.approx(math.hypot(cx - x, cy - y))


# ------------------------------------------------------------------ formulas

def test_formulas_are_short_exact_and_never_use_a_taken_name():
    sizes = Sizes(design('let pi = 3; let a = 2 in; let b = a; let c = sqrt(a * b); let t = (a + b) / (b * 3); let area = a * b;'
                         'let d = area / a - a + 1 mm;'))
    held = {name: formula.text() for name, (formula, _) in sizes.named.items()}
    assert held == {'pi_': '3', 'a': '50.8', 'b': '"a"', 'c': 'sqr("a" * "b")', 'd': '(("a" * "b") / "a") - "a" + 1', **(
        {'t': '("a" + "b") / (3 * "b")'} if 't' in held else {})}
    assert [n for n, _ in sizes.used(['"c" * 2'])] == ['a', 'b', 'c']
    assert (constant(2.0, PLAIN) * constant(4.0)).text() == '8' and (-constant(4.0)).text() == '-4'
    assert sizes.of(None, 7.0).text() == '7' and sizes.field('no', 'such', 1.5).text() == '1.5'


@settings(max_examples=examples(200))
@given(st.data())
def test_numbers_are_written_in_full_and_read_back_the_same(data):
    value = data.draw(st.integers(-10**9, 10**9)) * 10.0 ** data.draw(st.integers(-15, 3))
    assert float(number(value)) == value and 'e' not in number(value).lower()


# ------------------------------------------------------------------ the file, the command and the build

def test_the_file_is_what_windows_and_solidworks_expect(tmp_path):
    ran = Ran(design(box('block')))
    ran.script.write(tmp_path / 'part.swb')
    data = (tmp_path / 'part.swb').read_bytes()
    assert data.isascii() and data.count(b'\n') == data.count(b'\r\n') and data.rstrip().endswith(b'End Sub')
    assert b'As SldWorks' not in data and b'swDoc' not in data  # a .swb brings no list of SolidWorks' own names along
    (path, lines), = ran.program.files.items()
    assert path.endswith('part-solidworks.swb.txt') and lines[0] == 'SolidWorks 25.0.0' and 'volume' in lines[1]


def test_a_script_that_fails_never_costs_the_part(monkeypatch, tmp_path):
    source = design(box('block'))

    def build(took=1):
        made = {'files': [['p.step', ''], ['p.mir', ''], ['report.json', '']], 'notes': []}
        assert worker._with_solidworks(made, source, 'p', tmp_path, print, took=took) is made
        return [f[0] for f in made['files']], made['notes']

    def fail(ir):
        raise ValueError('odd')
    monkeypatch.setattr(solidworks, 'measures', fail)
    without = ['p.step', 'p.mir', 'report.json']
    assert build() == (without, ['There is no SolidWorks script: odd'])
    files, (note,) = build(worker.SCRIPT_S + 1)
    assert files == without and 'mirum solidworks' in note and not list(tmp_path.iterdir())
    measured = mimic(reverie.compile_design(source).ir.model_dump(mode='json', exclude_none=True))[1]
    monkeypatch.setattr(solidworks, 'measures', lambda ir: measured)
    assert build() == (['p.step', 'p.mir', 'p-solidworks.swb', 'report.json'], [])
    assert (tmp_path / 'p-solidworks.swb').is_file()


def test_the_command_finds_the_design_and_says_what_is_left_out(monkeypatch, tmp_path, capsys):
    (tmp_path / 'my part.mir').write_bytes(design(box('block')))
    seen = []

    def script(source, *, name, into, say):
        seen.append((source, name, into))
        return into / f'{name}-solidworks.swb', {'left_out': ['One thing is not the same.'], 'tips': ['Know this.']}
    monkeypatch.setattr(cli.build, 'script', script)
    assert cli.main(['solidworks', str(tmp_path)]) == 0
    assert cli.main(['solidworks', str(tmp_path / 'my part.mir'), '--out', str(tmp_path / 'x')]) == 0
    assert [s[2] for s in seen] == [tmp_path.resolve(), tmp_path / 'x'] and b'block' in seen[0][0]
    out = capsys.readouterr().out
    assert 'One thing is not the same.' in out and 'Know this.' in out and 'SolidWorks 2017' in out
    (tmp_path / 'empty').mkdir()
    assert cli.main(['solidworks', str(tmp_path / 'empty')]) == 1
    assert 'Only parts made from a Reverie design have steps' in capsys.readouterr().err


# ------------------------------------------------------------------ the interpreter is as strict as it says

@pytest.mark.parametrize('line, says', [
    ('x = 1', 'not defined'), ('Dim a As Object\n a = Nothing', 'not set'), ('Dim a As Long\n Set a = Nothing', 'Object required'),
    ('Dim a As Long\n a = "x"', 'mismatch'), ('Other 1, 2', 'number of arguments'), ('Nowhere 1', 'not defined'),
    ('Dim a As Double\n a = 1 / 0', 'zero'), ('Dim a(2) As Double\n a(3) = 1', 'out of range'),
    ('Dim a As Object\n Set a = Application.SldWorks.NoSuch', "doesn't support"),
    ('Dim a As Object\n Set a = Application.SldWorks.NewDocument("x")', 'takes 4'),
    ('Dim step As Long', 'cannot be a name'), ('If 1 = 1 Then', 'not closed')])
def test_what_visual_basic_refuses_is_refused(line, says):
    with pytest.raises(BasicError, match=says):
        Program(f'Option Explicit\nSub Other(ByVal n As Long)\nEnd Sub\nSub main()\n{line}\nEnd Sub\n').run(SolidWorks(None))


@pytest.mark.parametrize('line, says', [
    ('x = 1', 'not defined'), ('Dim a As Long\nDim a As Long', 'Duplicate'), ('Other 1, 2', 'Wrong number'), ('Nowhere 1', 'not defined'),
    ('Dim k As Long\nFor k = 1 To 2\nFor k = 1 To 2\nNext k\nNext k', 'already in use'), ('Exit For', 'not within'), ('Exit Function', 'not allowed'),
    ('Dim a(3) As Long\nReDim a(4)', 'already dimensioned'), ('On Error GoTo Away', 'Label not defined'), ('Dim n As Long\nn = Len()', 'Wrong number'),
    ('Dim n As Long\nn = Other(1)', 'is a Sub'), ('Dim n As Double\nFill n', 'ByRef argument type mismatch'), ('Fill 1', 'ByRef argument type mismatch')])
def test_what_visual_basic_refuses_before_it_runs_is_refused_where_nothing_runs(line, says):
    """SolidWorks checks the whole macro before its first line, so a fault in a Sub that is never called stops all of it."""
    head = 'Option Explicit\nSub Other(ByVal n As Long)\nEnd Sub\nSub Fill(ByRef n As Long)\nEnd Sub\n'
    with pytest.raises(BasicError, match=says):
        Program(f'{head}Sub Never(ByVal m As Long)\n{line}\nEnd Sub\nSub main()\nEnd Sub\n')


def test_a_declaration_after_the_first_sub_is_refused():
    """The first macro of an engine had some there. The stand-in took it, and in SolidWorks nothing happened at all."""
    with pytest.raises(BasicError, match='Only comments may appear after End Sub'):
        Program('Option Explicit\nSub Other(ByVal n As Long)\nEnd Sub\nDim late As Long\nSub main()\nEnd Sub\n')


def test_the_interpreter_does_what_visual_basic_does():
    program = Program('''Option Explicit
Dim total As Double
Function Twice(ByVal x As Double, ByRef calls As Long) As Double
    calls = calls + 1
    Twice = x * 2
End Function
Sub main()
    Dim k As Long
    Dim n As Long
    Dim list() As Double
    On Error GoTo Broken
    For k = 5 To 1 Step -2
        ReDim Preserve list(n)
        list(n) = Twice(k, n) - 1
        total = total + list(UBound(list))
    Next k
    If Not total = 15 Or n <> 3 Then
        MsgBox "wrong"
    ElseIf total > 1 And "a" & 1.5 = "a1.5" Then
        MsgBox "right ""so far""" & vbCrLf & total
    End If
    list(9) = 1
    MsgBox "not reached"
Broken:
    MsgBox Err.Description
End Sub
''')
    program.run(None)
    assert program.said[0] == 'right "so far"\r\n15' and program.said[1].startswith('Subscript out of range')
    assert len(program.said) == 2


def test_base_planes_are_known_by_their_order_when_solidworks_gives_no_place(monkeypatch):
    monkeypatch.setattr(RefPlane, 'Transform', None)
    ran = Ran(DESIGNS['motor-housing'].read_bytes())
    assert 'axis_z' not in ran.said and 'body_outline' in ran.said  # past the axis, to the sketch, which needs a place


def test_a_part_that_stays_in_inches_says_so_and_loses_only_its_equations():
    ran = Ran(DESIGNS['motor-housing'].read_bytes(), refuse=['units'])
    assert '19 of 19 steps' in ran.said and 'The part is not in millimetres' in ran.said
    assert 'The equations changed the part' in ran.said and 'The first size that moved is ' in ran.said
