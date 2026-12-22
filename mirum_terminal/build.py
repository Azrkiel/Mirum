"""Runs a build in its own process and publishes a finished folder, or nothing."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

WORKER = Path(__file__).with_name('worker.py')
_SECRET = re.compile(r'KEY|TOKEN|SECRET|PASSW|AUTH|CREDENTIAL|COOKIE', re.I)


class BuildError(Exception):
    """The part was not made. The message is for the person who asked for it."""


def default_root() -> Path:
    return Path.home() / 'Mirum'


def _environment() -> dict:
    env = {k: v for k, v in os.environ.items() if not _SECRET.search(k) and not k.upper().startswith('PYTHON')}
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
    log = stage / 'log.txt'
    try:
        with open(log, 'wb') as errors:
            process = subprocess.Popen([sys.executable, '-I', str(WORKER)], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=errors, cwd=stage, env=_environment())
        late = threading.Event()

        def stop():
            late.set()
            _kill(process)
        timer = threading.Timer(timeout_s, stop)
        timer.start()
        outcome: dict = {}
        try:
            process.stdin.write(json.dumps({**job, 'out': str(out)}).encode())
            process.stdin.close()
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
        if late.is_set():
            raise BuildError(f'The build took longer than {timeout_s // 60} minutes and was stopped')
        if 'result' not in outcome:
            reason = outcome.get('failed') or 'The builder stopped before it finished'
            if outcome.get('unexpected') or not outcome:
                kept = root / 'last-error.txt'
                shutil.copyfile(log, kept)
                reason += f'. Details are in {kept}'
            raise BuildError(reason)
        target = _folder(root, name)
        out.rename(target)
        return target, outcome['result']
    finally:
        shutil.rmtree(stage, ignore_errors=True)
