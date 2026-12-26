"""Bought parts, such as motors and bearings: the STEP files that somebody else made.

A design names such a file by what is in it (``solid`` in LANGUAGE-0.7.md section 6), so Mirum keeps a copy of each one by its hash,
and every saved assembly has the file itself in ``parts``. The files are not trusted: they are only opened by the CAD kernel in a process of
its own, with limits on its time and memory. Pure: no CAD kernel here.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import build, use_backend
from .shapes import SizeError, plain
from .signin import config_folder

STEP = ('.step', '.stp')
KEPT_S = 180 * 24 * 3600  # a copy that nothing used for this long goes; the folders that were saved have their own
LOOK_S = 150
WORDS = {'language', 'mirum', 'design', 'let', 'name', 'require', 'true', 'false', 'null', 'sqrt', 'use', 'part', 'component', 'where', 'requires', 'ensures',
         'and', 'export', 'assembly', 'place', 'array', 'check', 'joint', 'solid', 'board'}


def folder() -> Path:
    """Where the copies are. Not in the folder of the sign-in, and the same one in the processes that build."""
    if os.environ.get('MIRUM_SOLIDS'):
        return Path(os.environ['MIRUM_SOLIDS'])
    home = config_folder()
    return home.with_name(f'{home.name}-solids')


def _at(digest: str, ending: str = '.step') -> Path:
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('not a hash')
    return folder() / f'{digest}{ending}'


def file(digest: str) -> Path | None:
    """The kept copy of the STEP file with this hash."""
    path = _at(digest)
    if not path.is_file():
        return None
    with contextlib.suppress(OSError):
        os.utime(path)
    return path


def read(path: Path) -> bytes:
    """A STEP file as it came, after a first look at what it is."""
    use_backend()
    from engineering.program import solid_build
    try:
        return solid_build.data_of(path)
    except solid_build.Refused as exc:
        raise SizeError(f'{plain(path.name, 80)} cannot be used. {exc}') from None
    except OSError as exc:
        raise SizeError(f'Cannot read {plain(path.name, 80)}: {exc.strerror}') from None


def keep(data: bytes) -> str:
    """Keeps a copy and gives its hash."""
    digest = hashlib.sha256(data).hexdigest()
    if file(digest) is None:
        try:
            _put(_at(digest), data)
        except OSError as exc:
            if _at(digest).is_file():  # somebody else just did
                return digest
            raise SizeError(f'Mirum cannot keep a copy of the file in {folder()}: {exc.strerror}') from None
        _tidy()
    return digest


def _put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, made = tempfile.mkstemp(dir=path.parent, prefix='.new-')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(made, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(made)
        raise


def _tidy() -> None:
    for old in folder().glob('*'):
        with contextlib.suppress(OSError):
            if re.fullmatch(r'[0-9a-f]{64}\.(step|json)|\.new-\w+', old.name) and time.time() - old.stat().st_mtime > KEPT_S:
                old.unlink()


def known(digest: str) -> dict | None:
    """What was measured in a file before."""
    try:
        found = json.loads(_at(digest, '.json').read_text(encoding='utf-8'))
        if found['ok'] is True and found['file_sha256'] == digest and len(found['bbox']) == 6 and all(isinstance(v, (int, float)) for v in (*found['bbox'], found['volume'])):
            return found
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


def look(digest: str, name: str, say=lambda text: None) -> dict:
    """What is in the kept file with this hash: its bodies, box and volume, or ``SizeError`` with what is wrong with it."""
    if found := known(digest):
        return found
    say(f'Reading and measuring {name}')
    stage = Path(tempfile.mkdtemp(prefix='mirum-reading-'))
    try:
        outcome, late = build.converse(Path(__file__).with_name('read_worker.py'), {'solid': str(_at(digest)), 'sha256': digest, 'out': str(stage)},
                                       stage=stage, timeout_s=LOOK_S, say=say)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    found = outcome.get('result')
    if late:
        raise SizeError(f'{name} took too long to read. Export a simpler one')
    if found is None:
        why = outcome.get('failed') if not outcome.get('unexpected') else None
        raise SizeError(f'{name} cannot be used. {why or "It is damaged, or needs more memory than Mirum allows"}')
    with contextlib.suppress(OSError):  # only saves the look the next time
        _put(_at(digest, '.json'), json.dumps(found).encode())
    return found


def name_for(stem: str) -> str:
    """A name of the language for what a file is called."""
    name = re.sub('_+', '_', re.sub('[^a-z0-9]+', '_', stem.lower())).strip('_')[:40].strip('_') or 'bought_part'
    return f'part_{name}' if not name[0].isalpha() or name in WORDS else name


def source(name: str, digest: str) -> bytes:
    return f'language mirum "0.7";\nsolid {name} {{\n  file = sha256:{digest};\n}}\n'.encode()


def from_file(path: Path, say=lambda text: None):
    """A model of one design: the bought part in a STEP file, measured, with no points yet."""
    from .assembly import Model
    digest = keep(read(path))
    look(digest, plain(path.name, 80), say)
    name = name_for(path.stem)
    return Model(((name, source(name, digest)),))


def beside(name: str, digest: str, folders) -> tuple[str, str | None]:
    """(the hash of the file that the solid ``name`` now stands for, a note). The saved assembly has it in ``parts`` under the name of the
    part. One that was changed since is used as it is now, like a design is."""
    from .assembly import file_name
    for at in folders:
        for ending in STEP:
            path = at / f'{file_name(name)}{ending}'
            if path.is_file():
                now = keep(read(path))
                return now, None if now == digest else f'{path.name} was changed after Mirum saved it, and is used as it is now. Check that its points still fit.'
    if file(digest):
        return digest, None
    for at in folders:  # under another name
        for path in sorted(p for p in at.glob('*') if p.suffix.lower() in STEP)[:200]:
            with contextlib.suppress(SizeError, OSError):
                if hashlib.sha256(data := read(path)).hexdigest() == digest:
                    return keep(data), None
    raise SizeError(f'The STEP file of {name} is not there. Keep the whole folder together, or put the file in parts as {file_name(name)}.step')
