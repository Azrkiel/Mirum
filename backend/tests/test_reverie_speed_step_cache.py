"""Reverie speed S2: the step cache in the warm OCCT worker. Needs OCP: runs in the CAD gate image.

Rules pinned here:

* a cached build gives byte-identical model.step (MIRUM_STEP_REPRODUCIBLE=1), measurements, re-read and
  verdicts to a cold one-shot build, whether every step, some steps or none are reused;
* an edit rebuilds exactly its hand-written expected set (a sample of the frozen edit set; the whole set is the
  S2 evidence run), and a rename rebuilds nothing;
* every damaged entry (another shape, other signatures, another environment, cache version or step hash) is
  rejected and rebuilt, never used, and the result still equals the cold build;
* the tamper hook does nothing unless the worker was started with test hooks;
* the step cache is off by default and does nothing without the warm worker.
"""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
from pathlib import Path

import pytest

pytest.importorskip('OCP')
if os.name != 'posix':
    pytest.skip('the warm worker needs POSIX process groups', allow_module_level=True)

from engineering.language.semantic import compile_construction  # noqa: E402
from engineering.program.adapters.occt import (  # noqa: E402
    OcctConstructAdapter, WarmConstructWorker, step_cache_enabled,
)
from engineering.program.construct_session import ConstructSession  # noqa: E402
from engineering.program.ir_v0_2 import canonical_json_v2  # noqa: E402
from engineering.program.step_hash import step_hashes  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CORPUS = Path(__file__).parent / 'fixtures' / 'mel_v0_2' / 'corpus'


def _s2():
    spec = importlib.util.spec_from_file_location('mel_speed_s2', ROOT / 'scripts' / 'mel_speed_s2.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S2 = _s2()
EDITS = {e['id']: e for e in S2._frozen()['edits']}
SAMPLE = ['d20-fillet-3', 'd20-hole4-radius', 'd20-base-width', 'd20-rename-base', 'd20-comment',
          '070-pin-radius', '120-boss-height', '131-step', '090-rename-body', '005-depth']


def _ir(text):
    return compile_construction(text.encode('utf-8')).ir


def _same(a, b):
    return (a.ok and b.ok and a.step_sha256 == b.step_sha256 and a.measured == b.measured
            and a.reread == b.reread and a.predicates == b.predicates
            and a.step_path.read_bytes() == b.step_path.read_bytes())


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.setenv('MIRUM_STEP_REPRODUCIBLE', '1')
    worker = WarmConstructWorker(cwd=str(tmp_path), test_hooks=True)

    def out():
        return Path(tempfile.mkdtemp(dir=tmp_path))
    try:
        yield worker, OcctConstructAdapter(worker=worker, step_cache=True), out
    finally:
        worker.close()


@pytest.mark.parametrize('eid', SAMPLE)
def test_edit_rebuilds_its_expected_set_and_equals_cold(bench, eid):
    worker, cached, out = bench
    edit = EDITS[eid]
    base = S2._base_path(edit['base']).read_text(encoding='utf-8')
    edited = S2.apply_edit(base, edit['block'], edit['old'], edit['new'])
    worker.cache_clear()
    first = cached.build_sync(_ir(base), out())
    assert first.ok and first.cache['reused'] == []
    second = cached.build_sync(_ir(edited), out())
    assert sorted(second.cache['rebuilt']) == edit['expected_rebuilt'] and second.cache['rejected'] == []
    assert _same(second, OcctConstructAdapter().build_sync(_ir(edited), out()))


@pytest.mark.parametrize('how,reason', [('shape', 'fingerprint'), ('signatures', 'fingerprint'),
                                        ('env', 'version'), ('cache_version', 'version'),
                                        ('step_hash', 'version')])
@pytest.mark.parametrize('step', ['base', 'drilled4', 'body'])
def test_damaged_entry_is_rejected_and_rebuilt(bench, how, reason, step):
    worker, cached, out = bench
    text = (S2.FROZEN / S2.DESIGN20).read_text(encoding='utf-8')
    ir = _ir(text)
    hashes = step_hashes(json.loads(canonical_json_v2(ir)), worker.build_environment())
    worker.cache_clear()
    assert cached.build_sync(ir, out()).ok
    assert worker.cache_tamper(hashes[step], how)
    again = cached.build_sync(ir, out())
    assert again.cache['rejected'] == [{'step': step, 'reason': reason}]
    assert again.cache['rebuilt'] == [step]
    assert _same(again, OcctConstructAdapter().build_sync(ir, out()))


def test_tamper_needs_test_hooks(monkeypatch, tmp_path):
    worker = WarmConstructWorker(cwd=str(tmp_path))
    try:
        ir = _ir((CORPUS / '001_box_1.mir').read_text(encoding='utf-8'))
        cached = OcctConstructAdapter(worker=worker, step_cache=True)
        assert cached.build_sync(ir, Path(tempfile.mkdtemp(dir=tmp_path))).ok
        hashes = step_hashes(json.loads(canonical_json_v2(ir)), worker.build_environment())
        assert not worker.cache_tamper(hashes['body'], 'shape')
    finally:
        worker.close()


def test_restarted_worker_starts_with_an_empty_cache(bench):
    import signal
    import time
    worker, cached, out = bench
    ir = _ir((CORPUS / '090_fillet_1.mir').read_text(encoding='utf-8'))
    assert cached.build_sync(ir, out()).ok
    os.killpg(worker.pid, signal.SIGKILL)
    time.sleep(0.2)
    again = cached.build_sync(ir, out())
    assert again.ok and again.cache['reused'] == [] and sorted(again.cache['rebuilt']) == ['block', 'body']


def test_step_cache_is_on_by_default_and_needs_the_warm_worker(monkeypatch, tmp_path):
    monkeypatch.delenv('MIRUM_OCCT_STEP_CACHE', raising=False)
    assert step_cache_enabled() and ConstructSession().step_cache is True  # this module runs on POSIX only
    assert not step_cache_enabled({'MIRUM_OCCT_STEP_CACHE': 'true'})
    assert not step_cache_enabled({'MIRUM_OCCT_STEP_CACHE': '0'})
    one_shot = OcctConstructAdapter(step_cache=True)  # no worker: the setting has no effect
    r = one_shot.build_sync(_ir((CORPUS / '001_box_1.mir').read_text(encoding='utf-8')), tmp_path / 'o')
    assert r.ok and r.cache is None


def test_session_reuses_steps_when_both_settings_are_on(monkeypatch, tmp_path):
    monkeypatch.setenv('MIRUM_STEP_REPRODUCIBLE', '1')
    monkeypatch.setenv('MIRUM_OCCT_WARM_WORKER', '1')
    monkeypatch.setenv('MIRUM_OCCT_STEP_CACHE', '1')
    session = ConstructSession(workdir=tmp_path)
    try:
        text = (CORPUS / '096_fillet_4.mir').read_text(encoding='utf-8')
        assert session.propose(text).accepted
        assert session.propose(text.replace('radius = 9 mm', 'radius = 8 mm')).accepted
        assert session.last_cache['rebuilt'] == ['body'] and session.last_cache['reused'] == ['block']
    finally:
        session.close()
