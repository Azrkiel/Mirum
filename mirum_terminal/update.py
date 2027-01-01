"""``mirum update``, and the line in the menu that says a newer version is out.

The version number stays the same between changes, so a build is known by its commit: GitHub writes it into
``build-id.txt`` when it packs the zip that uv installs (``export-subst`` in ``.gitattributes``). What to install is
fixed here. Nothing that GitHub answers can change the address, only whether there is something newer to say.
"""
from __future__ import annotations

import contextlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

REPO = 'Azrkiel/Mirum'
ARCHIVE = f'https://github.com/{REPO}/archive/refs/heads/main.zip'
API = f'https://api.github.com/repos/{REPO}'
BY_HAND = f'uv tool install --reinstall --python 3.12 {ARCHIVE}'
# What pyproject.toml puts in the installed app. A change to the rest of the repo is not a new version of it.
PACKAGED = ('pyproject.toml', 'mirum_terminal/', 'backend/cars/', 'backend/cem/', 'backend/dragsters/', 'backend/engineering/', 'backend/engines/', 'backend/evolution/',
            'backend/gliders/', 'backend/reference_inputs/', 'backend/slicing/', 'backend/smooth/', 'backend/vendor/',
            'backend/verification/__init__.py', 'backend/verification/material.py',
            'chatgpt_connection/__init__.py', 'chatgpt_connection/provider.py')
NOT_PACKAGED = ('mirum_terminal/tests/',)
PAGE = ('mirum_terminal/view.html', 'mirum_terminal/preview.py', 'backend/slicing/')  # what a saved 3D view holds
MAX_FILES = 300  # GitHub lists no more than this
MAX_ANSWER = 30_000_000
DAY_S = 24 * 3600
QUIET = 'MIRUM_NO_UPDATE_CHECK'
_COMMIT = re.compile(r'[0-9a-f]{40}')


class UpdateError(Exception):
    pass


class NoAnswer(Exception):
    """GitHub answered, but not with what was asked: a limit, or a commit it does not know."""


# ------------------------------------------------------------------ this copy of Mirum

@dataclass(frozen=True)
class Installed:
    commit: str = ''     # '' in a checkout, which has no build of its own
    day: str = ''
    address: str = ''    # where it was installed from
    editable: bool = False
    tool: Path | None = None          # its folder when "uv tool install" made it
    commands: tuple[Path, ...] = ()   # the files that start it

    @property
    def is_main(self) -> bool:
        return self.address.lower() == ARCHIVE.lower()

    @property
    def build(self) -> str:
        return ' from '.join(filter(None, [f'build {self.commit[:7]}', _day(self.day)])) if self.commit else ''

    @property
    def origin(self) -> str:
        """Where a copy that is not the main version came from, in words."""
        found = re.fullmatch(rf'https://github\.com/{REPO}/archive/(refs/heads/)?(.+)\.zip', self.address, re.I)
        if found:
            ref = plain(found[2])
            return 'as one fixed build' if _COMMIT.fullmatch(ref) else f'from the branch {ref}'
        url = urlsplit(self.address)
        if url.scheme == 'file':
            return f'from this computer ({plain(url.path)})'
        return plain(f'from {url.hostname or ""}{url.path}') if url.path else 'from somewhere else'


def plain(text: str, most: int = 100) -> str:
    """One printable line: no colour codes or hidden characters from a commit or an address."""
    text = ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())
    return text if len(text) <= most else text[:most - 4].rstrip() + ' ...'


def _day(text: str) -> str:
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return ''
    return f'{day:%b} {day.day}, {day.year}'


def build_id(text: str) -> tuple[str, str]:
    """(commit, day) from ``build-id.txt``, or two empty strings when GitHub did not fill it in."""
    commit, _, day = text.strip().partition(' ')
    return (commit, day if _day(day) else '') if _COMMIT.fullmatch(commit) else ('', '')


def _packed() -> tuple[str, str]:
    try:
        return build_id((Path(__file__).resolve().parent / 'build-id.txt').read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError):
        return '', ''


