"""Opens a file someone added and has it read, with time and memory limits. Nothing here calls ChatGPT.

The rules for what a file may be, and the reader itself, are the Docker version's (``backend/reference_inputs``).
Video is added here. The person's own file is only ever opened for reading.
"""
from __future__ import annotations

import base64
import contextlib
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import build, use_backend, video
from .shapes import SizeError, plain
from .signin import config_folder

WORKER = Path(__file__).with_name('read_worker.py')
# Longer than the Docker version's 45 seconds: the first file on a slow laptop waits for the CAD kernel to load.
TIMEOUT_S = 150
_PREFIX = 'mirum-reading-'


@dataclass(frozen=True)
class Opened:
    path: Path
    name: str  # for the person's own screen; never sent to ChatGPT
    format: str
    label: str
    data: bytes | None = field(repr=False)
    container: str | None = None

    @property
    def unitless(self) -> bool:
        from reference_inputs.formats import UNITLESS
        return self.format in UNITLESS

    @property
    def is_3d(self) -> bool:
        from reference_inputs.formats import FORMATS
        return FORMATS[self.format][0] in ('solid', 'mesh')


@dataclass(frozen=True)
class Read:
    opened: Opened
    reference: object = field(repr=False)  # reference_inputs.store.Reference
    times: tuple = ()  # of a video's stills, in seconds
    seconds: float | None = None

    def pictures(self) -> tuple[str, ...]:
        return tuple(f'data:{p["mime"]};base64,{base64.b64encode(p["data"]).decode("ascii")}'
                     for p in self.reference.pages)


def _tidy() -> None:
    """Removes what a terminal that was closed in the middle of reading left behind."""
    for old in Path(tempfile.gettempdir()).glob(f'{_PREFIX}*'):
        with contextlib.suppress(OSError):
            if time.time() - old.lstat().st_mtime > 3600:
                shutil.rmtree(old)  # refuses a link


def _here(text: str) -> str:
    """The shared reader's words for this app, where nothing is uploaded."""
    return re.sub(r'\bupload\b', 'add', re.sub(r'\bUpload\b', 'Add', text))


def open_file(path: Path) -> Opened:
    """What ``path`` is, from its bytes. ``SizeError`` when it cannot be read or is no kind of file Mirum reads."""
    use_backend()
    from reference_inputs.formats import FORMATS, ReferenceError, detect
    from reference_inputs.store import MAX_UPLOAD_BYTES
    name = plain(path.name, 80) or 'the file'
    try:
        with open(path, 'rb') as handle:
            if kind := video.detect(handle.read(64)):
                if path.stat().st_size > video.MAX_BYTES:
                    raise SizeError(f'{name} is larger than {video.MAX_BYTES // 1024**3} GB. Cut it to the part that '
                                    'matters.')
                return Opened(path, name, video.LABEL, f'{video.KINDS[kind]} video', None, kind)
            handle.seek(0)
            data = handle.read(MAX_UPLOAD_BYTES + 1)
    except OSError as exc:
        raise SizeError(f'Cannot read {name}: {exc.strerror or "it cannot be opened"}') from None
    if len(data) > MAX_UPLOAD_BYTES:
        raise SizeError(f'{name} is larger than {MAX_UPLOAD_BYTES // 1024**2} MB. Add a smaller one.')
    try:
        fmt = detect(data)
    except ReferenceError as exc:
        more = ', or an MP4, MOV, WebM, MKV or AVI video.' if 'type is not supported' in str(exc) else '.'
        raise SizeError(f'{name}: {_here(str(exc)).removesuffix(".")}{more}') from None
    return Opened(path, name, fmt, FORMATS[fmt][1], data)


def read(opened: Opened, units: str | None = None, *, say=lambda text: None) -> Read:
    """The file as pictures and numbers. ``units`` is what the person said, for a mesh that does not store it."""
    use_backend()
    from reference_inputs.formats import MAX_PAGE_BYTES
    from reference_inputs.store import Reference
    _tidy()
    stage = Path(tempfile.mkdtemp(prefix=_PREFIX))
    try:
        out = stage / 'out'
        out.mkdir()
        source = opened.path
        if opened.data is not None:
            source = stage / 'file.bin'
            source.write_bytes(opened.data)
        # The font lists that drawing a DXF needs, which are slow to make each time. Not in the folder of the sign-in.
        cache = config_folder().with_name(f'{config_folder().name}-cache')
        outcome, late = build.converse(
            WORKER, {'source': str(source), 'format': opened.format, 'container': opened.container,
                     'units': units if opened.unitless else None, 'out': str(out)},
            stage=stage, timeout_s=TIMEOUT_S, say=say,
            extra={'MPLBACKEND': 'Agg', 'MPLCONFIGDIR': str(cache), 'XDG_CACHE_HOME': str(cache)})
        if late:
            raise SizeError(f'{opened.name} took too long to read. Add a simpler one.')
        report = outcome.get('result')
        if report is None:
            reason = _here(outcome['failed']) if outcome.get('failed') and not outcome.get('unexpected') else \
                'It could not be read. It may be damaged, or need more memory than Mirum allows.'
            raise SizeError(f'{opened.name}: {reason}')
        pages = [dict(mime=p['mime'], data=(out / Path(p['file']).name).read_bytes()) for p in report['pages']]
    except OSError as exc:
        raise SizeError(f'Cannot read {opened.name}: {exc.strerror}') from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    while sum(len(p['data']) for p in pages) > MAX_PAGE_BYTES:
        if len(pages) == 1:
            raise SizeError(f'{opened.name}: The picture is too detailed to send. Save a smaller one.')
        pages.pop()
    reference = Reference(
        id=opened.name, format=opened.format, name=opened.name, pages=pages, page_count=int(report['page_count']),
        units=report.get('units'), chosen_units=units if opened.unitless else None,
        measured=report.get('measured'), printed_numbers=report.get('printed_numbers'))
    return Read(opened, reference, tuple(report.get('times', ()))[:len(pages)], report.get('seconds'))
