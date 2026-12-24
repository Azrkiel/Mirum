"""Reverie speed S1: the ``check`` operation, the stage timing record and the kernel-call hook.

``check`` runs every compile-time check of a source and calls no kernel. Rules pinned here:

* every negative Reverie 0.2 step fixture is refused by ``check`` with the code and position its fixture expects,
  and with zero kernel calls (the kernel-call hook counts every OCCT construct worker request);
* the refusal equals the full build's refusal (a ConstructSession that builds) in code, span and field, on
  all four transports (Python facade, HTTP, CLI, MCP);
* a valid design passes ``check`` with the same IR and fixed-requirements hashes the compiler gives;
* timings are a separate record: compiling with the timer gives byte-identical IR.

The full-build side needs no OCP: every negative fixture is refused before the worker starts, which is the
point. The transport half needs fastapi and httpx (skipped where they are missing, like the parity tests).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from engineering.language.semantic import compile_construction
from engineering.program import interface as api
from engineering.program import offline
from engineering.program.construct_session import ConstructSession
from engineering.program.timing import (
    StageTimer, counting_kernel_calls, frontend_timing, kernel_calls, record_kernel_call,
)
from tests.hypothesis_profiles import examples

STEPS = Path(__file__).parent / 'fixtures' / 'mel_v0_2' / 'steps'
CORPUS = Path(__file__).parent / 'fixtures' / 'mel_v0_2' / 'corpus'
EXPECTED = json.loads((STEPS / 'expected.json').read_text(encoding='utf-8'))
NEGATIVES = sorted(k for k, v in EXPECTED.items() if not v['ok'])
POSITIVES = sorted(k for k, v in EXPECTED.items() if v['ok'])


def _span(d):
    s = d.get('span') if isinstance(d, dict) else None
    return None if s is None else (s['line'], s['column'], s['end_line'], s['end_column'])


def full_build(source: bytes) -> dict:
    """The full build's refusal (ConstructSession with build on), as code, span and field."""
    session = ConstructSession(build=True, warm_worker=False)
    proposal = session.propose(source)
    assert not proposal.accepted
    d = proposal.diagnostic
    return {'code': d['code'], 'span': _span(d), 'field': d.get('field')}


def from_envelope(body: dict) -> dict:
    return {'code': body['code'], 'span': _span(body), 'field': body.get('field')}


# ---------------------------------------------------------------- offline check against the fixtures

def test_fixture_sets_are_the_frozen_ones():
    assert len(NEGATIVES) >= 100 and len(POSITIVES) >= 100


@pytest.mark.parametrize('name', NEGATIVES)
def test_negative_fixture_refused_by_check_with_zero_kernel_calls(name):
    source = (STEPS / name).read_bytes()
    with counting_kernel_calls() as seen:
        with pytest.raises(api.InterfaceFailure) as info:
            offline.check_source(source, None)
        full = full_build(source)
    assert seen() == 0, name
    err = info.value.error
    want = EXPECTED[name]
    assert (err.code, err.span.line, err.span.column) == (want['code'], want['line'], want['column']), name
    assert from_envelope(json.loads(err.model_dump_json())) == full, name
    assert err.kind in ('invalid_source', 'unsupported') and err.changed == 'nothing_written'


@pytest.mark.parametrize('name', POSITIVES[::7])
def test_positive_fixture_passes_check(name):
    source = (STEPS / name).read_bytes()
    with counting_kernel_calls() as seen:
        result = offline.check_source(source, 'part.mir')
    compiled = compile_construction(source, source_id='part.mir')
    assert seen() == 0
    assert result.design_kind == 'construction' and result.backend == 'occt'
    assert result.ir_sha256 == compiled.ir_sha256
    assert result.fixed_requirements_sha256 == compiled.fixed_requirements_sha256
    assert result.checks == ('compile', 'supports') and result.kernel_calls == 0


def test_capability_design_check_matches_plan():
    beam = (Path(__file__).parent / 'fixtures' / 'program' / 'f08' / 'beam.mir').read_bytes()
    checked = offline.check_source(beam, 'beam.mir')
    planned = offline.plan_source(beam, 'beam.mir')
    assert checked.design_kind == 'capability' and checked.checks == ('compile', 'plan')
    assert checked.semantic_sha256 == planned.semantic_sha256 and checked.backend == planned.backend


def test_x001_support_refusal_names_the_step():
    from engineering.program.adapters.occt import ConstructDiagnostic
    from engineering.program.errors import SourceSpan
    d = ConstructDiagnostic('MEL-X001', 'execution', 'x', '', 'body', 'picogk', SourceSpan(line=3, column=2,
                                                                                         end_line=3, end_column=9))
    err = api.from_construct(d, source_id='a.mir')
    assert err.kind == 'unsupported' and err.operation_ids == ('body',) and err.span.line == 3
    assert err.next_action == 'use_supported_capability'


def test_from_reverie_is_unchanged_for_other_operations():
    # validate/plan still map a construction design to service_unavailable exactly as before S1.
    source = (STEPS / POSITIVES[0]).read_bytes()
    with pytest.raises(api.InterfaceFailure) as info:
        offline.plan_source(source, None)
    assert info.value.error.code == 'service_unavailable'


# ---------------------------------------------------------------- timing is a separate record

