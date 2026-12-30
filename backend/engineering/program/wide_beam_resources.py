"""Attempt-local observations for the opt-in wide-beam service."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import os
from pathlib import Path
import threading
import time

from process_runner import CLEANUP_SCOPE, _token_pids, process_observer

current_resources = ContextVar('wide_beam_resources', default=None)
_logger = logging.getLogger(__name__)
_sample_seconds = 0.2


def _bytes(root):
    if root is None:
        return None
    total = 0
    for directory, _, names in os.walk(root):
        for name in names:
            path = Path(directory) / name
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except FileNotFoundError:
                continue  # Scratch can disappear between enumeration and stat.
    return total


def _process_samples(token):
    for pid in _token_pids(token) or ():
        root = Path('/proc') / str(pid)
        try:
            before = (root / 'stat').read_text().rsplit(')', 1)[1].split()
            status = (root / 'status').read_text().splitlines()
            after = (root / 'stat').read_text().rsplit(')', 1)[1].split()
            if before[19] != after[19]:
                continue  # PID was recycled between reads.
            rss = next((int(line.split()[1]) * 1024 for line in status if line.startswith('VmHWM:')), 0)
            yield (pid, after[19]), int(after[11]) + int(after[12]), rss
        except (OSError, IndexError, ValueError):
            continue


class _ProcessSample:
    def __init__(self):
        self.token = None
        self.cpu_ticks = {}
        self.peak_rss = 0
        self.process_count_after_cleanup = None
        self.cleanup_unverifiable = False  # any reaped call whose lingering-process scan could not run

    def sample(self):
        if self.token is not None:
            for identity, ticks, rss in _process_samples(self.token):
                self.cpu_ticks[identity] = max(ticks, self.cpu_ticks.get(identity, 0))
                self.peak_rss = max(self.peak_rss, rss)

    def observe(self, token, event):
        self.token = token
        if event == 'reaped':
            # Worst case over every process call in the stage: a clean later call must not hide a survivor.
            # An unchecked call keeps the whole stage unverifiable (None), never a verified 0.
            pids = _token_pids(token)
            if pids is None:
                self.cleanup_unverifiable = True
            else:
                self.process_count_after_cleanup = max(len(pids), self.process_count_after_cleanup or 0)
        else:
            self.sample()

    def report(self):
        return {
            'worker_processes_sampled': len(self.cpu_ticks),
            'worker_cpu_seconds_sampled': (
                sum(self.cpu_ticks.values()) / os.sysconf('SC_CLK_TCK') if self.cpu_ticks else None),
            'peak_worker_rss_bytes_sampled': self.peak_rss if self.cpu_ticks else None,
            'cleanup_unverifiable': self.cleanup_unverifiable,
            # Counts token-tagged processes only; an untagged descendant is not observed.
            'cleanup_scope': CLEANUP_SCOPE,
            'owned_processes_after_cleanup': (
                None if self.cleanup_unverifiable else self.process_count_after_cleanup),
        }


class AttemptResources:
    """Observe one admitted attempt. Samples are lower bounds for short-lived work."""
    def __init__(self, attempt_id, revision_id, budget_seconds, work_root, archive, *, started=None):
        self.attempt_id, self.revision_id = attempt_id, revision_id
        self.budget_seconds = budget_seconds
        self.started = time.monotonic() if started is None else started
        self.scratch = None if work_root is None else Path(work_root) / attempt_id
        self.archive = archive
        self.stages = []
        self.peak_scratch = None
        self.archive_bytes_at_admission = self._archive_usage()
        self._active = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample_until_stopped, daemon=True)
        self._thread.start()

    def _archive_usage(self):
        try:
            return None if self.archive is None else self.archive.used_bytes()
        except OSError:
            return None

    def sample(self):
        try:
            size = _bytes(self.scratch)
        except OSError:
            size = None
        with self._lock:
            if size is not None:
                self.peak_scratch = max(size, self.peak_scratch or 0)
            for worker in self._active:
                worker.sample()

    def _sample_until_stopped(self):
        while not self._stop.wait(_sample_seconds):
            self.sample()

    @contextmanager
    def stage(self, name, *, worker=False):
        wall = time.monotonic()
        cpu = time.thread_time()
        row = {'stage': name, 'offset_seconds': wall - self.started}
        with self._lock:
            self.stages.append(row)
        sample = _ProcessSample() if worker else None
        if sample is not None:
            def observe(token, event):
                with self._lock:
                    sample.observe(token, event)
            observer = process_observer.set(observe)
            with self._lock:
                self._active.add(sample)
        try:
            yield
        finally:
            row.update(wall_seconds=time.monotonic() - wall, caller_thread_cpu_seconds=time.thread_time() - cpu)
            self.sample()
            if sample is not None:
                process_observer.reset(observer)
                with self._lock:
                    self._active.remove(sample)
                    row.update(sample.report())

    def finish(self, **result):
        self._stop.set()
        self._thread.join()
        self.sample()
        try:
            if self.scratch is not None:
                self.scratch.rmdir()  # Only empty paths left by pre-grade work.
        except OSError:
            pass
        try:
            remaining = _bytes(self.scratch)
        except OSError:
            remaining = None
        elapsed = time.monotonic() - self.started
        result.setdefault('budget_remaining_seconds', self.budget_seconds - elapsed)
        report = dict(result, attempt_id=self.attempt_id, revision_id=self.revision_id,
                      budget_seconds=self.budget_seconds, wall_seconds=elapsed,
                      sample_interval_seconds=_sample_seconds,
                      peak_scratch_bytes_sampled=self.peak_scratch, scratch_bytes_after_cleanup=remaining,
                      archive_used_bytes_at_admission=self.archive_bytes_at_admission,
                      archive_used_bytes_after_cleanup=self._archive_usage(), stages=self.stages)
        _logger.info('wide_beam_resources %s', json.dumps(report, sort_keys=True))


@contextmanager
def stage(name, *, worker=False):
    resources = current_resources.get()
    if resources is None:
        yield
    else:
        with resources.stage(name, worker=worker):
            yield


def scratch_parent():
    resources = current_resources.get()
    if resources is None or resources.scratch is None:
        return None
    resources.scratch.mkdir(parents=True, exist_ok=True)
    return resources.scratch
