"""Reverie 0.7: joints and ``check moves`` in the language, and the rechecker's own look at both."""
import copy
import hashlib
import json
from fractions import Fraction

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.parser import parse_construction
from engineering.language.units import compile_units
from engineering.program import assembly_tree as T
from engineering.program import motion
from engineering.program import spatial as S
from engineering.program.source_map import source_map
from mirum_recheck.motion import recheck_moves
from mirum_recheck.sweep import candidates, leaves, pose_json
from tests.reverie_joint_cases import BLOCK, HASH, cases, hinge, slide, source
from tests.test_reverie_motion import Balls, model

CASES = cases()


def compiled(text: bytes):
    return compile_units(text, {HASH: BLOCK}.get)


def rechecked(text: bytes, ir: bytes | None = None):
    h = hashlib.sha256(text).hexdigest()
    maps = {h: source_map(text), HASH: source_map(BLOCK)}
    irs = {HASH: compile_units(BLOCK, {}.get).units[HASH].compiled.ir_bytes} | ({h: ir} if ir else {})
    return mirum_recheck.recheck_units(maps, h, ir_bytes=irs)[h]


def test_there_are_ten_right_and_ten_wrong_examples_of_each():
    for what in ('joint', 'hinge', 'slide', 'moves'):
        for right in (True, False):
            assert sum(c[0] == what and (c[3] == 'ok') is right for c in CASES) >= 10


@pytest.mark.parametrize('case', [c for c in CASES if c[3] == 'ok'], ids=lambda c: c[1])
def test_a_right_example_compiles_and_the_rechecker_gets_the_same_record(case):
    text = source(case[2])
    record = compiled(text).units[hashlib.sha256(text).hexdigest()].compiled.record
    said = rechecked(text, compiled(text).units[hashlib.sha256(text).hexdigest()].compiled.ir_bytes)
    assert said['agree'], said['differences']
    assert record['schema_version'] == 'mirum_assembly_ir_v0_2' and record['compiler_version'] == 'mirum_mel_compiler_v0_7'
    again = format_source(text)
    assert format_source(again.encode()) == again
    other = compiled(again.encode())
    mine = dict(record, provenance=None)
    assert dict(other.units[other.root].compiled.record, provenance=None) == mine


@pytest.mark.parametrize('case', [c for c in CASES if c[3] != 'ok'], ids=lambda c: c[1])
def test_a_wrong_example_is_refused_where_it_is_wrong(case):
    text = source(case[2])
    with pytest.raises(ReverieError) as err:
        compiled(text)
    d = err.value.diagnostic
    assert d.code == case[3] and text[d.span.start.offset:].decode().startswith(case[4]), d
    if not d.code.startswith(('MEL-P', 'MEL-S')):  # it can be read, so the rechecker has a say too
        said = rechecked(text)
        assert said['decision']['rechecker'] == 'refused' and said['decision']['rechecker_code'] == d.code


def test_what_moves_with_what():
    joints = compiled(source(hinge() + ' ' + slide(moves='free', more=' on = knob;')))
    first, second = joints.units[joints.root].compiled.record['joints']
    assert first['moves'] == ['door', 'knob'] and first['on'] is None and first['through'] == ['0', '10', '10'] and first['at'] == '0'
    assert second['moves'] == ['free'] and second['on'] == 'h'
    later = compiled(source(hinge(low='20 deg', high='30 deg')))
    assert later.units[later.root].compiled.record['joints'][0]['at'] == '20'  # the end that is nearest to 0


def test_two_that_hold_one_thing_must_move_together():
    items = '  place a1 = block;\n  place b1 = block { move = [0 mm, 0 mm, -10 mm]; }\n  place c1 = block { attach = [top, a1.top]; seat = [under, b1.lid]; }\n'
    text = source(slide(moves='a1'), items)
    with pytest.raises(ReverieError) as err:
        compiled(text)
    assert err.value.diagnostic.code == 'MEL-C041' and 'do not move together' in err.value.diagnostic.message
    assert rechecked(text)['decision']['rechecker_code'] == 'MEL-C041'


@pytest.mark.parametrize('text', [b'design a { }', BLOCK.split(b'\n', 1)[1]])
def test_only_an_assembly_is_written_in_0_7(text):
    with pytest.raises(ReverieError) as err:
        parse_construction(b'language mirum "0.7";\n' + text)
    assert err.value.diagnostic.code == 'MEL-C040'


