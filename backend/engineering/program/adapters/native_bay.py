"""mirum-native equipment-bay adapter (N2e-2): builds equipment_bay@1.0.0 with the pinned native kernel.

Same trust model as the plate adapter (native.py), through the same shared helper (_native_common.py): the binary
is pinned by SHA-256, every probe re-checks the file, the handshake and an analytic plate build, and the kernel
runs with 256 MB, 30 s and LANG=C. The kernel never measures its own output: the assembly STEP it writes is
re-read by the existing OCCT bay worker (`inspect`), and that OCCT report, with the Python search and BOM, is the
evidence. A disagreement between the two appends `native_disagreement` to the report diagnostics and makes the
build `rejected`:

- the native `search` differs from the Python search (exact on everything except floats; floats within 1e-12
  relative, because Mirum runs CPython 3.10 and the kernel follows 3.12's math.dist, which differ by one ulp on
  rare pairs);
- the native BOM differs from the Python BOM (exact);
- the native envelope or a bore offset differs from the OCCT reread by more than 1e-6 mm;
- the native rotation is not the one the Python search selects.

Nothing here falls back to the OCCT adapter; this module never imports or constructs it. A missing binary is
`runtime_missing`.
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path
from typing import Any

from ..kernel import (
    NATIVE_CLAIMS, Artifact, BackendDescription, Built, BuildPlan, BuildResult, ExecutionContext, ExportResult,
    InspectResult, KernelFormat, Measurement, ProbeResult, SupportDecision, ToleranceConvention, check_plan,
    make_description,
)
from . import _native_common as common
from .native_pin import BINARY_PATH, PIN, NativePin

__all__ = ['NativeBayAdapter', 'ADAPTER_VERSION']

ADAPTER_VERSION = 'mirum-native-bay-0.1.0'
REPORT_SCHEMA = 'mirum_native_bay_report_v1'
CLAIM = NATIVE_CLAIMS['equipment_bay@1.0.0']

_NATIVE_METHOD = 'mirum-native-bay-v1'
_NATIVE_LENGTH_TOL = 1e-6
_FLOAT_RELATIVE_TOL = 1e-12
_BAY_CAPABILITY = 'equipment_bay'  # the only capability this adapter builds; never the constructor option
_ROTATIONS = (0, 90)

_Refused = common.Refused
_finite = common.finite


def _same(native, python) -> bool:
    """Exact on non-floats (a bool is never an int, an int is never a float); floats within 1e-12 relative."""
    if isinstance(native, float) and isinstance(python, float):
        return native == python or math.isclose(native, python, rel_tol=_FLOAT_RELATIVE_TOL, abs_tol=0.0)
    if isinstance(native, dict) and isinstance(python, dict):
        return native.keys() == python.keys() and all(_same(native[key], python[key]) for key in native)
    if isinstance(native, list) and isinstance(python, list):
        return len(native) == len(python) and all(_same(a, b) for a, b in zip(native, python))
    return type(native) is type(python) and native == python


def _native_numbers(native) -> tuple[list[float], dict[tuple[str, str], float | None]]:
    """The envelope and the per-bore offsets of the kernel's own `native` block. Raises _Refused if malformed."""
    try:
        measured = native['envelope']['measured_mm']
        rows = native['mounting']['correspondences']
        if (not isinstance(measured, list) or len(measured) != 2 or not all(_finite(v) for v in measured)
                or not isinstance(rows, list)):
            raise _Refused('evidence_invalid')
        offsets: dict[tuple[str, str], float | None] = {}
        for row in rows:
            key = (row['occurrence_id'], row['module_hole_id'])
            offset = row['offset_mm']
            if (not isinstance(key[0], str) or not isinstance(key[1], str) or key in offsets
                    or not (offset is None or _finite(offset))):
                raise _Refused('evidence_invalid')
            offsets[key] = offset
    except (KeyError, TypeError):
        raise _Refused('evidence_invalid') from None
    return [float(v) for v in measured], offsets


def _occt_numbers(report) -> tuple[Any, dict | None]:
    try:
        measured = report['envelope']['measured_mm']
        rows = report['mounting']['correspondences']
        return measured, {(row['occurrence_id'], row['module_hole_id']): row['offset_mm'] for row in rows}
    except (KeyError, TypeError):
        return None, None


