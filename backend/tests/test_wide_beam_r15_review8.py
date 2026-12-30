"""R15 regressions from the eighth code review: import forms the audit check missed, and incomplete CPU scans."""
import pytest

import process_runner
from engineering.program.adapters import wide_beam as wb

POSIX = pytest.mark.skipif(process_runner.os.name != 'posix', reason='needs os.sysconf')


@pytest.fixture
def tree(monkeypatch, tmp_path):
    monkeypatch.setattr(wb, 'auditor_identity', lambda: dict(wb.AUDITOR_SHA256))
    root = tmp_path / 'repo'
    (root / 'backend').mkdir(parents=True)
    monkeypatch.setattr(wb, 'REPO_ROOT', root)
    monkeypatch.setattr(wb, 'BACKEND', root / 'backend')
    monkeypatch.delenv('PYTHONPATH', raising=False)
    wb.check_auditor()
    return root


@pytest.mark.parametrize('name', ['json/__init__.py', 'json/__init__.pyc', 'sitecustomize/__init__.so', 'json.pyc',
                                  'math.cpython-310-x86_64-linux-gnu.so', 'sitecustomize.pyw'])
def test_every_importable_form_is_refused(tree, name):
    path = tree / name
    path.parent.mkdir(exist_ok=True)
    path.write_text('')
    with pytest.raises(ValueError, match='auditor_mismatch: ' + name.split('/')[0]):
        wb.check_auditor()


def test_relative_path_entry_is_read_from_the_folder_the_child_starts_in(tree, monkeypatch, tmp_path):
    (tree / 'vendor').mkdir()
    (tree / 'vendor' / 'sitecustomize.py').write_text('')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PYTHONPATH', 'vendor')
    with pytest.raises(ValueError, match='auditor_mismatch: sitecustomize.py'):
        wb.check_auditor()


def test_repository_archive_on_the_path_is_refused(tree, monkeypatch):
    (tree / 'vendor.zip').write_text('')
    monkeypatch.setenv('PYTHONPATH', str(tree / 'vendor.zip'))
    with pytest.raises(ValueError, match='auditor_mismatch: vendor.zip'):
        wb.check_auditor()


def _stat(root, pid):
    (root / str(pid)).mkdir(exist_ok=True)
    fields = ['S', 1, *[0] * 9, 100, 0, 0, 0, *[0] * 4, 5]
    (root / str(pid) / 'stat').write_text(f'{pid} (x) ' + ' '.join(map(str, fields)))


@POSIX
def test_scan_that_stays_incomplete_leaves_cpu_unmeasured(monkeypatch, tmp_path):
    scan = [([], False)]
    monkeypatch.setattr(process_runner, '_PROC', tmp_path)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: scan[0])
    clock = [100.0]
    monkeypatch.setattr(process_runner.time, 'monotonic', lambda: clock[0])
    meter = process_runner._CpuMeter('a' * 32)
    assert meter.seconds() == 0  # an exiting process hides its environment for a moment
    clock[0] += process_runner._EXIT_SETTLE + 1
    scan[0] = ([], True)
    assert meter.seconds() == 0
    scan[0] = ([], False)
    assert meter.seconds() == 0  # the wait starts again
    clock[0] += process_runner._EXIT_SETTLE + 1
    with pytest.raises(OSError):
        meter.seconds()


@POSIX
@pytest.mark.parametrize('state, measured', [('Z', True), ('S', False)])
def test_only_a_running_hidden_process_leaves_cpu_unmeasured(monkeypatch, tmp_path, state, measured):
    monkeypatch.setattr(process_runner, '_PROC', tmp_path)
    monkeypatch.setattr(process_runner, '_same_pid_namespace', lambda: True)
    monkeypatch.setattr(process_runner, '_unrestricted_proc', lambda: True)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: ([], False))
    clock = [100.0]
    monkeypatch.setattr(process_runner.time, 'monotonic', lambda: clock[0])
    _stat(tmp_path, 10)
    stat = tmp_path / '10' / 'stat'
    stat.write_text(stat.read_text().replace(') S', f') {state}'))
    (tmp_path / '10' / 'environ').mkdir()  # cannot be read
    uid = process_runner.os.geteuid()
    (tmp_path / '10' / 'status').write_text(f'Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n')  # and it is ours
    meter = process_runner._CpuMeter('a' * 32)
    meter.seconds()
    clock[0] += process_runner._EXIT_SETTLE + 1
    if measured:
        assert meter.seconds() == 0
    else:
        with pytest.raises(OSError):
            meter.seconds()


