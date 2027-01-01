"""What a run writes down, and what two runs differ in (LANGUAGE-0.11.md section 8). No CAD kernel: its numbers are given here."""
from __future__ import annotations

import copy
import json

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering.language.answers import Answers
from engineering.language.identity import definition_hashes
from engineering.language.parser import parse_construction
from engineering.language.semantic import compile_construction
from engineering.program.run_record import RunRecordError, compare, read, run_record
from tests.reverie_ask_cases import BY_SHARE, DEEP, HOLE, SHARE, TABLE, asks, cup, plate, use, with_components

BOX = [0.0, 0.0, 0.0, 40.0, 20.0, 10.0]


def record(text: str, volume=8000.0, *, box=None, state='passed', step='a' * 64, environment=None) -> dict:
    made = compile_construction(text.encode(), answers=Answers.of(TABLE))
    checks = [{'id': p.id, 'kind': p.kind, 'state': state, 'value': volume / 1e6} for p in made.ir.check_plan.predicates]
    return read(json.dumps(run_record(made, text.encode(), measured={'volume': volume, 'bbox': box or BOX}, predicates=checks, step_sha256=step,
                                      environment=environment or {'python': '3.12.1'})).encode())


HEAVY = asks('metal: density = "steel"', more='let wall = 2 mm; require { mass_max = 2 kg; density = metal; } ')


def test_a_record_holds_what_went_in_and_what_came_out():
    r = record(HEAVY)
    assert r['sizes'] == {'wall': '2 mm', 'metal': '7850 kg_per_m3'} and r['answers']['name'] == 'Workshop'
    assert r['source']['design'] == 'd' and r['source']['language'] == '0.11' and len(r['source']['sha256']) == 64
    assert [(s['name'], s['operation']) for s in r['steps']] == [('s', 'sketch'), ('plate', 'extrude')]
    assert r['steps'][1]['args'] == {'profile': {'ref': 's'}, 'distance': [10.0, 'mm']}
    assert r['limits']['require.mass_max']['limit'] == [2.0, 'kg'] and r['results']['requirements'] == {'require.mass_max': {'state': 'passed', 'value': 0.008}}
    assert record(plate())['answers'] is None


def test_one_number_changed_is_the_one_thing_that_is_named():
    found = compare(record(HEAVY), record(HEAVY.replace('distance = 10 mm', 'distance = 11 mm'), 8800.0, box=[*BOX[:5], 11.0], state='failed'))
    assert found['changed'] == [('step', 'plate.distance', [10.0, 'mm'], [11.0, 'mm'])]
    assert [(m[0], m[1], m[2]) for m in found['moved']] == [('volume', 8000.0, 8800.0), ('length along Z', 10.0, 11.0), ('require.mass_max', 0.008, 0.0088)]
    assert found['moved'][0][3] == pytest.approx(0.1) and found['verdicts'] == [('require.mass_max', 'passed', 'failed')] and not found['unexplained']


def test_a_change_is_named_where_it_starts_and_not_where_it_arrives():
    more = 'fillet f { target = plate; edges = plate.side_edges; radius = 1 mm; } ' + cup('plate.end_cap').replace('target = plate', 'target = f')
    a, b = record(plate(more=more)), record(plate(more=more).replace('distance = 10 mm', 'distance = 12 mm'))
    assert [s['sha256'] == t['sha256'] for s, t in zip(a['steps'], b['steps'])] == [True, False, False, False]  # everything after it is another shape
    assert [c[1] for c in compare(a, b)['changed']] == ['plate.distance']


