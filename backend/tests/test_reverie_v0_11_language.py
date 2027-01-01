"""Reverie 0.11: names for lines, questions, and components that share a name (LANGUAGE-0.11.md sections 2 to 5)."""
from __future__ import annotations

import json

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

import mirum_recheck
from engineering.language.answers import Answers, AnswersError
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.semantic import compile_construction
from engineering.program.certificate import certificate
from engineering.program.source_map import source_map
from tests.reverie_ask_cases import BY_SHARE, DEEP, HOLE, LINES, TABLE, asks, cases, cup, plate, use, with_components

CASES, ANSWERS = cases(), Answers.of(TABLE)


def compiled(text: str, answers=ANSWERS):
    return compile_construction(text.encode(), answers=answers)


def record(made) -> dict:
    """The shape alone: no places, no hash of the text."""
    def bare(v):
        if isinstance(v, dict):
            return {k: bare(x) for k, x in v.items() if k not in ('span', 'provenance')}
        return [bare(x) for x in v] if isinstance(v, list) else v
    return bare(json.loads(made.ir_bytes))


def refused(text: str, answers=ANSWERS):
    with pytest.raises(ReverieError) as err:
        compiled(text, answers)
    return err.value.diagnostic


def test_there_are_ten_right_and_ten_wrong_examples_of_each():
    for what in ('names', 'questions', 'components'):
        for right in (True, False):
            assert sum(c[0] == what and (c[3] == 'ok') is right for c in CASES) >= 10, (what, right)


@pytest.mark.parametrize('case', [c for c in CASES if c[3] == 'ok'], ids=lambda c: c[1])
def test_a_right_example_compiles_and_the_rechecker_gets_the_same(case):
    text = case[2].encode()
    made, spots = compile_construction(text, answers=ANSWERS), source_map(text, answers=ANSWERS)
    said = mirum_recheck.recheck(spots, ir_bytes=made.ir_bytes, source=text, certificate=certificate(made, spots))
    assert said['agree'], said['differences']
    again = format_source(text)
    assert format_source(again.encode()) == again and record(compiled(again)) == record(made)


@pytest.mark.parametrize('case', [c for c in CASES if c[3] != 'ok'], ids=lambda c: c[1])
def test_a_wrong_example_is_refused_where_it_is_wrong(case):
    _, _, text, code, at = case
    d = refused(text)
    assert d.code == code and text.encode()[d.span.start.offset:].decode().startswith(at), (d.code, d.message)
    if code[4] in 'LP':
        return  # no source map without a syntax tree
    said = mirum_recheck.recheck(source_map(text.encode(), answers=ANSWERS), compiler_code=code)['decision']
    assert (said['rechecker'], said['rechecker_code']) == ('refused', code)
    assert (said['rechecker_span']['line'], said['rechecker_span']['column']) == (d.span.start.line, d.span.start.column)


# ---------------------------------------------------------------- names

NAMES = st.lists(st.from_regex(r'[a-z][a-z0-9_]{0,6}', fullmatch=True).filter(lambda n: n not in ('let', 'ask', 'use', 'sqrt', 'part', 'where', 'and', 'solid', 'array', 'check',
                 'joint', 'place', 'true', 'false', 'null', 'name', 'design', 'export', 'mirum', 'require')), min_size=4, max_size=4, unique=True)


@settings(max_examples=examples(150))
@given(NAMES, st.sets(st.integers(1, 4)), st.lists(st.tuples(st.sampled_from(['side', 'start_edge', 'end_edge', 'side_edge']), st.integers(1, 4)), min_size=1, max_size=3, unique=True))
def test_a_file_with_names_has_the_record_of_the_file_with_numbers(names, named, picked):
    faces = [p for p in picked if p[0] == 'side'] or None
    edges = [p for p in picked if p[0] != 'side']
    which = {k: names[k - 1] for k in named}

    def text(with_names: bool) -> str:
        def ref(group, k):
            return f'plate.{group}.{which[k]}' if with_names and k in which else f'plate.{group}_{k}'
        more = cup(f'[{", ".join(ref(*p) for p in faces)}]') if faces else f'fillet f {{ target = plate; edges = [{", ".join(ref(*p) for p in edges)}]; radius = 1 mm; }}'
        return plate(which if with_names else None, more)
    assert record(compiled(text(True))) == record(compiled(text(False)))


def test_a_name_keeps_its_line_when_another_line_is_put_in_before_it():
    """What the names are for: the number means another face now, and the name the same one."""
    longer = [LINES[0], '["line", "du", 20 mm, "horizontal"]', '["line", "du", 20 mm, "horizontal"]', *LINES[2:]]

    def opened(text) -> list:
        steps = {s['id']: s for s in record(compiled(text))['construction']['steps']}
        number = int(steps['cup']['args']['remove']['items'][0]['target'].rpartition('_')[2])
        return steps['s']['args']['segments']['items'][number - 1]
    before = opened(plate({3: 'back'}, cup('[plate.side.back]')))
    assert opened(plate({4: 'back'}, cup('[plate.side.back]'), longer)) == before
    assert opened(plate(None, cup('[plate.side_3]'))) == before != opened(plate(None, cup('[plate.side_3]'), longer))


@pytest.mark.parametrize('version', ['0.2', '0.3', '0.5', '0.10'])
def test_the_older_versions_know_none_of_it(version):
    for text in (plate({3: 'back'}), asks('metal: density = "steel"')):
        assert refused(text.replace('"0.11"', f'"{version}"')).code[:5] in ('MEL-P', 'MEL-L')
    assert refused(with_components(HOLE + BY_SHARE, use(*DEEP)).replace('"0.11"', f'"{version}"')).code in ('MEL-C005', 'MEL-L005')


