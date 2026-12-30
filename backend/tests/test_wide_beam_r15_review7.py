"""R15 regressions from the seventh code review: start-up hooks, repository path entries and unreadable processes."""
import asyncio
import sys

import pytest

import process_runner
from engineering.program.adapters import wide_beam as wb


def _plant(folder, name):
    folder.mkdir(exist_ok=True)
    path = folder / name
    if path.suffix:
        path.write_text('')
    else:
        path.mkdir()


@pytest.mark.parametrize('name', ['sitecustomize.py', 'usercustomize.py', 'json.py'])
@pytest.mark.parametrize('place', ['root', 'backend', 'path entry'])
def test_start_up_hook_or_hidden_library_is_refused_by_name(monkeypatch, tmp_path, name, place):
    monkeypatch.setattr(wb, 'auditor_identity', lambda: dict(wb.AUDITOR_SHA256))
    backend, extra = tmp_path / 'backend', tmp_path / 'extra'
    backend.mkdir()
    extra.mkdir()
    monkeypatch.setattr(wb, 'REPO_ROOT', tmp_path)
    monkeypatch.setattr(wb, 'BACKEND', backend)
    monkeypatch.setenv('PYTHONPATH', str(extra))
    wb.check_auditor()
    _plant({'root': tmp_path, 'backend': backend, 'path entry': extra}[place], name)
    with pytest.raises(ValueError, match='auditor_mismatch.*' + name):
        wb.check_auditor()


@pytest.mark.parametrize('name', ['study.py', 'json', 'json.md'])
def test_harmless_repository_names_are_accepted(monkeypatch, tmp_path, name):
    monkeypatch.setattr(wb, 'auditor_identity', lambda: dict(wb.AUDITOR_SHA256))
    monkeypatch.setattr(wb, 'REPO_ROOT', tmp_path)
    monkeypatch.setattr(wb, 'BACKEND', tmp_path)
    _plant(tmp_path, name)
    assert wb.check_auditor() == wb.AUDITOR_SHA256


def test_unreadable_root_is_an_auditor_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(wb, 'auditor_identity', lambda: dict(wb.AUDITOR_SHA256))
    monkeypatch.setattr(wb, 'BACKEND', tmp_path / 'absent')
    with pytest.raises(ValueError, match='auditor_mismatch: FileNotFoundError'):
        wb.check_auditor()


@pytest.mark.skipif(process_runner.os.name != 'posix', reason='needs os.sysconf')
def test_unreadable_process_of_the_call_is_not_counted_as_zero(monkeypatch, tmp_path):
    (tmp_path / '10' / 'stat').mkdir(parents=True)  # reading a directory fails, but the process is not gone
    monkeypatch.setattr(process_runner, '_PROC', tmp_path)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: ([10], True))
    with pytest.raises(OSError):
        process_runner._CpuMeter('a' * 32).seconds()
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: ([11], True))
    assert process_runner._CpuMeter('a' * 32).seconds() == 0  # another process, or one that has exited


@pytest.mark.skipif(process_runner.os.name != 'posix', reason='needs POSIX processes')
def test_limit_passed_as_the_child_finishes_is_still_a_limit(monkeypatch):
    monkeypatch.setattr(process_runner._CpuMeter, 'seconds', lambda self: 99.0)
    wait, calls = asyncio.wait, []

    async def together(tasks, **kwargs):
        if not calls and isinstance(tasks, list) and len(tasks) == 3:
            calls.append(1)
            await wait({tasks[0], tasks[2]})
            return {t for t in tasks if t.done()}, {t for t in tasks if not t.done()}
        return await wait(tasks, **kwargs)

    monkeypatch.setattr(process_runner.asyncio, 'wait', together)
    result = asyncio.run(process_runner.ProcessRunner(timeout=20, cpu_seconds=5).run([sys.executable, '-c', 'print(1)']))
    assert calls and result['code'] == 'CPU_LIMIT'
