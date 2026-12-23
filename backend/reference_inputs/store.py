"""Short-lived memory of read files for the single-process generation API.

The uploaded bytes are dropped as soon as the worker has read them. What stays, for at most an hour,
is the re-encoded pictures and the numbers. Nothing is written to disk outside the worker's own
temporary folder. The id is an unguessable bearer value, like the other resource ids in this API.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from .formats import FORMATS, MAX_PAGE_BYTES, UNITLESS, ReferenceError, detect
from .reading import Reading, read_pages, settle

logger = logging.getLogger('mirum.references')


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


MAX_UPLOAD_BYTES = _env_int('MIRUM_REFERENCE_MAX_BYTES', 20 * 1024**2, 1024, 64 * 1024**2)
TTL_SECONDS = _env_int('MIRUM_REFERENCE_TTL_S', 3600, 60, 24 * 3600)
MAX_ENTRIES = _env_int('MIRUM_REFERENCE_MAX_ENTRIES', 64, 1, 4096)
MAX_ENTRIES_PER_CLIENT = _env_int('MIRUM_REFERENCE_MAX_PER_CLIENT', 16, 1, 4096)
MAX_STORE_BYTES = _env_int('MIRUM_REFERENCE_MAX_STORE_BYTES', 256 * 1024**2, 1024**2, 8 * 1024**3)
WORKER_TIMEOUT_S = 45
MAX_READING = 2


@dataclass
class Reference:
    id: str
    format: str
    name: str = field(repr=False)
    pages: list = field(repr=False)  # [{mime, data}]
    page_count: int
    units: str | None
    chosen_units: str | None
    measured: dict | None = field(default=None, repr=False)
    printed_numbers: list | None = field(default=None, repr=False)
    client: str | None = field(default=None, repr=False)
    readings: dict = field(default_factory=dict, repr=False)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @property
    def family(self) -> str:
        return FORMATS[self.format][0]

    @property
    def is_3d(self) -> bool:
        return self.family in ('solid', 'mesh')

    @property
    def size(self) -> int:
        return sum(len(p['data']) for p in self.pages) + 4096

    async def reading(self, index: int, selection=None) -> Reading:
        """The settled reading of a drawing or picture; each signed-in person's model is asked once per file."""
        # By session too: a reading paid for by one person's plan is not handed to someone else with the file's id.
        session = getattr(selection, 'session', None)
        key = (getattr(selection, 'model', None), hashlib.sha256(session.encode()).hexdigest() if session else None)
        async with self.lock:
            if key not in self.readings:
                from generation_provider import ChatGPTGenerationError
                try:
                    self.readings[key] = await read_pages(self.pages, selection=selection)
                except Exception as exc:  # an unread file must stop the request, never be ignored quietly
                    # A sign-in or usage problem is the person's to fix, so its own message goes to them.
                    if isinstance(exc, ChatGPTGenerationError) and exc.code != 'invalid_output':
                        raise
                    # The type only: a validation error quotes the reply, and the reply quotes the user's file.
                    logger.error('reference reading failed: %s', type(exc).__name__)
                    raise ReferenceError(f'File {index} could not be read by the model. Try again.', status=502) from exc
        return settle(self.readings[key], index=index, printed_numbers=self.printed_numbers,
                      file_units=self.units, chosen_units=self.chosen_units)

    def summary(self) -> dict:
        """What the uploader is shown. No text from the file."""
        out = dict(reference_id=self.id, name=self.name, format=self.format, label=FORMATS[self.format][1],
                   family=self.family, page_count=self.page_count, pages_used=len(self.pages),
                   units=self.chosen_units or self.units, warnings=[])
        if self.page_count > len(self.pages) and self.pages:
            out['warnings'].append(f'Only the first {len(self.pages)} of {self.page_count} pages are used.')
        if self.measured is not None:
            out['measured'] = {k: v for k, v in self.measured.items() if k != 'holes'}
            if self.units is None:
                out['warnings'].append('This format does not store units. Choose the unit so its sizes can be used.')
            if not self.measured['closed']:
                out['warnings'].append('The surface is not closed, so its volume cannot be measured.')
        return out