def _hidden(monkeypatch, root, scan=([], False)):
    monkeypatch.setattr(process_runner, '_PROC', root)
    monkeypatch.setattr(process_runner, '_same_pid_namespace', lambda: True)
    monkeypatch.setattr(process_runner, '_unrestricted_proc', lambda: True)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: scan)
    clock = [100.0]
    monkeypatch.setattr(process_runner.time, 'monotonic', lambda: clock[0])
    meter = process_runner._CpuMeter('a' * 32)
    meter.seconds()
    clock[0] += process_runner._EXIT_SETTLE + 1
    return meter


@POSIX
@pytest.mark.parametrize('ours', [True, False])
def test_hidden_process_with_unreadable_stat_counts_only_when_it_is_ours(monkeypatch, tmp_path, ours):
    uid = process_runner.os.geteuid() + (0 if ours else 1)
    for name in ('stat', 'environ'):
        (tmp_path / '10' / name).mkdir(parents=True)  # cannot be read
    (tmp_path / '10' / 'status').write_text(f'Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
    _stat(tmp_path, 11)
    stat = tmp_path / '11' / 'stat'
    stat.write_text(stat.read_text().replace(') S', ') Z'))
    (tmp_path / '11' / 'environ').mkdir()  # an exited process explains the incomplete scan
    meter = _hidden(monkeypatch, tmp_path)
    if ours:
        with pytest.raises(OSError):
            meter.seconds()
    else:
        assert meter.seconds() == 0


@POSIX
def test_exited_process_does_not_excuse_a_running_hidden_one(monkeypatch, tmp_path):
    uid = process_runner.os.geteuid()
    for pid, state in ((10, 'S'), (11, 'Z')):
        _stat(tmp_path, pid)
        stat = tmp_path / str(pid) / 'stat'
        stat.write_text(stat.read_text().replace(') S', f') {state}'))
        (tmp_path / str(pid) / 'environ').mkdir()  # cannot be read
        (tmp_path / str(pid) / 'status').write_text(f'Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
    with pytest.raises(OSError):
        _hidden(monkeypatch, tmp_path).seconds()


@POSIX
def test_ticks_of_an_exited_process_that_explains_the_scan_are_counted(monkeypatch, tmp_path):
    _stat(tmp_path, 11)
    stat = tmp_path / '11' / 'stat'
    stat.write_text(stat.read_text().replace(') S', ') Z'))
    (tmp_path / '11' / 'environ').mkdir()  # cannot be read
    meter = _hidden(monkeypatch, tmp_path, scan=([11], False))
    assert meter.seconds() == 100 / process_runner.os.sysconf('SC_CLK_TCK')


@POSIX
def test_incomplete_scan_without_an_explanation_leaves_cpu_unmeasured(monkeypatch, tmp_path):
    with pytest.raises(OSError):
        _hidden(monkeypatch, tmp_path).seconds()


@POSIX
def test_sampled_process_that_becomes_unreadable_is_not_treated_as_gone(monkeypatch, tmp_path):
    scan = [([10], True)]
    monkeypatch.setattr(process_runner, '_PROC', tmp_path)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: scan[0])
    meter = process_runner._CpuMeter('a' * 32)
    _stat(tmp_path, 10)
    first = meter.seconds()
    scan[0] = ([], True)
    (tmp_path / '10' / 'stat').unlink()
    assert first > 0 and meter.seconds() == first  # it vanished while being read: exited
    other = process_runner._CpuMeter('a' * 32)
    _stat(tmp_path, 10)
    scan[0] = ([10], True)
    other.seconds()
    scan[0] = ([], True)
    (tmp_path / '10' / 'stat').unlink()
    (tmp_path / '10' / 'stat').mkdir()
    with pytest.raises(OSError):
        other.seconds()
