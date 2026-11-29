"""N2e-2: native equipment-bay conformance, mirroring every OCCT P04/P05 bay row against NativeBayAdapter.

Layering (as test_program_adapter_native_plate.py).
- Fake-binary rows (no kernel, no OCCT) always run: P05 description, GLB/STL, missing binary, SHA mismatch, deadline,
  cancellation, mock, backend mismatch, the claims pin, the native/OCCT disagreement table and the plate refusal.
- Real-binary rows need the pinned binary and the OCCT bay worker. They FAIL instead of skipping only when
  MIRUM_NATIVE_GATE_IMAGE=1 and MIRUM_NATIVE_REQUIRE_BINARY=1 (the gate image); elsewhere they skip. They are
  added below the fake rows.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engineering.equipment_bay import kernel_inputs
from engineering.language.semantic import compile_source
from engineering.program.adapters import adapter_for
from engineering.program.adapters.native_pin import NativePin
from engineering.program.kernel import ExecutionContext, NATIVE_CLAIMS, check_plan, plan_for
from engineering.program.planning import generator_candidates
from tests.bay_canned import BOM, NOMINAL, NATIVE, SEARCH, native_block, native_source, occt_output, rows
from tests.test_program_n1c2_adapter import FAKE, VERSION_LINE, kernel_enabled, write_cfg  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='ProcessRunner needs posix process groups')

STEP_BYTES = b'ISO-10303-21;FAKE-BAY-STEP'

BAY_BRANCH = '''
if args[:1] == ['bay']:
    import hashlib
    files = {}
    for a in args:
        if a.endswith('.json') and os.path.isfile(a):
            files[os.path.basename(a)] = open(a, 'rb').read().decode('latin1')
    record({'files': files})
    bay = cfg['bay']
    step_path = args[args.index('--step') + 1]
    step = bay.get('step_text', 'ISO-10303-21;FAKE-BAY-STEP').encode()
    report = {'schema': bay.get('schema', 'mirum_native_bay_report_v1'), 'outcome': bay.get('outcome', 'built'),
              'assembly_id': 'equipment-bay', 'rotation_deg': bay.get('rotation_deg', 90),
              'rotation_source': 'selected', 'search': bay['search'], 'bom': bay['bom'],
              'step': {'bytes': len(step), 'sha256': bay.get('step_sha', hashlib.sha256(step).hexdigest())},
              'native': bay['native'], 'diagnostics': bay.get('diagnostics', [])}
    if bay.get('stdout', 'normal') == 'normal':
        sys.stdout.write(json.dumps(report) + '\\n')
    else:
        sys.stdout.write('not json')
    if bay.get('step_mode', 'normal') == 'normal':
        open(step_path, 'wb').write(step)
    elif bay['step_mode'] == 'oversize':
        open(step_path, 'wb').write(b'S' * (600 * 1024))
    if cfg.get('sleep'):
        import time
        time.sleep(cfg['sleep'])
    sys.exit(cfg.get('exit', 0))
'''


def _script():
    import sys as _sys
    text = FAKE.replace('{python}', _sys.executable).replace('{{', '{').replace('}}', '}')
    marker = "record()\nplan = json.load"
    assert text.count(marker) == 1
    return text.replace(marker, BAY_BRANCH + marker)


def make_fake_bay(directory: Path, bay=None, **cfg):
    """A fake mirum-native with `version`, `plate` (for the probe) and `bay`; returns (binary, pin)."""
    directory.mkdir(mode=0o755, exist_ok=True)
    os.chmod(directory, 0o755)
    binary = directory / 'mirum-native'
    binary.write_text(_script())
    os.chmod(binary, 0o755)
    config = dict(search=SEARCH, bom=BOM, native=native_block())
    config.update(bay or {})
    write_cfg(directory, bay=config, **cfg)
    sha = hashlib.sha256(binary.read_bytes()).hexdigest()
    return binary, NativePin(sha256=sha, commit=VERSION_LINE['commit'], version='0.1.0')


def bay_adapter(binary, pin):
    from engineering.program.adapters.native_bay import NativeBayAdapter
    return NativeBayAdapter(binary=str(binary), pin=pin)


def run(coro):
    return asyncio.run(coro)


def ctx(deadline_s=30.0):
    return ExecutionContext(deadline_s=deadline_s, max_artifact_bytes=1024 ** 2, workspace='n2e2-bay')


def plan_of(source=None, backend=NATIVE, exports=('step',)):
    source = (native_source() if backend == NATIVE else NOMINAL) if source is None else source
    candidate = generator_candidates(compile_source(source).brief_content)[0]
    return plan_for('equipment_bay', '1.0.0', backend, candidate, exports)


@pytest.fixture()
def fake_occt(monkeypatch):
    """The OCCT bay worker replaced by an in-process fake. `state` lets a row change what OCCT measures."""
    import engineering.equipment_bay_adapter as eba
    state = SimpleNamespace(calls=[], kwargs={})

    async def worker(python, operation, spec, *, step=None, seconds=30):
        state.calls.append((operation, dict(spec), step))
        assert operation == 'inspect' and step is not None
        return occt_output(step, **state.kwargs)

    monkeypatch.setattr(eba, 'worker', worker)
    return state


# ============================================================ fake-binary rows (always run)

def test_native_claims_pin_and_every_completed_result_is_geometry_checks_only(tmp_path, fake_occt):
    assert dict(NATIVE_CLAIMS) == {'editable_plate@1.0.0': 'geometry_checks_only',
                                   'equipment_bay@1.0.0': 'geometry_checks_only'}
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.outcome == 'completed'
    assert built.result.claim_scope == NATIVE_CLAIMS['equipment_bay@1.0.0']
    from engineering.equipment_bay_adapter import CLAIM_SCOPE
    assert built.result.claim_scope == CLAIM_SCOPE  # equal to the OCCT bay's own constant


def test_p05_description_declares_representations_exports_and_tolerances(tmp_path):
    binary, pin = make_fake_bay(tmp_path / 'b')
    d = bay_adapter(binary, pin).describe()
    assert (d.backend, d.mode, d.representations, d.export_formats) == (NATIVE, 'native', ('brep', 'report'), ('step',))
    assert d.capabilities == ('editable_plate@1.0.0', 'equipment_bay@1.0.0')
    by = {t.name: t for t in d.tolerances}
    assert (by['native_length'].value, by['native_length'].unit) == (1e-6, 'mm')
    assert (by['alignment'].value, by['alignment'].unit, by['alignment'].source) == (
        0.05, 'mm', 'equipment-bay digital mounting criterion')
    from engineering.program.adapters.native_bay import ADAPTER_VERSION
    assert d.adapter_version == ADAPTER_VERSION != 'mirum-native-plate-0.1.0'


@pytest.mark.parametrize('fmt', ['glb', 'stl'])
def test_glb_and_stl_are_unsupported_and_never_converted(tmp_path, fake_occt, fmt):
    binary, pin = make_fake_bay(tmp_path / 'b')
    adapter = bay_adapter(binary, pin)
    built = run(adapter.build(plan_of(exports=(fmt,)), ctx()))
    assert built.result.outcome == 'unsupported' and 'export_not_supported' in built.result.reasons
    assert built.artifacts == () and not (binary.parent / 'record-bay.json').exists()
    (step,) = run(adapter.build(plan_of(), ctx())).artifacts
    fake_artifact = SimpleNamespace(ref=step.ref.model_copy(update={'format': fmt}), data=step.data)
    assert run(adapter.inspect(fake_artifact, plan_of())).outcome == 'unsupported'
    assert adapter.export(step, fmt).outcome == 'unsupported'


def test_missing_binary_is_runtime_missing_and_sha_mismatch_is_probe_failed(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b')
    missing = bay_adapter(tmp_path / 'b' / 'nope', pin)
    assert run(missing.probe()).reasons == ('runtime_missing',)
    built = run(missing.build(plan_of(), ctx()))
    assert (built.result.outcome, built.result.reasons) == ('unavailable', ('runtime_missing',))
    bad = NativePin(sha256='0' * 64, commit=pin.commit, version=pin.version)
    assert run(bay_adapter(binary, bad).probe()).reasons == ('probe_failed',)
    built = run(bay_adapter(binary, bad).build(plan_of(), ctx()))
    assert (built.result.outcome, built.result.reasons) == ('unavailable', ('probe_failed',))
    assert fake_occt.calls == []  # no OCCT fallback: the OCCT worker was never asked to build or measure


def test_the_kernel_flag_off_is_runtime_missing(tmp_path, monkeypatch, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b')
    monkeypatch.delenv('MIRUM_NATIVE_KERNEL')
    assert run(bay_adapter(binary, pin).probe()).reasons == ('runtime_missing',)


def test_deadline_is_deadline_exceeded(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', sleep=5)
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx(deadline_s=2.0)))
    assert (built.result.outcome, built.result.reasons) == ('unavailable', ('deadline_exceeded',))


def test_cancellation_stops_the_build(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', sleep=20)
    adapter = bay_adapter(binary, pin)

    async def go():
        task = asyncio.create_task(adapter.build(plan_of(), ctx(deadline_s=30)))
        await asyncio.sleep(1.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(go())


def test_mock_adapter_cannot_build_or_complete():
    adapter = adapter_for(NATIVE, mode='mock')
    assert adapter.mode == 'mock' and run(adapter.probe()).reasons == ('mock_backend',)
    # Security review of PR #160, LOW 2: the mock must never complete a native bay build.
    built = run(adapter.build(plan_of(), ctx()))
    assert built.result.outcome != 'completed' and built.artifacts == ()


def test_measure_bay_refuses_a_plan_the_adapter_does_not_support(tmp_path, fake_occt):
    # Security review of PR #160, LOW 1: the supports() guard in measure_bay had no test.
    from engineering.service import EngineeringUnavailable
    binary, pin = make_fake_bay(tmp_path / 'b')
    with pytest.raises(EngineeringUnavailable):
        run(bay_adapter(binary, pin).measure_bay(b'ISO-10303-21;', plan_of(backend='occt')))
    assert fake_occt.calls == []


def test_the_bay_adapter_refuses_the_plate_and_other_capabilities(tmp_path, fake_occt):
    from engineering.program.planning import _program_candidates
    FIX = Path(__file__).resolve().parents[1] / 'engineering' / 'fixtures'
    binary, pin = make_fake_bay(tmp_path / 'b')
    for capability, directory in (('editable_plate', 'editable_plate'), ('thermal_bar', 'thermal'),
                                  ('rectangular_cantilever', 'structural')):
        compiled_ = compile_source(sorted((FIX / directory).glob('*.mir'))[0].read_bytes())
        candidate_ = (_program_candidates(compiled_.brief_content)[0] if capability == 'rectangular_cantilever'
                      else generator_candidates(compiled_.brief_content)[0])
        plan = plan_for(capability, '1.0.0', NATIVE, candidate_, ('step',))
        decision = bay_adapter(binary, pin).supports(plan)
        assert not decision.supported and decision.reasons == ('capability_not_supported_by_backend',), capability
        built = run(bay_adapter(binary, pin).build(plan, ctx()))
        assert built.result.outcome == 'unsupported'
    assert not (binary.parent / 'record-version.json').exists()  # refused before the binary was ever started


def test_a_forged_capability_option_cannot_widen_the_bay_adapter(tmp_path):
    from engineering.program.adapters.native_bay import NativeBayAdapter
    from engineering.program.adapters.native import NativePlateAdapter
    binary, pin = make_fake_bay(tmp_path / 'b')
    plate_plan = plan_for('editable_plate', '1.0.0', NATIVE, generator_candidates(compile_source(
        (Path(__file__).resolve().parents[1] / 'engineering' / 'fixtures' / 'editable_plate' / 'edge.mir')
        .read_bytes().replace(b'backend = "occt"', b'backend = "mirum-native"')).brief_content)[0], ('step',))
    for capability in ('editable_plate', 'anything'):
        assert not NativeBayAdapter(binary=str(binary), pin=pin, capability=capability).supports(plate_plan).supported
    assert not NativePlateAdapter(binary=str(binary), pin=pin).supports(plan_of()).supported  # H1 stays


def test_native_plan_to_occt_and_occt_plan_to_native_are_backend_mismatch(tmp_path):
    from engineering.equipment_bay_adapter import describe
    binary, pin = make_fake_bay(tmp_path / 'b')
    assert bay_adapter(binary, pin).supports(plan_of(backend='occt')).reasons == ('backend_mismatch',)
    assert check_plan(describe(), plan_of()).reasons == ('backend_mismatch',)
    from engineering.program.adapters.occt import OcctAdapter
    assert OcctAdapter(capability='equipment_bay').supports(plan_of()).reasons == ('backend_mismatch',)


def test_a_missing_binary_never_constructs_the_occt_adapter(tmp_path, monkeypatch, fake_occt):
    from engineering.program.adapters import occt

    def boom(*args, **kwargs):
        raise AssertionError('the native bay adapter must never construct the OCCT adapter')

    monkeypatch.setattr(occt.OcctAdapter, '__init__', boom)
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(tmp_path / 'b' / 'nope', pin).build(plan_of(), ctx()))
    assert built.result.reasons == ('runtime_missing',)
    source = (Path(__file__).resolve().parents[1] / 'engineering' / 'program' / 'adapters' / 'native_bay.py').read_text()
    assert 'import OcctAdapter' not in source and 'adapters.occt' not in source and 'from .occt' not in source


# ---------------------------------------------------------------- build behaviour

def test_build_completes_runs_bay_with_limits_and_remeasures_with_occt(tmp_path, monkeypatch, fake_occt):
    import process_runner
    made = []
    original = process_runner.ProcessRunner

    class Spy(original):
        def __init__(self, *args, **kwargs):
            made.append(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(process_runner, 'ProcessRunner', Spy)
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx(deadline_s=120.0)))
    assert built.result.outcome == 'completed' and built.result.domain_outcome == 'accepted'
    assert built.result.backend == NATIVE and built.result.mode == 'native'
    from engineering.program.adapters.native_bay import ADAPTER_VERSION
    assert built.result.adapter_version == ADAPTER_VERSION
    (step,) = built.artifacts
    assert step.data == STEP_BYTES and step.ref.sha256 == hashlib.sha256(STEP_BYTES).hexdigest()
    # the native kernel ran with 256 MB and at most 30 s, and the OCCT worker measured the native STEP
    bay_runs = [kw for kw in made if kw.get('memory_mb') == 256]
    assert bay_runs and all(kw['timeout'] <= 30 for kw in bay_runs), made
    assert [(op, step_) for op, _spec, step_ in fake_occt.calls] == [('inspect', STEP_BYTES)]
    assert {a for a in built.evaluation['artifacts']} == {'generator-body.step', 'generator-bom.json',
                                                           'generator-report.json'}
    names = {m.name for m in built.result.measurements}
    assert {'bay.length', 'bay.width', 'bay.max_offset'} <= names


def test_the_kernel_gets_the_exact_design_bytes_lang_c_and_no_forced_rotation(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b')
    plan = plan_of()
    run(bay_adapter(binary, pin).build(plan, ctx()))
    record = json.loads((binary.parent / 'record-bay.json').read_text())
    design, supplier = kernel_inputs(plan.candidate.content.specification)
    assert supplier is None
    assert record['env']['LANG'] == 'C'
    assert '--rotation' not in record['argv'] and '--substitution' not in record['argv']
    assert list(record['files'].values()) == [design.decode('latin1')]


def test_the_supplier_bytes_go_to_the_kernel_with_the_substitution_flag(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b')
    plan = plan_of(native_source(NOMINAL.replace(b'"nominal"', b'"supplier-shifted"')))
    run(bay_adapter(binary, pin).build(plan, ctx()))
    record = json.loads((binary.parent / 'record-bay.json').read_text())
    design, supplier = kernel_inputs(plan.candidate.content.specification)
    assert supplier is not None and '--substitution' in record['argv']
    assert sorted(record['files'].values()) == sorted([design.decode('latin1'), supplier.decode('latin1')])


@pytest.mark.parametrize('bay', [
    {'schema': 'mirum_native_bay_report_v0'}, {'outcome': 'fail'}, {'diagnostics': [{'code': 'x'}]},
    {'step_sha': '0' * 64}, {'stdout': 'garbage'}, {'step_mode': 'oversize'},
])
def test_an_invalid_native_report_or_step_is_unavailable_and_publishes_nothing(tmp_path, fake_occt, bay):
    binary, pin = make_fake_bay(tmp_path / 'b', bay)
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.outcome == 'unavailable' and built.artifacts == ()
    assert built.result.reasons[0] in ('evidence_invalid', 'native_failed')


def test_a_native_nonzero_exit_is_native_failed(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', exit=1)
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert (built.result.outcome, built.result.reasons) == ('unavailable', ('native_failed',))
    assert fake_occt.calls == []


def test_an_occt_worker_failure_is_unavailable_never_a_native_self_verdict(tmp_path, monkeypatch):
    import engineering.equipment_bay_adapter as eba
    from engineering.service import EngineeringUnavailable

    async def worker(*args, **kwargs):
        raise EngineeringUnavailable('down')

    monkeypatch.setattr(eba, 'worker', worker)
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert (built.result.outcome, built.result.reasons) == ('unavailable', ('native_failed',))
    assert built.artifacts == ()


# ---------------------------------------------------------------- native/OCCT disagreement

def _bump(value, factor):
    return value * (1 + factor)


def _search_with(path_value):
    search = copy.deepcopy(SEARCH)
    search['candidates'][0]['predicted_envelope_mm'][0] = path_value
    return search


def _disagreements(built):
    return [d for d in built.evaluation['report']['diagnostics'] if d.get('code') == 'native_disagreement']


def _assert_rejected(built, field):
    assert built.result.outcome == 'completed' and built.result.domain_outcome == 'rejected'
    assert built.artifacts == () and built.result.artifacts == ()
    assert [d['field'] for d in _disagreements(built)] == [field], _disagreements(built)
    assert built.evaluation['report']['outcome'] == 'fail'


def test_an_agreeing_native_and_occt_build_is_accepted_without_disagreements(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.domain_outcome == 'accepted' and _disagreements(built) == []


def test_a_last_bit_float_difference_in_search_is_accepted(tmp_path, fake_occt):
    # CPython 3.10 (Mirum) and 3.12 (the kernel) differ by one ulp in math.dist on rare pairs.
    binary, pin = make_fake_bay(tmp_path / 'b', dict(search=_search_with(math.nextafter(480.0, 1e9))))
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.domain_outcome == 'accepted' and _disagreements(built) == []


def test_a_1e_9_float_difference_in_search_is_rejected(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', dict(search=_search_with(_bump(480.0, 1e-9))))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'search')


@pytest.mark.parametrize('mutate', [
    lambda s: s.update(selected_rotation_deg=0),  # a non-float
    lambda s: s['candidates'][0].update(feasible=False),  # a bool
    lambda s: s.update(outcome='infeasible'),  # a string
    lambda s: s['candidates'].pop(),  # a shorter list
    lambda s: s.update(extra=1),  # an extra key
    lambda s: s.update(module_count=10.0),  # an int that became a float
    lambda s: s['bay_allowance_mm'].__setitem__(0, 560),  # a float that became an int
])
def test_any_other_search_difference_is_rejected_exactly(tmp_path, fake_occt, mutate):
    search = copy.deepcopy(SEARCH)
    mutate(search)
    binary, pin = make_fake_bay(tmp_path / 'b', dict(search=search))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'search')


def test_a_bom_difference_is_rejected_exactly(tmp_path, fake_occt):
    bom = copy.deepcopy(BOM)
    bom['items'][0]['quantity'] = 11
    binary, pin = make_fake_bay(tmp_path / 'b', dict(bom=bom))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'bom')


def test_an_envelope_difference_over_1e_6_mm_is_rejected_and_under_it_accepted(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', dict(native=native_block(envelope=(480.0 + 5e-6, 250.0))))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'envelope_mm')
    binary, pin = make_fake_bay(tmp_path / 'c', dict(native=native_block(envelope=(480.0 + 5e-8, 250.0))))
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.domain_outcome == 'accepted'


@pytest.mark.parametrize('bad', [math.nan, math.inf, -math.inf])
def test_a_non_finite_occt_envelope_is_a_disagreement(tmp_path, fake_occt, bad):
    # Security review of PR #160, LOW 1: abs(nan - x) > tol is False, so a NaN OCCT envelope must never
    # compare as agreeing. The OCCT evidence check refuses it first (evidence_invalid); the finite guard in
    # _disagreements is defence in depth behind it. Either way nothing is accepted or published.
    fake_occt.kwargs = dict(envelope=(bad, 250.0))
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.outcome == 'unavailable' and built.result.reasons == ('evidence_invalid',)
    assert built.result.domain_outcome is None and built.artifacts == () and built.result.artifacts == ()


def test_an_offset_difference_over_1e_6_mm_is_rejected_and_under_it_accepted(tmp_path, fake_occt):
    bumped = rows()
    bumped[3]['offset_mm'] = 5e-6
    binary, pin = make_fake_bay(tmp_path / 'b', dict(native=native_block(correspondences=bumped)))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'offset_mm')
    small = rows()
    small[3]['offset_mm'] = 5e-8
    binary, pin = make_fake_bay(tmp_path / 'c', dict(native=native_block(correspondences=small)))
    assert run(bay_adapter(binary, pin).build(plan_of(), ctx())).result.domain_outcome == 'accepted'


def test_a_missing_or_extra_correspondence_is_a_disagreement(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', dict(native=native_block(correspondences=rows()[:-1])))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'offset_mm')


def test_the_native_rotation_must_be_the_one_python_selects(tmp_path, fake_occt):
    binary, pin = make_fake_bay(tmp_path / 'b', dict(rotation_deg=0))
    _assert_rejected(run(bay_adapter(binary, pin).build(plan_of(), ctx())), 'rotation_deg')


def test_a_native_report_with_a_non_finite_or_malformed_native_block_is_unavailable(tmp_path, fake_occt):
    block = native_block()
    block['envelope']['measured_mm'] = ['x', 250.0]
    binary, pin = make_fake_bay(tmp_path / 'b', dict(native=block))
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.outcome == 'unavailable' and built.result.reasons == ('evidence_invalid',)


def test_native_disagreement_makes_the_published_evidence_rejected_end_to_end(tmp_path, fake_occt):
    # The OCCT oracle says the bay is 580 x 210 (does not fit); the native kernel claims 480 x 250 (fits).
    fake_occt.kwargs = dict(envelope=(580.0, 210.0))
    binary, pin = make_fake_bay(tmp_path / 'b')
    built = run(bay_adapter(binary, pin).build(plan_of(), ctx()))
    assert built.result.domain_outcome == 'rejected' and built.artifacts == ()
    assert 'envelope_mm' in [d['field'] for d in _disagreements(built)]


# ============================================================ real-binary rows

GATE = os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1' and os.environ.get('MIRUM_NATIVE_REQUIRE_BINARY') == '1'
BIN = os.environ.get('MIRUM_NATIVE_BIN') or os.environ.get('MIRUM_N1C2_REAL_BIN') or (
    '/opt/mirum-native/bin/mirum-native' if GATE else None)
OCCT_PYTHON = (os.environ.get('MIRUM_NATIVE_OCCT_PYTHON') or os.environ.get('MIRUM_N1C2_OCCT_PYTHON')
               or sys.executable)

# Design 6.6, typed from the study table and the analytic layout arithmetic. Never from native output.
# (id, width, module_count, preferred angle deg, supplier, rotation built, state, envelope mm, envelope outcome,
#  mounting pass, mounting fail, max offset)
SIX = [
    ('row1-fits-0deg', '260 mm', 8, 0, 'nominal', 0, 'accepted', [470.0, 210.0], 'pass', 32, 0, 0.0),
    ('row2-both-infeasible-0deg', '200 mm', 10, 0, 'nominal', 0, 'rejected', [580.0, 210.0], 'fail', 40, 0, 0.0),
    ('row3-fits-90deg', '260 mm', 10, 90, 'nominal', 90, 'accepted', [480.0, 250.0], 'pass', 40, 0, 0.0),
    ('row4-12-0deg-infeasible', '260 mm', 12, 0, 'nominal', 0, 'rejected', [690.0, 210.0], 'fail', 48, 0, 0.0),
    ('row5-12-90deg-infeasible', '260 mm', 12, 90, 'nominal', 90, 'rejected', [570.0, 250.0], 'fail', 48, 0, 0.0),
    ('row6-supplier-shifted', '260 mm', 10, 90, 'supplier-shifted', 90, 'rejected', [480.0, 250.0], 'pass', 36, 4, 2.0),
]


def six_source(width, count, angle, supplier, backend=NATIVE):
    text = (NOMINAL.replace(b'width = 260 mm', f'width = {width}'.encode())
            .replace(b'module_count = 10', f'module_count = {count}'.encode())
            .replace(b'preferred_angle = 0 deg', f'preferred_angle = {angle} deg'.encode())
            .replace(b'"nominal"', f'"{supplier}"'.encode()))
    assert text.count(b'backend = "occt"') == 1
    return text if backend == 'occt' else native_source(text)


def _unavailable(why):
    if GATE:
        pytest.fail(f'MIRUM_NATIVE_GATE_IMAGE=1 but {why}')
    pytest.skip(why)


def _require_real():
    import subprocess
    from engineering.program.adapters.native_pin import PIN
    if not BIN or not os.path.isfile(BIN):
        _unavailable('the pinned mirum-native binary is missing (set MIRUM_NATIVE_BIN)')
    if hashlib.sha256(Path(BIN).read_bytes()).hexdigest() != PIN.sha256:
        pytest.fail('MIRUM_NATIVE_BIN does not match the pinned SHA-256')
    if subprocess.run([OCCT_PYTHON, '-c', 'import cadquery'], capture_output=True).returncode:
        _unavailable('CadQuery is not importable (set MIRUM_NATIVE_OCCT_PYTHON)')


@pytest.fixture(scope='module')
def real():
    """The pinned binary, the OCCT bay worker, and the six builds on both backends (built once)."""
    _require_real()
    patch = pytest.MonkeyPatch()
    patch.setenv('MIRUM_NATIVE_KERNEL', '1')
    patch.delenv('MIRUM_NATIVE_BIN', raising=False)
    from engineering.program.adapters.native_bay import NativeBayAdapter
    from engineering.program.adapters.occt import OcctAdapter
    native = NativeBayAdapter(binary=BIN, python=OCCT_PYTHON)
    occt = OcctAdapter(capability='equipment_bay', python=OCCT_PYTHON)
    context = ExecutionContext(deadline_s=120, max_artifact_bytes=1024 ** 2, workspace='n2e2-bay-conformance')
    out = SimpleNamespace(native=native, occt=occt, ctx=context)
    assert run(native.probe()).available
    cache = {}

    def build(name):
        """The native build, the OCCT oracle build and the native plan of one row, built on first use."""
        if name not in cache:
            _id, width, count, angle, supplier, *_ = next(row for row in SIX if row[0] == name)
            native_plan = plan_of(six_source(width, count, angle, supplier))
            occt_plan = plan_of(six_source(width, count, angle, supplier, 'occt'), backend='occt')
            cache[name] = (run(native.build(native_plan, context)), run(occt.build(occt_plan, context)), native_plan)
        return cache[name]

    out.build = build
    yield out
    patch.undo()


def _failing(report):
    return {(r['occurrence_id'], r['module_hole_id'])
            for r in report['mounting']['correspondences'] if r['outcome'] == 'fail'}


def _offsets(report):
    return {(r['occurrence_id'], r['module_hole_id']): r['offset_mm'] for r in report['mounting']['correspondences']}


@pytest.mark.parametrize('row', SIX, ids=[r[0] for r in SIX])
def test_six_product_outcomes_through_the_native_adapter_and_the_occt_oracle(real, row):
    name, _width, _count, _angle, _supplier, rotation, state, envelope, env_outcome, n_pass, n_fail, offset = row
    native, occt, _plan = real.build(name)
    for built in (native, occt):
        assert built.result.outcome == 'completed' and built.result.claim_scope == 'geometry_checks_only'
        assert built.result.domain_outcome == state, (name, built.result.domain_outcome)
        report = built.evaluation['report']
        assert report['envelope']['measured_mm'] == envelope and report['envelope']['outcome'] == env_outcome
        assert report['mounting']['counts'] == {'pass': n_pass, 'fail': n_fail, 'unresolved': 0}
        from engineering.equipment_bay import selected_rotation
        assert selected_rotation(report['search']) == rotation
        assert max(v for v in _offsets(report).values() if v is not None) == offset
        assert report['diagnostics'] == []
        assert (built.artifacts != ()) == (state == 'accepted')
    assert native.result.backend == NATIVE and occt.result.backend == 'occt'
    assert native.result.adapter_version != occt.result.adapter_version
    n_report, o_report = native.evaluation['report'], occt.evaluation['report']
    # the two builds agree: the failing bores (module-01 h1..h4 only for the shifted row), offsets, search, BOM
    assert _failing(n_report) == _failing(o_report)
    assert _failing(n_report) == ({('module-01', f'h{i}') for i in (1, 2, 3, 4)} if n_fail else set())
    for key, expected in _offsets(o_report).items():
        assert abs(_offsets(n_report)[key] - expected) <= 1e-6
    assert n_report['search'] == o_report['search']
    assert native.evaluation['outcome'] == occt.evaluation['outcome']
    if state == 'accepted':
        assert (native.evaluation['artifacts']['generator-bom.json']
                == occt.evaluation['artifacts']['generator-bom.json'])
    from engineering.program.kernel import NATIVE_CLAIMS
    assert native.result.claim_scope == NATIVE_CLAIMS['equipment_bay@1.0.0']


def test_the_real_probe_reports_the_pinned_versions(real):
    from engineering.program.adapters.native_pin import PIN
    probe = run(real.native.probe())
    assert probe.available and [v.version for v in probe.native_versions] == [PIN.version, PIN.commit, PIN.sha256]
    assert PIN.protocol == 'mirum_native_v2'


# ---------------------------------------------------------------- the delivered verifier, real STEP and real OCCT

def _delivered(real, row):
    """Verify the native STEP of a six-row build through the real OCCT bay worker; returns (record, measured)."""
    import engineering.equipment_bay_adapter as eba
    from engineering.program.adapters.occt import OcctAdapter
    from tests.test_program_n2e2_delivered_bay import World
    name, width, count, angle, supplier, *_ = row
    plan = plan_of(six_source(width, count, angle, supplier))
    spec = dict(plan.candidate.content.specification)
    step = run(real.native._native_bay(real.native._path(), spec, 60))[1]
    output = run(eba.worker(OCCT_PYTHON, 'inspect', spec, step=step))
    world = World(NATIVE, step=step, output=output, source=six_source(width, count, angle, supplier))
    measured = []

    class Proxy(OcctAdapter):
        async def measure_bay(self, step_, plan_):
            result = await super().measure_bay(step_, plan_)
            measured.append(result)
            return result

    adapter = Proxy(capability='equipment_bay', python=OCCT_PYTHON)
    verifier = world.verifier(adapter)
    verifier.timeout_s = 120  # the real OCCT worker needs more than the stub's 5 s
    record = asyncio.run(verifier.verify(world.revision, world.ir))
    return record, measured


def test_the_delivered_verifier_verifies_the_native_nominal_step(real):
    record, measured = _delivered(real, SIX[2])
    assert record.verdict == 'verified', (record.verdict, record.reasons)
    assert record.claim_scope == 'geometry_checks_only'
    assert [c.check_id for c in record.checks] == ['bay.bay_envelope', 'bay.mounting_alignment',
                                                   'bay.occurrence_binding']
    assert len(measured) == 1 and measured[0]['report']['mounting']['counts']['pass'] == 40


def test_the_delivered_verifier_fails_the_native_shifted_step_with_four_module_01_rows(real):
    record, measured = _delivered(real, SIX[5])
    assert record.verdict == 'failed', (record.verdict, record.reasons)
    assert {c.check_id for c in record.checks if c.state == 'failed'} == {'bay.mounting_alignment'}
    failing = [r for r in measured[0]['report']['mounting']['correspondences'] if r['outcome'] == 'fail']
    assert len(failing) == 4 and {r['occurrence_id'] for r in failing} == {'module-01'}
    assert {r['offset_mm'] for r in failing} == {2.0}


def test_an_old_3501017_native_plate_lock_still_verifies_with_the_new_binary(real):
    from engineering.editable_plate_adapter import REPORT as PLATE_REPORT, STEP as PLATE_STEP
    from engineering.program.adapters.native import NativePlateAdapter
    from engineering.program.adapters.native_pin import VERIFIABLE_PINS
    from engineering.program.adapters.occt import OcctAdapter
    from engineering.program.kernel import NativeVersion
    from tests.test_program_n1c3_delivered import World as PlateWorld
    old = VERIFIABLE_PINS[0]
    assert (old.commit, old.version) == ('3501017b40c07b77d9cd48c0e7c1dcee744fd5fb', '0.1.0')
    versions = (NativeVersion(name='mirum-native', version=old.version),
                NativeVersion(name='mirum-native-commit', version=old.commit),
                NativeVersion(name='mirum-native-sha256', version=old.sha256))
    world = PlateWorld(NATIVE, b'placeholder', versions=versions)
    plan = plan_for('editable_plate', '1.0.0', NATIVE, world.candidate, ('step',))
    built = run(NativePlateAdapter(binary=BIN, python=OCCT_PYTHON).build(plan, real.ctx))
    assert built.result.outcome == 'completed' and built.result.domain_outcome == 'accepted'
    world.blobs = {PLATE_STEP: built.evaluation['artifacts'][PLATE_STEP],
                   PLATE_REPORT: built.evaluation['artifacts'][PLATE_REPORT]}
    verifier = world.verifier()
    verifier.timeout_s = 120  # the real OCCT worker needs more than the stub's 5 s
    verifier.adapter_factory = lambda backend, **options: OcctAdapter(capability='editable_plate',
                                                                      python=OCCT_PYTHON)
    record = asyncio.run(verifier.verify(world.revision, world.ir))
    assert record.verdict == 'verified', (record.verdict, record.reasons)
    assert [v.version for v in record.native_versions] == [old.version, old.commit, old.sha256]


# ---------------------------------------------------------------- the three HTTP rows, backend = mirum-native

NATIVE_SOURCE = native_source()
CLIENT = 'bay-review'  # the helpers imported from test_program_equipment_bay_native use this client identity


@pytest.fixture()
def native_app_env(monkeypatch):
    _require_real()
    monkeypatch.setenv('MIRUM_NATIVE_KERNEL', '1')
    monkeypatch.setenv('MIRUM_NATIVE_BIN', BIN)
    monkeypatch.setenv('MIRUM_NATIVE_OCCT_PYTHON', OCCT_PYTHON)


def test_native_bay_promote_reject_and_preserve_immutable_package(tmp_path, monkeypatch, native_app_env):
    from engineering.program.client import ProgramClient
    from engineering.program.replay import capture, replay
    from tests.test_program_equipment_bay_native import export, review, run as run_job, stage
    from tests.test_program_interface_parity import BASE, TOKEN, V1, bridge, http_headers, parity_app
    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        headers = http_headers(CLIENT)
        created = w.c.post(f'{V1}/programs', headers=headers)
        assert created.status_code == 201, created.text
        program = created.json()['program_id']
        staged = stage(w, program, NATIVE_SOURCE)
        assert staged.status_code == 201, staged.text
        rid = review(w, staged)
        published = run_job(w, rid)
        assert published['state'] == 'published', published
        evidence = w.c.get(f'{V1}/revisions/{rid}/evidence', headers=headers).json()['evidence']
        assert evidence['verdict'] == 'verified', evidence
        step = export(w, rid, 'generator-body-step')
        assert evidence['step_sha256'] == hashlib.sha256(step).hexdigest()
        bom = export(w, rid, 'generator-bom')
        assert sorted(item['quantity'] for item in json.loads(bom)['items']) == [1, 10]
        report = json.loads(export(w, rid, 'generator-report'))
        assert report['search']['selected_rotation_deg'] == 90
        assert report['envelope']['measured_mm'] == [480.0, 250.0]
        assert report['mounting']['counts']['pass'] == 40
        client = ProgramClient(BASE, token=TOKEN, transport=bridge(w, CLIENT))
        package = capture(client, rid)
        assert 'generator-bom.json' in replay(package)['verified_files']
        with pytest.raises(ValueError):
            replay(package[:len(package) // 2])
        guard = published['fixed_requirements_sha256']
        change = stage(w, program, NATIVE_SOURCE.replace(b'560 mm', b'561 mm'), rid, guard)
        assert change.status_code == 409 and change.json()['code'] == 'requirements_changed'
        shifted = stage(w, program, NATIVE_SOURCE.replace(b'"nominal"', b'"supplier-shifted"'), rid, guard)
        assert shifted.status_code == 201, shifted.text
        failed_id = review(w, shifted)
        rejected = run_job(w, failed_id)
        assert rejected['state'] == 'rejected', rejected
        bad_report = json.loads(export(w, failed_id, 'generator-report'))
        failures = [row for row in bad_report['mounting']['correspondences'] if row['outcome'] == 'fail']
        assert len(failures) == 4
        assert {(row['occurrence_id'], row['offset_mm']) for row in failures} == {('module-01', 2.0)}
        assert bad_report['envelope']['outcome'] == 'pass'
        assert stage(w, program, NATIVE_SOURCE).status_code == 409
        assert export(w, rid, 'generator-body-step') == step
        assert export(w, rid, 'generator-bom') == bom
        history = w.c.get(f'{V1}/programs/{program}/history', headers=headers).json()
        assert history['head_revision_id'] == rid


def test_native_bay_unit_equivalence_through_adapter(tmp_path, monkeypatch, native_app_env):
    from tests.test_program_equipment_bay_native import export, review, run as run_job, stage
    from tests.test_program_interface_parity import V1, http_headers, parity_app
    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        measured = []
        for value in (b'1 m', b'1000 mm'):
            program = w.c.post(f'{V1}/programs', headers=http_headers(CLIENT)).json()['program_id']
            staged = stage(w, program, NATIVE_SOURCE.replace(b'560 mm', value))
            assert staged.status_code == 201, staged.text
            rid = review(w, staged)
            published = run_job(w, rid)
            assert published['state'] == 'published'
            report = json.loads(export(w, rid, 'generator-report'))
            assert report['envelope']['allowance_mm'][0] == 1000
            measured.append(report['envelope']['measured_mm'])
        assert measured == [[580, 210], [580, 210]]
        rotated = NATIVE_SOURCE.replace(b'560 mm', b'1000 mm').replace(b'= 0 deg', b'= 90 deg')
        guard = published['fixed_requirements_sha256']
        candidate = stage(w, program, rotated, rid, guard)
        assert candidate.status_code == 201, candidate.text
        rotated_id = review(w, candidate)
        new_head = run_job(w, rotated_id)
        assert new_head['state'] == 'published' and new_head['is_current']
        assert new_head['fixed_requirements_sha256'] == guard
        new_report = json.loads(export(w, rotated_id, 'generator-report'))
        assert new_report['envelope']['measured_mm'] == [480, 250]


def test_native_bay_interrupted_link_recovers_and_retry_preserves_artifacts(tmp_path, monkeypatch, native_app_env):
    from tests.test_program_equipment_bay_native import export, review, run as run_job, stage
    from tests.test_program_interface_parity import V1, http_headers, parity_app

    def interrupt(seam):
        if seam == 'after_link_before_start':
            raise RuntimeError('simulated process interruption after the durable job link')

    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        headers = http_headers(CLIENT)
        pid = w.c.post(f'{V1}/programs', headers=headers).json()['program_id']
        head = review(w, stage(w, pid, NATIVE_SOURCE))
        assert run_job(w, head)['state'] == 'published'
        step, bom = export(w, head, 'generator-body-step'), export(w, head, 'generator-bom')
        pending = review(w, stage(w, pid, NATIVE_SOURCE, head))
        monkeypatch.setattr(w.service, '_crash_point', interrupt)
        response = w.c.post(f'{V1}/revisions/{pending}/run', headers=headers)
        assert response.status_code == 503
        assert w.c.get(f'{V1}/programs/{pid}', headers=headers).json()['head_revision_id'] == head

    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        headers = http_headers(CLIENT)
        recovered = w.c.get(f'{V1}/revisions/{pending}', headers=headers).json()['revision']
        assert recovered['state'] == 'cancelled'
        assert export(w, head, 'generator-body-step') == step
        assert export(w, head, 'generator-bom') == bom
        rebuilt = w.c.post(f'{V1}/revisions/{pending}/rebuild',
                           headers={**headers, 'X-Mirum-Expected-Parent': head})
        assert rebuilt.status_code == 200, rebuilt.text
        revision = rebuilt.json()['revision']
        fields = compile_source(NATIVE_SOURCE).brief_content.review_fields
        retry = review(w, rebuilt, fields)
        assert revision['kind'] == 'rebuild'
        assert run_job(w, retry)['state'] == 'published'
        assert export(w, head, 'generator-body-step') == step
        assert export(w, head, 'generator-bom') == bom