@pytest.mark.parametrize('name', sorted(p.name for p in CORPUS.glob('*.mir'))[::11])
def test_timer_never_changes_the_ir(name):
    source = (CORPUS / name).read_bytes()
    plain = compile_construction(source)
    timed, record = frontend_timing(source)
    assert timed.ir_bytes == plain.ir_bytes and timed.ir_sha256 == plain.ir_sha256
    assert timed.fixed_requirements_sha256 == plain.fixed_requirements_sha256
    assert [s for s, _ in record.stages] == ['lex', 'parse', 'lower']
    assert all(ns >= 0 for _, ns in record.stages)
    for word in (b'timing', b'_ns', b'perf_counter'):
        assert word not in plain.ir_bytes


@given(st.lists(st.tuples(st.sampled_from(['lex', 'parse', 'lower', 'build']), st.integers(0, 10 ** 12)),
                max_size=20))
@settings(max_examples=examples(200))
def test_stage_timer_keeps_order_and_sums(pairs):
    timer = StageTimer('t', clock=iter(range(0, 10 ** 9)).__next__)
    for name, ns in pairs:
        timer.add(name, ns)
    rec = timer.record()
    assert list(rec.stages) == [(n, ns) for n, ns in pairs]
    for name in {n for n, _ in pairs}:
        assert rec.stage_ns(name) == sum(ns for n, ns in pairs if n == name)
    assert rec.as_dict()['stages'] == [[n, ns] for n, ns in pairs]


def test_kernel_call_counter():
    before = kernel_calls()
    with counting_kernel_calls() as seen:
        record_kernel_call('occt_construct')
        record_kernel_call('occt_construct')
    assert seen() == 2 and kernel_calls() == before + 2


def test_warm_worker_on_by_default_reproducible_step_off(monkeypatch):
    """Since the speed settings were turned on: the warm worker is on when its setting is unset (on POSIX) and
    off for any value but ``1``; MIRUM_STEP_REPRODUCIBLE stays off unless it is exactly ``1``."""
    import os
    from engineering.program.adapters.occt import reproducible_step_enabled, warm_worker_enabled
    monkeypatch.delenv('MIRUM_OCCT_WARM_WORKER', raising=False)
    monkeypatch.delenv('MIRUM_STEP_REPRODUCIBLE', raising=False)
    assert warm_worker_enabled() is (os.name == 'posix') and not reproducible_step_enabled()
    assert ConstructSession().warm_worker is (os.name == 'posix')
    for value in ('0', 'true', 'yes', ' 1', ''):
        assert not warm_worker_enabled({'MIRUM_OCCT_WARM_WORKER': value})
        assert not reproducible_step_enabled({'MIRUM_STEP_REPRODUCIBLE': value})
    assert warm_worker_enabled({'MIRUM_OCCT_WARM_WORKER': '1'})
    monkeypatch.setenv('MIRUM_OCCT_WARM_WORKER', '0')
    assert ConstructSession().warm_worker is False
    monkeypatch.setenv('MIRUM_OCCT_WARM_WORKER', '1')
    assert ConstructSession().warm_worker is True


# ---------------------------------------------------------------- the four transports

class _CheckPaths:
    """check on the four transports over one parity app (facade, http, cli, mcp)."""

    def __init__(self, w, tmp_path):
        from tests.test_program_interface_parity import Paths
        self.paths = Paths(w, tmp_path, 'speed')
        self.paths.STATELESS = ('validate', 'format', 'plan', 'check')

    def facade(self, source):
        from tests.test_program_interface_parity import Outcome
        w = self.paths.w
        try:
            result = w.on_loop(w.face.check(source, api.CheckRequest(source_id='part.mir'), client='speed'))
        except api.InterfaceFailure as failure:
            return Outcome(False, json.loads(failure.error.model_dump_json()), api.http_status(failure.error), {})
        return Outcome(True, json.loads(result.model_dump_json()), 200, {})

    def all(self, source):
        out = {'facade': self.facade(source)}
        for path in ('http', 'cli', 'mcp'):
            out[path] = self.paths.call(path, 'check', source=source, source_id='part.mir')
        return out


@pytest.fixture
def speed_app(tmp_path, monkeypatch):
    from tests.test_program_interface_parity import parity_app
    with parity_app(tmp_path, monkeypatch, 'stub') as w:
        yield w


def test_check_on_four_transports_equals_full_build(speed_app, tmp_path):
    paths = _CheckPaths(speed_app, tmp_path)
    for name in NEGATIVES:
        source = (STEPS / name).read_bytes()
        with counting_kernel_calls() as seen:
            results = paths.all(source)
            full = full_build(source)
        assert seen() == 0, name
        offline_err = None
        try:
            offline.check_source(source, 'part.mir')
        except api.InterfaceFailure as failure:
            offline_err = json.loads(failure.error.model_dump_json())
        for path, out in results.items():
            assert not out.ok, (name, path)
            assert from_envelope(out.body) == full, (name, path, out.body)
            assert out.body == offline_err, (name, path)
    for name in POSITIVES[::10]:
        source = (STEPS / name).read_bytes()
        results = paths.all(source)
        first = results['facade'].body
        for path, out in results.items():
            assert out.ok and out.body == first, (name, path)
            assert out.body['design_kind'] == 'construction' and out.body['kernel_calls'] == 0