def test_answers_components_limits_and_the_computer_are_all_told_apart():
    def what(a, b):
        return [(c[0], c[1]) for c in compare(a, b)['changed']]
    one = record(HEAVY)
    assert what(one, record(HEAVY.replace('"steel"', '"oak"'))) == [('size', 'metal'), ('limit', 'require.mass_max.density')]
    assert what(one, record(HEAVY.replace('2 kg', '3 kg'))) == [('limit', 'require.mass_max.limit')]
    assert what(one, record(HEAVY, environment={'python': '3.13.0'})) == [('environment', 'python')]
    assert what(one, record(HEAVY.replace('wall = 2 mm', 'wall = 3 mm'))) == [('size', 'wall')]
    assert what(one, record(HEAVY + '// a comment\n')) == []
    both = with_components(HOLE + BY_SHARE, use(*SHARE))
    changed = what(record(both), record(both.replace('across / 2', 'across / 4')))
    assert changed == [('component', 'hole(base: solid, across: length, deep: length)'), ('component', 'hole(base: solid, across: length, share: number)'),
                       ('step', 'a__h__c.segments[0][3]')]


def test_a_result_that_moved_with_nothing_changed_is_said_to_be_unexplained():
    a, b = record(HEAVY), record(HEAVY, 8000.1, step='b' * 64)
    assert compare(a, b)['unexplained'] and not compare(a, b, accept=0.001)['moved'] and not compare(a, b, accept=0.001)['unexplained']
    same = compare(a, copy.deepcopy(a))
    assert same == {'moved': [], 'verdicts': [], 'changed': [], 'same_file': True, 'unexplained': False}


@settings(max_examples=examples(200))
@given(st.floats(1e-3, 1e9), st.floats(1e-3, 1e9), st.floats(0, 1))
def test_a_volume_is_reported_exactly_when_it_moved_further_than_accepted(first, second, accept):
    a, b = record(plate(), first), record(plate(), second)
    share = abs(first - second) / first
    if abs(share - accept) > 1e-6 * accept:  # not on the edge itself, where a rounding decides
        assert bool(compare(a, b, accept=accept)['moved']) is (share > accept)
    assert compare(a, a, accept=0.0)['moved'] == []


@pytest.mark.parametrize('spoil', [
    lambda r: r.pop('results'), lambda r: r.update(schema='mirum_run_record_v9'), lambda r: r['results'].update(volume='8000'), lambda r: r['results'].update(box=[1, 2]),
    lambda r: r['steps'].append(r['steps'][0]), lambda r: r['steps'][0].pop('args'), lambda r: r.update(sizes=[]), lambda r: r['results']['requirements'].update(x={'state': 1}),
    lambda r: r['results']['requirements'].update(x={'state': 'passed', 'value': ['a']}), lambda r: r.update(answers='x'), lambda r: r['steps'].append(3)], ids=range(11))
def test_a_spoiled_record_is_refused_in_words(spoil):
    r = record(HEAVY)
    spoil(r)
    with pytest.raises(RunRecordError):
        read(json.dumps(r).encode())


@pytest.mark.parametrize('data', [b'', b'\xff\xfe', b'[]', b'null', b'{"schema": "mirum_run_record_v0_1"}', b'[' * 100_000, b'{"a": NaN}'], ids=range(7))
def test_a_file_that_is_no_record_is_refused_in_words(data):
    with pytest.raises(RunRecordError):
        read(data)


# ---------------------------------------------------------------- the hash of a definition

def hashes(components: str, more=use(*DEEP)) -> dict:
    return definition_hashes(parse_construction(with_components(components, more).encode()))


def test_a_definition_is_the_same_whatever_it_is_called_and_however_it_is_laid_out():
    [plain] = hashes(HOLE).values()
    [renamed] = hashes(HOLE.replace('component hole', 'component bore')).values()
    [laid_out] = hashes(HOLE.replace('; ', ';\n    // a comment\n    ')).values()
    [other] = hashes(HOLE.replace('across / 2', 'across / 3')).values()
    assert plain == renamed == laid_out != other


def test_a_change_deep_down_shows_in_everything_above_it():
    a, b = hashes(HOLE + BY_SHARE), hashes(HOLE.replace('across / 2', 'across / 3') + BY_SHARE)
    assert len(a) == 2 and all(a[n] != b[n] for n in a)
    c = hashes(HOLE + BY_SHARE.replace('10 mm * share', '9 mm * share'))
    assert [a[n] == c[n] for n in a] == [True, False]
