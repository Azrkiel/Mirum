"""``mirum update`` and the notice, with GitHub and uv replaced. The real ones run in terminal.yml on all three systems."""
import dataclasses
import io
import json
import os
import subprocess
import sys
import time
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import cli, update
from mirum_terminal.signin import Store

ROOT = Path(__file__).resolve().parents[2]
OLD, NEW = 'a' * 40, 'b' * 40


def _merge(number, title):
    return {'commit': {'message': f'Merge pull request #{number} from Azrkiel/x\n\n{title}'}}


@pytest.fixture
def github(monkeypatch):
    """What GitHub answers. ``asked`` holds every address that was called."""
    said = SimpleNamespace(asked=[], latest=NEW, status=200, compare_status=200, compare={
        'status': 'ahead', 'total_commits': 3, 'files': [{'filename': 'mirum_terminal/view.html'}],
        'commits': [_merge(1, 'First'), {'commit': {'message': 'A step on the way'}}, _merge(2, 'Second')]})

    def answer(request):
        said.asked.append(str(request.url))
        if said.status is None:
            raise httpx.ConnectError('offline')
        if '/compare/' in request.url.path:
            return httpx.Response(said.compare_status, json=said.compare)
        return httpx.Response(said.status, text=said.latest)
    real = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    return said


@pytest.fixture
def mine(monkeypatch, tmp_path):
    """A copy that "uv tool install" made from main, and the uv that would replace it."""
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path / 'home'))
    monkeypatch.delenv(update.QUIET, raising=False)
    tool = tmp_path / 'tools' / 'mirum'
    (tool / 'Scripts').mkdir(parents=True)
    starter = tmp_path / 'bin' / 'mirum.exe'
    starter.parent.mkdir()
    starter.write_bytes(b'old starter')
    state = SimpleNamespace(copy=update.Installed(OLD, '2026-12-01', update.ARCHIVE, False, tool, (starter,)), ran=[],
                            uv_exit=0, version=f'mirum 0.1.0 (build {NEW[:7]}, 2026-12-25)\n', starter=starter)
    monkeypatch.setattr(update, 'installed', lambda: state.copy)
    monkeypatch.setattr(update, 'find_uv', lambda: '/opt/uv')

    def run(command, **kw):
        state.ran.append((command, kw))
        if command[0] == '/opt/uv':
            if isinstance(state.uv_exit, BaseException):
                raise state.uv_exit
            return SimpleNamespace(returncode=state.uv_exit)
        return SimpleNamespace(returncode=0 if state.version else 1, stdout=state.version)
    monkeypatch.setattr(subprocess, 'run', run)

    def change(**kw):
        state.copy = dataclasses.replace(state.copy, **kw)
    state.change = change
    return state


# ------------------------------------------------------------------ the command

def test_update_says_what_changed_installs_main_and_names_the_new_build(mine, github, capsys):
    assert cli.main(['update']) == 0
    out = capsys.readouterr().out
    assert 'You have build aaaaaaa from Dec 1, 2026.' in out and 'build bbbbbbb' in out
    assert out.index('- Second') < out.index('- First') and 'A step on the way' not in out
    assert 'keep the 3D view they were made with' in out
    command, kw = mine.ran[0]
    assert command[:3] == ['/opt/uv', 'tool', 'install'] and command[-1] == update.ARCHIVE
    assert kw['env']['UV_TOOL_DIR'] == str(mine.copy.tool.parent)
    assert kw['env']['UV_TOOL_BIN_DIR'] == str(mine.starter.parent)


def test_update_keeps_the_python_it_runs_on_and_never_forces(mine, github):
    """uv deletes the whole copy first with --force, --reinstall of another Python, or another --python."""
    assert cli.main(['update']) == 0
    command = mine.ran[0][0]
    assert command[command.index('--python') + 1] == (getattr(sys, '_base_executable', None) or sys.executable)
    assert '--force' not in command and command[command.index('--reinstall-package') + 1] == 'mirum'


@pytest.mark.parametrize('compare', [
    {'status': 'ahead', 'total_commits': 1, 'files': [{'filename': 'docs/x.md'}, {'filename': 'mirum_terminal/tests/x.py'}],
     'commits': [_merge(3, 'Elsewhere')]}, None])
def test_nothing_is_installed_when_the_app_did_not_change(mine, github, capsys, compare):
    if compare:
        github.compare = compare
    else:
        github.latest = OLD
    assert cli.main(['update']) == 0
    assert 'That is the newest.' in capsys.readouterr().out and not mine.ran


def test_check_only_tells(mine, github, capsys):
    assert cli.main(['update', '--check']) == 0
    out = capsys.readouterr().out
    assert '- Second' in out and 'To install it, run: mirum update' in out and not mine.ran


