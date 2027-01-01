"""Numbered faces across an edit, and edits that end exactly once (LANGUAGE-0.11.md sections 6 and 7)."""
from __future__ import annotations

import json

import pytest
from hypothesis import assume, given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering.language.formatter import format_source
from engineering.language.patch import PATCH_VERSION, apply_patch, derive_patch, sha256
from engineering.language.references import stale_references
from engineering.language.semantic import compile_construction
from engineering.program.construct_session import ConstructSession, EditClosed, EditForgotten


def polygon(points, more='', version='0.5', close=True) -> bytes:
    rows = [f'["start", {points[0][0]} mm, {points[0][1]} mm]', *(f'["line", "u", {u} mm, "v", {v} mm]' for u, v in points[1:]), *(['["close"]'] if close else [])]
    return (f'language mirum "{version}"; design d {{ let wall = 1 mm; sketch s {{ plane = "XY"; offset = 0 mm; profile = [{", ".join(rows)}]; }} '
            f'extrude plate {{ profile = s; distance = 10 mm; }} {more}}}').encode()


def profile_of(source: bytes) -> str:
    text = format_source(source)
    return text[text.index('profile = [') + 10:text.index('];') + 1]


def patch(source: bytes, *ops) -> dict:
    return {'schema': PATCH_VERSION, 'base_source_sha256': sha256(source), 'ops': list(ops)}


def put(path: str, value: str) -> dict:
    return {'op': 'set', 'path': path, 'value': value}


def ends(source: bytes, step='cup') -> list:
    """Where each line that ``step`` names by its number ends, as the solver puts it, and of a corner where it is."""
    steps = {s['id']: s['args'] for s in json.loads(compile_construction(source).ir_bytes)['construction']['steps']}
    lines = steps['s']['segments']['items']
    refs = steps[step]['remove']['items'] if step == 'cup' else steps[step]['edges']['items']
    return [tuple(round(v['value'], 6) for v in lines[int(r['target'].rpartition('_')[2]) - 1]['items'][slice(1, 3) if 'side_edge' in r['target'] else slice(3, 5)]) for r in refs]


SQUARE = [(0, 0), (40, 0), (40, 20), (0, 20)]
CUP = 'shell cup { target = plate; remove = [plate.side_3]; thickness = wall; } '
LONGER = [(0, 0), (20, 0), (40, 0), (40, 20), (0, 20)]


# ---------------------------------------------------------------- numbers that would name another line

def test_a_patch_that_would_open_another_side_is_refused_and_says_the_new_number():
    """Before 0.11 this patch went through, and the shell was open on the right instead of at the back."""
    before, longer = polygon(SQUARE, CUP), profile_of(polygon(LONGER, CUP))
    done = apply_patch(before, patch(before, put('s.profile', longer)))
    assert not done['ok'] and done['error']['code'] == 'MEL-E008'
    assert done['error']['stale'] == [{'path': 'cup.remove', 'reference': 'plate.side_3', 'line': '["line", "u", 0 mm, "v", 20 mm]', 'now': 'side_4', 'at': done['error']['stale'][0]['at']}]
    assert 'plate.side_4' in done['error']['message']
    kept = apply_patch(before, patch(before, put('s.profile', longer), put('cup.remove', '[plate.side_4]')))
    assert kept['ok'] and ends(kept['source']) == ends(before) == [(0.0, 20.0)]
    meant = apply_patch(before, patch(before, put('cup.remove', '[plate.side_3]'), put('s.profile', longer)))
    assert meant['ok'] and ends(meant['source']) == [(40.0, 20.0)]


@pytest.mark.parametrize('version', ['0.2', '0.3', '0.5', '0.10', '0.11'])
def test_it_holds_for_files_of_every_version(version):
    more = CUP.replace('wall;', '1 mm;')
    before = polygon(SQUARE, more, version)
    assert apply_patch(before, patch(before, put('s.profile', profile_of(polygon(LONGER, more, version)))))['error']['code'] == 'MEL-E008'


