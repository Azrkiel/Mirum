"""``scripts/laptop_checks.py``: that it runs what the workflow files say. Nothing is built, fetched or installed here.

It reads the workflow files, which the native gate image does not have, so it is skipped there and runs in ci.yml's schema-tests job.
"""
import importlib.util
import json
import os
import re
import sys
from argparse import Namespace
from pathlib import Path

import pytest

if os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1':
    pytest.skip('native gate image has no repo-level workflow files', allow_module_level=True)

import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('laptop_checks', ROOT / 'scripts/laptop_checks.py')
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)


@pytest.fixture(params=['ubuntu-latest', 'windows-latest', 'macos-latest'])
def computer(request, tmp_path, monkeypatch):
    """One kind of computer, where each job is only written down: (its system, [(title, in Docker?, {file: its text})], the checks)."""
    system, ran = request.param, []
    monkeypatch.setattr(checks, 'SYSTEM', system)
    monkeypatch.setattr(checks, 'WINDOWS', system == 'windows-latest')
    monkeypatch.setattr(checks, 'MAC', system == 'macos-latest')
    monkeypatch.setattr(checks, 'bash', lambda: 'bash')
    monkeypatch.setattr(checks, 'docker', lambda: True)
    monkeypatch.setattr(checks, 'node', lambda: 'node')
    monkeypatch.setattr(checks, 'chrome', lambda: 'C:\\Chrome\\chrome.exe')
    monkeypatch.setattr(checks.Checks, 'workflow', lambda self, name: yaml.safe_load((ROOT / '.github/workflows' / name).read_text(encoding='utf-8')))
    inside = []

    real, commands = checks.Checks._in_docker, {}

    def natively(self, folder, code, *more):
        code.mkdir()
        if folder.name.startswith('install'):  # what the browser opens later
            (code / 'parts').mkdir()
        self.around = {}
        commands[folder.name] = ('here', more[-1], self._uses_docker(folder))  # does it have the code, does it start containers
        inside.append(False)
        return []

    def follow(self, command, where, env, log, minutes):
        folder = log.parent
        ran.append((folder.name, inside.pop(), {p.name: p.read_text(encoding='utf-8') for p in (folder / 'steps').iterdir()}))
        return True
    monkeypatch.setattr(checks.Checks, '_natively', natively)

    def in_docker(self, folder, *more):
        inside.append(True)
        commands[folder.name] = ('in Docker', more[-1], real(self, folder, *more))
        return []
    monkeypatch.setattr(checks.Checks, '_in_docker', in_docker)
    monkeypatch.setattr(checks.Checks, '_follow', follow)
    it = checks.Checks(Namespace(folder=tmp_path, no_docker=False, here=False, again=False, failed=False, quiet=True, only=list(checks.GROUPS), branch='b', repository=''))
    it.head = it.tested = 'a' * 40
    it.here, it.state, it.done = tmp_path / 'aaa', tmp_path / 'aaa/results.json', {}
    it.here.mkdir()
    it.source, it.commands = tmp_path / 'code.git', commands
    return system, ran, it


@pytest.fixture
def done(computer):
    """The same after everything ran, with a line for each check."""
    system, ran, it = computer
    for name in checks.GROUPS:
        getattr(it, name)()
    return system, ran, it.rows


def test_every_check_of_a_pull_request_runs_or_is_named(done):
    system, ran, rows = done
    jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8'))['jobs']
    said = [title for title, *_ in rows]
    for name, job in jobs.items():
        if name not in checks.QUICK_LEFT_OUT and 'if' not in job:
            assert job['name'] in said, name
    assert {j for j in checks.QUICK_LEFT_OUT} <= set(jobs)  # what is left out by name is still there under that name
    assert all(s == 'passed' or system != 'windows-latest' and s == 'left out: needs Windows' for _, s, _ in rows), rows
    assert len([1 for t in said if t.startswith('Tests (')]) == (1 if system == 'ubuntu-latest' else 2)


