"""Reverie parts for Morpheus: the request says what the record says, a refusal stays a refusal, and nothing chooses this way by itself.

The last tests hold real parts against OpenCascade. They need a Morpheus that knows ``construct`` (MIRUM_MORPHEUS_BIN) and OCP. The pinned
release does not know it yet, so the checks on GitHub leave these out until the next pin.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering.language.semantic import compile_construction
from engineering.program import morpheus
from engineering.program.adapters import morpheus_construct as M
from engineering.program.adapters.occt import construct_supports
from tests.reverie_shape_cases import BOX, cases, source

RIGHT = [c for c in cases() if c[3] == 'ok']
BIN = os.environ.get('MIRUM_MORPHEUS_BIN')
posix = pytest.mark.skipif(os.name != 'posix', reason='the stand-in program is a script')


def record(body: str) -> dict:
    return json.loads(compile_construction(source(body)).ir_bytes)


@pytest.mark.parametrize('case', RIGHT, ids=lambda c: c[1])
def test_every_step_of_a_record_is_in_the_request(case):
    ir = record(case[2])
    said = {s['id']: s['operation'].split('.')[1] for s in ir['construction']['steps']}
    try:
        asked = M.request(ir)
    except M.NotMade as no:
        assert no.operation == said[no.step] and no.operation not in M._STEPS
        return
    assert {s['id']: s['kind'] for s in asked['steps']} == said and asked['output'] == ir['output']
    before = set()
    for s in asked['steps']:  # every name is one of an earlier step
        names = [s[k] for k in ('profile', 'target', 'tool') if k in s] + s.get('profiles', []) + s.get('solids', [])
        assert set(names) <= before
        before.add(s['id'])


@settings(max_examples=examples(60))
@given(st.tuples(*[st.integers(1, 9999)] * 3), st.tuples(*[st.integers(1, 9999)] * 3), st.sampled_from('XYZ'), st.integers(1, 359))
def test_numbers_arrive_as_they_were_written(size, by, axis, turn):
    (a, b, c), way = ([n / 100 for n in v] for v in (size, by))
    ir = record(f'''sketch s {{ plane = "YZ"; offset = {way[0]} mm; profile = [["start", 0 mm, 0 mm], ["line", "u", {a} mm, "v", 0 mm], ["line", "u", {a} mm, "v", {b} mm],
      ["line", "u", 0 mm, "v", {b} mm], ["close"]]; }} extrude e {{ profile = s; distance = {c} mm; }}
      move m {{ target = e; turn = [["{axis}", {turn} deg]]; by = [{", ".join(f"{n} mm" for n in way)}]; }}''')
    sketch, extrude, move = M.request(ir)['steps']
    assert (sketch['plane'], sketch['offset'], extrude['distance']) == ('YZ', way[0], c)
    assert [s['to'] for s in sketch['segments']] == [[a, 0], [a, b], [0, b], [0, 0]]
    assert (move['turn'], move['by']) == ([[axis, turn]], way)


def test_what_morpheus_does_not_have_is_refused_by_its_step():
    ir = record(BOX + ' chamfer c { target = box; edges = [box.end_edge_1]; distance = 0.1 mm; }')
    with pytest.raises(M.NotMade) as no:
        M.request(ir)
    assert (no.value.step, no.value.operation) == ('c', 'chamfer')


def test_nothing_goes_to_morpheus_unasked():
    made = compile_construction(source(BOX))
    assert construct_supports(made.ir, 'occt').supported and not construct_supports(made.ir, 'mirum-native').supported
    root = Path(M.__file__).resolve().parents[3]
    users = [p for p in root.rglob('*.py') if 'tests' not in p.parts and p.name != 'morpheus_construct.py' and 'morpheus_construct' in p.read_text(encoding='utf-8')]
    assert [p.name for p in users] == ['morpheus.py']


def stand_in(folder: Path, answer: str) -> Path:
    path = folder / 'morpheus'
    path.write_text(f'''#!{sys.executable}
import sys, json, time
if sys.argv[1] == 'version':
    print(json.dumps({{'name': 'morpheus', 'version': '9'}})); sys.exit(0)
step = sys.argv[4]
{answer}
''', encoding='utf-8')
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


PASS = "{'schema': 'mirum_native_construct_report_v1', 'outcome': 'pass', 'diagnostics': []}"
FAIL = "{'schema': 'mirum_native_construct_report_v1', 'outcome': 'fail', 'diagnostics': [{'code': 'unsupported_geometry', 'message': 'no'}]}"


@posix
def test_a_refusal_comes_back_and_nothing_else_is_tried(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'engineering.program.adapters._occt_construct_worker', None)  # an import of it would fail
    made = M.build(record(BOX), binary=stand_in(tmp_path, f'print(json.dumps({FAIL})); sys.exit(1)'))
    assert not made.ok and made.step is None and made.report['diagnostics'][0]['code'] == 'unsupported_geometry'
    assert made.version['version'] == '9' and len(made.binary_sha256) == 64


@posix
@pytest.mark.parametrize('answer', [
    f'print(json.dumps({PASS}))',  # a pass without a file
    f"open(step, 'w').write('x'); print(json.dumps({FAIL})); sys.exit(1)",  # a refusal with one
    f"open(step, 'w').write('x'); print(json.dumps({PASS})); sys.exit(1)",
    "open(step, 'w').write('x'); print('{}')",
    'print("what?"); sys.exit(2)',
    'time.sleep(9)',
])
def test_an_answer_that_is_none_is_an_error(tmp_path, answer):
    with pytest.raises(M.NoAnswer):
        M.build(record(BOX), binary=stand_in(tmp_path, answer), seconds=1.5)


def test_a_binary_that_is_not_there_is_an_error(tmp_path):
    with pytest.raises(M.NoAnswer):
        M.build(record(BOX), binary=tmp_path / 'none')


@posix
def test_the_command_says_what_it_did(tmp_path, capsys):
    part, step = tmp_path / 'p.mir', tmp_path / 'p.step'
    part.write_bytes(source(BOX))
    good = stand_in(tmp_path, f"open(step, 'w').write('ISO'); print(json.dumps({PASS}))")
    assert morpheus.main([str(part), '--binary', str(good), '--step', str(step)]) == 0
    assert step.read_text() == 'ISO' and json.loads(capsys.readouterr().out)['report']['outcome'] == 'pass'
    assert morpheus.main([str(part), '--binary', str(good), '--step', str(step)]) == 2  # the file is there already
    part.write_bytes(source(BOX + ' chamfer c { target = box; edges = [box.end_edge_1]; distance = 0.1 mm; }'))
    capsys.readouterr()
    assert morpheus.main([str(part), '--binary', str(good)]) == 1
    assert json.loads(capsys.readouterr().out)['operation'] == 'chamfer'
    part.write_bytes(b'nonsense')
    assert morpheus.main([str(part), '--binary', str(good)]) == 2


@pytest.mark.skipif(not BIN, reason='set MIRUM_MORPHEUS_BIN to a morpheus that knows construct')
@pytest.mark.parametrize('case', RIGHT, ids=lambda c: c[1])
def test_a_right_example_is_the_same_in_both_kernels(case):
    pytest.importorskip('OCP')
    from engineering.program.adapters import _occt_construct_worker as W
    ir = record(case[2])
    try:
        made = M.build(ir, binary=BIN)
    except M.NotMade:
        return
    if not made.ok:
        assert made.report['diagnostics'][0]['code'] == 'unsupported_geometry', made.report['diagnostics']
        return
    try:
        shapes, _ = W.build(ir)
    except W.StepFailure as exc:
        pytest.fail(f'only OpenCascade refuses it: {exc}')
    off = M.differences(made.report, W.measure(shapes[ir['output']]))
    assert abs(off['volume']) < 2e-6 and off['solids'] == 0 and off['bounds_mm'] < 1e-5, off
    back = subprocess.run([BIN, 'version'], capture_output=True, check=True)
    assert json.loads(back.stdout) == made.version