def test_names_and_edges_and_copies_are_followed_to_the_sketch():
    for more, path in (('name top_side = plate.side_3; ' + CUP.replace('[plate.side_3]', 'top_side'), 'top_side'),
                       ('fillet f { target = plate; edges = [plate.side_edge_1, plate.end_edge_3]; radius = 1 mm; } ', 'f.edges'),
                       ('copy other { source = plate; } shell cup { target = other; remove = [other.side_3]; thickness = 1 mm; } '
                        'boolean b { operation = "union"; target = plate; tool = cup; } ', 'cup.remove')):
        before, after = polygon(SQUARE, more), polygon(LONGER, more)
        assert {s.path for s in stale_references(before, after)} == {path}, more
        assert stale_references(before, before) == []


def test_what_does_not_move_a_line_is_not_questioned():
    before = polygon(SQUARE, CUP)
    for op in (put('wall', '2 mm'), put('s.profile[2]', '["line", "u", 50 mm, "v", 20 mm]'), put('s.offset', '3 mm'), {'op': 'rename', 'from': 'plate', 'to': 'slab'},
               {'op': 'insert', 'after': 'wall', 'text': 'let more = 3 mm;'}):
        assert apply_patch(before, patch(before, op))['ok'], op


def test_a_derived_patch_says_the_field_again_so_that_a_reviewer_sees_it():
    before, after = polygon(SQUARE, CUP), polygon(LONGER, CUP)
    made = derive_patch(before, after)
    assert [op['path'] for op in made['ops']] == ['s.profile', 'cup.remove']
    assert apply_patch(before, made)['source'] == format_source(after).encode()


POINTS = st.lists(st.tuples(st.integers(-50, 50), st.integers(-50, 50)), min_size=5, max_size=8, unique=True)


@settings(max_examples=examples(150))
@given(POINTS, st.data())
def test_a_number_is_accepted_only_where_it_names_the_line_it_named_before(points, data):
    """Lines put in, taken out and swapped. The solver, which the check never asks, says where each line ends."""
    points, spare = points[:-1], points[-1]
    k = data.draw(st.integers(1, len(points) - 1))
    if (do := data.draw(st.sampled_from(['in', 'out', 'swap']))) == 'in':
        now = [*points[:k], spare, *points[k:]]
    elif do == 'out':
        now = [*points[:k], *points[k + 1:]]
    else:
        j = data.draw(st.integers(1, len(points) - 1))
        assume(j != k)
        now = list(points)
        now[j], now[k] = now[k], now[j]
    number = data.draw(st.integers(1, min(len(points), len(now))))
    what = data.draw(st.sampled_from(['end_edge', 'side_edge']))  # of a line, and of the corner where it starts
    more = f'fillet f {{ target = plate; edges = [plate.{what}_{number}]; radius = 1 mm; }} '
    before, after = polygon(points, more), polygon(now, more)
    try:
        was, new = ends(before, 'f'), ends(after, 'f')
    except ValueError:  # an outline that crosses itself has no lines to compare
        assume(False)
    done = apply_patch(before, patch(before, put('s.profile', profile_of(after))))
    assert done['ok'] is (was == new), (done.get('error'), was, new)
    if not done['ok'] and (there := done['error']['stale'][0]['now']):
        assert ends(polygon(now, more.replace(f'{what}_{number}', there)), 'f') == was


# ---------------------------------------------------------------- an edit ends exactly once

def session() -> ConstructSession:
    out = ConstructSession(build=False)
    assert out.propose(polygon(SQUARE, CUP)).accepted
    return out


def thicker(source: bytes, n=2) -> dict:
    return patch(source, put('wall', f'{n} mm'))


