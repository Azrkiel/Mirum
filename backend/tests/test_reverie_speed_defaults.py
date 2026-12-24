"""Turning the Reverie speed settings on by default, and the two security review findings on PR #201.

Rules pinned here (no OCP needed: the process tests swap the construct worker script for a stand-in that
only waits on its stdin, so they run in the quick checks as well as the CAD gate):

* each of MIRUM_OCCT_WARM_WORKER, MIRUM_OCCT_STEP_CACHE and MIRUM_OCCT_VERDICT_CACHE is on when unset (on
  POSIX) and, when set, on exactly for the value ``1``; any other value turns it off;
* finding 1: every warm worker process carries a fresh MIRUM_PROCESS_TOKEN and, when an engineering job owner
  is set, MIRUM_ENGINEERING_OWNER, so ``recover_process_owner`` reaps it after a server crash; ``close()``
  also reaps a descendant that left the worker's process group;
* finding 2: one process holds at most MIRUM_OCCT_WARM_WORKER_MAX warm workers (default 4, clamped to 1..64);
  one more raises WarmWorkerLimitReached, ``close()`` or garbage collection frees the slot, and a
  ConstructSession at the cap builds with a one-shot process instead.
"""
from __future__ import annotations

import gc
import os
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from engineering.program.adapters import occt
from engineering.program.adapters.occt import (
    STEP_CACHE_SETTING, VERDICT_CACHE_SETTING, WARM_WORKER_MAX_SETTING, WARM_WORKER_SETTING, WarmConstructWorker,
    WarmWorkerLimitReached, step_cache_enabled, verdict_cache_enabled, warm_worker_enabled, warm_worker_max,
    warm_workers_in_use,
)
from engineering.program.construct_session import ConstructSession
from tests.hypothesis_profiles import examples

SETTINGS = ((WARM_WORKER_SETTING, warm_worker_enabled), (STEP_CACHE_SETTING, step_cache_enabled),
            (VERDICT_CACHE_SETTING, verdict_cache_enabled))

linux_only = pytest.mark.skipif(not Path('/proc/self/environ').exists() or os.name != 'posix',
                                reason='reads /proc and needs POSIX process groups')


# ---------------------------------------------------------------- the settings


def test_speed_settings_are_on_when_unset(monkeypatch):
    for name, enabled in SETTINGS:
        monkeypatch.delenv(name, raising=False)
        assert enabled() is (os.name == 'posix')
        assert enabled({}) is (os.name == 'posix')
    session = ConstructSession(build=False)
    on = os.name == 'posix'
    assert (session.warm_worker, session.step_cache, session.verdict_cache) == (on, on, on)


@given(st.text(max_size=6))
@settings(max_examples=examples(200))
def test_a_set_value_turns_a_setting_on_only_when_it_is_exactly_1(value):
    for name, enabled in SETTINGS:
        assert enabled({name: value}) is (value == '1')


@pytest.mark.parametrize('raw, expected', [
    (None, 4), ('2', 2), (' 3 ', 3), ('0', 1), ('64', 64), ('1000', 64), ('-2', 4), ('x', 4), ('', 4), ('2.5', 4),
])
def test_warm_worker_max(raw, expected):
    assert warm_worker_max({} if raw is None else {WARM_WORKER_MAX_SETTING: raw}) == expected


# ---------------------------------------------------------------- the worker process

@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """Swap the construct worker for a script that only waits on stdin. With ``child=True`` it first starts a
    descendant in a new session (outside the worker's process group) and writes that pid to child.pid."""
    def make(child: bool = False) -> Path:
        script = tmp_path / ('stand_in_child.py' if child else 'stand_in.py')
        body = ['import subprocess, sys, time']
        if child:
            pid_file = tmp_path / 'child.pid'
            body += [f'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], '
                     f'start_new_session=True)',
                     f'open({str(pid_file)!r}, "w").write(str(p.pid))']
        body += ['sys.stdin.read()']
        script.write_text('\n'.join(body) + '\n', encoding='utf-8')
        monkeypatch.setattr(occt, '_CONSTRUCT_WORKER', script)
        return script
    return make


def _environ(pid: int) -> dict:
    raw = Path(f'/proc/{pid}/environ').read_bytes()
    return dict(item.split(b'=', 1) for item in raw.split(b'\0') if b'=' in item)


