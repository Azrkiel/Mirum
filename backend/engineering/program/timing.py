"""Stage timings for the Reverie edit-compile-check loop (Reverie speed plan, phase S1).

A timing record is kept apart from everything that is checked: it never goes into ProgramIR, a hash, a
diagnostic, a measurement or a verdict. Stages are wall-clock nanoseconds from ``time.perf_counter_ns``.

PURE: stdlib and the language package only (the front-end stages call the public language entry points).

The kernel-call counter is a test hook: every OCCT construct worker request is recorded here before it is
sent, so a test can assert that a refusal was reached with zero kernel calls.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

__all__ = ['TIMING_VERSION', 'StageTimer', 'TimingRecord', 'frontend_timing', 'record_kernel_call',
           'kernel_calls', 'counting_kernel_calls']

TIMING_VERSION = 'mirum_stage_timing_v0_1'


@dataclass(frozen=True)
class TimingRecord:
    """Ordered (stage, nanoseconds) pairs plus the total. ``as_dict`` is the JSON form used in evidence."""

    name: str
    stages: tuple = ()
    total_ns: int = 0

    def as_dict(self) -> dict:
        return {'timing_version': TIMING_VERSION, 'name': self.name,
                'stages': [[s, ns] for s, ns in self.stages], 'total_ns': self.total_ns}

    def stage_ns(self, name: str) -> int:
        return sum(ns for s, ns in self.stages if s == name)


@dataclass
class StageTimer:
    """``with timer.stage('lex'): ...`` appends one stage. ``record()`` freezes the stages so far."""

    name: str
    clock: object = time.perf_counter_ns
    _stages: list = field(default_factory=list)
    _start: int | None = None

    def __post_init__(self):
        self._start = self.clock()

    @contextmanager
    def stage(self, name: str):
        t0 = self.clock()
        try:
            yield
        finally:
            self._stages.append((name, self.clock() - t0))

    def add(self, name: str, ns: int) -> None:
        self._stages.append((name, int(ns)))

    def record(self) -> TimingRecord:
        return TimingRecord(self.name, tuple(self._stages), self.clock() - self._start)


def frontend_timing(source: bytes, *, name: str = 'frontend'):
    """Time the Reverie 0.2 construction front end stage by stage, outside the language package.

    Returns ``(compiled, TimingRecord)``. Stages: ``lex`` (decode and tokenize), ``parse`` (parse_v0_2 minus
    its own lexing, so lex + parse is one parse), ``lower`` (names, units, caps, sketches, selectors, require,
    IR). The compiled result is the same object ``compile_construction`` returns; timing never changes it.
    Raises ReverieError exactly as the compiler does."""
    from engineering.language.lexer import decode, tokenize_v0_2, tokenize_v0_3, tokenize_v0_4, tokenize_v0_5, tokenize_v0_7, tokenize_v0_11
    from engineering.language.lower_construct import compile_construction_program
    from engineering.language.parser import V0_3, V0_4, V0_5, V0_10, V0_11, parse_v0_2, parse_v0_3, parse_v0_4, parse_v0_5, parse_v0_10, parse_v0_11, sniff_version
    timer = StageTimer(name)
    data = bytes(source)
    version = sniff_version(data)  # Reverie 0.3 (R1) and 0.4 (M3) take their own lexers and parsers
    with timer.stage('lex'):
        decode(data)
        {V0_3: tokenize_v0_3, V0_4: tokenize_v0_4, V0_5: tokenize_v0_5, V0_10: tokenize_v0_7, V0_11: tokenize_v0_11}.get(version, tokenize_v0_2)(data)
    t0 = time.perf_counter_ns()
    program = {V0_3: parse_v0_3, V0_4: parse_v0_4, V0_5: parse_v0_5, V0_10: parse_v0_10, V0_11: parse_v0_11}.get(version, parse_v0_2)(data)
    lex_ns = timer._stages[-1][1]
    timer.add('parse', max(0, time.perf_counter_ns() - t0 - lex_ns))
    with timer.stage('lower'):
        compiled = compile_construction_program(program, data)
    return compiled, timer.record()


# ---------------------------------------------------------------- kernel-call test hook

_LOCK = threading.Lock()
_CALLS: list = []


def record_kernel_call(kind: str) -> None:
    """Called by a kernel adapter just before it sends a request to a kernel process."""
    with _LOCK:
        _CALLS.append(kind)


def kernel_calls() -> int:
    with _LOCK:
        return len(_CALLS)


@contextmanager
def counting_kernel_calls():
    """``with counting_kernel_calls() as seen: ...; seen()`` is the number of kernel calls inside the block."""
    start = kernel_calls()
    yield lambda: kernel_calls() - start
