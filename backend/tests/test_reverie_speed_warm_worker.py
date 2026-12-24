"""Reverie speed S1: the warm OCCT construct worker. Needs OCP: runs in the CAD gate image.

Rules pinned here:

* a warm build gives byte-identical model.step (with MIRUM_STEP_REPRODUCIBLE=1), measurements, re-read and
  verdicts to a cold build of the same program, also for the second and later builds in one worker (OCCT
  numbers STEP products per process; the worker renames its product back to the fresh-process name);
* with the reproducible setting off, the cold STEP bytes are what they were before S1 apart from OCCT's
  wall-clock FILE_NAME time stamp (the product rename is a no-op in a fresh process);
* a killed worker is restarted by the next build, which returns the same result as a cold build;
* a worker that does not answer in time is killed and the build is MEL-X005, never a partial result;
* the timing record is separate: it never appears in measured, reread or predicates;
* ConstructSession uses one worker for all its builds only when the setting is on (the default on POSIX).
"""
from __future__ import annotations

import os
import re
import signal
import tempfile
import time
from pathlib import Path

import pytest

pytest.importorskip('OCP')
if os.name != 'posix':
    pytest.skip('the warm worker needs POSIX process groups', allow_module_level=True)

from engineering.language.semantic import compile_construction  # noqa: E402
from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker  # noqa: E402
from engineering.program.construct_session import ConstructSession  # noqa: E402
from engineering.program.timing import counting_kernel_calls  # noqa: E402

CORPUS = Path(__file__).parent / 'fixtures' / 'mel_v0_2' / 'corpus'
SAMPLE = ['001_box_1.mir', '041_lshape_2.mir', '081_intersect_1.mir', '101_chamfer_6.mir',
          '121_pattern_linear_2.mir', '141_sweep_arc_2.mir']


def _ir(name):
    return compile_construction((CORPUS / name).read_bytes()).ir


def _same(a, b):
    return (a.ok and b.ok and a.step_sha256 == b.step_sha256 and a.measured == b.measured
            and a.reread == b.reread and a.predicates == b.predicates
            and a.step_path.read_bytes() == b.step_path.read_bytes())


@pytest.fixture
def reproducible(monkeypatch):
    monkeypatch.setenv('MIRUM_STEP_REPRODUCIBLE', '1')


def test_warm_equals_cold_for_every_build_in_one_worker(reproducible, tmp_path):
    worker = WarmConstructWorker(cwd=str(tmp_path))
    try:
        for rounds in range(2):
            for name in SAMPLE:
                ir = _ir(name)
                cold = OcctConstructAdapter().build_sync(ir, Path(tempfile.mkdtemp(dir=tmp_path)))
                with counting_kernel_calls() as seen:
                    warm = OcctConstructAdapter(worker=worker).build_sync(ir, Path(tempfile.mkdtemp(dir=tmp_path)))
                assert seen() == 1
                assert _same(cold, warm), (rounds, name)
        assert worker.starts == 1 and worker.restarts == 0
    finally:
        worker.close()


def test_step_product_is_the_fresh_process_name(reproducible, tmp_path):
    worker = WarmConstructWorker(cwd=str(tmp_path))
    try:
        for _ in range(3):
            r = OcctConstructAdapter(worker=worker).build_sync(_ir(SAMPLE[0]), Path(tempfile.mkdtemp(dir=tmp_path)))
            text = r.step_path.read_text(encoding='utf-8', errors='replace')
            assert re.search(r"PRODUCT\('Open CASCADE STEP translator [^']* 1',", text)
            assert "'1970-01-01T00:00:00'" in text
    finally:
        worker.close()


def test_setting_off_only_the_time_stamp_varies(monkeypatch, tmp_path):
    monkeypatch.delenv('MIRUM_STEP_REPRODUCIBLE', raising=False)
    ir = _ir(SAMPLE[2])
    a = OcctConstructAdapter().build_sync(ir, Path(tempfile.mkdtemp(dir=tmp_path))).step_path.read_text()
    time.sleep(1.1)
    b = OcctConstructAdapter().build_sync(ir, Path(tempfile.mkdtemp(dir=tmp_path))).step_path.read_text()
    stamp = re.compile(r"FILE_NAME\('Open CASCADE Shape Model','[0-9T:-]+'")
    assert "1970-01-01T00:00:00" not in a
    assert stamp.sub('X', a) == stamp.sub('X', b)