def test_linux_checks_run_in_docker_elsewhere_and_nothing_is_left_to_fill_in(done):
    system, ran, _ = done
    assert any(inside for _, inside, _ in ran) is (system != 'ubuntu-latest')
    for title, inside, files in ran:
        assert 'all.sh' in files and len(files) > 1, title
        for name, text in files.items():
            assert '${{' not in text, (title, name)
            assert not re.search(r'git config --global', text), (title, name)  # nothing on the computer itself is changed
    gate = next(files for title, _, files in ran if title.startswith('native-cad'))
    shards = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8'))['jobs']['native-shard']['strategy']['matrix']['shard']
    assert all(any(f'--shard {n}' in t or f'shard-{n}' in t for t in gate.values()) for n in shards)


def test_without_node_the_tests_of_the_app_here_are_left_out_by_name(computer, monkeypatch):
    """They run the scripts of the pages in Node, so without it they would fail and say nothing about the code."""
    system, ran, it = computer
    monkeypatch.setattr(checks, 'node', lambda: None)
    it.app()
    assert it.rows[0] == (f'Tests ({system})', 'left out: Node.js is not installed', 0)
    assert [inside for _, inside, _ in ran] == ([] if system == 'ubuntu-latest' else [True])  # the one in Docker has its own


def test_linux_in_docker_gets_the_node_that_the_tests_ask_for(tmp_path):
    asked = [p for p in (ROOT / 'mirum_terminal/tests').glob('test_*.py') if "which('node')" in p.read_text(encoding='utf-8')]
    assert asked and re.search(r'apt-get install [^&]*\bnodejs\b', checks.LIBRARIES)
    guide = (ROOT / 'docs/laptop-checks.md').read_text(encoding='utf-8')
    assert 'OpenJS.NodeJS.LTS' in guide and 'https://nodejs.org/' in guide


def test_a_job_has_the_code_only_where_github_gives_it(computer):
    """Python looks for a script's imports beside the script first, so with the code there the installed Mirum was not the one tried."""
    system, _, it = computer
    for name in checks.GROUPS:
        getattr(it, name)()
    without = [name for name, (_, code, _) in it.commands.items() if not code]
    assert [name.startswith('install-and-build') for name in without] == [True]
    for name, (where, code, how) in it.commands.items():
        assert where == 'here' or ('git clone' in how[-1]) is code, name


def test_only_what_starts_containers_keeps_gits_bash_from_turning_paths_round(computer):
    """Elsewhere a path such as "$PWD/engine.wasm" has to reach the programs of Windows as C:/..., and not as /c/..."""
    _, _, it = computer
    for name in checks.GROUPS:
        getattr(it, name)()
    assert [name for name, (where, _, starts) in it.commands.items() if where == 'here' and starts] == [
        name for name in it.commands if name.startswith('native-cad')]


def test_the_pages_are_opened_on_linux_or_a_mac_and_on_windows_in_docker(computer):
    system, _, it = computer
    it.shapes(), it.browser()
    where, _, how = it.commands['3d-view-in-a-browser']
    assert (where == 'in Docker') is (system == 'windows-latest')
    if where == 'in Docker':
        assert 'google-chrome-stable' in how[-1] and f'{it.parts.as_posix()}:/parts:ro' in how and 'python:3.12' in how
    it.rows.clear(), it.done.clear()
    it.has_docker = False
    it.browser()
    assert it.rows[0][1] == ('left out: Docker is not running' if system == 'windows-latest' else 'passed')


def test_a_word_of_github_that_is_not_known_stops_the_job():
    assert checks.filled('a ${{ github.sha }} b', {'github.sha': 'f'}) == 'a f b'
    with pytest.raises(checks.Stop, match='secrets.KEY'):
        checks.filled('${{ secrets.KEY }}', {})


def test_the_file_of_what_failed_has_the_reasons_and_not_the_rest(tmp_path):
    log = tmp_path / 'log.txt'
    test = '\n'.join(['def test_bad():', '>       assert 1 == 2', 'E       assert 1 == 2'])
    log.write_text('--- Build it\nCollecting cadquery\n' + 'noise\n' * 5000 + f"""tests/test_a.py::test_good PASSED [ 1%]
tests/test_a.py::test_bad FAILED [ 2%]
{'noise' * 3}
=================================== FAILURES ===================================
{test}
=============================== warnings summary ===============================
a warning
=========================== short test summary info ============================
FAILED tests/test_a.py::test_bad - assert 1 == 2
========================= 1 failed, 1 passed in 3.21s ==========================
""" + 'more noise\n' * 200 + 'FAILED: Build it\n', encoding='utf-8')
    kept = checks.what_failed(log)
    assert all(line in kept for line in (*test.splitlines(), 'tests/test_a.py::test_bad FAILED [ 2%]', '--- Build it',
                                         'FAILED tests/test_a.py::test_bad - assert 1 == 2', 'FAILED: Build it'))
    assert 'a warning' not in kept and kept.count('noise') == 0 and len(kept) < 120
    assert checks.what_failed(tmp_path / 'none.txt') == ['there is no log']