class ReferenceStore:
    def __init__(self, max_entries: int = MAX_ENTRIES, max_bytes: int = MAX_STORE_BYTES, ttl: float = TTL_SECONDS):
        self._max_entries, self._max_bytes, self._ttl = max_entries, max_bytes, ttl
        self._entries: dict[str, tuple[float, Reference]] = {}
        self._lock = Lock()

    def _purge(self) -> None:
        now = time.monotonic()
        for key in [k for k, (expires, _) in self._entries.items() if expires <= now]:
            del self._entries[key]

    def purge(self) -> None:
        """Forget what has expired, also when nobody uploads or asks again."""
        with self._lock:
            self._purge()

    def add(self, reference: Reference) -> None:
        with self._lock:
            self._purge()
            if reference.client is not None:  # one visitor pushes out their own files before anyone else's
                own = [k for k, (_, r) in self._entries.items() if r.client == reference.client]
                for key in own[:max(0, len(own) - MAX_ENTRIES_PER_CLIENT + 1)]:
                    del self._entries[key]
            self._entries[reference.id] = (time.monotonic() + self._ttl, reference)
            while len(self._entries) > 1 and (
                    len(self._entries) > self._max_entries
                    or sum(r.size for _, r in self._entries.values()) > self._max_bytes):
                del self._entries[next(iter(self._entries))]  # oldest first

    def get(self, reference_id: str) -> Reference | None:
        with self._lock:
            entry = self._entries.get(reference_id)
            if entry is None or entry[0] <= time.monotonic():
                self._entries.pop(reference_id, None)
                return None
            return entry[1]


store = ReferenceStore()
_reading = 0  # files being read now; touched only on the event loop


async def run_worker(data: bytes, fmt: str, units: str | None) -> tuple[dict, list]:
    """(report, pages) from the bounded worker process, or ReferenceError. No key reaches its environment."""
    from compiler import _WORK_DIR
    from process_runner import ProcessRunner
    _WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='reference-', dir=_WORK_DIR) as temporary:
        folder = Path(temporary)
        source, out = folder / 'upload.bin', folder / 'out'
        source.write_bytes(data)
        out.mkdir()
        env = {k: os.environ[k] for k in ('PATH', 'LANG', 'SYSTEMROOT') if k in os.environ}
        env.update(HOME=temporary, TMPDIR=temporary, MPLCONFIGDIR=temporary, MPLBACKEND='Agg',
                   XDG_CACHE_HOME=temporary, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1')
        runner = ProcessRunner(max_processes=1, timeout=WORKER_TIMEOUT_S, output_limit=1 << 20, memory_mb=2048)
        try:
            outcome = await runner.run([sys.executable, str(Path(__file__).with_name('worker.py')), str(source), fmt,
                                        units or '-', str(out)], cwd=temporary, env=env)
        finally:
            await runner.close()
        if outcome.get('code') == 'TIMEOUT':
            raise ReferenceError('The file took too long to read. Upload a simpler one.')
        try:
            report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            from debug import log_event
            log_event('reference_worker', 'worker produced no report',
                      dict(format=fmt, code=outcome.get('code'), returncode=outcome.get('returncode'),
                           stderr=(outcome.get('stderr') or '')[-2000:]))
            raise ReferenceError('The file could not be read.') from None
        if report.get('ok') is not True:
            raise ReferenceError(report.get('message') or 'The file could not be read.')
        pages = [dict(mime=p['mime'], data=(out / Path(p['file']).name).read_bytes()) for p in report['pages']]
    while sum(len(p['data']) for p in pages) > MAX_PAGE_BYTES:
        if len(pages) == 1:
            raise ReferenceError('The picture is too detailed to send. Save a smaller one.')
        pages.pop()
    return report, pages


async def ingest(data: bytes, name: str, units: str | None, *, client: str | None = None,
                 into: ReferenceStore | None = None) -> Reference:
    """Detect, read in the worker, keep the result. Refuses instead of queueing when both slots are busy."""
    global _reading
    if len(data) > MAX_UPLOAD_BYTES:
        raise ReferenceError(f'The file is larger than {MAX_UPLOAD_BYTES // 1024**2} MB.', status=413)
    if _reading >= MAX_READING:
        raise ReferenceError('Another file is being read. Try again in a few seconds.', status=503)
    _reading += 1
    try:
        fmt = await asyncio.to_thread(detect, data)
        report, pages = await run_worker(data, fmt, units)
    finally:
        _reading -= 1
    # A chosen unit is meaningful only where the file is silent or is a drawing; a solid's own unit is exact.
    chosen = units if (fmt in UNITLESS or FORMATS[fmt][0] in ('drawing', 'image')) else None
    reference = Reference(
        id=secrets.token_urlsafe(32), format=fmt, name=name, pages=pages, page_count=int(report['page_count']),
        units=report.get('units'), chosen_units=chosen, measured=report.get('measured'),
        printed_numbers=report.get('printed_numbers'), client=client)
    kept = into if into is not None else store
    kept.add(reference)
    asyncio.get_running_loop().call_later(TTL_SECONDS + 1, kept.purge)
    return reference
