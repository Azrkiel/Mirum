"""Reverie R5 for 0.2 designs: the design certificate and the independent rechecker (pure: no OCP).

Rules pinned here:

* the rechecker (``mirum_recheck``) imports only the standard library, by source scan and in a fresh process;
* compiler and rechecker agree on every program of the 0.2 corpus, the 0.2 step fixtures and the frozen R5
  requirement corpus: same decision, same refusal code, byte-identical IR, same obligations;
* the rechecker refuses to agree when the IR, the certificate, the measurement or the source was changed;
* verdicts are recomputed from the measurement record, and a level is never reported above the rechecker's;
* every predicate that is not evaluated is listed in the certificate's assumptions;
* the R5 inputs are frozen (the manifest hash is pinned in scripts/mel_r5.py).

The full gate, with builds and the 87 seeded compiler faults, is ``scripts/mel_r5.py all`` (CI job ``mel-r5``).
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

import mirum_recheck
from engineering.language.semantic import compile_construction
from engineering.program.certificate import CERTIFICATE_VERSION, certificate
from engineering.program.source_map import SOURCE_MAP_VERSION, source_map

ROOT = Path(__file__).resolve().parents[2]
REQ = Path(__file__).parent / 'fixtures' / 'r5' / 'requirements'


def _script():
    spec = importlib.util.spec_from_file_location('mel_r5', ROOT / 'scripts' / 'mel_r5.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _compiled(name: str):
    src = (REQ / name).read_bytes()
    return src, compile_construction(src), source_map(src)


def _measured(volume=8000.0, bbox=(0, 0, 0, 40, 20, 10), predicates=()):
    return {'ok': True, 'measured': {'volume': volume, 'centroid': [20, 10, 5], 'bbox': list(bbox), 'solids': 1,
                                     'valid': True},
            'reread': {'volume': volume, 'centroid': [20, 10, 5], 'bbox': list(bbox), 'solids': 1, 'valid': True,
                       'ok': True},
            'predicates': list(predicates), 'step_sha256': '0' * 64}


def test_inputs_are_frozen():
    s = _script()
    assert s.FROZEN_MANIFEST_SHA256 is not None
    assert s.check_frozen()['manifest_sha256'] == s.FROZEN_MANIFEST_SHA256
    mutants = json.loads(s.MUTANTS.read_text(encoding='utf-8'))['mutants']
    assert len(mutants) >= 60 and len({m['id'] for m in mutants}) == len(mutants)


def test_every_seeded_fault_still_applies_to_the_compiler_source():
    """The frozen faults are text edits; a compiler change that removes a fault's anchor would break the R5
    mutation run in the gate image, so it is caught here first."""
    mutants = json.loads(_script().MUTANTS.read_text(encoding='utf-8'))['mutants']
    broken = [m['id'] for m in mutants if (ROOT / m['file']).read_text(encoding='utf-8').count(m['find']) != 1]
    assert broken == []


def test_rechecker_imports_only_the_standard_library():
    result = _script().independence()
    assert result['non_stdlib_imports'] == [] and result['foreign_modules_loaded'] == [], result
    assert result['passed']


def test_compiler_and_rechecker_agree_on_every_program():
    summary = _script().agreement(build=False)['summary']
    assert summary['programs'] >= 400
    assert summary['agree'] == summary['programs']
    assert summary['ir_identical'] == summary['accepted']
    assert summary['refusal_same_code'] == summary['refused']
    assert summary['passed']


def test_source_map_record():
    src, _, smap = _compiled('pos_mass_pass.mir')
    assert smap['schema_version'] == SOURCE_MAP_VERSION
    step = next(i for i in smap['items'] if i['item'] == 'step' and i['name'] == 'body')
    distance = next(f for f in step['fields'] if f['name'] == 'distance')
    assert distance['value'] == {'kind': 'quantity', 'number': '10', 'unit': 'mm', 'span': distance['value']['span']}
    with pytest.raises(ValueError):
        source_map(b'language mirum "0.1";\ndesign x {\n}\n')


@pytest.mark.parametrize('path,new', [
    (('construction', 'steps', 1, 'args', 'distance', 'value'), 11.0),
    (('check_plan', 'predicates', 0, 'limit', 'value'), 0.2),
    (('check_plan', 'predicates', 0, 'comparison'), 'ge'),
    (('construction', 'steps', 0, 'args', 'plane', 'text'), 'YZ'),
    (('output',), 's'),
])
def test_a_changed_ir_is_not_agreed(path, new):
    src, c, smap = _compiled('pos_mass_pass.mir')
    ir = json.loads(c.ir_bytes)
    node = ir
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = new
    data = json.dumps(ir, sort_keys=True, separators=(',', ':')).encode('ascii')
    result = mirum_recheck.recheck(smap, ir_bytes=data, source=src)
    assert not result['agree'] and result['level']['reported'] is None


def test_a_refused_source_the_compiler_accepted_is_not_agreed():
    src = (REQ / 'neg_envelope_zero.mir').read_bytes()
    good_ir = compile_construction((REQ / 'pos_envelope_pass.mir').read_bytes()).ir_bytes
    result = mirum_recheck.recheck(source_map(src), ir_bytes=good_ir, source=src)
    assert result['decision']['rechecker'] == 'refused' and result['decision']['rechecker_code'] == 'MEL-C018'
    assert not result['agree']


def test_a_changed_source_is_not_agreed():
    src, c, smap = _compiled('pos_mass_pass.mir')
    assert not mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, source=src + b'\n')['agree']


def test_certificate_lists_obligations_and_requirements():
    src, c, smap = _compiled('pos_all_mixed.mir')
    cert = certificate(c, smap)
    assert cert['schema_version'] == CERTIFICATE_VERSION
    ids = [o['id'] for o in cert['obligations']]
    assert ids[-3:] == ['design.steps', 'design.pattern_instances', 'design.work_units']
    assert {'b1_s.profile.radius', 'plate.distance', 'require.mass_max.value', 'require.density.value',
            'require.envelope.value.0', 'require.clearance.value', 'require.temperature.value'} <= set(ids)
    assert all(o['holds'] and o['discharged'] == 'evaluated' for o in cert['obligations'])
    assert cert['assumptions']['materials'][0]['id'] == 'require.density'
    # Without a build nothing is evaluated, and every predicate is listed as an assumption.
    assert cert['assumptions']['not_evaluated'] == sorted(p.id for p in c.ir.check_plan.predicates)
    assert cert['level'] == {'reported': None, 'blocked_by': 'build', 'gates': False}
    assert mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, source=src)['agree']


def test_measured_verdicts_are_recomputed():
    src, c, smap = _compiled('pos_mass_pass.mir')  # 40 x 20 x 10 mm steel box, mass_max 0.1 kg
    mass = 8000.0 * 7850e-9
    worker = [{'id': 'require.mass_max', 'kind': 'mass_le', 'value': mass, 'limit': 0.1, 'state': 'passed'}]
    m = _measured(predicates=worker)
    cert = certificate(c, smap, measurement=m)
    assert cert['predicates'][0]['state'] == 'passed' and cert['level']['reported'] == 'L2'
    r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, measurement=m, source=src)
    assert r['agree'] and r['level']['reported'] == 'L2'
    # A worker verdict that does not follow from its own measurement is caught.
    lying = _measured(volume=20000.0, predicates=worker)
    cert = certificate(c, smap, measurement=lying)
    r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, measurement=lying, source=src)
    assert not r['agree'] and r['level']['reported'] is None


def test_level_is_never_reported_above_the_rechecker():
    result = _script().level_test()
    assert result['cases'] >= 20 and result['passed']
    src, c, smap = _compiled('pos_envelope_fail.mir')
    worker = [{'id': 'require.envelope', 'kind': 'envelope_le', 'value': [40, 20, 10], 'limit': [41, 19, 11],
               'state': 'failed'}]
    m = _measured(predicates=worker)
    cert = certificate(c, smap, measurement=m)
    assert cert['level']['reported'] == 'L1'
    raised = copy.deepcopy(cert)
    raised['level']['reported'] = 'L2'
    r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=raised, measurement=m, source=src)
    assert not r['agree'] and r['level']['rechecker']['reported'] == 'L1' and r['level']['reported'] is None


@pytest.mark.parametrize('tamper', ['obligation', 'not_evaluated', 'measurement', 'work_units', 'version'])
def test_a_changed_certificate_is_not_agreed(tamper):
    src, c, smap = _compiled('pos_all_mixed.mir')
    m = _measured()
    cert = certificate(c, smap, measurement=m)
    if tamper == 'obligation':
        cert['obligations'][0]['value'] = 1e9
    elif tamper == 'not_evaluated':
        cert['assumptions']['not_evaluated'] = cert['assumptions']['not_evaluated'][1:]
    elif tamper == 'measurement':
        cert['measurement']['sha256'] = '0' * 64
    elif tamper == 'work_units':
        cert['program']['work_units'] += 1
    else:
        cert['schema_version'] = 'mirum_design_certificate_v0_0'
    assert not mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, measurement=m, source=src)['agree']


def test_seeded_faults_are_caught_sample():
    """Three of the frozen seeded faults, one per area; the gate runs all of them."""
    s = _script()
    import subprocess
    import sys
    import os
    import base64
    mutants = {m['id']: m for m in json.loads(s.MUTANTS.read_text(encoding='utf-8'))['mutants']}
    baseline = s.compile_all()
    for mid in ('unit_cm', 'positive_zero', 'constraint_du'):
        out = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'mel_r5.py'), '_mutant', mid], capture_output=True,
                             text=True, check=True,
                             env={**os.environ, 'PYTHONPATH': f'{ROOT}{os.pathsep}{ROOT / "backend"}'}).stdout
        outputs = json.loads(out)
        changed = [k for k in baseline if outputs[k] != baseline[k] and 'parse' not in baseline[k]
                   and not (outputs[k].get('decision') == baseline[k].get('decision') == 'refused')]
        assert changed, mid
        for key in changed:
            group, name = key.split('/', 1)
            path = {'corpus': s.CORPUS, 'steps': s.STEPS, 'requirements': s.REQUIREMENTS}[group] / name
            src = path.read_bytes()
            mine = outputs[key]
            ir = base64.b64decode(mine['ir']) if mine.get('decision') == 'accepted' else None
            r = mirum_recheck.recheck(source_map(src), ir_bytes=ir, compiler_code=mine.get('code'),
                                      certificate=mine.get('certificate') if ir is not None else None, source=src)
            assert not r['agree'], (mid, key)
        assert mutants[mid]['area'] in ('dimension', 'obligation', 'lowering')