def installed() -> Installed:
    commit, day = _packed()
    address, editable = '', False
    # Only folders: ``mirum.exe`` itself is on the path, as a zip, and would stay open. Windows then refuses to rename it.
    folders = [p for p in sys.path if os.path.isdir(p)]
    with contextlib.suppress(StopIteration, OSError, ValueError, AttributeError):
        mirum = next(iter(importlib.metadata.distributions(name='mirum', path=folders)))
        direct = json.loads(mirum.read_text('direct_url.json') or '{}')
        address = str(direct.get('url', ''))
        editable = bool(direct.get('dir_info', {}).get('editable'))
        git = str(direct.get('vcs_info', {}).get('commit_id', ''))
        commit = commit or (git if _COMMIT.fullmatch(git) else '')
    folder = Path(sys.prefix)
    try:
        receipt = tomllib.loads((folder / 'uv-receipt.toml').read_text(encoding='utf-8'))
        commands = tuple(Path(e['install-path']) for e in receipt['tool']['entrypoints'] if e['name'] == 'mirum')
    except (OSError, ValueError, KeyError, TypeError):
        return Installed(commit, day, address, editable)
    return Installed(commit, day, address, editable, folder, commands)


def version_text(version: str) -> str:
    commit, day = _packed()
    return f'mirum {version}' + (f' (build {", ".join(filter(None, [commit[:7], day]))})' if commit else '')


# ------------------------------------------------------------------ what GitHub says

@dataclass(frozen=True)
class News:
    """What main has that this copy does not. ``known`` is False when GitHub could not compare the two."""
    latest: str
    known: bool = False
    whole: bool = False      # everything in this copy is in main too
    files: tuple[str, ...] = ()
    changes: tuple[str, ...] = ()

    def touches(self, paths) -> bool:
        return (not self.known or len(self.files) >= MAX_FILES
                or any(f.startswith(paths) and not f.startswith(NOT_PACKAGED) for f in self.files))

    @property
    def newer(self) -> bool:
        return self.touches(PACKAGED)


def _get(http, path: str, accept: str) -> bytes:
    import httpx
    try:
        with http.stream('GET', f'{API}/{path}', headers={'Accept': accept, 'User-Agent': 'mirum'}) as answer:
            if answer.status_code != 200:
                raise NoAnswer
            body = bytearray()
            for piece in answer.iter_bytes():
                body += piece
                if len(body) > MAX_ANSWER:
                    raise NoAnswer
            return bytes(body)
    except httpx.HTTPError:
        raise UpdateError('Could not reach GitHub to look for a newer Mirum. Nothing was changed.') from None


def _changes(commits: list) -> tuple[str, ...]:
    """The titles of the merged pull requests, newest first, or of the commits when there are none."""
    merged, single = [], []
    for one in reversed(commits):
        lines = [line for line in str(one['commit']['message']).splitlines() if line.strip()]
        if lines and lines[0].startswith('Merge pull request #') and len(lines) > 1:
            merged.append(plain(lines[1]))
        elif lines and not lines[0].startswith('Merge '):
            single.append(plain(lines[0]))
    return tuple(merged or single)


def look(mine: Installed, *, timeout: float = 10) -> News:
    """Asks GitHub for main's newest commit and what is between it and this copy. Raises ``UpdateError`` offline."""
    import httpx
    with httpx.Client(timeout=timeout) as http:
        latest = _get(http, 'commits/main', 'application/vnd.github.sha').decode('ascii', 'replace').strip()
        if not _COMMIT.fullmatch(latest):
            raise NoAnswer
        if latest == mine.commit:
            return News(latest, known=True, whole=True)
        if not mine.commit:
            return News(latest)
        try:
            found = json.loads(_get(http, f'compare/{mine.commit}...{latest}', 'application/vnd.github+json'))
            commits = found['commits']
            return News(latest, True, found['status'] in ('ahead', 'identical'),
                        tuple(str(f['filename']) for f in found['files']),
                        _changes(commits) if len(commits) == found['total_commits'] else ())
        except (NoAnswer, ValueError, KeyError, TypeError):
            return News(latest)


# ------------------------------------------------------------------ the line in the menu