def test_the_older_versions_know_no_joints():
    with pytest.raises(ReverieError):
        compiled(source(hinge(), version='0.5'))
    word = source('place joint = block;', version='0.5')  # and their names stay free
    assert compiled(word).units[hashlib.sha256(word).hexdigest()].compiled.record['schema_version'] == 'mirum_assembly_ir_v0_1'
    old, new = (source('check no_interference;', version=v) for v in ('0.5', '0.7'))
    a, b = (compiled(t).units[hashlib.sha256(t).hexdigest()].compiled.record for t in (old, new))
    changed = {'language_version', 'compiler_version', 'schema_version', 'provenance'}
    assert {k: v for k, v in a.items() if k not in changed} == {k: v for k, v in b.items() if k not in changed | {'joints'}} and b['joints'] == []


# ------------------------------------------------------------------ an assembly at the position of its joints

NUMBERS = st.integers(-40, 40).map(lambda n: Fraction(n, 2))


@settings(max_examples=examples(150), deadline=None)
@given(turn=st.sampled_from([-90, -45, 0, 30, 90, 180]), way=NUMBERS, axis=st.sampled_from('XYZ'), other=st.sampled_from('XYZ'), rides=st.booleans(), row=st.booleans(),
       line=st.tuples(NUMBERS, NUMBERS, NUMBERS))