# ---------------------------------------------------------------- questions

def test_the_certificate_says_what_was_asked_and_who_answered():
    text = asks('metal: density = "steel"', more='require { mass_max = 2 kg; density = metal; } ')
    made = compiled(text)
    said = certificate(made, source_map(text.encode(), answers=ANSWERS))['assumptions']
    assert said['answers'] == {'table': {'name': 'Workshop', 'sha256': ANSWERS.sha256},
                               'asked': [{'name': 'metal', 'type': 'density', 'what': 'steel', 'answer': '7850 kg_per_m3'}]}
    assert said['materials'] == [{'id': 'require.density', 'value': pytest.approx(7.85e-6), 'unit': 'kg_per_mm3'}]
    assert 'answers' not in certificate(compiled(plate()), source_map(plate().encode()))['assumptions']
    other = Answers.of({**TABLE, 'answers': {'density': {'steel': '7900 kg_per_m3'}}})
    assert compiled(text, other).fixed_requirements_sha256 != made.fixed_requirements_sha256


def test_the_rechecker_notices_an_answer_that_was_changed_afterwards():
    text = asks('metal: density = "steel"', more='require { mass_max = 2 kg; density = metal; } ').encode()
    made, spots = compile_construction(text, answers=ANSWERS), source_map(text, answers=ANSWERS)
    false = certificate(made, spots)
    false['assumptions']['answers']['asked'][0]['answer'] = '2700 kg_per_m3'
    assert not mirum_recheck.recheck(spots, ir_bytes=made.ir_bytes, source=text, certificate=false)['agree']


def test_without_a_table_nothing_is_assumed():
    d = refused(asks('metal: density = "steel"'), None)
    assert d.code == 'MEL-C047' and 'nobody gave a table' in d.message
    assert 'steel' in refused(asks('metal: density = "stel"')).message  # what comes closest


@settings(max_examples=examples(100))
@given(st.integers(-10**6, 10**6), st.sampled_from(['mm', 'cm', 'm', 'in']))
def test_an_answer_means_what_a_let_with_that_text_means(number, unit):
    table = Answers('t', {'length': {'it': f'{number} {unit}'}})
    more = 'sketch q {{ plane = "XY"; offset = {}; profile = [["circle", 0 mm, 0 mm, 1 mm]]; }} extrude e {{ profile = q; distance = 1 mm; }} boolean b {{ operation = "union"; target = plate; tool = e; }}'.format('it')
    asked, let = asks('it: length = "it"').replace('10 mm; } ', '10 mm; } ' + more), plate(more=more, before=f'let it = {number} {unit}; ')
    assert record(compiled(asked, table)) == record(compiled(let))


@pytest.mark.parametrize('wrong', [
    b'', b'[]', b'{', b'\xff', b'{"schema": "mirum_answers_v0_1", "name": "x"}', json.dumps({**TABLE, 'more': 1}).encode(), json.dumps({**TABLE, 'name': ''}).encode(),
    json.dumps({**TABLE, 'name': 'a\nb'}).encode(), json.dumps({**TABLE, 'schema': 'mirum_answers_v0_2'}).encode(), json.dumps({**TABLE, 'answers': {'volume': {}}}).encode(),
    json.dumps({**TABLE, 'answers': {'density': {'steel': 7850}}}).encode(), json.dumps({**TABLE, 'answers': {'density': {'steel': '1 + 1 kg'}}}).encode(),
    json.dumps({**TABLE, 'answers': []}).encode(), b'{"schema": "mirum_answers_v0_1", "name": "x", "answers": {"density": {"a": "1 kg_per_m3", "a": "2 kg_per_m3"}}}',
    b'[' * 100_000, b' ' * 300_000], ids=range(16))
def test_a_table_that_is_none_is_refused_in_words(wrong):
    with pytest.raises(AnswersError):
        Answers.read(wrong)


def test_the_hash_of_a_table_does_not_depend_on_how_it_was_written():
    turned = {'name': TABLE['name'], 'answers': dict(reversed(list(TABLE['answers'].items()))), 'schema': TABLE['schema']}
    assert Answers.read(json.dumps(turned, indent=3).encode()).sha256 == ANSWERS.sha256 == Answers.of(ANSWERS.record()).sha256


# ---------------------------------------------------------------- one name for several components

def test_each_of_several_has_its_own_interface_under_its_own_heading():
    names = [n for n, _ in compiled(with_components(HOLE + BY_SHARE, use(*DEEP))).interfaces]
    assert names == ['hole(base: solid, across: length, deep: length)', 'hole(base: solid, across: length, share: number)']
    assert [n for n, _ in compiled(with_components(HOLE, use(*DEEP))).interfaces] == ['hole']


def test_the_one_that_is_taken_is_the_one_that_fits():
    share = with_components(HOLE + BY_SHARE, use('base = plate', 'across = 5 mm', 'share = 0.4'))
    deep = with_components(HOLE + BY_SHARE, use(*DEEP))
    depth = [next(s['args']['distance']['value'] for s in record(compiled(t))['construction']['steps'] if s['id'].endswith('tool')) for t in (share, deep)]
    assert depth == [4.0, 4.0]


@pytest.mark.parametrize('version', ['0.10', '0.11'])
def test_a_component_of_0_10_can_be_given_a_solid(version):
    """``solid`` became a reserved word in 0.7, and with that the type of a parameter could not be written in 0.10."""
    made = compiled(with_components(HOLE, use(*DEEP)).replace('"0.11"', f'"{version}"'))
    assert made.ir.output == 'a__body'
