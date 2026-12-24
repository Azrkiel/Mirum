"""Runs a build in its own process and publishes a finished folder, or nothing."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from .shapes import plain

WORKER = Path(__file__).with_name('worker.py')
# All the worker is told about this computer. Everything else, secrets included, stays out.
_PASS_ON = {'PATH', 'HOME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'TMP', 'TEMP', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR',
            'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'COMSPEC', 'PATHEXT', 'NUMBER_OF_PROCESSORS',
            'PROCESSOR_ARCHITECTURE'}


class BuildError(Exception):
    """The part was not made. The message is for the person who asked for it, ``reason`` is what ChatGPT may be told:
    the same without where things are on this computer."""

    def __init__(self, message: str, reason: str | None = None):
        super().__init__(message)
        self.reason = message if reason is None else reason


def _without_places(text: str, *places: Path) -> str:
    for place in (*places, Path.home()):
        for written in (str(place), str(place).replace('\\', '\\\\'), place.as_posix()):
            text = text.replace(written, '...')
    return text


def default_root() -> Path:
    return Path.home() / 'Mirum'


def _environment() -> dict:
    env = {k: v for k, v in os.environ.items() if k.upper() in _PASS_ON}
    env.update(OPENBLAS_NUM_THREADS='2', OMP_NUM_THREADS='2', PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
    return env


def _folder(root: Path, name: str) -> Path:
    stem = f'{name}-{datetime.now():%Y-%m-%d-%H%M%S}'
    for n in range(100):
        path = root / (stem if not n else f'{stem}-{n + 1}')
        if not path.exists():
            return path
    raise BuildError(f'Could not find a free folder name in {root}')


def _kill(process) -> None:
    """Stops the worker. In a Windows virtual environment ``python.exe`` only starts the real Python as a child, so
    there the whole tree has to go."""
    if process.poll() is not None:
        return
    if os.name == 'nt':
        taskkill = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe'
        subprocess.run([str(taskkill), '/F', '/T', '/PID', str(process.pid)], capture_output=True, check=False)
    if process.poll() is None:
        process.kill()


def converse(worker: Path, job: dict, *, stage: Path, timeout_s: float, say=lambda text: None,
             extra=()) -> tuple[dict, bool]:
    """(the worker's last record, whether it was stopped for being late). Runs ``worker`` in its own process, inside
    ``stage``, with its messages in ``stage/log.txt``. ``extra`` is added to its environment."""
    with open(stage / 'log.txt', 'wb') as errors:
        process = subprocess.Popen([sys.executable, '-I', str(worker)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=errors, cwd=stage, env={**_environment(), **dict(extra)})
    late = threading.Event()

    def stop():
        late.set()
        _kill(process)
    timer = threading.Timer(timeout_s, stop)
    timer.start()
    outcome: dict = {}
    try:
        # One line, and the pipe stays open: the worker stops itself when it closes, which is also what happens
        # if this process is killed.
        process.stdin.write(json.dumps(job).encode() + b'\n')
        process.stdin.flush()
        for line in process.stdout:
            record = json.loads(line)
            if 'progress' in record:
                say(record['progress'])
            else:
                outcome = record
        process.wait()
    except BrokenPipeError:
        process.wait()
    finally:
        timer.cancel()
        _kill(process)
        process.wait()
        process.stdout.close()
        with contextlib.suppress(OSError):
            process.stdin.close()
    return outcome, late.is_set()


def run(job: dict, *, name: str, timeout_s: int, root: Path | None = None, say=lambda text: None) -> tuple[Path, dict]:
    """(finished folder, result record). ``job`` is a worker job without ``out``. Ctrl+C stops the build."""
    root = (root or default_root()).expanduser().resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix='.building-', dir=root))
    except OSError as exc:
        raise BuildError(f'Cannot write to {root}: {exc.strerror}') from None
    out = stage / 'part'
    out.mkdir()
    try:
        outcome, late = converse(WORKER, {**job, 'out': str(out)}, stage=stage, timeout_s=timeout_s, say=say)
        if late:
            raise BuildError(f'The build took longer than {timeout_s // 60} minutes and was stopped')
        if 'result' not in outcome:
            reason = plain(outcome.get('failed') or 'The builder stopped before it finished, perhaps out of memory', 600)
            private = _without_places(reason, stage, root)
            if outcome.get('unexpected') or not outcome:
                kept = root / 'last-error.txt'
                os.replace(stage / 'log.txt', kept)  # replaces a link with that name instead of writing through it
                reason += f'. Details are in {kept}'
            raise BuildError(reason, private)
        target = _folder(root, name)
        out.rename(target)
        return target, outcome['result']
    finally:
        shutil.rmtree(stage, ignore_errors=True)
