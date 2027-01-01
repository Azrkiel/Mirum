"""The compiled inner loops of Mirum's searches, and how Python calls them.

``loops.wasm`` is one small file for every computer; ``wasmtime``, which Mirum installs anyway for its circuit engine, turns it into machine code when a search first asks. ``here()`` gives the loops, or None where they can't run
(no ``wasmtime``, or ``MIRUM_LOOPS=off``). Whoever calls keeps the same loop in Python for that case, so nothing depends on them but the time that a search takes."""
from __future__ import annotations

import atexit
import ctypes
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

FILE = Path(__file__).with_name('loops.wasm')
_own = threading.local()  # a store serves one thread


class Loops:
    """Calls by name: numbers go in as they are, arrays as copies, and every ``(shape,)`` or ``[array]`` among them comes back as an array; ``[array]`` is one that goes in first."""

    def __init__(self, engine, module):
        import wasmtime
        self._store = wasmtime.Store(engine)
        self._here = wasmtime.Instance(self._store, module, []).exports(self._store)
        self._memory, self._room, self._start = self._here['memory'], 0, 0

    def __call__(self, name: str, *given):
        sizes = [0 if isinstance(q, (int, float)) else int(np.prod(q)) if isinstance(q, tuple) else (q[0] if isinstance(q, list) else q).size for q in given]
        if sum(sizes) > self._room:
            self._room = 2 * sum(sizes)
            self._start = self._here['room'](self._store, self._room)
        start = self._start
        whole = np.ctypeslib.as_array(ctypes.cast(ctypes.addressof(self._memory.data_ptr(self._store).contents) + start, ctypes.POINTER(ctypes.c_double)), (max(sum(sizes), 1),))
        say, back, at = [], [], 0
        for q, size in zip(given, sizes):
            if not size and isinstance(q, (int, float)):
                say.append(q)
                continue
            part = whole[at:at + size]
            say.append(start + 8 * at)
            at += size
            if isinstance(q, tuple):
                back.append((part, q, float))
                continue
            array = q[0] if isinstance(q, list) else q
            part = part.view(np.int64) if array.dtype.kind in 'iu' else part
            part[:] = array.ravel()
            if isinstance(q, list):
                back.append((part, array.shape, array.dtype))
        told = self._here[name](self._store, *say)
        out = [part.reshape(shape).copy() for part, shape, _ in back]
        return (told, *out) if told is not None else out[0] if len(out) == 1 else tuple(out)


@lru_cache(maxsize=1)
def _module():
    try:
        import wasmtime
    except ImportError:
        return None
    atexit.register(_module.cache_clear)
    engine = wasmtime.Engine()
    return engine, wasmtime.Module(engine, FILE.read_bytes())


def here() -> Loops | None:
    """This thread's loops, or None: then the caller does it in Python."""
    if os.environ.get('MIRUM_LOOPS', '') == 'off' or _module() is None:
        return None
    if not hasattr(_own, 'loops'):
        _own.loops = Loops(*_module())
        atexit.register(_own.__dict__.clear)  # while Python is still whole: later wasmtime can't tidy up after itself
    return _own.loops