def test_killed_worker_restarts_cleanly(reproducible, tmp_path):
    worker = WarmConstructWorker(cwd=str(tmp_path))
    try:
        adapter = OcctConstructAdapter(worker=worker)
        first = adapter.build_sync(_ir(SAMPLE[1]), Path(tempfile.mkdtemp(dir=tmp_path)))
        pid = worker.pid
        os.killpg(pid, signal.SIGKILL)
        time.sleep(0.2)
        again = adapter.build_sync(_ir(SAMPLE[1]), Path(tempfile.mkdtemp(dir=tmp_path)))
        assert worker.restarts == 1 and worker.pid not in (None, pid)
        assert _same(first, again)
    finally:
        worker.close()
    assert worker.pid is None


def test_unanswered_request_is_x005_and_kills_the_worker(tmp_path):
    worker = WarmConstructWorker(cwd=str(tmp_path), timeout_s=1)
    try:
        worker._start()
        os.killpg(worker.pid, signal.SIGSTOP)  # the process never answers
        result = OcctConstructAdapter(worker=worker).build_sync(_ir(SAMPLE[0]), Path(tempfile.mkdtemp(dir=tmp_path)))
        assert not result.ok and result.diagnostics[0].code == 'MEL-X005' and result.measured is None
        assert worker.pid is None
        worker._timeout = 120  # the restarted worker imports OCP again, which takes longer than 1 s on CI
        later = OcctConstructAdapter(worker=worker).build_sync(_ir(SAMPLE[0]), Path(tempfile.mkdtemp(dir=tmp_path)))
        assert later.ok and worker.restarts == 1
    finally:
        worker.close()


def test_timing_is_a_separate_record(reproducible, tmp_path):
    r = OcctConstructAdapter().build_sync(_ir(SAMPLE[4]), Path(tempfile.mkdtemp(dir=tmp_path)))
    names = [s for s, _ in r.timing]
    assert names[:2] == ['process', 'import_ocp'] and 'build' in names and 'reread' in names
    assert any(n.startswith('step:pattern:') for n in names)
    blob = repr((r.measured, r.reread, r.predicates))
    assert 'timing' not in blob and 'import_ocp' not in blob


def test_session_uses_one_worker_only_when_the_setting_is_on(monkeypatch, reproducible, tmp_path):
    monkeypatch.setenv('MIRUM_OCCT_WARM_WORKER', '1')
    session = ConstructSession(workdir=tmp_path)
    try:
        for name in SAMPLE[:3]:
            assert session.propose((CORPUS / name).read_bytes()).accepted
        assert session._worker is not None and session._worker.starts == 1
        assert dict(session.last_timing).get('process') is not None
    finally:
        session.close()
    monkeypatch.setenv('MIRUM_OCCT_WARM_WORKER', '0')  # unset now means on
    cold = ConstructSession(workdir=tmp_path)
    assert cold.propose((CORPUS / SAMPLE[0]).read_bytes()).accepted and cold._worker is None
    assert cold.current.step_sha256 == session.revisions[0].step_sha256


def test_default_session_is_warm_with_both_caches_and_equals_cold(monkeypatch, reproducible, tmp_path):
    """The speed settings are on by default: with none of them set, a session builds in one warm worker with
    the step and verdict caches, and every accepted revision equals the same proposal built cold."""
    for name in ('MIRUM_OCCT_WARM_WORKER', 'MIRUM_OCCT_STEP_CACHE', 'MIRUM_OCCT_VERDICT_CACHE'):
        monkeypatch.delenv(name, raising=False)
    warm = ConstructSession(workdir=tmp_path)
    cold = ConstructSession(workdir=tmp_path, warm_worker=False)
    try:
        assert (warm.warm_worker, warm.step_cache, warm.verdict_cache) == (True, True, True)
        text = (CORPUS / '096_fillet_4.mir').read_text(encoding='utf-8')
        for source in (text, text.replace('radius = 9 mm', 'radius = 8 mm'), text):
            a, b = warm.propose(source), cold.propose(source)
            assert a.accepted and b.accepted
            assert (a.revision.step_sha256, a.revision.measured) == (b.revision.step_sha256, b.revision.measured)
        assert warm._worker is not None and warm._worker.starts == 1 and cold._worker is None
        assert warm.last_cache is not None and warm.last_cache['reused']
    finally:
        warm.close()
        cold.close()
