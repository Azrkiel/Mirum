"""Shared mirum-native probe and binary checks (N2e-2 step 2), factored out of NativePlateAdapter.

Trust model (unchanged): the binary is pinned by SHA-256 (adapters/native_pin.py) and every probe re-checks the
file (absolute path with no symlinked component, regular file, not group/world-writable, bounded size, SHA,
version handshake); every ancestor directory must also be root- or service-user owned and not group/world-writable
(unless sticky). Both the plate and the bay adapter use these functions, so they cannot drift apart.

This module never imports an OCCT adapter. Nothing here falls back to another backend.
"""
from __future__ import annotations

import hashlib
import math
import os
import stat
import tempfile
from typing import Any, Mapping

from .native_pin import MAX_BINARY_BYTES, NativePin

__all__ = ['Refused', 'ENV_FLAG', 'ENV_BIN', 'STDOUT_LIMIT', 'RUN_MEMORY_MB', 'RUN_SECONDS', 'VERSION_KEYS',
           'finite', 'no_duplicates', 'check_ancestors', 'check_file', 'run_process', 'stage_dir', 'outcome_reason',
           'parse_stdout', 'handshake_matches']

ENV_FLAG = 'MIRUM_NATIVE_KERNEL'
ENV_BIN = 'MIRUM_NATIVE_BIN'
STDOUT_LIMIT = 1024 * 1024
RUN_MEMORY_MB = 256
RUN_SECONDS = 30
VERSION_KEYS = frozenset({'name', 'version', 'commit', 'protocol'})


class Refused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def no_duplicates(pairs):
    """object_pairs_hook: a JSON object with a repeated key is evidence_invalid, never last-wins."""
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError('duplicate key')
    return dict(pairs)


def check_ancestors(path: str, geteuid) -> None:
    """No symlinked component, and every ancestor directory up to / is owned by root or the service user
    and is not group/world-writable (unless sticky), so nobody else can swap a component of the path."""
    if not callable(geteuid):  # no ownership information: fail closed, never skip the check
        raise Refused('probe_failed')
    if os.path.realpath(path) != os.path.normpath(path):
        raise Refused('probe_failed')
    directory = os.path.dirname(path)
    while True:
        try:
            info = os.lstat(directory)
        except OSError:
            raise Refused('probe_failed') from None
        if not stat.S_ISDIR(info.st_mode):
            raise Refused('probe_failed')
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not info.st_mode & stat.S_ISVTX:
            raise Refused('probe_failed')
        if info.st_uid not in (0, geteuid()):
            raise Refused('probe_failed')
        parent = os.path.dirname(directory)
        if parent == directory:
            return
        directory = parent


def check_file(path: str, pin: NativePin) -> None:
    """Raises Refused. Synchronous; called in a thread."""
    if not isinstance(path, str) or not os.path.isabs(path) or '\x00' in path:
        raise Refused('probe_failed')
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise Refused('runtime_missing') from None
    except OSError:
        raise Refused('probe_failed') from None
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BINARY_BYTES or before.st_size == 0:
        raise Refused('probe_failed')
    if before.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or not before.st_mode & stat.S_IXUSR:
        raise Refused('probe_failed')
    geteuid = getattr(os, 'geteuid', None)
    if not callable(geteuid) or before.st_uid not in (0, geteuid()):
        raise Refused('probe_failed')
    try:
        parent = os.lstat(os.path.dirname(path))
    except OSError:
        raise Refused('probe_failed') from None
    if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise Refused('probe_failed')
    check_ancestors(path, geteuid)
    digest = hashlib.sha256()
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as source:
            after = os.fstat(source.fileno())
            if (after.st_ino, after.st_dev) != (before.st_ino, before.st_dev) or not stat.S_ISREG(after.st_mode):
                raise Refused('probe_failed')
            total = 0
            while True:
                block = source.read(1 << 20)
                if not block:
                    break
                total += len(block)
                if total > MAX_BINARY_BYTES:
                    raise Refused('probe_failed')
                digest.update(block)
    except OSError:
        raise Refused('probe_failed') from None
    if digest.hexdigest() != pin.sha256:
        raise Refused('probe_failed')


async def run_process(argv: list[str], *, seconds: float, cwd: str | None = None):
    from process_runner import ProcessRunner
    runner = ProcessRunner(timeout=seconds, output_limit=STDOUT_LIMIT, memory_mb=RUN_MEMORY_MB)
    try:
        return await runner.run(argv, env={'LANG': 'C'}, cwd=cwd)
    finally:
        await runner.close()


def stage_dir():
    from compiler import _WORK_DIR
    os.makedirs(_WORK_DIR, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix='kernel-native-', dir=str(_WORK_DIR))


def outcome_reason(result) -> str | None:
    """None when the process exited 0 cleanly, else the unavailable reason."""
    if not isinstance(result, Mapping):
        return 'native_failed'
    code = result.get('code')
    if code == 'TIMEOUT':
        return 'deadline_exceeded'
    if code == 'OUTPUT_LIMIT':
        return 'budget_exceeded'
    if code or result.get('returncode') != 0:
        return 'native_failed'
    return None


def parse_stdout(stdout) -> Any:
    from ..delivered import _Problem, parse_json_bounded
    if not isinstance(stdout, str):
        raise Refused('evidence_invalid')
    try:
        return parse_json_bounded(stdout.encode('utf-8', 'ignore'), STDOUT_LIMIT, object_pairs_hook=no_duplicates)
    except (_Problem, ValueError, RecursionError):
        raise Refused('evidence_invalid') from None


def handshake_matches(handshake, pin: NativePin) -> bool:
    return (isinstance(handshake, dict) and set(handshake) == VERSION_KEYS
            and handshake == {'name': pin.name, 'version': pin.version, 'commit': pin.commit,
                              'protocol': pin.protocol})