def _wait_for_exec(pid: int, script: Path, seconds: float = 10.0) -> dict:
    """The environment of ``pid`` once _memory_entry.py has exec'd the stand-in (the wrapper keeps the env)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if script.name.encode() in Path(f'/proc/{pid}/cmdline').read_bytes():
                return _environ(pid)
        except OSError:
            pass
        time.sleep(0.02)
    raise AssertionError('the stand-in worker did not start')


def _gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
        except (OSError, IndexError):
            return True
        if state in ('Z', 'X'):
            return True
        time.sleep(0.02)
    return False


@linux_only
def test_worker_carries_a_fresh_token_and_the_job_owner(stand_in, tmp_path, monkeypatch):
    from process_runner import process_owner
    script = stand_in()
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', 'never-in-the-child')
    owner = process_owner.set('a' * 32)
    try:
        worker = WarmConstructWorker(cwd=str(tmp_path))
    finally:
        process_owner.reset(owner)
    try:
        worker._start()
        first = _wait_for_exec(worker.pid, script)
        token = first[b'MIRUM_PROCESS_TOKEN']
        assert len(token) == 32 and first[b'MIRUM_ENGINEERING_OWNER'] == b'a' * 32
        assert b'GEMINI_API_KEY_HEAVY' not in first
        worker._kill()
        worker._start()  # a restart gets a new token and keeps the owner the worker was made under
        second = _wait_for_exec(worker.pid, script)
        assert second[b'MIRUM_PROCESS_TOKEN'] != token and second[b'MIRUM_ENGINEERING_OWNER'] == b'a' * 32
    finally:
        worker.close()


@linux_only
def test_worker_without_an_owner_carries_only_the_token(stand_in, tmp_path):
    script = stand_in()
    worker = WarmConstructWorker(cwd=str(tmp_path))
    try:
        worker._start()
        env = _wait_for_exec(worker.pid, script)
        assert b'MIRUM_PROCESS_TOKEN' in env and b'MIRUM_ENGINEERING_OWNER' not in env
    finally:
        worker.close()


@linux_only
def test_recover_process_owner_reaps_a_warm_worker(stand_in, tmp_path):
    """After a server crash the next job store start calls recover_process_owner with the old owner id."""
    from process_runner import process_owner, recover_process_owner
    script = stand_in()
    owner = process_owner.set('b' * 32)
    try:
        worker = WarmConstructWorker(cwd=str(tmp_path))
        worker._start()
    finally:
        process_owner.reset(owner)
    try:
        pid = worker.pid
        _wait_for_exec(pid, script)
        recover_process_owner('c' * 32)  # another owner's recovery leaves it alone
        assert not _gone(pid, 0.3)
        recover_process_owner('b' * 32)
        assert _gone(pid)
    finally:
        worker.close()


@linux_only
def test_close_reaps_a_descendant_outside_the_process_group(stand_in, tmp_path):
    script = stand_in(child=True)
    worker = WarmConstructWorker(cwd=str(tmp_path))
    pid_file = tmp_path / 'child.pid'
    try:
        worker._start()
        _wait_for_exec(worker.pid, script)
        deadline = time.monotonic() + 10
        while not pid_file.exists() or not pid_file.read_text():
            assert time.monotonic() < deadline, 'the stand-in did not start its descendant'
            time.sleep(0.02)
        child = int(pid_file.read_text())
        assert os.getpgid(child) != os.getpgid(worker.pid)
        assert b'MIRUM_PROCESS_TOKEN' in _environ(child)
    finally:
        worker.close()
    assert worker.pid is None
    assert _gone(child)


# ---------------------------------------------------------------- the global cap


@pytest.fixture
def cap(monkeypatch):
    gc.collect()
    base = warm_workers_in_use()
    monkeypatch.setenv(WARM_WORKER_MAX_SETTING, str(base + 2))
    return base


def test_cap_refuses_one_worker_more_and_close_frees_the_slot(cap, tmp_path):
    a = WarmConstructWorker(cwd=str(tmp_path))
    b = WarmConstructWorker(cwd=str(tmp_path))
    try:
        assert warm_workers_in_use() == cap + 2
        with pytest.raises(WarmWorkerLimitReached):
            WarmConstructWorker(cwd=str(tmp_path))
        assert warm_workers_in_use() == cap + 2
        a.close()
        assert warm_workers_in_use() == cap + 1
        c = WarmConstructWorker(cwd=str(tmp_path))
        c.close()
        a.close()  # closing twice frees nothing more
        assert warm_workers_in_use() == cap + 1
    finally:
        a.close()
        b.close()
    assert warm_workers_in_use() == cap


def test_a_closed_worker_does_not_start_again(cap, tmp_path):
    worker = WarmConstructWorker(cwd=str(tmp_path))
    worker.close()
    with pytest.raises(RuntimeError):
        worker._start()
    assert warm_workers_in_use() == cap


@linux_only
def test_an_unclosed_worker_is_killed_and_freed_when_collected(cap, stand_in, tmp_path):
    script = stand_in()
    worker = WarmConstructWorker(cwd=str(tmp_path))
    worker._start()
    pid = worker.pid
    _wait_for_exec(pid, script)
    assert warm_workers_in_use() == cap + 1
    del worker
    gc.collect()
    assert warm_workers_in_use() == cap
    assert _gone(pid)


def test_session_at_the_cap_builds_one_shot_and_takes_a_worker_once_one_is_free(cap, tmp_path):
    held = [WarmConstructWorker(cwd=str(tmp_path)) for _ in range(2)]
    session = ConstructSession(workdir=tmp_path, warm_worker=True, step_cache=True, verdict_cache=True)
    try:
        adapter = session._adapter()
        assert adapter._worker is None and not adapter._step_cache and session._worker is None
        held.pop().close()
        adapter = session._adapter()
        assert adapter._worker is session._worker is not None and adapter._step_cache and adapter._verdict_cache
        assert session._adapter()._worker is session._worker  # the session keeps the one worker
    finally:
        session.close()
        for worker in held:
            worker.close()
    assert warm_workers_in_use() == cap


def test_construct_env_never_carries_a_secret(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', 'x')
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'y')
    env = occt._construct_env()
    assert not any('KEY' in k or 'TOKEN' in k for k in env)
