"""``scripts/laptop_checks.py``: that it runs what the workflow files say. Nothing is built, fetched or installed here."""
import importlib.util
import re
from argparse import Namespace
from pathlib import Path

import pytest

yaml = pytest.importorskip('yaml')
ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('laptop_checks', ROOT / 'scripts/laptop_checks.py')
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)


@pytest.fixture(params=['ubuntu-latest', 'windows-latest', 'macos-latest'])
def done(request, tmp_path, monkeypatch):
    """[(title, in Docker?, {file: its text})] of everything that would run on one kind of computer."""
    system, ran = request.param, []
    monkeypatch.setattr(checks, 'SYSTEM', system)
    monkeypatch.setattr(checks, 'WINDOWS', system == 'windows-latest')
    monkeypatch.setattr(checks, 'MAC', system == 'macos-latest')
    monkeypatch.setattr(checks, 'bash', lambda: 'bash')
    monkeypatch.setattr(checks, 'docker', lambda: True)
    monkeypatch.setattr(checks, 'chrome', lambda: 'C:\\Chrome\\chrome.exe')
    monkeypatch.setattr(checks.Checks, 'workflow', lambda self, name: yaml.safe_load((ROOT / '.github/workflows' / name).read_text(encoding='utf-8')))
    inside = []

    def natively(self, folder, code, *_):
        code.mkdir()
        if folder.name.startswith('install'):  # what the browser opens later
            (code / 'parts').mkdir()
        self.around = {}
        inside.append(False)
        return []

    def follow(self, command, where, env, log, minutes):
        folder = log.parent
        ran.append((folder.name, inside.pop(), {p.name: p.read_text(encoding='utf-8') for p in (folder / 'steps').iterdir()}))
        return True
    monkeypatch.setattr(checks.Checks, '_natively', natively)
    monkeypatch.setattr(checks.Checks, '_in_docker', lambda *_, **__: inside.append(True) or [])
    monkeypatch.setattr(checks.Checks, '_follow', follow)
    it = checks.Checks(Namespace(folder=tmp_path, no_docker=False, here=False, again=False, quiet=True, only=list(checks.GROUPS), branch='b', repository=''))
    it.head = it.tested = 'a' * 40
    it.here, it.state, it.done = tmp_path / 'aaa', tmp_path / 'aaa/results.json', {}
    it.here.mkdir()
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


def test_a_word_of_github_that_is_not_known_stops_the_job():
    assert checks.filled('a ${{ github.sha }} b', {'github.sha': 'f'}) == 'a f b'
    with pytest.raises(checks.Stop, match='secrets.KEY'):
        checks.filled('${{ secrets.KEY }}', {})


def test_with_here_nothing_is_installed():
    text = 'python -m pip install a==1 \\\n  b==2\npython -m pytest x\nuv venv\nuv pip install -e .\nuv run --no-sync python -m pytest y'
    assert checks.without_installs(text) == 'python -m pytest x\npython -m pytest y'


def test_a_group_that_there_is_not_is_refused(capsys):
    with pytest.raises(SystemExit):
        checks.main(['--only', 'quick,all'])
    assert 'no group called all' in capsys.readouterr().err
