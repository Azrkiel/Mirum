"""N2e-2 step 4: equipment_bay_adapter.build_result takes backend, adapter_version, claim_scope and measurements.

The OCCT call stays byte-identical: the defaults reproduce the previous hard-coded values, and the report bytes,
artifacts and evaluation do not depend on the new parameters.
"""
from __future__ import annotations

from base64 import b64encode

import pytest

from engineering.equipment_bay import KERNEL_REVISION
from engineering.equipment_bay_adapter import BOM, REPORT, STEP, build_result
from engineering.language.semantic import compile_source
from engineering.program.kernel import ExecutionContext, Measurement, plan_for
from engineering.program.planning import generator_candidates
from tests.bay_canned import NOMINAL, NATIVE, native_source, occt_output

STEP_BYTES = b'ISO-10303-21;FAKE-BAY-STEP'


def _plan(backend):
    source = native_source() if backend == NATIVE else NOMINAL
    candidate = generator_candidates(compile_source(source).brief_content)[0]
    return plan_for('equipment_bay', '1.0.0', backend, candidate, ('step',))


def _output():
    out = occt_output(STEP_BYTES)
    out['step'] = b64encode(STEP_BYTES).decode('ascii')
    return out


def _ctx():
    return ExecutionContext(deadline_s=5.0, max_artifact_bytes=1024 ** 2, workspace='n2e2')


def test_defaults_are_the_occt_values_that_were_hard_coded():
    built = build_result(_plan('occt'), _output(), _ctx())
    result = built.result
    assert (result.backend, result.adapter_version, result.mode, result.claim_scope) == (
        'occt', KERNEL_REVISION, 'native', 'geometry_checks_only')
    assert result.measurements == () and result.outcome == 'completed' and result.domain_outcome == 'accepted'


def test_explicit_defaults_give_a_byte_identical_result():
    default = build_result(_plan('occt'), _output(), _ctx())
    explicit = build_result(_plan('occt'), _output(), _ctx(), backend='occt', adapter_version=KERNEL_REVISION,
                            claim_scope='geometry_checks_only', measurements=())
    assert default.result == explicit.result
    assert default.evaluation['report_bytes'] == explicit.evaluation['report_bytes']
    assert default.evaluation['artifacts'] == explicit.evaluation['artifacts']
    assert default.artifacts == explicit.artifacts


def test_native_parameters_reach_the_result_and_leave_the_evidence_bytes_alone():
    measurements = (Measurement(name='bay.length', value=480.0, unit='mm', source='report'),)
    native = build_result(_plan(NATIVE), _output(), _ctx(), backend=NATIVE, adapter_version='mirum-native-bay-test',
                          claim_scope='geometry_checks_only', measurements=measurements)
    occt = build_result(_plan('occt'), _output(), _ctx())
    assert native.result.backend == NATIVE and native.result.adapter_version == 'mirum-native-bay-test'
    assert native.result.measurements == measurements
    assert native.result.mode == 'native' and native.result.claim_scope == 'geometry_checks_only'
    assert native.evaluation['report_bytes'] == occt.evaluation['report_bytes']
    assert native.evaluation['artifacts'] == occt.evaluation['artifacts']
    assert {STEP, BOM, REPORT} == set(native.evaluation['artifacts'])


def test_a_rejected_native_result_carries_the_parameters_and_no_artifacts():
    out = _output()
    out['report']['outcome'] = 'fail'
    built = build_result(_plan(NATIVE), out, _ctx(), backend=NATIVE, adapter_version='mirum-native-bay-test',
                         claim_scope='geometry_checks_only')
    assert built.result.backend == NATIVE and built.result.domain_outcome == 'rejected'
    assert built.artifacts == () and built.result.artifacts == ()