def test_offline_changes_nothing(mine, github, capsys):
    github.status = None
    assert cli.main(['update']) == 1
    err = capsys.readouterr().err
    assert 'Could not reach GitHub' in err and err.count('\n') == 1 and not mine.ran


@pytest.mark.parametrize('field, value', [('status', 403), ('compare_status', 404), ('latest', 'x; rm -rf'), ('compare', [])])
def test_update_still_works_when_github_does_not_say_what_is_new(mine, github, capsys, field, value):
    setattr(github, field, value)
    assert cli.main(['update']) == 0
    assert 'GitHub did not say what is new.' in capsys.readouterr().out
    assert mine.ran[0][0][-1] == update.ARCHIVE


def test_nothing_from_github_reaches_the_install(mine, github, capsys):
    """Commit titles are other people's text: shown without control codes, and never part of the command."""
    github.compare['commits'] = [_merge(9, '\x1b[2J\u202eevil https://example.com/x.zip ' + 'y' * 500)]
    github.compare['total_commits'] = 1
    assert cli.main(['update']) == 0
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if 'evil' in x)
    assert '\x1b' not in out and '\u202e' not in out and len(line) < 110
    command = mine.ran[0][0]
    assert [part for part in command if '://' in part] == [update.ARCHIVE] and NEW not in ' '.join(command)
    assert all(a.startswith('https://api.github.com/repos/Azrkiel/Mirum/') for a in github.asked)


@pytest.mark.parametrize('address, says', [
    ('https://github.com/Azrkiel/Mirum/archive/refs/heads/mirum/slicing.zip', 'from the branch mirum/slicing'),
    (f'https://github.com/Azrkiel/Mirum/archive/{OLD}.zip', 'as one fixed build'),
    ('https://user:secret@example.com/fork.zip?token=1', 'from example.com/fork.zip'),
    ('file:///home/me/Mirum', 'from this computer (/home/me/Mirum)'), ('', 'from somewhere else')])
def test_another_copy_is_replaced_only_after_a_yes(mine, github, monkeypatch, capsys, address, says):
    mine.change(address=address)
    monkeypatch.setattr(sys, 'stdin', io.StringIO())
    assert cli.main(['update']) == 1 and not mine.ran
    shown = capsys.readouterr()
    assert f'It was installed {says}, not' in shown.out and 'secret' not in shown.out and '--yes' in shown.err
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    asked = []
    for reply, code in (('', 1), ('n', 1), ('y', 0)):
        monkeypatch.setattr('builtins.input', lambda prompt='', reply=reply: asked.append(prompt) or reply)
        assert cli.main(['update']) == code and bool(mine.ran) == (reply == 'y')
    assert 'only in this copy' not in asked[0]
    github.compare['status'] = 'diverged'
    cli.main(['update'])
    assert 'What is only in this copy goes away.' in asked[-1]
    mine.ran.clear()
    assert cli.main(['update', '--yes']) == 0 and mine.ran


@pytest.mark.parametrize('kw', [{'tool': None}, {'editable': True}])
def test_a_checkout_is_left_alone(mine, github, capsys, kw):
    mine.change(**kw)
    assert cli.main(['update', '--yes']) == 1
    assert 'does not update itself' in capsys.readouterr().err and not mine.ran and not github.asked


@pytest.mark.parametrize('field, value, says', [
    ('uv_exit', 2, 'could not install the update'), ('uv_exit', KeyboardInterrupt(), 'Stopped.'),
    ('uv_exit', OSError(), 'Nothing was changed'), ('version', '', 'does not start')])
def test_a_failed_update_says_how_to_repair_it(mine, github, capsys, field, value, says):
    setattr(mine, field, value)
    assert cli.main(['update']) == 1
    shown = capsys.readouterr()
    assert says in shown.err and 'Updated.' not in shown.out
    assert isinstance(value, OSError) or update.BY_HAND in shown.err


# ------------------------------------------------------------------ Windows

def test_the_running_starter_is_renamed_and_a_copy_takes_its_place(mine):
    before = mine.starter.stat().st_ino
    update.step_aside(mine.copy)
    old = [p for p in mine.starter.parent.iterdir() if p != mine.starter]
    assert mine.starter.read_bytes() == b'old starter' and mine.starter.stat().st_ino != before
    assert [p.stat().st_ino for p in old] == [before]
    update.tidy(mine.copy)
    assert list(mine.starter.parent.iterdir()) == [mine.starter]


def test_a_starter_that_cannot_be_copied_is_put_back(mine, monkeypatch):
    def full(*args):
        raise OSError('disk full')
    monkeypatch.setattr(update.shutil, 'copy2', full)
    with pytest.raises(update.UpdateError, match='Nothing was changed'):
        update.step_aside(mine.copy)
    assert list(mine.starter.parent.iterdir()) == [mine.starter]


