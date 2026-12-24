"""Reverie 0.4, phase R3 (component contracts): refinements, requires and ensures (pure: no OCP).

Rules pinned here:

* ``p: type where c and ...`` and ``requires c and ...;`` are decided exactly at each use with the evaluated
  arguments; a false clause is MEL-C025 at the call (the argument for where, the instance name for requires), and
  its message names the clause and the arguments;
* ``ensures value c;`` is decided at expansion; false is MEL-C025 at the clause;
* ``ensures measured m(s) op v;`` becomes a CheckPlan predicate ``ensures.<instance>.<n>`` on the instance's steps,
  not_evaluated until built; it never changes the design's fixed-requirements hash;
* who a clause may read, the registered measures and their comparisons are checked when the component is declared;
* every component has an interface hash (parameters, refinements, clauses); a body edit keeps it, and
  ``ConstructSession(fixed_contracts=True)`` refuses a proposal that changes one;
* the rechecker agrees, the formatter round-trips, and a contract-free component compiles exactly as in M3;
* the R3 corpus is frozen (its hash is pinned in scripts/mel_r3.py).

The full gate is ``scripts/mel_r3.py all`` (CI job ``mel-r3``) and ``measured`` in the gate image.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.semantic import compile_construction
from engineering.program.certificate import certificate
from engineering.program.construct_session import ConstructSession
from engineering.program.source_map import source_map

ROOT = Path(__file__).resolve().parents[2]
PLATE = ('  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 80 mm, '
         '"horizontal"], ["line", "vertical", "dv", 40 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }\n'
         '  extrude plate { profile = s; distance = 10 mm; }\n')
BOSS = ('component boss(base: solid, r: length where 0 mm < r and r <= 20 mm, h: length)\n'
        '  requires h >= r;\n'
        '  ensures value r * 2 <= 40 mm;\n'
        '  ensures measured volume(pin) <= 3.2 * r * r * h;\n'
        '{\n'
        '  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 20 mm, 20 mm, r]]; }\n'
        '  extrude pin { profile = c; distance = h; }\n'
        '  boolean body { operation = "union"; target = base; tool = pin; }\n'
        '}\n')


def _src(comps: str, call: str) -> bytes:
    return f'language mirum "0.4";\n{comps}design t {{\n{PLATE}{call}}}\n'.encode()


def _call(r='3 mm', h='9 mm'):
    return f'  use boss k {{ base = plate; r = {r}; h = {h}; }}\n'


def _agrees(src: bytes) -> dict:
    smap = source_map(src)
    try:
        c = compile_construction(src)
    except ReverieError as exc:
        r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=exc.diagnostic.code, source=src)
    else:
        r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=certificate(c, smap), source=src)
    assert r['agree'], r.get('differences') or r['decision']
    return r


def _refused(src: bytes):
    with pytest.raises(ReverieError) as err:
        compile_construction(src)
    d = err.value.diagnostic
    return d.code, (d.span.start.line, d.span.start.column), d.message


def test_contracts_hold_and_measured_ensures_become_scoped_predicates():
    src = _src(BOSS, _call())
    c = compile_construction(src)
    preds = json.loads(c.ir_bytes)['check_plan']['predicates']
    assert [(p['id'], p['kind'], p['subjects'], p['comparison']) for p in preds] == [
        ('ensures.k.1', 'volume_le', ['k__pin'], 'le')]
    assert preds[0]['limit'] == {'kind': 'quantity', 'dimension': 'volume', 'value': 3.2 * 3 * 3 * 9, 'unit': 'mm3'}
    assert [o['id'] for o in c.contract_obligations] == ['contract.k.where.r.1', 'contract.k.where.r.2',
                                                         'contract.k.requires.1.1', 'contract.k.ensures.1.1']
    cert = certificate(c, source_map(src))
    assert 'ensures.k.1' in cert['assumptions']['not_evaluated']
    assert set(cert['program']['interfaces']) == {'boss'}
    _agrees(src)


def test_ensures_never_change_the_fixed_requirements():
    with_ensures = compile_construction(_src(BOSS, _call()))
    plain = compile_construction(_src(BOSS.replace('  ensures measured volume(pin) <= 3.2 * r * r * h;\n', ''),
                                      _call()))
    assert with_ensures.fixed_requirements_sha256 == plain.fixed_requirements_sha256


@pytest.mark.parametrize('call, at, words', [
    (_call(r='30 mm'), (14, 34), ['r where 0 mm < r and r <= 20 mm', 'r = 30 mm']),
    (_call(r='0 mm'), (14, 34), ['r = 0 mm']),
    (_call(h='2 mm'), (14, 12), ['requires h >= r', 'h = 2 mm', 'r = 3 mm']),
])
def test_violations_are_refused_at_the_call_with_the_evaluated_arguments(call, at, words):
    code, where, message = _refused(_src(BOSS, call))
    assert (code, where) == ('MEL-C025', at)
    assert all(w in message for w in words), message
    _agrees(_src(BOSS, call))


def test_a_false_ensures_value_is_refused_at_the_clause():
    src = _src(BOSS.replace('r * 2 <= 40 mm', 'r * 2 <= 4 mm'), _call())
    code, where, message = _refused(src)
    assert (code, where) == ('MEL-C025', (4, 3)) and 'r = 3 mm' in message
    _agrees(src)


@pytest.mark.parametrize('old, new, code', [
    ('requires h >= r;', 'requires h >= q;', 'MEL-C006'),
    ('volume(pin)', 'mass(pin)', 'MEL-C027'),
    ('volume(pin) <=', 'extent_z(pin) >=', 'MEL-C027'),
    ('3.2 * r * r * h', '3.2 * r * h', 'MEL-C010'),
    ('requires h >= r;', 'requires h >= 2;', 'MEL-C010'),
    ('ensures value r * 2 <= 40 mm;', 'ensures value pin <= 40 mm;', 'MEL-C006'),
])
def test_static_contract_faults(old, new, code):
    src = _src(BOSS.replace(old, new), _call())
    assert _refused(src)[0] == code
    _agrees(src)


def test_interface_hash_and_contract_review():
    base = _src(BOSS, _call())
    body_only = _src(BOSS.replace('offset = 10 mm', 'offset = 10 mm + 0 mm'), _call())
    contract = _src(BOSS.replace('requires h >= r;', 'requires h >= r / 2;'), _call())
    a, b, c = (dict(compile_construction(s).interfaces) for s in (base, body_only, contract))
    assert a == b and a != c
    guarded = ConstructSession(build=False, fixed_contracts=True)
    assert guarded.propose(base).accepted
    assert guarded.propose(body_only).accepted
    refused = guarded.propose(contract)
    assert not refused.accepted and refused.diagnostic['code'] == 'contract_changed'
    assert refused.contract_changes == (('boss', 'changed'),)
    reviewed = ConstructSession(build=False)
    reviewed.propose(base)
    flagged = reviewed.propose(contract)
    assert flagged.accepted and flagged.contract_changes == (('boss', 'changed'),)


def test_formatter_round_trips_contracts():
    once = format_source(_src(BOSS, _call()))
    assert format_source(once.encode()) == once
    assert 'component boss(base: solid, r: length where 0 mm < r and r <= 20 mm, h: length)\n' in once


def test_contract_free_components_compile_as_in_m3():
    spec = importlib.util.spec_from_file_location('mel_m3', ROOT / 'scripts/mel_m3.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = mod._frozen()['rows'][:30]
    for row in rows:
        if row['category'] == 'equivalence':
            c = compile_construction(row['source'].encode())
            assert c.contract_obligations == ()


def test_the_r3_corpus_is_frozen():
    spec = importlib.util.spec_from_file_location('mel_r3', ROOT / 'scripts/mel_r3.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = (ROOT / 'backend/tests/fixtures/r3/corpus.json').read_bytes()
    assert hashlib.sha256(data).hexdigest() == mod.FROZEN_CORPUS_SHA256