class NativeBayAdapter:
    backend = 'mirum-native'
    mode = 'native'

    def __init__(self, *, binary: str | None = None, pin: NativePin | None = None, python: str | None = None,
                 capability: str = 'equipment_bay'):
        # `pin` exists so tests can pin a fake binary. It is a constructor argument on purpose: no environment
        # variable or configuration can reach it, and production callers never pass it. `capability` is accepted
        # because adapter_for_program passes it, and is never trusted (see supports).
        self._binary = binary
        self._pin = pin or PIN
        self._python = python or sys.executable
        self._capability = capability

    # ------------------------------------------------------------------ description

    def describe(self) -> BackendDescription:
        tolerances = (
            ToleranceConvention(name='native_length', value=_NATIVE_LENGTH_TOL, unit='mm', source=_NATIVE_METHOD),
            ToleranceConvention(name='alignment', value=0.05, unit='mm',
                                source='equipment-bay digital mounting criterion'),
        )
        return make_description(self.backend, mode='native', adapter_version=ADAPTER_VERSION,
                                tolerances=tolerances)

    def supports(self, plan: BuildPlan) -> SupportDecision:
        decision = check_plan(self.describe(), plan)
        if decision.supported and plan.capability_id != _BAY_CAPABILITY:
            # The declaration also names editable_plate@1.0.0; the plate adapter builds that, never this one.
            return SupportDecision(backend=self.backend, mode='native', supported=False,
                                   reasons=('capability_not_supported_by_backend',))
        return decision

    # ------------------------------------------------------------------ probe

    def _path(self) -> str:
        return self._binary or os.environ.get(common.ENV_BIN) or BINARY_PATH

    async def probe(self) -> ProbeResult:
        def no(reason: str) -> ProbeResult:
            return ProbeResult(backend=self.backend, mode='native', available=False, reasons=(reason,))

        if os.environ.get(common.ENV_FLAG) != '1':
            return no('runtime_missing')
        try:
            await common.probe_binary(self._path(), self._pin)
        except _Refused as refusal:
            return no(refusal.reason)
        return ProbeResult(backend=self.backend, mode='native', available=True,
                           native_versions=common.native_versions(self._pin))

    # ------------------------------------------------------------------ the kernel run

    async def _native_bay(self, path: str, spec: dict, seconds: float) -> tuple[dict, bytes]:
        """Run `bay` on the design bytes of `spec`; returns (validated report, STEP bytes). Raises _Refused."""
        from hashlib import sha256
        from engineering.equipment_bay import kernel_inputs
        from engineering.equipment_bay_adapter import MAX_STEP_BYTES
        from engineering.regen_adapter import RegenUnavailable, read_bounded
        try:
            design, supplier = kernel_inputs(spec)
        except (ValueError, TypeError, KeyError, OSError):
            raise _Refused('evidence_invalid') from None
        with common.stage_dir() as temporary:
            stage = Path(temporary)
            design_path, supplier_path, step_path = stage / 'design.json', stage / 'supplier.json', stage / 'out.step'
            design_path.write_bytes(design)
            argv = [path, 'bay', str(design_path)]
            if supplier is not None:
                supplier_path.write_bytes(supplier)
                argv += ['--substitution', str(supplier_path)]
            argv += ['--step', str(step_path)]
            result = await common.run_process(argv, seconds=seconds, cwd=str(stage))
            reason = common.outcome_reason(result)
            if reason is not None:
                raise _Refused(reason)
            report = common.parse_stdout(result.get('stdout'))
            if (not isinstance(report, dict) or report.get('schema') != REPORT_SCHEMA
                    or report.get('outcome') != 'built' or report.get('diagnostics') != []):
                raise _Refused('evidence_invalid')
            rotation = report.get('rotation_deg')
            if (isinstance(rotation, bool) or rotation not in _ROTATIONS or not isinstance(report.get('search'), dict)
                    or not isinstance(report.get('bom'), dict) or not isinstance(report.get('native'), dict)):
                raise _Refused('evidence_invalid')
            _native_numbers(report['native'])
            try:
                step = read_bounded(step_path, MAX_STEP_BYTES)
            except (RegenUnavailable, OSError):
                raise _Refused('evidence_invalid') from None
            declared = report.get('step')
            if (not step or not isinstance(declared, dict)
                    or declared != {'bytes': len(step), 'sha256': sha256(step).hexdigest()}):
                raise _Refused('evidence_invalid')
        return report, step

    # ------------------------------------------------------------------ build

    async def build(self, plan: BuildPlan, context: ExecutionContext) -> Built:
        import engineering.equipment_bay_adapter as eba
        from base64 import b64encode
        from engineering.equipment_bay import selected_rotation
        from engineering.service import EngineeringUnavailable
        common_fields = dict(backend=self.backend, adapter_version=ADAPTER_VERSION, mode='native',
                             capability_id=plan.capability_id, capability_version=plan.capability_version)

        def refuse(outcome: str, reasons: tuple, code: str | None = None) -> Built:
            return Built(BuildResult(outcome=outcome, reasons=reasons, diagnostic_code=code, **common_fields))

        decision = self.supports(plan)
        if not decision.supported:
            return refuse('unsupported', decision.reasons, decision.diagnostic_code)
        probe = await self.probe()
        if not probe.available:
            return refuse('unavailable', probe.reasons)
        spec = dict(plan.candidate.content.specification)
        try:
            report, step = await self._native_bay(self._path(), spec, min(context.deadline_s, common.RUN_SECONDS))
        except _Refused as refusal:
            return refuse('unavailable', (refusal.reason,))
        try:
            output = await eba.worker(self._python, 'inspect', spec, step=step, seconds=context.deadline_s)
            occt = dict(output['report'])
            search, bom = output['search'], output['bom']
            python_rotation = selected_rotation(search)
        except (KeyError, TypeError, OSError, ValueError, EngineeringUnavailable):
            return refuse('unavailable', ('native_failed',))
        try:
            native_envelope, native_offsets = _native_numbers(report['native'])
        except _Refused as refusal:
            return refuse('unavailable', (refusal.reason,))
        occt['diagnostics'] = list(occt.get('diagnostics', ()))
        disagreements = self._disagreements(report, native_envelope, native_offsets, search, bom, occt,
                                            python_rotation)
        if disagreements:
            occt['diagnostics'].extend(disagreements)
            occt['outcome'] = 'fail'
        measured = [row for row in native_offsets.values() if row is not None]
        measurements = tuple(
            Measurement(name=name, value=float(value), unit=unit, source='report')
            for name, value, unit in (('bay.length', native_envelope[0], 'mm'), ('bay.width', native_envelope[1], 'mm'),
                                      ('bay.max_offset', max(measured, default=0.0), 'mm'),
                                      ('bay.correspondences', len(measured), 'count')))
        try:
            return eba.build_result(plan, {'report': occt, 'step': b64encode(step).decode('ascii'),
                                           'search': search, 'bom': bom}, context,
                                    backend=self.backend, adapter_version=ADAPTER_VERSION,
                                    claim_scope=CLAIM, measurements=measurements)
        except (KeyError, TypeError, ValueError):
            return refuse('unavailable', ('evidence_invalid',))

    @staticmethod
    def _disagreements(native: dict, native_envelope, native_offsets, search, bom, occt: dict,
                       python_rotation) -> list[dict]:
        from engineering.program.hashing import canonical_json
        found = []

        def add(field: str, message: str) -> None:
            found.append({'code': 'native_disagreement', 'field': field, 'message': message})

        if not _same(native['search'], search):
            add('search', 'the native and Python layout searches differ')
        try:
            same_bom = canonical_json(native['bom']) == canonical_json(bom)
        except (TypeError, ValueError):
            same_bom = False
        if not same_bom:
            add('bom', 'the native and Python bills of materials differ')
        if native['rotation_deg'] != python_rotation:
            add('rotation_deg', 'the native and Python selected rotations differ')
        envelope, offsets = _occt_numbers(occt)
        if (not isinstance(envelope, list) or len(envelope) != 2 or not all(_finite(v) for v in envelope)
                or any(abs(a - b) > _NATIVE_LENGTH_TOL for a, b in zip(envelope, native_envelope))):
            add('envelope_mm', 'the native and OCCT envelopes differ')
        if offsets is None or offsets.keys() != native_offsets.keys() or any(
                (offsets[key] is None) != (native_offsets[key] is None)
                or (offsets[key] is not None and (not _finite(offsets[key])
                                                   or abs(offsets[key] - native_offsets[key]) > _NATIVE_LENGTH_TOL))
                for key in native_offsets if key in offsets):
            add('offset_mm', 'the native and OCCT bore offsets differ')
        return found

    # ------------------------------------------------------------------ inspect / export

    async def measure_bay(self, step: bytes, plan: BuildPlan) -> dict:
        import engineering.equipment_bay_adapter as eba
        from engineering.service import EngineeringUnavailable
        if not self.supports(plan).supported:
            raise EngineeringUnavailable('Native bay inspection is unsupported')
        return await eba.worker(self._python, 'inspect', plan.candidate.content.specification, step=step)

    async def inspect(self, artifact: Artifact, plan: BuildPlan) -> InspectResult:
        from engineering.service import EngineeringUnavailable
        sha = artifact.ref.sha256

        def refuse(outcome: str, reason: str) -> InspectResult:
            return InspectResult(backend=self.backend, mode='native', outcome=outcome, reasons=(reason,),
                                 artifact_sha256=sha)

        if artifact.ref.format != 'step' or not self.supports(plan).supported:
            return refuse('unsupported', 'operation_not_supported')
        try:
            output = await self.measure_bay(artifact.data, plan)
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