@pytest.mark.skipif(os.name != 'nt', reason='only Windows keeps a running program from being replaced')
def test_a_library_in_use_is_noticed(tmp_path):
    import _ctypes
    import ctypes
    held = tmp_path / 'held.pyd'
    held.write_bytes(Path(_ctypes.__file__).read_bytes())
    assert not update._in_use(tmp_path)
    library = ctypes.WinDLL(str(held))
    assert update._in_use(tmp_path)
    ctypes.windll.kernel32.FreeLibrary.argtypes = [ctypes.c_void_p]
    ctypes.windll.kernel32.FreeLibrary(library._handle)


def test_the_starter_is_not_held_open(tmp_path):
    """Python runs ``mirum.exe`` as a zip on ``sys.path``. ``importlib.metadata`` opens each zip there and keeps it open,
    and Windows then refuses the rename."""
    starter = tmp_path / 'starter.exe'
    with zipfile.ZipFile(starter, 'w') as z:
        z.writestr('__main__.py', 'import os, sys, zipfile\n'
                                  'opened = []\nreal = zipfile.ZipFile.__init__\n'
                                  'zipfile.ZipFile.__init__ = lambda self, *a, **kw: opened.append(a) or real(self, *a, **kw)\n'
                                  f'sys.path.append({str(ROOT)!r})\n'
                                  'import httpx\nfrom mirum_terminal import cli, update\n'
                                  'update.installed()\nhttpx.Client().close()\n'
                                  'os.rename(sys.path[0], sys.path[0] + ".old")\nprint(opened)\n')
    done = subprocess.run([sys.executable, str(starter)], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == '[]', done.stdout + done.stderr


def test_update_loads_no_library_that_it_may_have_to_replace():
    """Windows would refuse to replace one that this very process holds."""
    code = ('import sys, httpx\nfrom mirum_terminal import cli, update\nupdate.installed()\n'
            'httpx.Client().close()\n'
            'print([n for n, m in sys.modules.items() if "site-packages" in (getattr(m, "__file__", None) or "")'
            ' and m.__file__.endswith((".pyd", ".so"))])')
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == '[]', done.stdout + done.stderr


def test_uv_is_not_taken_from_the_current_folder(monkeypatch, tmp_path):
    name = 'uv.exe' if os.name == 'nt' else 'uv'
    for folder in ('here', 'there'):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).write_bytes(b'')
        (tmp_path / folder / name).chmod(0o755)
    monkeypatch.chdir(tmp_path / 'here')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'nobody')
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    monkeypatch.setenv('PATH', os.pathsep.join(['.', '', str(tmp_path / 'there')]))
    assert update.find_uv() == str(tmp_path / 'there' / name)
    monkeypatch.setenv('PATH', '.')
    with pytest.raises(update.UpdateError, match='Cannot find uv'):
        update.find_uv()


# ------------------------------------------------------------------ the notice

def _menu(monkeypatch, store, *, checks=False):
    if not checks:  # so that no check outlives the test that replaced GitHub
        monkeypatch.setattr(update.Notice, 'start', lambda self: None)
    monkeypatch.setattr('builtins.input', lambda prompt='': 'q')
    out = io.StringIO()
    assert cli.menu(cli.Screen(out), store) == 0
    return out.getvalue()


def _checked(store):
    notice = update.Notice(store.folder)
    notice.start()
    if notice.checking:
        notice.checking.join(20)
    return notice


def test_the_menu_says_it_once_the_check_is_in(mine, github, monkeypatch, tmp_path):
    store = Store(tmp_path / 'home')
    _checked(store)
    assert 'A newer Mirum is out. Type q to quit, then run: mirum update' in _menu(monkeypatch, store)
    mine.change(commit=NEW)
    assert 'newer Mirum' not in _menu(monkeypatch, store)


def test_it_asks_once_a_day(mine, github, monkeypatch, tmp_path):
    store = Store(tmp_path / 'home')
    _checked(store)
    count = len(github.asked)
    assert count == 2 and _checked(store).checking is None and len(github.asked) == count
    now = time.time()
    monkeypatch.setattr(update.time, 'time', lambda: now + update.DAY_S + 1)
    _checked(store)
    assert len(github.asked) == 2 * count