class Notice:
    """Whether a newer version is out, as far as is known: the menu never waits for it. At most once a day it asks
    GitHub in the background, and the answer shows the next time the menu is drawn."""

    def __init__(self, folder: Path):
        self.path = folder / 'update.json'
        self.mine = installed()
        self.checking: threading.Thread | None = None

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, RecursionError):
            return {}

    def _write(self, **values) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump({**self._read(), **values}, handle)
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    @property
    def wanted(self) -> bool:
        return not os.environ.get(QUIET) and self._read().get('notice') is not False

    def turn(self, on: bool) -> None:
        self._write(notice=on)

    def start(self) -> None:
        """A copy that did not come from Mirum's GitHub has no build to compare, so it never asks."""
        if not self.mine.commit or not self.mine.tool or not self.wanted:
            return
        held = self._read()
        checked = held.get('checked')
        if (held.get('commit') == self.mine.commit and isinstance(checked, (int, float))
                and 0 <= time.time() - checked < DAY_S):
            return
        self.checking = threading.Thread(target=self._check, daemon=True)
        self.checking.start()

    def _check(self) -> None:
        with contextlib.suppress(Exception):  # it is only a hint: no failure in it may show or stop anything
            try:
                news = look(self.mine, timeout=5)
                newer = news.known and news.whole and news.newer
            except NoAnswer:
                newer = False
            self._write(checked=time.time(), commit=self.mine.commit, newer=newer)

    def text(self) -> str:
        held = self._read()
        if held.get('newer') is True and self.mine.commit and held.get('commit') == self.mine.commit and self.wanted:
            return 'A newer Mirum is out. Type q to quit, then run: mirum update'
        return ''


# ------------------------------------------------------------------ installing

