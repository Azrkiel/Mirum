"""R15 regressions from the sixth code review: what the audit child loads, where it writes, and unmeasured CPU."""
import asyncio
import hashlib
import sys

import pytest

import process_runner
from engineering.program import wide_beam_attempts as wba
from engineering.program.adapters import wide_beam as wb
from engineering.program.wide_beam_product import ProductGrader
from tests.test_wide_beam_attempts import settings_rows
from tests.test_wide_beam_worker import ROOT

LEGACY = [row for row in settings_rows() if not row['field'].startswith('applied.')]


def test_launcher_and_package_files_of_the_audit_are_pinned():
    for name in ('backend/_memory_entry.py', 'backend/cad_evaluations/__init__.py',
                 'backend/verification/__init__.py'):
        assert wb.AUDITOR_SHA256[name] == hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    for name in list(wb.AUDITOR_SHA256):  # a package file added later must be pinned too
        for parent in (ROOT / name).parents:
            if parent == ROOT:
                break
            init = parent / '__init__.py'
            assert not init.is_file() or init.relative_to(ROOT).as_posix() in wb.AUDITOR_SHA256


@pytest.mark.parametrize('name', ['hashlib.py', 'numpy.py', 'json'])
def test_repository_file_that_hides_a_library_is_refused(monkeypatch, tmp_path, name):
    wb.check_auditor()
    path = tmp_path / name
    if path.suffix:
        path.write_text('')
    else:
        path.mkdir()
        (path / '__init__.py').write_text('')
    monkeypatch.setattr(wb, 'BACKEND', tmp_path)
    with pytest.raises(ValueError, match='auditor_mismatch'):
        wb.check_auditor()


def test_missing_audit_file_is_refused(monkeypatch):
    def missing(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(wb, 'file_sha256', missing)
    with pytest.raises(ValueError, match='auditor_mismatch: FileNotFoundError'):
        wb.check_auditor()


def test_audit_scratch_is_inside_the_measured_folder(monkeypatch, tmp_path):
    used = []

    async def stage(ctx, *args, **kwargs):
        used.append(ctx.env['TMPDIR'])
        return dict(returncode=0, code=None, stdout='{}')

    monkeypatch.setattr(wb, '_stage', stage)
    lease = tmp_path / ('a' * 32) / 'lease'
    (lease / 'score').mkdir(parents=True)
    ProductGrader().verify(lease / 'x.step', lease / 'score' / 'receipt.json', lease / 'score')
    assert len(used) == 1 and str(lease) in used[0]


@pytest.mark.skipif(process_runner.os.name != 'posix', reason='needs POSIX processes')
def test_unmeasured_cpu_is_reported_even_when_the_child_has_finished(monkeypatch):
    def broken(self):
        raise OSError('proc')

    async def both(tasks, **kwargs):
        await real(tasks)  # every watched task that can finish has finished
        return {t for t in tasks if t.done()}, {t for t in tasks if not t.done()}

    async def real(tasks):
        first, _overflow, cpu = tasks
        await wait({first, cpu})

    wait = asyncio.wait
    monkeypatch.setattr(process_runner._CpuMeter, 'seconds', broken)
    runner = process_runner.ProcessRunner(timeout=20, cpu_seconds=5)

    async def go():
        calls = []

        async def patched(tasks, **kwargs):
            if not calls and isinstance(tasks, list) and len(tasks) == 3:
                calls.append(1)
                return await both(tasks, **kwargs)
            return await wait(tasks, **kwargs)

        monkeypatch.setattr(process_runner.asyncio, 'wait', patched)
        result = await runner.run([sys.executable, '-c', 'print(1)'])
        assert calls
        return result

    assert asyncio.run(go())['code'] == 'CPU_UNMEASURED'


@pytest.mark.parametrize('name', sorted(row['field'] for row in LEGACY))
def test_earlier_row_set_must_be_complete(name):
    assert wba.settings_rows_agree({'fields': LEGACY}, earlier=True)
    assert not wba.settings_rows_agree({'fields': LEGACY})
    assert not wba.settings_rows_agree({'fields': [r for r in LEGACY if r['field'] != name]}, earlier=True)


def test_partly_applied_row_set_is_refused():
    applied = [row for row in settings_rows() if row['field'].startswith('applied.')]
    assert not wba.settings_rows_agree({'fields': [*LEGACY, *applied[1:]]}, earlier=True)