@pytest.mark.parametrize('how', ['setting', 'environment', 'checkout', 'not by uv'])
def test_it_never_asks_when_turned_off_or_without_a_build(mine, github, monkeypatch, tmp_path, how):
    store = Store(tmp_path / 'home')
    _checked(store)
    github.asked.clear()
    (store.folder / 'update.json').write_text(json.dumps({'newer': True, 'commit': OLD}), encoding='utf-8')
    if how == 'setting':
        assert cli.main(['update', '--notice', 'off']) == 0
    elif how == 'environment':
        monkeypatch.setenv(update.QUIET, '1')
    else:
        mine.change(**({'commit': ''} if how == 'checkout' else {'tool': None}))
    notice = _checked(store)
    assert notice.checking is None and not github.asked
    if how in ('setting', 'environment'):
        assert notice.text() == ''
    if how == 'setting':
        assert cli.main(['update', '--notice', 'on']) == 0 and _checked(store).text()


@pytest.mark.parametrize('field, value', [('status', None), ('status', 500), ('compare_status', 404), ('compare', 'no')])
def test_a_check_that_fails_says_nothing(mine, github, tmp_path, capfd, field, value):
    setattr(github, field, value)
    assert _checked(Store(tmp_path / 'home')).text() == ''
    assert capfd.readouterr() == ('', '')


@pytest.mark.parametrize('status, shown', [('ahead', True), ('diverged', False), ('behind', False)])
def test_a_test_copy_hears_of_main_only_once_it_is_merged(mine, github, tmp_path, status, shown):
    mine.change(address='https://github.com/Azrkiel/Mirum/archive/refs/heads/mirum/x.zip')
    github.compare['status'] = status
    assert bool(_checked(Store(tmp_path / 'home')).text()) == shown


def test_the_menu_does_not_wait_for_the_check(mine, monkeypatch, tmp_path):
    waiting = update.threading.Event()
    monkeypatch.setattr(update, 'look', lambda *args, **kw: waiting.wait(30))
    start = time.monotonic()
    _menu(monkeypatch, Store(tmp_path / 'home'), checks=True)
    waiting.set()
    assert time.monotonic() - start < 10


@given(st.one_of(st.binary(max_size=40), st.recursive(
    st.none() | st.booleans() | st.floats() | st.text(max_size=8),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(
        st.sampled_from(['notice', 'checked', 'commit', 'newer']), inner, max_size=4)).map(lambda v: json.dumps(v).encode())))
@settings(max_examples=examples(200))
def test_no_state_file_can_stop_the_menu(tmp_path_factory, held):
    folder = tmp_path_factory.mktemp('state')
    (folder / 'update.json').write_bytes(held)
    notice = update.Notice(folder)
    notice.mine = update.Installed(OLD, tool=folder)
    notice._check = lambda: None
    notice.start()
    assert notice.text() in ('', 'A newer Mirum is out. Type q to quit, then run: mirum update')


# ------------------------------------------------------------------ the build

def test_the_build_id_is_filled_in_by_the_zip_and_only_there():
    assert update.build_id((ROOT / 'mirum_terminal/build-id.txt').read_text(encoding='utf-8')) == ('', '')
    assert update.build_id(f'{OLD} 2026-12-25\n') == (OLD, '2026-12-25')
    assert update.build_id(f'{OLD} soon') == (OLD, '') and update.build_id('main 2026-12-25') == ('', '')
    assert 'mirum_terminal/build-id.txt text eol=lf export-subst' in (ROOT / '.gitattributes').read_text(encoding='utf-8')


@given(st.text(max_size=80))
@settings(max_examples=examples(200))
def test_a_build_id_is_a_commit_or_nothing(text):
    commit, day = update.build_id(text)
    assert commit == '' == day or update._COMMIT.fullmatch(commit)


@given(st.text(max_size=300))
@settings(max_examples=examples(200))
def test_shown_text_is_one_short_printable_line(text):
    shown = update.plain(text)
    assert len(shown) <= 100 and (shown == '' or shown.isprintable()) and update.plain(shown) == shown


def test_packaged_is_what_the_package_holds():
    build = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['tool']['hatch']['build']
    wheel = build['targets']['wheel']
    held = {f'{p}/' if (ROOT / p).is_dir() else p for p in [*wheel['packages'], *wheel['force-include']]}
    assert set(update.PACKAGED) == held | {'pyproject.toml'}


def test_the_receipt_of_uv_is_read(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'prefix', str(tmp_path))
    assert update.installed().tool is None
    (tmp_path / 'uv-receipt.toml').write_text(
        '[tool]\nrequirements = [{ name = "mirum" }]\nentrypoints = [\n'
        "    { name = \"mirum\", install-path = 'C:\\bin\\mirum.exe', from = \"mirum\" },\n]\n", encoding='utf-8')
    found = update.installed()
    assert found.tool == tmp_path and found.commands == (Path('C:\\bin\\mirum.exe'),)
    (tmp_path / 'uv-receipt.toml').write_text('[tool', encoding='utf-8')
    assert update.installed().tool is None
