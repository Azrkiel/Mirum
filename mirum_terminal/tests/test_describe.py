"""Descriptions become checked data. The model is a stand-in: nothing here calls OpenAI."""
import json

import pytest

from mirum_terminal import describe, reverie
from mirum_terminal.shapes import SizeError

GOOD = (reverie.DESIGNS / 'valve-manifold.mir').read_text(encoding='utf-8')
BAD = GOOD.replace('radius = 6 mm', 'radius = 6')


def replies(*texts):
    calls = []

    def ask(prompt, instructions):
        calls.append(prompt)
        return texts[len(calls) - 1]
    ask.calls = calls
    return ask


def design(source=GOOD, **more):
    return json.dumps({'kind': 'design', 'title': 'Valve block', 'reverie': source, **more})


def test_a_ready_made_shape_with_the_sizes_that_were_said():
    ask = replies(json.dumps({'kind': 'shape', 'shape': 'rocket-chamber', 'values': {'channel_count': 40}}))
    drafted = describe.draft(ask, 'rocket chamber with 40 cooling channels')
    assert (drafted.shape.id, drafted.values, drafted.source) == ('rocket-chamber', {'channel_count': 40}, None)
    assert '40 cooling channels' in ask.calls[0]


def test_a_design_keeps_its_sizes_editable():
    drafted = describe.draft(replies('```json\n' + design(assumed=['The ports are plain.']) + '\n```'), 'a block')
    assert drafted.shape.id == 'valve-block' and drafted.assumed == ('The ports are plain.',)
    assert b'let stations = 4;' in drafted.shape.spec({'stations': 4})


def test_a_refused_design_goes_back_with_the_compilers_words():
    ask = replies(design(BAD), design())
    drafted = describe.draft(ask, 'a block')
    assert drafted.asked == 2 and 'needs a length unit' in ask.calls[1] and 'MEL-C010' in ask.calls[1]


def test_it_never_asks_more_than_three_times():
    ask = replies(*[design(BAD)] * 9)
    with pytest.raises(SizeError, match='simpler'):
        describe.draft(ask, 'a block')
    assert len(ask.calls) == 1 + describe.MAX_REPAIRS


def test_a_kernel_failure_uses_what_is_left_of_the_same_allowance():
    first = describe.draft(replies(design(BAD), design()), 'a block')
    ask = replies(design())
    assert describe.repair(ask, 'a block', first, 'fillet failed').asked == 3 and 'fillet failed' in ask.calls[0]
    spent = describe.Drafted(first.shape, {}, (), first.source, 3)
    with pytest.raises(SizeError, match='fillet failed'):
        describe.repair(replies(), 'a block', spent, 'fillet failed')


def test_questions_and_refusals_are_passed_on_as_plain_text():
    with pytest.raises(describe.Question, match='^How long is it\\?$'):
        describe.draft(replies('{"kind": "question", "question": "How\\n long is it?"}'), 'a rod')
    with pytest.raises(describe.CannotDescribe) as caught:
        describe.draft(replies('{"kind": "cannot", "reason": "\\u001b[2J\\u0007organic"}'), 'a face')
    assert str(caught.value) == '[2Jorganic'  # no escape codes reach the terminal


@pytest.mark.parametrize('text', ['no', '[]', '{}', '{"kind": "shape", "shape": "rocket-chamber", "values": [1]}',
                                  '{"kind": "shape", "shape": "../x"}', '{"kind": "design", "reverie": 3}',
                                  '{"kind": "shape", "shape": "rocket-chamber", "values": {"__class__": 1}}',
                                  '[' * 100_000, '{"kind": "design", "reverie": "\\ud800"}',
                                  json.dumps({'kind': 'design', 'reverie': 'import cadquery as cq\nresult = cq'})],
                         ids=['prose', 'list', 'empty', 'values-list', 'no-such-shape', 'reverie-number', 'dunder', 'deep',
                              'half-character', 'python'])
def test_anything_else_is_refused(text):
    with pytest.raises(SizeError):
        describe.draft(replies(text, text, text), 'a part')


def test_names_are_safe_as_file_names():
    for title, name in (('../../etc/passwd', 'etc-passwd'), ('CON', 'part-con'), ('***', 'part'), ('A' * 99, 'a' * 40)):
        reply = json.dumps({'kind': 'design', 'title': title, 'reverie': GOOD})
        assert describe.draft(replies(reply), 'x').shape.id == name


def test_the_guide_teaches_only_what_the_compiler_accepts():
    """Every step form in the guide, joined into designs that compile."""
    square = '[["start", {0} mm, {0} mm], ["line", "du", 40 mm, "horizontal"], ["line", "vertical", "dv", 40 mm], ' \
             '["line", "u", {0} mm, "horizontal"], ["close"]]'
    head = 'language mirum "0.3";\ndesign t {\n'
    s = 'sketch s { plane = "XY"; offset = 0 mm; profile = ' + square.format(0) + '; }\n'
    b = s + 'extrude b { profile = s; distance = 10 mm; }\n'
    circle = 'sketch c { plane = "XY"; offset = 0 mm; profile = [["circle", 20 mm, 20 mm, 3 mm]]; }\n' \
             'extrude c1 { profile = c; distance = 10 mm; }\n'
    cases = [
        b + 'fillet a { target = b; edges = b.side_edges; radius = 2 mm; }',
        b + 'chamfer a { target = b; edges = [b.end_edge_1]; distance = 1 mm; }',
        b + 'shell a { target = b; remove = b.end_cap; thickness = 2 mm; }',
        b + circle + 'pattern p { target = c1; arrangement = "linear"; count = 2; direction = "X"; spacing = 9 mm; }\n'
        'boolean a { operation = "subtract"; target = b; tool = p; }',
        b + circle + 'let n = 7;\npattern p { target = c1; arrangement = "polar"; count = n; axis = "Z"; '
        'step = (360 deg - 0.000001 deg) / n; }\nboolean a { operation = "union"; target = b; tool = p; }',
        'sketch s { plane = "XZ"; offset = 0 mm; profile = ' + square.format(5) + '; }\n'
        'revolve a { profile = s; axis = "Z"; angle = 360 deg; }',
        'sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 3 mm]]; }\n'
        'sketch path { plane = "XZ"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "vertical", "dv", '
        '30 mm]]; }\nsweep a { profile = s; path = path; }',
        s + 'sketch s2 { plane = "XY"; offset = 30 mm; profile = ' + square.format(5) + '; }\n'
        'loft a { profiles = [s, s2]; mode = "smooth"; }',
        b + circle + 'copy d { source = c1; }\nboolean e { operation = "subtract"; target = b; tool = c1; }\n'
        'boolean a { operation = "union"; target = e; tool = d; }',
    ]
    for body in cases:
        reverie.compile_design((head + body + '\n}\n').encode())
    for kind in ('sketch', 'extrude', 'revolve', 'boolean', 'fillet', 'chamfer', 'shell', 'pattern', 'sweep', 'loft',
                 'copy'):
        assert f'  {kind} ' in describe.REVERIE_GUIDE
    assert len(describe.instructions()) < 65_536  # the limit the sign-in service sets, kept here too