def _steps(tmp_path, monkeypatch, steps, **more):
    """One job of ``steps`` that runs for real in bash, without Git, Python or Docker around it."""
    monkeypatch.setattr(checks, 'docker', lambda: False)

    def natively(self, folder, code, *_):
        code.mkdir()
        self.around = {**os.environ, 'STEPS': str(folder / 'steps')}
        return ['bash', str(folder / 'steps' / 'all.sh')]
    monkeypatch.setattr(checks.Checks, '_natively', natively)
    it = checks.Checks(Namespace(folder=tmp_path, no_docker=True, here=False, again=False, quiet=True, **{'failed': False, **more}))
    it.head = it.tested = 'b' * 40
    it.here, it.state, it.done = tmp_path / 'bbb', tmp_path / 'bbb/results.json', {}
    it.here.mkdir()
    it.earlier = it._earlier() if it.args.failed else {}
    return it, it.job('A job', steps)


@pytest.mark.skipif(sys.platform == 'win32', reason='needs a bash on the path')
def test_the_parts_of_the_gate_all_run_and_one_that_failed_still_counts(tmp_path, monkeypatch):
    go = {'go on': True}
    it, passed = _steps(tmp_path, monkeypatch, [{'run': 'echo one; false', **go}, {'run': 'echo two', **go}, {'run': 'exit 3'}, {'run': 'echo never'}])
    log = (tmp_path / 'bbb/a-job/log.txt').read_text(encoding='utf-8')
    assert not passed and it.failed and 'one' in log.split() and 'two' in log.split() and '\nnever' not in log
    (tmp_path / 'more').mkdir()
    assert not _steps(tmp_path / 'more', monkeypatch, [{'run': 'false', **go}, {'run': 'true', **go}])[1]
    (tmp_path / 'good').mkdir()
    assert _steps(tmp_path / 'good', monkeypatch, [{'run': 'true', **go}, {'run': 'true'}])[1]


@pytest.mark.skipif(sys.platform == 'win32', reason='needs a bash on the path')
def test_failed_leaves_out_what_passed_the_last_time_only(tmp_path, monkeypatch):
    def before(name, at, **found):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'results.json').write_text(json.dumps({k.replace('_', ' '): {'passed': v, 'seconds': 1} for k, v in found.items()}))
        os.utime(tmp_path / name / 'results.json', (at, at))
    before('old', 1000, A_job=True)
    before('new', 2000, A_job=False)
    it, _ = _steps(tmp_path, monkeypatch, [{'run': 'true'}], failed=True)
    assert [said for _, said, _ in it.rows] == ['passed']  # it failed the last time, so it ran
    before('newest', 3000, A_job=True)
    checks.Checks.clear(tmp_path / 'bbb')
    it, passed = _steps(tmp_path, monkeypatch, [{'run': 'false'}], failed=True)
    assert passed and [said for _, said, _ in it.rows] == ['passed for newest, not run again']
    with pytest.raises(checks.Stop, match='needs a run before'):
        _steps(tmp_path / 'empty', monkeypatch, [], failed=True)


def test_with_here_nothing_is_installed():
    text = 'python -m pip install a==1 \\\n  b==2\npython -m pytest x\nuv venv\nuv pip install -e .\nuv run --no-sync python -m pytest y'
    assert checks.without_installs(text) == 'python -m pytest x\npython -m pytest y'


def test_a_group_that_there_is_not_is_refused(capsys):
    with pytest.raises(SystemExit):
        checks.main(['--only', 'quick,all'])
    assert 'no group called all' in capsys.readouterr().err
