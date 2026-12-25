"""Morpheus plate adapter (N1c-2, backend id mirum-native): builds editable_plate@1.0.0 with the pinned binary.

Trust model. The binary is pinned by SHA-256 (adapters/native_pin.py) and every probe re-checks the file
(absolute path with no symlinked component, regular file, not group/world-writable, bounded size, SHA,
version handshake, an analytic volume build); every ancestor directory must also be root- or service-user
owned and not group/world-writable (unless sticky). The kernel never measures its own output: the STEP it writes is
re-read by the existing OCCT plate worker, and that report is the evidence. A disagreement between the two
makes the build `rejected`. Nothing here falls back to the OCCT adapter; this module never imports or
constructs it.

Residual risk (documented): the SHA check and the exec are two steps on the same path. The file must be
owned by root or the service user, and neither it nor any ancestor directory may be group/world-writable
(sticky ancestors excepted), so only
the owner could swap it between the two.

Availability trade-off (intentional): the ancestor check refuses group-writable parents, for example a home
directory with mode 0775 (common when the user's private group has write access). Install the binary under a
directory chain that is not group/world-writable, such as /opt/mirum-native/bin. The checks also fail closed
(``probe_failed``) on a platform without ``os.geteuid``, instead of skipping the ownership checks.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Mapping

from ..kernel import (
    NATIVE_CLAIMS, Artifact, BackendDescription, Built, BuildPlan, BuildResult, ExecutionContext,
    ExportResult, InspectResult, KernelFormat, Measurement, ProbeResult, SupportDecision,
    ToleranceConvention, check_plan, make_description,
)
from . import _native_common as common
from .native_pin import BINARY_PATH, PIN, NativePin

__all__ = ['NativePlateAdapter', 'ADAPTER_VERSION']

ADAPTER_VERSION = 'mirum-native-plate-0.1.0'
ENV_FLAG = common.ENV_FLAG
ENV_BIN = common.ENV_BIN
REPORT_SCHEMA = common.REPORT_SCHEMA
PART_ID = common.PART_ID
CLAIM = NATIVE_CLAIMS['editable_plate@1.0.0']

_RUN_SECONDS = common.RUN_SECONDS
_NATIVE_LENGTH_TOL = 1e-6
_NATIVE_METHOD = 'mirum-native-plate-v1'
_PLATE_CAPABILITY = 'editable_plate'  # the only capability this adapter builds (N2e-1 security review, H1)


_finite = common.finite
_no_duplicates = common.no_duplicates
_Refused = common.Refused


class NativePlateAdapter:
    backend = 'mirum-native'
    mode = 'native'

    def __init__(self, *, binary: str | None = None, pin: NativePin | None = None, python: str | None = None,
                 capability: str = 'editable_plate'):
        # `pin` exists so tests can pin a fake binary. It is a constructor argument on purpose: no
        # environment variable or configuration can reach it, and production callers never pass it.
        self._binary = binary
        self._pin = pin or PIN
        self._python = python or sys.executable
        self._capability = capability

    # ------------------------------------------------------------------ description

    def describe(self) -> BackendDescription:
        from vendor.mirum_editable_plate import AXIS_TOL, LINEAR_TOL, VOLUME_RELATIVE_TOL, VOLUME_TOL
        method = 'editable-plate-occt-v1'
        tolerances = (
            ToleranceConvention(name='native_length', value=_NATIVE_LENGTH_TOL, unit='mm', source=_NATIVE_METHOD),
            ToleranceConvention(name='length', value=LINEAR_TOL, unit='mm', source=method),
            ToleranceConvention(name='axis', value=AXIS_TOL, unit='relative', source=method),
            ToleranceConvention(name='volume', value=VOLUME_TOL, unit='mm3', source=method),
            ToleranceConvention(name='volume_relative', value=VOLUME_RELATIVE_TOL, unit='relative', source=method),
        )
        return make_description(self.backend, mode='native', adapter_version=ADAPTER_VERSION,
                                tolerances=tolerances)

    def supports(self, plan: BuildPlan) -> SupportDecision:
        decision = check_plan(self.describe(), plan)
        if decision.supported and plan.capability_id != _PLATE_CAPABILITY:
            # The backend declaration also names equipment_bay@1.0.0 (N2e-1 records), but this adapter builds
            # the plate only. The bay adapter is N2e-2; until then a bay plan is refused, never rerouted.
            # The check is against the constant, never the constructor option: `adapter_for_program` passes
            # capability=<the IR's capability>, so trusting `self._capability` would accept a bay plan.
            return SupportDecision(backend=self.backend, mode='native', supported=False,
                                   reasons=('capability_not_supported_by_backend',))
        return decision

    # ------------------------------------------------------------------ binary checks

    def _path(self) -> str:
        return self._binary or os.environ.get(ENV_BIN) or BINARY_PATH

    @staticmethod
    def _check_ancestors(path: str, geteuid) -> None:
        common.check_ancestors(path, geteuid)

    def _check_file(self, path: str) -> None:
        """Raises _Refused. Synchronous; called in a thread. The checks live in _native_common."""
        common.check_file(path, self._pin)

    async def _run(self, argv: list[str], *, seconds: float, cwd: str | None = None):
        return await common.run_process(argv, seconds=seconds, cwd=cwd)

    @staticmethod
    def _stage_dir():
        return common.stage_dir()

    @staticmethod
    def _outcome_reason(result) -> str | None:
        return common.outcome_reason(result)

    @staticmethod
    def _parse(stdout) -> Any:
        return common.parse_stdout(stdout)

    async def _native_plate(self, path: str, spec: dict, seconds: float) -> tuple[dict, bytes]:
        """Run `plate` on `spec` in a temp dir; returns (validated report, STEP bytes). Raises _Refused."""
        return await common.native_plate(path, spec, seconds)

    # ------------------------------------------------------------------ probe

    async def probe(self) -> ProbeResult:
        def no(reason: str) -> ProbeResult:
            return ProbeResult(backend=self.backend, mode='native', available=False, reasons=(reason,))

        if os.environ.get(ENV_FLAG) != '1':
            return no('runtime_missing')
        try:
            await common.probe_binary(self._path(), self._pin)
        except _Refused as refusal:
            return no(refusal.reason)
        return ProbeResult(backend=self.backend, mode='native', available=True,
                           native_versions=common.native_versions(self._pin))

    # ------------------------------------------------------------------ build

    async def build(self, plan: BuildPlan, context: ExecutionContext) -> Built:
        import engineering.editable_plate_adapter as epa
        from base64 import b64encode
        from engineering.service import EngineeringUnavailable
        common = dict(backend=self.backend, adapter_version=ADAPTER_VERSION, mode='native',
                      capability_id=plan.capability_id, capability_version=plan.capability_version)

        def refuse(outcome: str, reasons: tuple, code: str | None = None) -> Built:
            return Built(BuildResult(outcome=outcome, reasons=reasons, diagnostic_code=code, **common))

        decision = self.supports(plan)
        if not decision.supported:
            return refuse('unsupported', decision.reasons, decision.diagnostic_code)
        probe = await self.probe()
        if not probe.available:
            return refuse('unavailable', probe.reasons)
        spec = dict(plan.candidate.content.specification)
        try:
            report, step = await self._native_plate(self._path(), spec, min(context.deadline_s, _RUN_SECONDS))
        except _Refused as refusal:
            return refuse('unavailable', (refusal.reason,))
        try:
            output = await epa.worker(self._python, 'inspect', spec, step=step, seconds=context.deadline_s)
            occt = dict(output['report'])
        except (KeyError, TypeError, OSError, ValueError, EngineeringUnavailable):
            return refuse('unavailable', ('native_failed',))
        occt['diagnostics'] = list(occt.get('diagnostics', ()))
        disagreements = self._disagreements(report, occt)
        if disagreements:
            occt['diagnostics'].extend(disagreements)
            occt['outcome'] = 'fail'
        w, h, t = report['envelope_mm']
        measurements = tuple(
            Measurement(name=name, value=float(value), unit=unit, source='report')
            for name, value, unit in (('plate.volume', report['volume_mm3'], 'mm3'), ('plate.width', w, 'mm'),
                                      ('plate.height', h, 'mm'), ('plate.thickness', t, 'mm')))
        try:
            return epa.build_result(plan, {'report': occt, 'step': b64encode(step).decode('ascii')}, context,
                                    backend=self.backend, adapter_version=ADAPTER_VERSION,
                                    claim_scope=CLAIM, measurements=measurements)
        except (KeyError, TypeError, ValueError):
            return refuse('unavailable', ('evidence_invalid',))

    @staticmethod
    def _disagreements(native: dict, occt: dict) -> list[dict]:
        from vendor.mirum_editable_plate import LINEAR_TOL, volume_tolerance
        found = []
        volume, envelope = occt.get('volume_mm3'), occt.get('envelope_mm')
        if _finite(volume) and abs(volume - native['volume_mm3']) > volume_tolerance(native['volume_mm3']):
            found.append({'code': 'native_disagreement', 'field': 'volume_mm3',
                          'message': 'the native and OCCT volumes differ'})
        if (isinstance(envelope, list) and len(envelope) == 3 and all(_finite(v) for v in envelope)
                and any(abs(a - b) > LINEAR_TOL for a, b in zip(envelope, native['envelope_mm']))):
            found.append({'code': 'native_disagreement', 'field': 'envelope_mm',
                          'message': 'the native and OCCT envelopes differ'})
        return found

    # ------------------------------------------------------------------ inspect / export

    async def measure_plate(self, step: bytes, plan: BuildPlan) -> dict:
        import engineering.editable_plate_adapter as epa
        from engineering.service import EngineeringUnavailable
        if not self.supports(plan).supported:
            raise EngineeringUnavailable('Native plate inspection is unsupported')
        return await epa.worker(self._python, 'inspect', plan.candidate.content.specification, step=step)

    async def inspect(self, artifact: Artifact, plan: BuildPlan) -> InspectResult:
        from engineering.service import EngineeringUnavailable
        sha = artifact.ref.sha256

        def refuse(outcome: str, reason: str) -> InspectResult:
            return InspectResult(backend=self.backend, mode='native', outcome=outcome, reasons=(reason,),
                                 artifact_sha256=sha)

        if artifact.ref.format != 'step' or not self.supports(plan).supported:
            return refuse('unsupported', 'operation_not_supported')
        try:
            output = await self.measure_plate(artifact.data, plan)
            consistent = output['report']['outcome'] == 'pass'
        except (KeyError, TypeError, OSError, ValueError, EngineeringUnavailable):
            return refuse('unavailable', 'native_failed')
        if not consistent:
            return refuse('precision_failure', 'measurement_out_of_tolerance')
        return InspectResult(backend=self.backend, mode='native', outcome='consistent', artifact_sha256=sha)

    def export(self, artifact: Artifact | None, fmt: KernelFormat) -> ExportResult:
        if artifact is not None and fmt == 'step' and artifact.ref.format == 'step':
            return ExportResult(backend=self.backend, mode='native', outcome='exported', format=fmt,
                                artifact=artifact.ref)
        return ExportResult(backend=self.backend, mode='native', outcome='unsupported',
                            reasons=('export_not_supported',), format=fmt)