def test_the_normal_way():
    s = session()
    with s.edit() as edit:
        edit.apply(thicker(edit.source))
        edit.apply(thicker(edit.source, 3))
        assert s.current.number == 1  # nothing has changed yet
        done = edit.commit()
    assert done.accepted and s.current is done.revision and b'wall = 3 mm' in s.current.source and s.current.number == 2


def test_an_exception_halfway_leaves_everything_as_it_was():
    s = session()
    with pytest.raises(ZeroDivisionError), s.edit() as edit:
        edit.apply(thicker(edit.source))
        1 / 0
    assert edit.ended == 'rolled back' and len(s.revisions) == 1


@pytest.mark.parametrize('first', ['commit', 'rollback'])
@pytest.mark.parametrize('second', ['commit', 'rollback', 'apply'])
def test_nothing_comes_after_the_end(first, second):
    s = session()
    edit = s.edit()
    edit.apply(thicker(edit.source))
    getattr(edit, first)()
    count = len(s.revisions)
    with pytest.raises(EditClosed):
        edit.apply(thicker(edit.source)) if second == 'apply' else getattr(edit, second)()
    with pytest.raises(EditClosed), edit:
        pass
    assert len(s.revisions) == count and b'wall = 2 mm' in edit.source


def test_an_edit_that_nobody_finished_is_rolled_back_and_said():
    s = session()
    with pytest.raises(EditForgotten), s.edit() as edit:
        edit.apply(thicker(edit.source))
    assert len(s.revisions) == 1


def test_a_refused_patch_leaves_the_edit_open_and_a_refused_commit_ends_it():
    s = session()
    with s.edit() as edit:
        with pytest.raises(ValueError, match='MEL-E003'):
            edit.apply(patch(edit.source, put('nothing', '1 mm')))
        edit.apply(patch(edit.source, put('wall', '5 deg')))
        done = edit.commit()
    assert not done.accepted and done.diagnostic['code'] == 'MEL-C010' and s.current.number == 1 and edit.ended == 'committed'


def test_an_edit_belongs_to_the_revision_that_it_was_opened_on():
    s = session()
    one, two = s.edit(), s.edit()
    one.apply(thicker(one.source))
    two.apply(thicker(two.source, 3))
    assert one.commit().accepted
    late = two.commit()
    assert not late.accepted and late.diagnostic['code'] == 'stale_edit' and b'wall = 2 mm' in s.current.source
    with pytest.raises(ValueError):
        ConstructSession(build=False).edit()


def test_a_whole_new_file_says_which_numbers_name_another_line_now():
    done = session().propose(polygon(LONGER, CUP))
    assert done.accepted and [(s.path, s.now) for s in done.stale_references] == [('cup.remove', 'side_4')]
    assert session().propose(polygon(SQUARE, CUP)).stale_references == ()


@settings(max_examples=examples(60))
@given(st.lists(st.tuples(st.integers(0, 2), st.sampled_from(['apply', 'commit', 'rollback', 'open'])), max_size=14))
def test_any_order_of_calls_agrees_with_a_small_model(calls):
    """The model: a design is one number, an edit holds a copy of it and is open or not."""
    s, wall, number = session(), 1, 1
    edits: dict = {}
    for n, (slot, call) in enumerate(calls, 2):
        if call == 'open':
            edits[slot] = [s.edit(), wall, number, True]
        elif slot in edits:
            edit, mine, base, live = edits[slot]
            if not live:
                with pytest.raises(EditClosed):
                    edit.apply(thicker(edit.source, n)) if call == 'apply' else getattr(edit, call)()
            elif call == 'apply':
                edit.apply(thicker(edit.source, n))
                edits[slot][1] = n
            else:
                done = getattr(edit, call)()
                edits[slot][3] = False
                if call == 'commit':
                    assert done.accepted is (base == number)
                    if base == number:
                        wall, number = mine, number + 1
        assert s.current.number == number and f'wall = {wall} mm'.encode() in s.current.source.replace(b'let wall = 1 mm', b'wall = 1 mm')
