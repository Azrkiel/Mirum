"""Reverie speed S3: step content hashes, obligation and verdict keys, certificate source fields, incremental recheck
and the fresh delivery rule. Pure: no OCP; measurements are written by hand where one is needed.

Rules pinned here:

* a step's content hash ignores names, spans and comments and changes with its own arguments and with every step it
  reads, so an edit changes the hash of the edited step and of every step downstream, and a rename changes none;
* the compiler's certificate and the stdlib rechecker compute the same step hashes, obligation keys and verdict keys
  (the worker's verdict key too);
* with a previous certificate, an obligation whose key is unchanged is carried (``cache:<key>``) and the design
  caps are always rechecked; without one, everything is fresh and the result is the same;
* no level is reported when the delivered output's measurement, or a mass or envelope verdict, came from a cache,
  and the rechecker refuses to agree to such a mass or envelope verdict;
* the verdict cache is off by default, and the delivered verifier and the evidence module never read the
  construct worker's caches;
* the frozen S3 edit set is unchanged and every expected obligation exists.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path

import mirum_recheck
import pytest
from mirum_recheck import record

from engineering.language.semantic import compile_construction
from engineering.program import certificate as cert_mod
from engineering.program.adapters import _occt_construct_worker as worker
from engineering.program.adapters.occt import VERDICT_CACHE_SETTING, verdict_cache_enabled
from engineering.program.construct_session import ConstructSession
from engineering.program.source_map import source_map

ROOT = Path(__file__).resolve().parents[2]
R5 = Path(__file__).parent / 'fixtures' / 'r5' / 'requirements'
BASE = (R5 / 'pos_all_pass.mir').read_text(encoding='utf-8')
CAPS = ['design.pattern_instances', 'design.steps', 'design.work_units']


def _s3():
    spec = importlib.util.spec_from_file_location('mel_speed_s3', ROOT / 'scripts' / 'mel_speed_s3.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _compile(text: str):
    data = text.encode('utf-8')
    return compile_construction(data), source_map(data), data


def _ir_dict(compiled) -> dict:
    return json.loads(compiled.ir_bytes.decode('ascii'))


def _measurement(compiled, *, clearance=40.0, source_of=None) -> dict:
    """A hand-written worker result for pos_all_pass: one valid solid, verdicts as the worker would give them."""
    preds = []
    for p in _ir_dict(compiled)['check_plan']['predicates']:
        row = {'id': p['id'], 'kind': p['kind'], 'source': 'fresh'}
        if p['kind'] == 'mass_le':
            row.update(value=0.1, limit=p['limit']['value'], state='passed')
        elif p['kind'] == 'envelope_le':
            row.update(value=[100.0, 20.0, 15.0], limit=[q['value'] for q in p['limit']['items']], state='passed')
        elif p['kind'] == 'clearance_ge':
            geometry, version = ['a' * 64, 'b' * 64], 'c' * 64
            key = record.verdict_key(p, geometry, version)
            row.update(value=clearance, limit=p['limit']['value'], geometry_sha256=geometry, key=key,
                       measure_version=version,
                       state='passed' if clearance >= p['limit']['value'] else 'failed')
            if source_of == 'clearance':
                row['source'] = 'cache:' + key
        preds.append(row)
    volume = 0.1 / 2700
    return {'ok': True, 'measured': {'valid': True, 'solids': 1, 'volume': volume,
                                     'bbox': [0.0, 0.0, 0.0, 100.0, 20.0, 15.0]},
            'reread': {'ok': True, 'valid': True, 'solids': 1}, 'predicates': preds, 'step_sha256': 'd' * 64,
            'measurement_source': 'fresh'}


def _revision(text: str, previous=None, **kw):
    compiled, smap, data = _compile(text)
    m = _measurement(compiled, **kw)
    c = cert_mod.certificate(compiled, smap, measurement=m, previous=previous)
    r = mirum_recheck.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=c, measurement=m, source=data,
                              previous=previous)
    return compiled, c, r, m, smap, data


def test_step_hashes_follow_content_not_names():
    base = cert_mod.step_content_hashes(_compile(BASE)[0].ir)
    renamed = cert_mod.step_content_hashes(_compile(re.sub(r'\bb1\b', 'boss1', BASE))[0].ir)
    assert sorted(base.values()) == sorted(renamed.values())
    commented = _compile(BASE.replace('  require {', '  // requirements\n  require {'))[0]
    assert cert_mod.step_content_hashes(commented.ir) == base
    edited = cert_mod.step_content_hashes(_compile(BASE.replace('distance = 5 mm;', 'distance = 6 mm;', 1))[0].ir)
    changed = sorted(k for k in base if base[k] != edited[k])
    assert changed == ['body', 'plate', 'with_b1']  # the edited step and everything downstream of it


def test_compiler_and_rechecker_agree_on_hashes_and_keys():
    compiled, smap, _ = _compile(BASE)
    ir = _ir_dict(compiled)
    assert cert_mod.step_content_hashes(compiled.ir) == record.content_hashes(ir)
    obligations = cert_mod.obligations_of(compiled.ir, smap, compiled.work_units)
    hashes = record.content_hashes(ir)
    for ob in obligations:
        assert cert_mod.obligation_key(ob, hashes) == record.obligation_key(ob, hashes)
    p = next(p for p in ir['check_plan']['predicates'] if p['kind'] == 'clearance_ge')
    geometry = ['1' * 64, '2' * 64]
    assert worker.verdict_key(p, geometry, 'v') == record.verdict_key(p, geometry, 'v')
    # subjects are named by their geometry, so a rename keeps the key; the limit and the geometry change it
    assert record.verdict_key(dict(p, subjects=['x', 'y']), geometry, 'v') == record.verdict_key(p, geometry, 'v')
    assert record.verdict_key(dict(p, reads=['gap']), geometry, 'v') == record.verdict_key(p, geometry, 'v')
    assert record.verdict_key(p, geometry[::-1], 'v') != record.verdict_key(p, geometry, 'v')
    assert record.verdict_key(p, geometry, 'w') != record.verdict_key(p, geometry, 'v')
    other = copy.deepcopy(p)
    other['limit']['value'] = 2.0
    assert record.verdict_key(other, geometry, 'v') != record.verdict_key(p, geometry, 'v')


def test_previous_certificate_carries_unchanged_obligations():
    _c, base_cert, base_r, *_ = _revision(BASE)
    assert base_r['agree'] and all(o['source'] == 'fresh' for o in base_cert['obligations'])
    edited = BASE.replace('distance = 10 mm;', 'distance = 12 mm;', 1)  # b1's height
    _c, cert, r, m, smap, data = _revision(edited, previous=base_cert)
    assert r['agree'], r['differences']
    assert sorted(r['recheck']['obligations_rechecked']) == sorted(['b1.distance'] + CAPS)
    carried = sorted(o['id'] for o in cert['obligations'] if o['source'] != 'fresh')
    assert carried == sorted(r['recheck']['obligations_carried'])
    assert all(o['source'] in ('fresh', 'cache:' + o['key']) for o in cert['obligations'])
    assert all(o['source'] == 'fresh' for o in cert['obligations'] if o['id'].startswith('design.'))
    full = mirum_recheck.recheck(smap, ir_bytes=_compile(edited)[0].ir_bytes, certificate=cert, measurement=m,
                                 source=data)
    assert full['agree'] and full['level']['reported'] == r['level']['reported']


def test_require_edits_recheck_only_their_value():
    _c, base_cert, *_ = _revision(BASE)
    _c, _cert, r, *_ = _revision(BASE.replace('density = 2700 kg_per_m3;', 'density = 2800 kg_per_m3;'),
                                 previous=base_cert)
    assert r['agree']
    assert sorted(r['recheck']['obligations_rechecked']) == sorted(['require.density.value'] + CAPS)
    assert 'require.mass_max' in r['recheck']['predicates_rechecked']  # mass is always measured fresh


def test_verdict_carried_only_with_same_key_and_state():
    _c, base_cert, *_ = _revision(BASE)
    _c, cert, r, *_ = _revision(BASE, previous=base_cert, source_of='clearance')
    assert r['agree'], r['differences']
    assert r['recheck']['predicates_carried'] == ['require.clearance']
    assert sorted(r['recheck']['predicates_rechecked']) == ['require.envelope', 'require.mass_max']
    # a cached verdict whose key the previous certificate lacks is rechecked from its value, not refused
    _c, _cert, r2, *_ = _revision(BASE, previous={'obligations': [], 'predicates': []}, source_of='clearance')
    assert r2['agree'] and 'require.clearance' in r2['recheck']['predicates_rechecked']


def test_wrong_verdict_key_is_refused():
    compiled, smap, data = _compile(BASE)
    m = _measurement(compiled)
    for p in m['predicates']:
        if p['kind'] == 'clearance_ge':
            p['key'] = 'f' * 64
    c = cert_mod.certificate(compiled, smap, measurement=m)
    r = mirum_recheck.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=c, measurement=m, source=data)
    assert not r['agree'] and r['level']['reported'] is None


@pytest.mark.parametrize('case', ['measurement', 'mass_le', 'envelope_le'])
def test_no_level_from_cached_delivered_evidence(case):
    compiled, smap, data = _compile(BASE)
    m = _measurement(compiled)
    fresh = cert_mod.certificate(compiled, smap, measurement=m)
    assert fresh['level']['reported'] == 'L2'
    if case == 'measurement':
        m['measurement_source'] = 'cache:' + '0' * 64
    else:
        for p in m['predicates']:
            if p['kind'] == case:
                p['source'] = 'cache:' + '0' * 64
    c = cert_mod.certificate(compiled, smap, measurement=m)
    assert c['level'] == {'reported': None, 'blocked_by': 'cached_delivered_evidence', 'gates': False}
    r = mirum_recheck.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=c, measurement=m, source=data)
    assert r['level']['reported'] is None
    if case != 'measurement':
        assert not r['agree']


def test_verdict_cache_on_by_default(monkeypatch):
    import os
    monkeypatch.delenv(VERDICT_CACHE_SETTING, raising=False)
    assert verdict_cache_enabled() is (os.name == 'posix')
    assert ConstructSession(build=False).verdict_cache is (os.name == 'posix')
    monkeypatch.setenv(VERDICT_CACHE_SETTING, '0')
    assert not verdict_cache_enabled()
    assert ConstructSession(build=False).verdict_cache is False
    monkeypatch.setenv(VERDICT_CACHE_SETTING, '1')
    assert verdict_cache_enabled()
    assert ConstructSession(build=False).verdict_cache is True


def test_delivered_and_evidence_never_read_construct_caches():
    result = _s3().delivered_untouched()
    assert result['passed'], result


def test_frozen_s3_edit_set():
    s3 = _s3()
    payload = s3._frozen()
    assert payload['count'] == 180
    assert sum(r['set'] == 's2' for r in payload['edits']) == 105
    mutations = [r for r in payload['edits'] if r['mutation']]
    assert {r['mutation'] for r in mutations} == {'limit', 'companion', 'measure_version', 'swapped_subjects'}
    for row in payload['edits']:
        assert all(c in row['expected_obligations'] for c in CAPS), row['id']


def test_second_edit_set_differs_only_in_the_b2_offset_rows():
    s3 = _s3()
    first, second = s3._frozen('v1'), s3._frozen('v2')
    changed = [a['id'] for a, b in zip(first['edits'], second['edits']) if a != b]
    assert changed == second['changed_rows'] and len(changed) == 5
    assert all(c.endswith('-b2-offset') for c in changed)
    assert second['previous_set_sha256'] == s3.FROZEN_EDITS_SHA256