def find_uv() -> str:
    """The full path of uv. Not ``shutil.which``: on Windows that looks in the current folder first."""
    name = 'uv.exe' if os.name == 'nt' else 'uv'
    folders = [Path(p.strip('"')) for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    folders += [Path.home() / '.local' / 'bin', Path.home() / '.cargo' / 'bin']
    if os.name == 'nt' and os.environ.get('LOCALAPPDATA'):
        folders.append(Path(os.environ['LOCALAPPDATA']) / 'Microsoft' / 'WinGet' / 'Links')
    for folder in folders:
        with contextlib.suppress(OSError):
            if folder.is_absolute() and (folder / name).is_file() and os.access(folder / name, os.X_OK):
                return str(folder / name)
    raise UpdateError('Cannot find uv, which installs Mirum. Nothing was changed. Open a new terminal and try again, '
                      'or install uv first: https://docs.astral.sh/uv/getting-started/installation/')


def _in_use(folder: Path) -> bool:
    """Whether a running program holds one of this copy's libraries. Windows then refuses to replace it."""
    for path in folder.rglob('*'):
        if path.suffix.lower() in ('.pyd', '.dll') and os.access(path, os.W_OK):
            try:
                with path.open('r+b'):
                    pass
            except PermissionError:
                return True
            except OSError:
                continue
    return False


def tidy(mine: Installed) -> None:
    """Removes what ``step_aside`` left. A file that is still running stays until the next time."""
    for command in _starters(mine):
        for old in command.parent.glob(f'{command.name}.old-*'):
            with contextlib.suppress(OSError):
                old.unlink()


def _starters(mine: Installed) -> list[Path]:
    return [*mine.commands, *([mine.tool / 'Scripts' / 'mirum.exe'] if mine.tool else [])]


def step_aside(mine: Installed) -> None:
    """Windows keeps a running .exe from being deleted, and uv then removes the whole install. It does let one be
    renamed, so ``mirum.exe`` gets another name and a copy that nobody runs takes its place."""
    tidy(mine)
    for command in _starters(mine):
        if command.is_file():
            old = command.with_name(f'{command.name}.old-{os.getpid()}')
            try:
                command.rename(old)
                try:
                    shutil.copy2(old, command)
                except OSError:
                    command.unlink(missing_ok=True)
                    old.rename(command)
                    raise
            except OSError as exc:
                raise UpdateError(f'Windows did not let Mirum replace the file that starts it ({exc.strerror or exc}). '
                                  f'Nothing was changed. Close every Mirum window, then run:\n  {BY_HAND}') from None


def install(mine: Installed, news: News | None) -> str:
    """Runs uv, then the new copy, and returns what that says its version is."""
    uv = find_uv()
    if os.name == 'nt':
        # Other libraries only change with pyproject.toml, so an open window is in the way only then.
        if (news is None or news.touches(('pyproject.toml',))) and _in_use(mine.tool):
            raise UpdateError('A program is using files of Mirum that this update may replace, most likely another '
                              'Mirum window. Nothing was changed. Close it and run "mirum update" again.')
        step_aside(mine)
    # The Python it already runs on: with any other, uv would delete this copy while it is running.
    command = [uv, 'tool', 'install', '--python', getattr(sys, '_base_executable', None) or sys.executable,
               '--reinstall-package', 'mirum', ARCHIVE]
    folders = {'UV_TOOL_DIR': str(mine.tool.parent)}
    if mine.commands:
        folders['UV_TOOL_BIN_DIR'] = str(mine.commands[0].parent)
    broken = f'If "mirum" does not start now, run:\n  {BY_HAND}'
    try:
        done = subprocess.run(command, env={**os.environ, **folders}, cwd=mine.tool.parent)
    except OSError:
        raise UpdateError(f'Could not run {uv}. Nothing was changed.') from None
    except KeyboardInterrupt:
        raise UpdateError(f'Stopped. {broken}') from None
    if done.returncode:
        raise UpdateError(f'uv could not install the update. What it said is above. {broken}')
    try:
        new = subprocess.run([sys.executable, '-I', '-m', 'mirum_terminal', '--version'], cwd=mine.tool.parent,
                             capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        new = None
    if new is None or new.returncode or not new.stdout.startswith('mirum '):
        raise UpdateError(f'The update was installed, but it does not start. Run:\n  {BY_HAND}')
    return plain(new.stdout)


# ------------------------------------------------------------------ the command

def command(screen, folder: Path, *, check: bool = False, sure: bool = False, notice: str | None = None) -> bool:
    """``mirum update``. False when nothing was installed because the person said no."""
    if notice:
        Notice(folder).turn(notice == 'on')
        screen.line('Mirum looks for a newer version once a day and says so in the menu.' if notice == 'on' else
                    'Mirum no longer looks for a newer version. "mirum update" still works.')
        return True
    mine = installed()
    if not mine.tool or mine.editable:
        where = Path(__file__).resolve().parent.parent
        raise UpdateError(f'This Mirum runs from {where}, not from "uv tool install", so it does not update itself. '
                          + ('Use git pull there.' if (where / '.git').exists() else f'To install it, run:\n  {BY_HAND}'))
    try:
        news = look(mine)
    except NoAnswer:
        news = None
    if mine.build:
        screen.line(f'You have {mine.build}.')
    if not mine.is_main:
        screen.line(f'It was installed {mine.origin}, not as the main version.')
    if news and mine.commit and not news.newer:
        if mine.is_main or check:
            screen.line('That is the newest.' if mine.is_main else 'The main version has nothing newer.')
            return True
    elif news and news.changes:
        screen.line('\nChanged in Mirum since then:')
        for title in news.changes[:8]:
            screen.line(f'  - {title}')
        if len(news.changes) > 8:
            screen.line(f'  and {len(news.changes) - 8} more')
    elif news is None or not news.known:
        screen.line('GitHub did not say what is new.')
    if check:
        if news and news.newer:
            screen.line('\nTo install it, run: mirum update')
        return True
    if not mine.is_main and not sure:
        if not sys.stdin.isatty():
            raise UpdateError('Add --yes to replace it with the main version.')
        lost = '' if news and news.whole else ' What is only in this copy goes away.'
        if screen.ask(f'\nReplace it with the main version?{lost} (y or Enter to leave it): ').lower() not in ('y', 'yes'):
            screen.line('Nothing was changed.')
            return False
    screen.line(f'\nInstalling the main version from {ARCHIVE}')
    now = install(mine, news)
    screen.line(screen.good(f'\nUpdated. You now have {now}.'))
    if news is None or news.touches(PAGE):
        screen.line('Parts you saved before keep the 3D view they were made with. Make a part again to get the new one.')
    return True
