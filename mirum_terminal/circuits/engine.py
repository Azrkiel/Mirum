"""Morpheus's circuit engine: one WebAssembly file that Mirum fetches once, checks and keeps.

It is not part of this repository and has a license of its own. It can open no file and no network connection, because a
WebAssembly module only has what its caller gives it, and this caller gives it nothing.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from ..build import BuildError

PROTOCOL = 'morpheus_circuit_v1'
VERSION = '0.4.0'
# The file of this version and nothing else.
SHA256 = '2c56ec85137a1e21d0c608ece77295f4bf5f2f3d876d1c867366d2f809d7948d'
ADDRESS = ('https://raw.githubusercontent.com/Azrkiel/morpheus-circuit/b04d75f8c6c07fa8fae2e0dc795a9bbab128fed7/'
           'morpheus_circuit.wasm')
MOST_BYTES = 8 << 20
MOST_MEMORY = 2 << 30


class CircuitError(BuildError):
    """The circuit was not simulated. The message is for the person who asked."""


def _folder() -> Path:
    from ..signin import config_folder
    return config_folder() / 'engines'


def find(say=lambda text: None) -> bytes:
    """The engine: the one that ``MIRUM_CIRCUIT_ENGINE`` names, the one kept from last time, or a new download."""
    if own := os.environ.get('MIRUM_CIRCUIT_ENGINE'):
        try:
            return Path(own).read_bytes()
        except OSError as exc:
            raise CircuitError(f'MIRUM_CIRCUIT_ENGINE names {own}, which cannot be read: {exc.strerror}') from None
    kept = _folder() / f'circuit-{VERSION}.wasm'
    with contextlib.suppress(OSError):
        found = kept.read_bytes()
        if hashlib.sha256(found).hexdigest() == SHA256:
            return found
    say('Fetching the circuit engine, once')
    found = _download()
    if hashlib.sha256(found).hexdigest() != SHA256:
        raise CircuitError('The circuit engine that arrived is not the one this version of Mirum knows. Nothing was run. '
                           'Try again, or run "mirum update"')
    with contextlib.suppress(OSError):  # a full disk only means that it is fetched again next time
        kept.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=kept.parent)
        with os.fdopen(handle, 'wb') as out:
            out.write(found)
        os.replace(name, kept)
    return found


def _download() -> bytes:
    import httpx
    for k, wait in enumerate((1, 4, 15, 30, None)):  # a server that is busy for a moment is asked again
        try:
            with httpx.stream('GET', ADDRESS, follow_redirects=True, timeout=30) as answer:
                answer.raise_for_status()
                out = bytearray()
                for piece in answer.iter_bytes():
                    out += piece
                    if len(out) > MOST_BYTES:
                        raise CircuitError('The circuit engine that arrived is far too large. Nothing was run')
                return bytes(out)
        except httpx.HTTPError as exc:
            code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            if wait is None or (k > 0 if code is None else code != 429 and code < 500):  # without a connection the person hears it soon
                what = f'the server answered {code}' if code else type(exc).__name__
                raise CircuitError(f'The circuit engine could not be fetched ({what}). Check the connection and try again') from None
            time.sleep(wait)


class Engine:
    def __init__(self, module: bytes):
        import wasmtime
        self._wasmtime = wasmtime
        config = wasmtime.Config()
        config.epoch_interruption = True  # so that Ctrl+C stops a run
        self._engine = wasmtime.Engine(config)
        try:
            self._module = wasmtime.Module(self._engine, module)
        except wasmtime.WasmtimeError as exc:
            raise CircuitError(f'The circuit engine cannot be read: {str(exc).splitlines()[0]}') from None
        if list(self._module.imports):
            raise CircuitError('This circuit engine asks for something outside itself, which Mirum does not give')

    def run(self, request: dict) -> dict:
        """The report for a request. Every run starts afresh."""
        text = json.dumps({'protocol': PROTOCOL, **request}).encode('utf-8')
        said: dict = {}
        store = self._wasmtime.Store(self._engine)
        store.set_limits(memory_size=MOST_MEMORY)
        store.set_epoch_deadline(1)  # before the thread starts, so that no Ctrl+C is too early for it
        thread = threading.Thread(target=self._run, args=(store, text, said), daemon=True)
        thread.start()
        try:
            while thread.is_alive():  # a plain join would not notice Ctrl+C on Windows
                thread.join(0.2)
        except KeyboardInterrupt:
            self._engine.increment_epoch()
            thread.join(5)
            raise
        if 'trouble' in said:
            raise CircuitError(f'The circuit engine stopped: {said["trouble"]}')
        return json.loads(said['report'])

    def _run(self, store, text: bytes, said: dict) -> None:
        w = self._wasmtime
        try:
            calls = w.Instance(store, self._module, []).exports(store)
            at = calls['morpheus_room'](store, len(text))
            calls['memory'].write(store, text, at)
            packed = calls['morpheus_run'](store, at, len(text)) & 0xFFFF_FFFF_FFFF_FFFF
            place, size = packed >> 32, packed & 0xFFFF_FFFF
            said['report'] = bytes(calls['memory'].read(store, place, place + size))
        except (w.WasmtimeError, w.Trap) as exc:
            said['trouble'] = str(exc).strip().splitlines()[0]
