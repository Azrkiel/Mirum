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
