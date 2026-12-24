"""Reverie scale U4.2: the build store keyed by the kernel binary, and its poisoned-entry checks."""
from __future__ import annotations

import json

from engineering.program.build_store import BuildStore, entry_key
from engineering.program.content_store import ContentStore

ENV = {'adapter_version': 'a1', 'ocp_wheel_sha256': '0' * 64, 'tolerance_policy': 'tol', 'c_library': 'glibc 2.35'}
UNIT = 'ab' * 32
STEP = b'ISO-10303-21;\nEND-ISO-10303-21;\n'
REPORT = {'ok': True, 'measured': {'volume': 1.0}}
CERT = {'version': 'c', 'level': 'L2'}


def _store(tmp_path):
    bs = BuildStore(ContentStore(tmp_path / 'store'))
    bs.put(UNIT, ENV, step=STEP, report=REPORT, certificate=CERT)
    return bs


def test_round_trip_and_equal(tmp_path):
    bs = _store(tmp_path)
    got = bs.get(UNIT, ENV)
    assert got['step'] == STEP and got['report'] == REPORT and got['certificate'] == CERT
    assert bs.check(UNIT, ENV, step=STEP, report=REPORT, certificate=CERT) == 'equal'
    assert bs.rejected == []


def test_other_kernel_or_c_library_misses(tmp_path):
    bs = _store(tmp_path)
    for name, value in (('ocp_wheel_sha256', '1' * 64), ('c_library', 'musl 1.2.4')):
        assert bs.get(UNIT, {**ENV, name: value}) is None
    assert bs.rejected == []  # a different key: nothing found, nothing used


def _manifest_path(bs):
    digest = bs.store.ref('build-' + entry_key(UNIT, ENV))
    return bs.store._path(digest)


def test_entry_claiming_another_environment_is_rejected(tmp_path):
    bs = _store(tmp_path)
    for name, value in (('ocp_wheel_sha256', '2' * 64), ('c_library', 'musl 1.2.4')):
        m = json.loads(_manifest_path(bs).read_bytes())
        m['environment'] = {**ENV, name: value}
        bs.store.set_ref('build-' + entry_key(UNIT, ENV), bs.store.put_json(m))
        assert bs.get(UNIT, ENV) is None
        assert bs.rejected[-1] == {'unit': UNIT, 'reason': name}
        bs.put(UNIT, ENV, step=STEP, report=REPORT, certificate=CERT)


def test_flipped_bytes_are_rejected(tmp_path):
    bs = _store(tmp_path)
    p = _manifest_path(bs)
    data = bytearray(p.read_bytes())
    data[5] ^= 1
    p.write_bytes(bytes(data))
    assert bs.get(UNIT, ENV) is None and bs.rejected[-1]['reason'] == 'manifest_hash'
    bs.put(UNIT, ENV, step=STEP, report=REPORT, certificate=CERT)
    step_blob = bs.store._path(json.loads(_manifest_path(bs).read_bytes())['step_sha256'])
    data = bytearray(step_blob.read_bytes())
    data[0] ^= 1
    step_blob.write_bytes(bytes(data))
    assert bs.get(UNIT, ENV) is None and bs.rejected[-1]['reason'] == 'step_sha256'


def test_forged_certificate_is_reported_and_fresh_result_kept(tmp_path):
    bs = _store(tmp_path)
    m = json.loads(_manifest_path(bs).read_bytes())
    m['certificate_sha256'] = bs.store.put_json({**CERT, 'level': 'L4'})
    bs.store.set_ref('build-' + entry_key(UNIT, ENV), bs.store.put_json(m))
    assert bs.check(UNIT, ENV, step=STEP, report=REPORT, certificate=CERT) == 'certificate'
    assert bs.rejected[-1] == {'unit': UNIT, 'reason': 'certificate'}