def test_the_rechecker_puts_everything_in_the_same_place(turn, way, axis, other, rides, row, line):
    through = '[' + ', '.join(f'{float(x):g} mm' for x in line) + ']'
    text = source(hinge(moves='door, row' if row else 'door', axis=f'"{axis}"', through=through, low='-90 deg', high='180 deg', more=f' at = {turn} deg;') + ' '
                  + slide(axis=f'"{other}"', low='-20 mm', high='20 mm', more=f' at = {float(way):g} mm;' + (' on = door;' if rides else '')) + ' check no_interference;')
    g = compiled(text)
    root, _ = T.load(g)
    box = (0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
    for part in T.parts_of(root).values():
        part.box = box
    records = {g.root: g.units[g.root].compiled.record}
    mine = {S.path_text(p): t for p, _, t in T.leaves(root)}
    theirs = {S.path_text(p): t for p, _, t in leaves(records, g.root)}
    assert mine.keys() == theirs.keys()
    for path, (r, v) in mine.items():
        assert [float(x) for x in (*sum(r, ()), *v)] == pytest.approx([float(x) for x in (*sum(theirs[path][0], ()), *theirs[path][1])], abs=1e-9)
        assert T.is_exact((r, v)) or turn % 90 or path == '4'  # askew was placed at an odd angle
    check = records[g.root]['checks'][0]
    index = S.Index(root)
    if turn % 90 == 0:  # an odd angle leaves faces that touch to rounding
        found = S.find(index, S.Search(index).node(root, T.IDENTITY, ()), check, S.placement_nodes(index, root), explicit=True)
        assert sorted(found.explicit) == sorted(S.brute_force(index, S.Search(index).node(root, T.IDENTITY, ()), check, {}))
        ours = candidates(records, g.root, check, {HASH: box})
        assert ours['classes'] == {json.dumps(pose_json(k), sort_keys=True): c['count'] for k, c in found.classes.items()}


def test_the_pairs_of_a_grid_at_an_odd_angle_are_the_same_for_both():
    """A row whose blocks touch, turned by 30 degrees: the compiler used to count its pairs together and the rechecker one by one."""
    text = source('joint h = hinge { moves = [row]; axis = "Z"; through = [0 mm, 0 mm, 0 mm]; from = 0 deg; to = 90 deg; at = 30 deg; } check no_interference;',
                  '  array row = block { grid = [[10 mm, 0 mm, 0 mm, 4]]; }\n')
    g = compiled(text)
    root, _ = T.load(g)
    box = (0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
    for part in T.parts_of(root).values():
        part.box = box
    check = g.units[g.root].compiled.record['checks'][0]
    index = S.Index(root)
    found = S.find(index, S.Search(index).node(root, T.IDENTITY, ()), check, {})
    ours = candidates({g.root: g.units[g.root].compiled.record}, g.root, check, {HASH: box})
    assert found.pairs >= 3 and ours['classes'] == {json.dumps(pose_json(k), sort_keys=True): c['count'] for k, c in found.classes.items()}


# ------------------------------------------------------------------ going over a certificate

def record_of(asm, joints: dict) -> dict:
    """The tree of ``model`` as a record, for the rechecker."""
    def text(x):
        return str(Fraction(x))
    places = [{'name': it.name, 'child': it.child.content_sha256, 'transform': {'orientation': 0, 'move': [text(x) for x in it.base[1]]}} for it in asm.items]
    return {'children': [{'name': h, 'content_sha256': h} for h in {it.child.content_sha256 for it in asm.items}], 'placements': places, 'arrays': [],
            'joints': joints['joints']}


def went(joints, names, **placed):
    asm, record, boxes = model(joints, **placed)
    row = [r for r in motion.check(asm, record, {'id': 'check.1', 'text': 't', 'joints': names}, Balls(), boxes)][-1]
    row = json.loads(json.dumps(row))  # as it is read back
    return row, {'root': record_of(asm, record)}, {'id': 'check.1', 'joints': names}, boxes


spots = st.integers(-300, 300).map(lambda n: Fraction(n, 10))
balls = st.tuples(st.integers(2, 60).map(lambda n: n / 10), spots, spots, spots)


@settings(max_examples=examples(250), deadline=None)
@given(still=st.lists(balls, min_size=1, max_size=4), moving=st.lists(balls, min_size=1, max_size=3), riding=st.lists(balls, max_size=2), kinds=st.tuples(st.booleans(), st.booleans()),
       axes=st.tuples(st.sampled_from('XYZ'), st.sampled_from('XYZ')), line=st.tuples(spots, spots, spots), low=st.integers(-180, 0), way=st.integers(1, 180), at=st.integers(0, 4))
def test_the_rechecker_agrees_with_every_way(still, moving, riding, kinds, axes, line, low, way, at):
    placed = {f's{k}': b for k, b in enumerate(still)} | {f'm{k}': b for k, b in enumerate(moving)} | {f'r{k}': b for k, b in enumerate(riding)}
    through = [str(x) for x in line]

    def joint(k, moves, name, on):
        kind = 'hinge' if kinds[k] else 'slide'
        return {'name': name, 'kind': kind, 'axis': axes[k], 'from': str(low), 'to': str(low + way), 'at': str(low + Fraction(way * at, 4)), 'moves': moves, 'on': on,
                **({'through': through} if kinds[k] else {})}
    joints, names = [joint(0, [f'm{k}' for k in range(len(moving))], 'first', None)], ['first']
    if riding:
        joints.append(joint(1, [f'r{k}' for k in range(len(riding))], 'second', 'first'))
        names.append('second')
    row, records, check, boxes = went(joints, names, **placed)
    assert recheck_moves(records, 'root', check, row, boxes) == []


def drawer():
    """A way with a collision in the middle, one that brushes past, and two ends."""
    joints = [{'name': 'j', 'kind': 'hinge', 'axis': 'Z', 'from': '0', 'to': '180', 'at': '0', 'on': None, 'through': ['0', '0', '0'], 'moves': ['arm']},
              {'name': 's', 'kind': 'slide', 'axis': 'X', 'from': '0', 'to': '10', 'at': '0', 'on': None, 'moves': ['tray']}]
    return went(joints, ['j', 's'], arm=(1, 20, 0, 0), wall=(1, 0, 20, 0), post=(1, 0, Fraction(2205, 100), 1), tray=(1, 0, 0, -30), stop=(1, 11, 0, -30))


def tampered(row, how):
    """One number of a certificate changed."""
    way = row['joints'][0]
    hit = next(p for p in way['pairs'] if any(v > motion.OVERLAP for *_, v in p['places']))
    places = hit['places']
    if how == 'a place left out':
        del places[len(places) // 3]
    elif how == 'the end left out':
        places.pop()
    elif how == 'the start left out':
        places.pop(0)
    elif how == 'a pair left out':
        way['pairs'].remove(hit)
    elif how == 'a volume gone':
        for p in places:
            p[2] = 0.0
    elif how == 'the verdict':
        row['state'] = 'passed'
    elif how == 'a shorter distance':  # the next place is too far away for it
        places[0][1] = .5
    elif how == 'where it starts':
        way['hits'][0]['from'] -= 5
    elif how == 'the range':
        way['to'] = '170'
    elif how == 'proven':
        way['proven'] = True
    elif how == 'the nearest':
        way['nearest']['distance'] += 1
    elif how == 'an end':
        row['ends'].pop()
    elif how == 'a pair at an end':
        next(e for e in row['ends'] if e['pairs'])['pairs'].pop()
    elif how == 'the other way round':
        hit['pair'].reverse()
    elif how == 'the joint':
        row['joints'].pop()


@pytest.mark.parametrize('how', ['a place left out', 'the end left out', 'the start left out', 'a pair left out', 'a volume gone', 'the verdict', 'a shorter distance',
                                 'where it starts', 'the range', 'proven', 'the nearest', 'an end', 'a pair at an end', 'the other way round', 'the joint'])
def test_one_thing_changed_in_a_certificate_is_noticed(how):
    row, records, check, boxes = drawer()
    assert row['state'] == 'failed' and recheck_moves(records, 'root', check, row, boxes) == []
    bad = copy.deepcopy(row)
    tampered(bad, how)
    assert bad != row and recheck_moves(records, 'root', check, bad, boxes)


def test_what_was_not_evaluated_claims_nothing():
    row, records, check, boxes = drawer()
    assert recheck_moves(records, 'root', check, {'state': 'not_evaluated', 'joints': [], 'ends': []}, boxes) == []
