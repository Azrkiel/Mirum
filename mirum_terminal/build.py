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

from . import preview
from .shapes import plain, slug

WORKER = Path(__file__).with_name('worker.py')
DRAWING_S = 240  # a drawing takes seconds; one that is still not done by then is given up
WHOLE_S = 900  # of an assembly, with every part of it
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
    from .solids import folder
    env['MIRUM_SOLIDS'] = str(folder())  # where the files of bought parts are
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


def _stage(root: Path) -> Path:
    try:
        root.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix='.building-', dir=root))
    except OSError as exc:
        raise BuildError(f'Cannot write to {root}: {exc.strerror}') from None


def _work(job: dict, *, stage: Path, root: Path, timeout_s: int, say, what: str = 'build') -> dict:
    """The worker's result, or ``BuildError`` in words for the person."""
    from .reverie import given_answers
    if table := given_answers():
        job = {**job, 'answers': table.record()}
    outcome, late = converse(WORKER, job, stage=stage, timeout_s=timeout_s, say=say)
    if late:
        raise BuildError(f'The {what} took longer than {timeout_s // 60} minutes and was stopped')
    if 'result' not in outcome:
        reason = plain(outcome.get('failed') or f'The {what} stopped before it finished, perhaps out of memory', 600)
        private = _without_places(reason, stage, root)
        if outcome.get('unexpected') or not outcome:
            kept = root / 'last-error.txt'
            os.replace(stage / 'log.txt', kept)  # replaces a link with that name instead of writing through it
            reason += f'. Details are in {kept}'
        raise BuildError(reason, private)
    return outcome['result']


def run(job: dict, *, name: str, timeout_s: int, root: Path | None = None, say=lambda text: None,
        given: dict | None = None) -> tuple[Path, dict]:
    """(finished folder, result record). ``job`` is a worker job without ``out``. Ctrl+C stops the build. ``given`` is
    what the person said for the drawing (``GIVEN``)."""
    root = (root or default_root()).expanduser().resolve()
    stage = _stage(root)
    out = stage / 'part'
    out.mkdir()
    try:
        result = _work({**job, 'out': str(out)}, stage=stage, root=root, timeout_s=timeout_s, say=say)
        if result['draw']:
            said = given or {}  # what the design itself knows, such as its wood, unless the person says otherwise
            said = {**said, **{k: v for k, v in result.get('draw_known', {}).items() if not said.get(k)}}
            try:
                drawn = _draw(out / result['draw'], out, result['draw_title'], said, stage=stage, root=root, say=say)
                result['files'] = preview.with_files(result['files'], drawn['files'])
                result['notes'] += [*drawn['notes'], *drawn['fitted']]
                result['sizes'], result['parts'] = drawn['sizes'], drawn.get('parts')
            except BuildError as exc:  # the part is good without it
                result['draw'] = None
                result['notes'].append(f'There is no 2D drawing: {exc}')
        target = _folder(root, name)
        out.rename(target)
        return target, result
    finally:
        shutil.rmtree(stage, ignore_errors=True)


GIVEN = {'material': '', 'tolerance': '', 'finish': '', 'threads': [], 'fits': [], 'notes': [], 'paper': 'letter', 'first_angle': False,
         'own': []}  # of an assembly: [what, part, text] for what was said about one part, by its number or name


def _draw(step: Path, into: Path, title: str, given: dict | None, *, stage: Path, root: Path, say) -> dict:
    """``step`` is the STEP file of one part, or the design (.mir) of an assembly in the folder that Mirum made for it."""
    made = stage / 'drawing'
    made.mkdir()
    result = _work({'draw': str(step), 'out': str(made), 'title': title, 'date': f'{datetime.now():%Y-%m-%d}',
                    'given': {**GIVEN, **(given or {})}}, stage=stage, root=root,
                   timeout_s=DRAWING_S if step.suffix.lower() != '.mir' else WHOLE_S, say=say, what='drawing')
    for path in [p for p in made.rglob('*') if p.is_file()]:
        to = into / path.relative_to(made)
        to.parent.mkdir(exist_ok=True)
        os.replace(path, to)
    if (into / 'view.html').is_file():
        preview.add_files(into / 'view.html', result['files'])
    return result


def draw(step: Path, *, title: str, given: dict | None = None, into: Path | None = None, root: Path | None = None,
         say=lambda text: None) -> tuple[Path, dict]:
    """(folder, result record) of a drawing of one STEP file, next to the part in ``into`` or in a new folder."""
    root = (into or root or default_root()).expanduser().resolve()
    stage = _stage(root)
    try:
        out = into or stage / 'part'
        out.mkdir(exist_ok=True)
        result = _draw(step, out, title, given, stage=stage, root=root, say=say)
        if into is None:
            into = _folder(root, f'{slug(step.stem)}-drawing')
            out.rename(into)
        return into, result
    except OSError as exc:  # such as a drawing that is open in another program
        raise BuildError(f'Cannot write the drawing: {exc.strerror}') from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def script(source: bytes, *, name: str, into: Path, timeout_s: int = 900, say=lambda text: None) -> tuple[Path, dict]:
    """(file, result record) of the SolidWorks script of a design, put in ``into``."""
    into = into.expanduser().resolve()
    stage = _stage(into)
    try:
        made = _work({'script': source.decode('utf-8'), 'name': name, 'out': str(stage)}, stage=stage, root=into,
                     timeout_s=timeout_s, say=say)
        os.replace(stage / made['file'], into / made['file'])
        return into / made['file'], made
    except OSError as exc:  # such as a script that is open in another program
        raise BuildError(f'Cannot write the script: {exc.strerror}') from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)
