"""OCCT kernel adapter (F03): a thin wrapper over the existing CadQuery beam path.

It never decides engineering acceptance and never re-implements beam mathematics: the verdict is
copied from the evaluation dict returned by engineering.cantilever.CantileverAdapter.evaluate
(policy.assess already ran inside it). Module-level imports stay native-free; cadquery and OCP are
only ever imported inside owned subprocesses (the probe script and the existing worker.py).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from pydantic import ValidationError

from ..errors import SourceSpan
from ..kernel import (
    Artifact, ArtifactRef, BackendDescription, Built, BuildPlan, BuildResult, ExecutionContext,
    ExportResult, InspectResult, KernelFormat, Measurement, NativeVersion, ProbeResult,
    SupportDecision, ToleranceConvention, check_plan, make_description,
)
from ..registry import ArtifactGraph, ArtifactNode

__all__ = ['OcctAdapter', 'ADAPTER_VERSION', 'compare_reread']

ADAPTER_VERSION = 'occt-0.1.0'

_PROBE_SCRIPT = Path(__file__).with_name('_occt_probe.py')
_WORKER_SCRIPT = Path(__file__).resolve().parents[2] / 'worker.py'

# Limits cited from engineering/service.py generate_verified (line 34): the worker runs under
# ProcessRunner(timeout=30, output_limit=1048576, memory_mb=1536) and its report is capped at 1 MiB.
_WORKER_TIMEOUT_S = 30
_WORKER_OUTPUT_LIMIT = 1048576
_WORKER_MEMORY_MB = 1536
_REPORT_CAP_BYTES = 1048576
# The probe prints one short JSON line; same memory and timeout budget as the worker.
_PROBE_OUTPUT_LIMIT = 65536

# The beam capability descriptor (engineering.capabilities.CAPABILITY) has no `claim` field. The
# existing code states the beam claim as this literal (engineering/api_v1.py:384, router.CHECKED).
_BEAM_CLAIM = 'checked_design'

_BOX_VOLUME = 1 * 2 * 3  # probe box 1 x 2 x 3 mm
_HEX64 = re.compile(r'^[0-9a-f]{64}$')

# report['measurements'] key -> (record name, unit)
_MEASUREMENT_NAMES: tuple[tuple[str, str, str], ...] = (
    ('length_mm', 'beam.length', 'mm'),
    ('width_mm', 'beam.width', 'mm'),
    ('height_mm', 'beam.height', 'mm'),
    ('volume_mm3', 'beam.volume', 'mm3'),
    ('surface_area_mm2', 'beam.surface_area', 'mm2'),
    ('section_area_mm2', 'beam.section_area', 'mm2'),
    ('section_iy_mm4', 'beam.section_iy', 'mm4'),
)
_REQUIRED_REREAD = ('length_mm', 'width_mm', 'height_mm', 'volume_mm3')
# verify_step checks that compare the reread geometry with the requested dimensions.
_DIMENSION_CHECKS = ('size_requirements', 'complete_prism_metrics', 'measured_root_section')
_MEASUREMENT_UNITS = ('mm', 'mm2', 'mm3', 'mm4')
_SEMANTIC_TAIL = re.compile(r'^[a-z][a-z0-9_]{0,63}$')

_ARTIFACT_SPECS = (
    # (artifact name in evaluation['artifacts'], format, representation, node id)
    ('model.step', 'step', 'brep', 'beam.solid'),
    ('preview.glb', 'glb', 'mesh', 'beam.preview'),
)


def _tolerances() -> tuple[ToleranceConvention, ...]:
    # The per-brief dimensional tolerance (spec.dimensional_tolerance_mm) has no static constant, so
    # it is deliberately not declared here.
    return (
        ToleranceConvention(
            name='topology_tolerance_max', value=1e-6, unit='mm',
            source='engineering.verify.verify_step dimensional_evidence_budget'),
        ToleranceConvention(
            name='datum_origin', value=1e-6, unit='mm',
            source='engineering.verify.verify_step datum_frame'),
        ToleranceConvention(
            name='volume_relative', value=1e-8, unit='relative',
            source='engineering.verify.verify_step complete_prism_metrics'),
        ToleranceConvention(
            name='volume_absolute_floor', value=1e-6, unit='mm3',
            source='engineering.verify.verify_step complete_prism_metrics'),
    )


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _reject_constant(_name):
    raise ValueError('non-finite JSON constant')


def _measurements(raw: Any, source: str) -> tuple[Measurement, ...]:
    """Map report measurement keys to records; only keys present and finite, never guessed."""
    if not isinstance(raw, Mapping):
        return ()
    return tuple(Measurement(name=name, value=float(raw[key]), unit=unit, source=source)
                 for key, name, unit in _MEASUREMENT_NAMES if _finite(raw.get(key)))


def compare_reread(report: Mapping[str, Any], spec: Any, artifact_sha256: str) -> InspectResult:
    """Pure comparison of a reread report against the requested dimensions (no native call)."""
    def result(outcome, reasons=(), measurements=(), deviations=()):
        return InspectResult(backend='occt', mode='native', outcome=outcome, reasons=reasons,
                             artifact_sha256=artifact_sha256, measurements=measurements,
                             deviations=deviations)

    if not isinstance(report, Mapping):
        return result('unavailable', ('evidence_invalid',))
    if report.get('step_sha256') != artifact_sha256:
        return result('precision_failure', ('reread_mismatch',))
    # verify_step stops before recording measurements when a dimensional check fails; the failed
    # check's own evidence (from the independent reader, never the adapter) is the deviation.
    checks = report.get('checks')
    failed = [checks[n] for n in _DIMENSION_CHECKS
              if isinstance(checks, Mapping) and isinstance(checks.get(n), Mapping)
              and checks[n].get('state') == 'failed']
    if failed:
        deviations = tuple(
            Measurement(name=f'beam.reread.{m["name"]}', value=float(m['value']), unit=m['unit'],
                        source='reread')
            for check in failed for m in (check.get('measurements') or ())
            if isinstance(m, Mapping) and isinstance(m.get('name'), str)
            and _SEMANTIC_TAIL.match(m['name']) and _finite(m.get('value'))
            and m.get('unit') in _MEASUREMENT_UNITS)
        return result('precision_failure', ('measurement_out_of_tolerance',), (), deviations)
    raw = report.get('measurements')
    if not isinstance(raw, Mapping) or not all(_finite(raw.get(k)) for k in _REQUIRED_REREAD):
        return result('unavailable', ('evidence_invalid',))
    measured = _measurements(raw, 'reread')
    length, width, height, volume = (float(raw[k]) for k in _REQUIRED_REREAD)
    requested = (spec.length_mm, spec.width_mm, spec.height_mm)
    dims = tuple(abs(a - b) for a, b in zip((length, width, height), requested))
    # Same rule as verify.verify_step size_requirements (tolerance = spec.dimensional_tolerance_mm).
    dims_ok = all(d <= spec.dimensional_tolerance_mm for d in dims)
    volume_error = abs(volume - length * width * height)
    # Same rule as verify.verify_step complete_prism_metrics.
    volume_ok = volume_error <= max(1e-6, volume * 1e-8)
    deviations = tuple(
        Measurement(name=name, value=value, unit=unit, source='reread')
        for name, value, unit in (('beam.length', dims[0], 'mm'), ('beam.width', dims[1], 'mm'),
                                  ('beam.height', dims[2], 'mm'), ('beam.volume', volume_error, 'mm3')))
    if not (dims_ok and volume_ok):
        return result('precision_failure', ('measurement_out_of_tolerance',), measured, deviations)
    return result('consistent', (), measured, deviations)


class OcctAdapter:
    backend = 'occt'
    mode = 'native'

    def __init__(self, *, python: str | None = None, capability: str = 'rectangular_cantilever'):
        if capability not in ('rectangular_cantilever', 'equipment_bay', 'editable_plate', 'thermal_bar', 'wide_beam'):
            raise ValueError('unsupported OCCT capability')
        self._python = python or sys.executable
        self._capability = capability

    def describe(self) -> BackendDescription:
        if self._capability == 'wide_beam':
            from ..wide_beam_bridge import wide_beam_description
            return wide_beam_description()
        if self._capability == 'equipment_bay':
            from engineering.equipment_bay_adapter import describe
            return describe()
        if self._capability == 'editable_plate':
            from engineering.editable_plate_adapter import describe
            return describe()
        if self._capability == 'thermal_bar':
            from engineering.thermal_bar_adapter import describe
            return describe()
        return make_description('occt', mode='native', adapter_version=ADAPTER_VERSION,
                                tolerances=_tolerances())

    # ------------------------------------------------------------------ probe

    async def probe(self) -> ProbeResult:
        def no(reason: str) -> ProbeResult:
            return ProbeResult(backend='occt', mode='native', available=False, reasons=(reason,))

        if not os.path.exists(self._python):
            return no('runtime_missing')
        from process_runner import ProcessRunner
        # Same timeout and memory budget as the worker (service.py:34); output capped at 64 KiB.
        runner = ProcessRunner(timeout=30, output_limit=_PROBE_OUTPUT_LIMIT, memory_mb=1536)
        try:
            outcome = await runner.run([self._python, str(_PROBE_SCRIPT)], env=None)
        finally:
            await runner.close()
        if not isinstance(outcome, Mapping):
            return no('probe_failed')
        if outcome.get('code'):  # includes PROCESS_TREE_UNAVAILABLE, TIMEOUT, OUTPUT_LIMIT
            return no('probe_failed')
        if outcome.get('returncode') == 3:
            return no('runtime_missing')
        if outcome.get('returncode') != 0:
            return no('probe_failed')
        stdout = outcome.get('stdout')
        if not isinstance(stdout, str) or len(stdout.encode('utf-8', 'ignore')) > _PROBE_OUTPUT_LIMIT:
            return no('probe_failed')
        try:
            data = json.loads(stdout, parse_constant=_reject_constant)
        except ValueError:
            return no('probe_failed')
        if not isinstance(data, dict):
            return no('probe_failed')
        if data.get('error') == 'import':
            return no('runtime_missing')
        cad, ocp, volume = data.get('cadquery'), data.get('ocp'), data.get('volume')
        if not (isinstance(cad, str) and isinstance(ocp, str) and cad and ocp and _finite(volume)):
            return no('probe_failed')
        # Same rule as verify.verify_step complete_prism_metrics.
        if abs(volume - _BOX_VOLUME) > max(1e-6, _BOX_VOLUME * 1e-8):
            return no('probe_failed')
        try:
            versions = (NativeVersion(name='cadquery', version=cad), NativeVersion(name='OCP', version=ocp))
            return ProbeResult(backend='occt', mode='native', available=True, native_versions=versions)
        except ValidationError:
            return no('probe_failed')

    # ------------------------------------------------------------------ support / build

    def supports(self, plan: BuildPlan) -> SupportDecision:
        return check_plan(self.describe(), plan)

    async def build(self, plan: BuildPlan, context: ExecutionContext) -> Built:
        common = dict(backend='occt', adapter_version=self.describe().adapter_version, mode='native',
                      capability_id=plan.capability_id, capability_version=plan.capability_version)

        def refuse(outcome: str, reasons: tuple, code: str | None = None) -> Built:
            return Built(BuildResult(outcome=outcome, reasons=reasons, diagnostic_code=code, **common))

        decision = self.supports(plan)
        if not decision.supported:
            return refuse('unsupported', decision.reasons, decision.diagnostic_code)
        probe = await self.probe()
        if not probe.available:
            return refuse('unavailable', probe.reasons)

        if self._capability in ('equipment_bay', 'editable_plate', 'thermal_bar'):
            if self._capability == 'equipment_bay':
                from engineering.equipment_bay_adapter import build_result, worker
            elif self._capability == 'editable_plate':
                from engineering.editable_plate_adapter import build_result, worker
            else:
                from engineering.thermal_bar_adapter import build_result, worker
            from engineering.service import EngineeringUnavailable
            try:
                output = await worker(self._python, 'build', plan.candidate.content.specification,
                                      seconds=context.deadline_s)
                return build_result(plan, output, context)
            except (KeyError, OSError, ValueError, EngineeringUnavailable):
                return refuse('unavailable', ('native_failed',))

        # Lazy: these modules sit next to native code and are only needed once a build starts.
        from engineering.cantilever import CantileverAdapter
        from engineering.capabilities import UnsupportedCapability
        from engineering.service import EngineeringUnavailable
        try:
            candidate = type(plan.candidate).model_validate(plan.candidate.model_dump())
        except ValueError:
            return refuse('unsupported', ('candidate_invalid',))
        try:
            evaluation = await asyncio.wait_for(CantileverAdapter().evaluate(candidate),
                                                context.deadline_s)
        except (asyncio.TimeoutError, TimeoutError):
            return refuse('unavailable', ('deadline_exceeded',))
        except EngineeringUnavailable:
            return refuse('unavailable', ('native_failed',))
        except UnsupportedCapability:
            return refuse('unsupported', ('candidate_invalid',))

        domain = getattr(evaluation.get('outcome'), 'value', None)
        if domain not in ('accepted', 'rejected'):
            return refuse('unavailable', ('evidence_invalid',))
        report = evaluation.get('report')
        report_sha = evaluation.get('report_sha256')
        measurements = _measurements(report.get('measurements') if isinstance(report, Mapping) else None,
                                     'report')
        refs: list[ArtifactRef] = []
        carried: list[Artifact] = []
        if domain == 'accepted':
            produced = evaluation.get('artifacts')
            produced = produced if isinstance(produced, Mapping) else {}
            data = {name: produced.get(name) for name, *_ in _ARTIFACT_SPECS}
            if not all(isinstance(v, (bytes, bytearray)) for v in data.values()):
                return refuse('unavailable', ('evidence_invalid',))
            if sum(len(v) for v in data.values()) > context.max_artifact_bytes:
                return refuse('unavailable', ('budget_exceeded',))
            for name, fmt, representation, node_id in _ARTIFACT_SPECS:
                blob = bytes(data[name])
                ref = ArtifactRef(name=name, format=fmt, representation=representation,
                                  sha256=hashlib.sha256(blob).hexdigest(), size=len(blob),
                                  node_id=node_id)
                refs.append(ref)
                carried.append(Artifact(ref, blob))
        build_span: SourceSpan | None = plan.op_stream.entries[0].span
        graph = ArtifactGraph(
            schema_version='mirum_artifact_graph_v0_1', op_stream=plan.op_stream,
            nodes=tuple(ArtifactNode(id=r.node_id, kind='solid', op_seq=0, span=build_span)
                        for r in refs))
        result = BuildResult(
            outcome='completed', domain_outcome=domain, claim_scope=_BEAM_CLAIM,
            artifacts=tuple(refs), measurements=measurements,
            report_sha256=report_sha if isinstance(report_sha, str) and _HEX64.match(report_sha) else None,
            op_stream=plan.op_stream, artifact_graph=graph, **common)
        return Built(result, tuple(carried), evaluation)

    # ------------------------------------------------------------------ inspect / export

    async def inspect(self, artifact: Artifact, plan: BuildPlan) -> InspectResult:
        sha = artifact.ref.sha256

        def refuse(outcome: str, reason: str) -> InspectResult:
            return InspectResult(backend='occt', mode='native', outcome=outcome, reasons=(reason,),
                                 artifact_sha256=sha)

        if artifact.ref.format != 'step' or not self.supports(plan).supported:
            return refuse('unsupported', 'operation_not_supported')

        if self._capability in ('equipment_bay', 'editable_plate', 'thermal_bar'):
            from engineering.service import EngineeringUnavailable
            measure = {'equipment_bay': self.measure_bay, 'editable_plate': self.measure_plate,
                       'thermal_bar': self.measure_thermal}[self._capability]
            try:
                output = await measure(artifact.data, plan)
                report = output['report']
                if self._capability == 'thermal_bar':
                    from engineering.thermal_bar_adapter import bound_report
                    report = bound_report(report, artifact.data, plan.candidate)
                consistent = report['outcome'] == 'pass'
            except (KeyError, OSError, ValueError, EngineeringUnavailable):
                return refuse('unavailable', 'native_failed')
            if not consistent:
                return refuse('precision_failure', 'measurement_out_of_tolerance')
            return InspectResult(backend='occt', mode='native', outcome='consistent', artifact_sha256=sha)

        from compiler import _WORK_DIR
        from process_runner import ProcessRunner
        from engineering.spec import canonical_spec
        spec = plan.candidate.specification
        with tempfile.TemporaryDirectory(prefix='kernel-occt-', dir=_WORK_DIR) as temporary:
            stage = Path(temporary)
            step_path, spec_path, report_path = (stage / n for n in ('model.step', 'spec.json', 'report.json'))
            step_path.write_bytes(artifact.data)
            spec_path.write_text(canonical_spec(spec), encoding='utf-8')
            # Same environment construction as engineering.service.generate_verified.
            env = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG', 'SYSTEMROOT', 'WINDIR',
                   'USERPROFILE', 'TEMP', 'TMP') if key in os.environ}
            env.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1')
            runner = ProcessRunner(timeout=_WORKER_TIMEOUT_S, output_limit=_WORKER_OUTPUT_LIMIT,
                                   memory_mb=_WORKER_MEMORY_MB)
            try:
                outcome = await runner.run([self._python, str(_WORKER_SCRIPT), str(step_path),
                                            str(spec_path), str(report_path)], cwd=str(stage), env=env)
            finally:
                await runner.close()
            if not isinstance(outcome, Mapping) or outcome.get('code') or outcome.get('returncode') != 0:
                return refuse('unavailable', 'native_failed')
            # Regular file only (lstat + O_NOFOLLOW + fstat), at most _REPORT_CAP_BYTES.
            from engineering.regen_adapter import RegenUnavailable, read_bounded
            try:
                raw = read_bounded(report_path, _REPORT_CAP_BYTES)
                report = json.loads(raw.decode('utf-8'), parse_constant=_reject_constant)
            except (RegenUnavailable, OSError, ValueError):
                return refuse('unavailable', 'native_failed')
        if not isinstance(report, dict):
            return refuse('unavailable', 'native_failed')
        return compare_reread(report, spec, sha)

    def export(self, artifact: Artifact, fmt: KernelFormat) -> ExportResult:
        if fmt in ('step', 'glb') and artifact.ref.format == fmt:
            return ExportResult(backend='occt', mode='native', outcome='exported', format=fmt,
                                artifact=artifact.ref)
        # No conversion, ever.
        return ExportResult(backend='occt', mode='native', outcome='unsupported',
                            reasons=('export_not_supported',), format=fmt)

    async def measure_bay(self, step: bytes, plan: BuildPlan) -> dict:
        from engineering.equipment_bay_adapter import worker
        from engineering.service import EngineeringUnavailable
        if self._capability != 'equipment_bay' or not self.supports(plan).supported:
            raise EngineeringUnavailable('Equipment-bay inspection is unsupported')
        return await worker(self._python, 'inspect', plan.candidate.content.specification, step=step)

    async def measure_plate(self, step: bytes, plan: BuildPlan) -> dict:
        from engineering.editable_plate_adapter import worker
        from engineering.service import EngineeringUnavailable
        if self._capability != 'editable_plate' or not self.supports(plan).supported:
            raise EngineeringUnavailable('Editable plate inspection is unsupported')
        return await worker(self._python, 'inspect', plan.candidate.content.specification, step=step)

    async def measure_thermal(self, step: bytes, plan: BuildPlan) -> dict:
        from engineering.thermal_bar_adapter import worker
        from engineering.service import EngineeringUnavailable
        if self._capability != 'thermal_bar' or not self.supports(plan).supported:
            raise EngineeringUnavailable('Thermal bar inspection is unsupported')
        return await worker(self._python, 'inspect', plan.candidate.content.specification, step=step)

    # ------------------------------------------------------------------ measure (F07, additive)

    async def measure(self, artifact_step: Artifact, artifact_glb: Artifact | None,
                      plan: BuildPlan) -> 'MeasureOutcome':
        """Measure the EXACT delivered bytes in an owned subprocess (_occt_measure.py).

        Not part of the KernelAdapter Protocol. Never raises on bad bytes: any failure is a
        MeasureOutcome with table None and a reason (native_failed / too_many_faces / unsupported).
        """
        if (artifact_step.ref.format != 'step'
                or (artifact_glb is not None and artifact_glb.ref.format != 'glb')
                or not self.supports(plan).supported):
            return MeasureOutcome(None, None, 'unsupported')
        from compiler import _WORK_DIR
        from process_runner import ProcessRunner
        try:
            with tempfile.TemporaryDirectory(prefix='kernel-occt-', dir=_WORK_DIR) as temporary:
                stage = Path(temporary)
                step_path, glb_path = stage / 'model.step', stage / 'preview.glb'
                step_path.write_bytes(artifact_step.data)
                command = [self._python, str(_MEASURE_SCRIPT), str(step_path)]
                if artifact_glb is not None:
                    glb_path.write_bytes(artifact_glb.data)
                    command.append(str(glb_path))
                env = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG', 'SYSTEMROOT', 'WINDIR',
                       'USERPROFILE', 'TEMP', 'TMP') if key in os.environ}
                env.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1')
                runner = ProcessRunner(timeout=_WORKER_TIMEOUT_S, output_limit=_WORKER_OUTPUT_LIMIT,
                                       memory_mb=_WORKER_MEMORY_MB)
                try:
                    outcome = await runner.run(command, cwd=str(stage), env=env)
                finally:
                    await runner.close()
        except OSError:
            return MeasureOutcome(None, None, 'native_failed')
        if not isinstance(outcome, Mapping) or outcome.get('code') or outcome.get('returncode') != 0:
            return MeasureOutcome(None, None, 'native_failed')
        return parse_measure_stdout(outcome.get('stdout'), want_mesh=artifact_glb is not None)


@dataclass(frozen=True)
class MeasureOutcome:
    """Result of OcctAdapter.measure. table None means no usable measurement (see reason).

    mesh_error is set when a GLB was supplied but was unparsable or out of budget; mesh is then an
    empty MeshSummary so the evaluator fails the preview closed (empty mesh), never silently skips it.
    """
    table: 'FaceTable | None'  # noqa: F821
    mesh: 'MeshSummary | None'  # noqa: F821
    reason: str | None = None
    mesh_error: str | None = None


_MEASURE_SCRIPT = Path(__file__).with_name('_occt_measure.py')
_MEASURE_STDOUT_LIMIT = 1048576


def parse_measure_stdout(stdout: Any, *, want_mesh: bool) -> MeasureOutcome:
    """Validate the measurement worker's single JSON object. Fails closed; never raises."""
    from ..evidence import GLB_LINEAR_DEFLECTION_MM, FaceTable, MeshSummary

    def fail(reason: str) -> MeasureOutcome:
        return MeasureOutcome(None, None, reason)

    if not isinstance(stdout, str) or len(stdout.encode('utf-8', 'ignore')) > _MEASURE_STDOUT_LIMIT:
        return fail('native_failed')
    try:
        data = json.loads(stdout, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return fail('native_failed')
    if not isinstance(data, dict):
        return fail('native_failed')
    if data.get('error') == 'too_many_faces':
        return fail('too_many_faces')
    table_raw = data.get('table')
    if data.get('error') or not isinstance(table_raw, dict):
        return fail('native_failed')
    try:
        table = FaceTable.model_validate_json(json.dumps(table_raw))
    except (ValidationError, ValueError):
        return fail('native_failed')
    if not want_mesh:
        return MeasureOutcome(table, None)
    mesh_raw = data.get('mesh')
    empty = MeshSummary(triangle_count=0, vertex_count=0, bounds_mm=(0.0,) * 6,
                        mesh_bound_mm=GLB_LINEAR_DEFLECTION_MM)
    if not isinstance(mesh_raw, dict) or mesh_raw.get('error') is not None or 'bounds_mm' not in mesh_raw:
        error = mesh_raw.get('error') if isinstance(mesh_raw, dict) else None
        code = error if isinstance(error, str) and re.fullmatch(r'[a-z_]{1,40}', error) else 'glb_invalid'
        return MeasureOutcome(table, empty, None, code)
    try:
        mesh = MeshSummary.model_validate_json(json.dumps({
            'triangle_count': mesh_raw.get('triangle_count'), 'vertex_count': mesh_raw.get('vertex_count'),
            'bounds_mm': mesh_raw.get('bounds_mm'), 'mesh_bound_mm': GLB_LINEAR_DEFLECTION_MM,
            'node_names': mesh_raw.get('node_names', [])}))
    except (ValidationError, ValueError):
        return MeasureOutcome(table, empty, None, 'glb_invalid')
    return MeasureOutcome(table, mesh)


# ---------------------------------------------------------------- MEL 0.2 construction designs (J2)
# LANGUAGE-0.2.md section 10: an adapter answers supports() for the whole program before running anything;
# an unsupported step is MEL-X001 naming the step and the backend, and there is no fallback.

CONSTRUCT_ADAPTER_VERSION = 'occt-construct-0.2.0'
_CONSTRUCT_WORKER = Path(__file__).with_name('_occt_construct_worker.py')
_CONSTRUCT_KINDS = ('sketch', 'extrude', 'revolve', 'boolean', 'fillet', 'chamfer', 'shell', 'pattern', 'sweep',
                    'loft')
# backend -> construction step kinds it can execute. Only OCCT executes construction steps in 0.2.
CONSTRUCT_BACKENDS: Mapping[str, frozenset] = {
    'occt': frozenset(_CONSTRUCT_KINDS) | {'import'},  # 'import': MEL 0.4 (U2) part.import
    'mirum-native': frozenset(), 'picogk': frozenset(),
}
_CONSTRUCT_TIMEOUT_S = 60


@dataclass(frozen=True)
class ConstructDiagnostic:
    code: str
    category: str
    message: str
    hint: str
    step: str | None
    backend: str
    span: SourceSpan | None


@dataclass(frozen=True)
class ConstructSupport:
    backend: str
    supported: bool
    diagnostics: tuple = ()


@dataclass(frozen=True)
class ConstructBuild:
    ok: bool
    diagnostics: tuple = ()
    measured: Mapping | None = None
    reread: Mapping | None = None
    step_sha256: str | None = None
    step_path: Path | None = None
    predicates: tuple = ()
    timing: tuple = ()  # (stage, ns) pairs: a separate record, never compared, hashed or judged
    cache: Mapping | None = None  # MEL speed S2: reused, rebuilt and rejected steps of a cached build
    verdict_cache: Mapping | None = None  # MEL speed S3: carried, measured and rejected verdicts
    measurement_source: str | None = None  # MEL speed S3: 'fresh' when the verdict cache is on
    parts_built: tuple = ()  # MEL 0.4 (U2): content hashes of the imported parts built, each once


def _construct_diagnostic(code: str, message: str, step: str | None, backend: str, span) -> ConstructDiagnostic:
    from engineering.language.diagnostics import EXECUTION, HINTS
    return ConstructDiagnostic(code=code, category='execution', message=message or EXECUTION[code],
                               hint=HINTS.get(code, ''), step=step, backend=backend, span=span)


def construct_supports(ir, backend: str) -> ConstructSupport:
    """Pure support check of a ProgramIR v0.2 for ``backend``: every step's operation must be executable in
    registry v0_8 and its kind supported by the backend. The first unsupported step is reported."""
    from ..errors import ProgramError
    from ..registry import CONSTRUCT_REGISTRY, IMPORT_REGISTRY
    kinds = CONSTRUCT_BACKENDS.get(backend, frozenset())
    registry = IMPORT_REGISTRY if ir.registry_version == IMPORT_REGISTRY.version else CONSTRUCT_REGISTRY
    for step in ir.construction.steps:
        kind = step.operation.split('.', 1)[1]
        try:
            registry.require_executable(step.operation, step.operation_version)
        except ProgramError as exc:
            return ConstructSupport(backend, False, (_construct_diagnostic(
                'MEL-X001', f'step {step.id!r}: {exc.message}', step.id, backend, step.span),))
        if kind not in kinds:
            return ConstructSupport(backend, False, (_construct_diagnostic(
                'MEL-X001', f'step {step.id!r} ({kind}) is not supported by backend {backend!r}', step.id, backend,
                step.span),))
    return ConstructSupport(backend, True)


class OcctConstructAdapter:
    """Builds MEL 0.2 construction programs with OCP in an owned subprocess (``_occt_construct_worker.py``):
    build, STEP export, independent STEP re-read, measurements and the measured requirement predicates.
    Never decides acceptance; never falls back to another backend.

    ``worker`` (MEL speed S1, off unless the caller passes one): a ``WarmConstructWorker`` that keeps one OCP
    process alive between builds. The request and the result are the same bytes either way; only the time
    to import OCP is saved. The result's ``timing`` is a separate record and is never compared or hashed."""

    backend = 'occt'

    def __init__(self, *, python: str | None = None, timeout_s: int = _CONSTRUCT_TIMEOUT_S, worker=None,
                 step_cache: bool = False, verdict_cache: bool = False, measure_version_override: str | None = None):
        self._python = python or sys.executable
        self._timeout = timeout_s
        self._worker = worker
        # MEL speed S2: reuse unchanged steps from the warm worker's in-process cache (needs a warm worker).
        self._step_cache = bool(step_cache) and worker is not None
        # MEL speed S3: carry clearance verdicts whose measured geometry, predicate and measure version are unchanged
        # (needs the warm worker; the delivered output is always measured fresh).
        self._verdict_cache = bool(verdict_cache) and worker is not None
        self._measure_version_override = measure_version_override  # honoured only by a worker with test hooks

    def supports(self, ir) -> ConstructSupport:
        return construct_supports(ir, self.backend)

    async def build(self, ir, out_dir: Path, units: dict | None = None) -> ConstructBuild:
        """``units`` (MEL 0.4, U2): content hash -> {"ir", "exports"} of every part the program imports."""
        support = self.supports(ir)
        if not support.supported:
            return ConstructBuild(ok=False, diagnostics=support.diagnostics)
        from ..ir_v0_2 import canonical_json_v2
        from ..timing import record_kernel_call
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        payload = {'ir': json.loads(canonical_json_v2(ir)), 'out_dir': str(out_dir)}
        if units:
            payload['units'] = units
        if reproducible_step_enabled():
            payload['reproducible_step'] = True
        if self._step_cache:
            from ..step_hash import step_hashes
            env = await asyncio.to_thread(self._worker.build_environment)
            if env is None:
                return ConstructBuild(ok=False, diagnostics=(_construct_diagnostic(
                    'MEL-X005', 'the OCCT construct worker did not report its environment', None, self.backend,
                    None),))
            payload['step_hashes'] = step_hashes(payload['ir'], env)
            payload['env_key'] = env.key
        if self._verdict_cache:
            payload['verdict_cache'] = True
            if self._measure_version_override is not None:
                payload['measure_version_override'] = self._measure_version_override
        request = json.dumps(payload).encode('utf-8')
        record_kernel_call('occt_construct')
        started = time.perf_counter_ns()
        if self._worker is not None:
            report = await asyncio.to_thread(self._worker.request, request)
        else:
            report = await self._run_once(request, out_dir)
        wall = time.perf_counter_ns() - started
        if report is None:
            return ConstructBuild(ok=False, diagnostics=(_construct_diagnostic(
                'MEL-X005', 'the OCCT construct worker did not return a result', None, self.backend, None),))
        return _construct_result(report, ir, out_dir, self.backend, wall)

    async def _run_once(self, request: bytes, out_dir: Path):
        from process_runner import ProcessRunner
        env = _construct_env()
        runner = ProcessRunner(timeout=self._timeout, output_limit=_WORKER_OUTPUT_LIMIT, memory_mb=_WORKER_MEMORY_MB)
        try:
            outcome = await runner.run([self._python, str(_CONSTRUCT_WORKER)], input=request, cwd=str(out_dir),
                                       env=env)
        finally:
            await runner.close()
        if not isinstance(outcome, Mapping) or outcome.get('code') or outcome.get('returncode') != 0:
            return None
        lines = [line for line in str(outcome.get('stdout', '')).splitlines() if line.startswith('{')]
        return _parse_report(lines[-1] if lines else '')

    def build_sync(self, ir, out_dir: Path, units: dict | None = None) -> ConstructBuild:
        return asyncio.run(self.build(ir, out_dir, units))


def _construct_env() -> dict:
    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG', 'SYSTEMROOT', 'WINDIR', 'USERPROFILE',
           'TEMP', 'TMP') if key in os.environ}
    # MALLOC_ARENA_MAX: see process_runner; the warm worker is started without it and has the same limit.
    env.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MALLOC_ARENA_MAX='2', PYTHONDONTWRITEBYTECODE='1')
    return env


def _parse_report(line: str):
    try:
        report = json.loads(line, parse_constant=_reject_constant)
    except ValueError:
        return None
    return report if isinstance(report, dict) else None


def _construct_result(report: Mapping, ir, out_dir: Path, backend: str, wall_ns: int) -> ConstructBuild:
    """The worker's report -> ConstructBuild. Identical for a one-shot and a warm worker; ``timing`` holds the
    worker's own stages plus ``process`` (wall time not spent inside them: spawn, startup, pipes)."""
    raw = report.get('timing') or []
    stages = tuple((str(s), int(ns)) for s, ns in raw if isinstance(ns, int))
    inside = sum(ns for s, ns in stages if not s.startswith('step:'))
    timing = (('process', max(0, wall_ns - inside)),) + stages
    if not report.get('ok'):
        error = report.get('error') or {}
        step = error.get('step')
        span = next((s.span for s in ir.construction.steps if s.id == step), ir.span)
        code = error.get('code') if error.get('code') in ('MEL-X001', 'MEL-X002', 'MEL-X003', 'MEL-X004') \
            else 'MEL-X002'
        return ConstructBuild(ok=False, diagnostics=(_construct_diagnostic(
            code, f'step {step!r}: {error.get("message", "")}'[:300], step, backend, span),), timing=timing)
    measured, reread = report['measured'], report['reread']
    diagnostics = ()
    if measured.get('solids') != 1 or not measured.get('valid') or reread.get('solids') != 1 \
            or not reread.get('valid'):
        out = ir.construction.steps[-1]
        diagnostics = (_construct_diagnostic('MEL-X004', f'output {out.id!r}: built {measured.get("solids")} '
                                             f'solid(s), re-read {reread.get("solids")}', out.id, backend,
                                             out.span),)
    cache = report.get('cache') if isinstance(report.get('cache'), Mapping) else None
    verdicts = report.get('verdict_cache') if isinstance(report.get('verdict_cache'), Mapping) else None
    source = report.get('measurement_source') if isinstance(report.get('measurement_source'), str) else None
    return ConstructBuild(ok=not diagnostics, diagnostics=diagnostics, measured=measured, reread=reread,
                          step_sha256=report['step_sha256'], step_path=out_dir / 'model.step',
                          predicates=tuple(report['predicates']), timing=timing, cache=cache,
                          verdict_cache=verdicts, measurement_source=source,
                          parts_built=tuple(report.get('parts_built') or ()))


# ---------------------------------------------------------------- warm construct worker (MEL speed S1)

WARM_WORKER_SETTING = 'MIRUM_OCCT_WARM_WORKER'


REPRODUCIBLE_STEP_SETTING = 'MIRUM_STEP_REPRODUCIBLE'


def reproducible_step_enabled(environ=None) -> bool:
    """Off unless ``MIRUM_STEP_REPRODUCIBLE`` is exactly ``1``: then the construct worker writes a fixed STEP
    FILE_NAME time stamp, so two builds of one program give the same model.step bytes."""
    return (os.environ if environ is None else environ).get(REPRODUCIBLE_STEP_SETTING) == '1'


STEP_CACHE_SETTING = 'MIRUM_OCCT_STEP_CACHE'


VERDICT_CACHE_SETTING = 'MIRUM_OCCT_VERDICT_CACHE'


def _on_by_default(name: str, environ=None) -> bool:
    """The MEL speed settings are on when unset or exactly ``1`` and off for any other value (``0``, ``false``,
    an empty string, ...), so an unrecognised value falls back to the one-shot build of before S1. They are on
    by default only on POSIX: the warm worker needs POSIX process groups, so elsewhere they stay off unless
    set to ``1``."""
    value = (os.environ if environ is None else environ).get(name)
    if value is None:
        return os.name == 'posix'
    return value == '1'


def verdict_cache_enabled(environ=None) -> bool:
    """``MIRUM_OCCT_VERDICT_CACHE`` (MEL speed S3), on by default on POSIX; any value but ``1`` turns it off. It
    needs the warm worker and is used with the step cache: clearance verdicts are carried only from that worker
    process."""
    return _on_by_default(VERDICT_CACHE_SETTING, environ)


def step_cache_enabled(environ=None) -> bool:
    """``MIRUM_OCCT_STEP_CACHE`` (MEL speed S2), on by default on POSIX; any value but ``1`` turns it off. It
    needs the warm worker: the cache lives in that worker process only."""
    return _on_by_default(STEP_CACHE_SETTING, environ)


def warm_worker_enabled(environ=None) -> bool:
    """``MIRUM_OCCT_WARM_WORKER`` (MEL speed S1), on by default on POSIX; any value but ``1`` turns it off."""
    return _on_by_default(WARM_WORKER_SETTING, environ)


WARM_WORKER_MAX_SETTING = 'MIRUM_OCCT_WARM_WORKER_MAX'
WARM_WORKER_MAX_DEFAULT = 4
_WARM_WORKER_MAX_LIMIT = 64


def warm_worker_max(environ=None) -> int:
    """The most warm workers one server process may hold at once (security review finding 2 on PR #201).
    ``MIRUM_OCCT_WARM_WORKER_MAX``, a whole number clamped to 1..64; default 4. Each worker may use up to
    1,536 MiB (RLIMIT_AS) and keeps at most 512 cached steps."""
    raw = (os.environ if environ is None else environ).get(WARM_WORKER_MAX_SETTING)
    if raw is None or not raw.strip().isdecimal():
        return WARM_WORKER_MAX_DEFAULT
    return max(1, min(_WARM_WORKER_MAX_LIMIT, int(raw.strip())))


class WarmWorkerLimitReached(RuntimeError):
    """Raised by ``WarmConstructWorker()`` when this process already holds ``warm_worker_max()`` workers. The
    caller builds with a one-shot process instead (same bytes, no step cache)."""


def _new_slot_table():
    import itertools
    import threading
    return threading.Lock(), set(), itertools.count(1)


_WARM_SLOTS_LOCK, _WARM_SLOTS, _WARM_SLOT_IDS = _new_slot_table()


def warm_workers_in_use() -> int:
    """How many warm workers this process holds now (created and not yet closed or collected)."""
    with _WARM_SLOTS_LOCK:
        return len(_WARM_SLOTS)


def _take_warm_slot(key: int) -> None:
    limit = warm_worker_max()
    with _WARM_SLOTS_LOCK:
        if len(_WARM_SLOTS) >= limit:
            raise WarmWorkerLimitReached(f'{len(_WARM_SLOTS)} warm construct workers already running '
                                         f'(limit {limit}, {WARM_WORKER_MAX_SETTING})')
        _WARM_SLOTS.add(key)


def _give_warm_slot(key: int) -> None:
    with _WARM_SLOTS_LOCK:
        _WARM_SLOTS.discard(key)


class _WarmProcess:
    """The live process of one warm worker and its slot. Kept apart from ``WarmConstructWorker`` so that a
    worker that is garbage-collected without ``close()`` still has its process killed and its slot freed."""

    def __init__(self, slot: int):
        self.slot = slot
        self.proc = None
        self.token = None

    def kill(self):
        proc, token, self.proc, self.token = self.proc, self.token, None, None
        if proc is None:
            return
        try:
            os.killpg(proc.pid, 9)
        except (OSError, ProcessLookupError):
            pass
        if token:
            _kill_token_processes(token)
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 - best effort reap
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    def shutdown(self):
        try:
            self.kill()
        finally:
            _give_warm_slot(self.slot)


def _kill_token_processes(token: str) -> None:
    """Linux: SIGKILL every process that still carries this worker's MIRUM_PROCESS_TOKEN, as ProcessRunner does
    after a one-shot build (a descendant that left the worker's process group is found this way)."""
    try:
        from process_runner import ProcessRunner, _token_pids
    except ImportError:  # pragma: no cover - backend/ is always on the path where the worker runs
        return
    for _ in range(5):
        pids = _token_pids(token)
        if not pids:
            return
        for pid in pids:
            ProcessRunner._kill_token_process(pid)
        time.sleep(0.01)


class WarmConstructWorker:
    """One long-lived ``_occt_construct_worker.py --serve`` process (POSIX only).

    Same limits as a one-shot build: the trusted ``_memory_entry.py`` wrapper sets RLIMIT_AS before Python
    starts, the process runs in its own session with the minimal construct environment, and a request that
    takes longer than ``timeout_s`` or returns no result kills the process. The next request then starts a
    fresh one (``restarts`` counts them). One request at a time; ``request`` is thread-safe.

    Like a one-shot build through ``ProcessRunner``, every worker process carries a fresh
    ``MIRUM_PROCESS_TOKEN`` (a kill also reaps any process still carrying it) and, when an engineering job
    owner is set, ``MIRUM_ENGINEERING_OWNER``, so ``recover_process_owner`` finds it after a server crash
    (security review finding 1 on PR #201). A process holds at most ``warm_worker_max()`` workers at once
    (finding 2); creating one more raises ``WarmWorkerLimitReached``. ``close()``, or garbage collection of an
    unclosed worker, kills the process and frees the slot."""

    def __init__(self, *, python: str | None = None, timeout_s: int = _CONSTRUCT_TIMEOUT_S,
                 memory_mb: int = _WORKER_MEMORY_MB, cwd: str | None = None, test_hooks: bool = False):
        import threading
        import weakref
        from process_runner import process_owner
        self._state = _WarmProcess(next(_WARM_SLOT_IDS))
        _take_warm_slot(self._state.slot)
        self._finalizer = weakref.finalize(self, self._state.shutdown)
        self._owner = process_owner.get()  # the job owner when the worker was made; read again at each start
        self._test_hooks = test_hooks
        self._environment = None
        self._python = python or sys.executable
        self._timeout = timeout_s
        self._memory_mb = memory_mb
        self._cwd = cwd or tempfile.gettempdir()
        self._lock = threading.Lock()
        self.starts = 0
        self.restarts = 0

    @property
    def _proc(self):
        return self._state.proc

    @property
    def pid(self) -> int | None:
        proc = self._state.proc
        return None if proc is None or proc.poll() is not None else proc.pid

    def rss_kb(self) -> int | None:
        """Resident memory of the worker process in KiB (Linux /proc), or None."""
        pid = self.pid
        if pid is None:
            return None
        try:
            for line in Path(f'/proc/{pid}/status').read_text().splitlines():
                if line.startswith('VmRSS:'):
                    return int(line.split()[1])
        except (OSError, ValueError, IndexError):
            return None
        return None

    def _start(self):
        import secrets
        import subprocess
        from process_runner import process_owner
        if os.name != 'posix':
            raise OSError('the warm construct worker needs POSIX process groups')
        if not self._finalizer.alive:
            raise RuntimeError('the warm construct worker is closed')
        entry = Path(__file__).resolve().parents[3] / '_memory_entry.py'
        command = [sys.executable, '-I', str(entry), str(self._memory_mb * 1024 * 1024), self._python,
                   str(_CONSTRUCT_WORKER), '--serve']
        if self.starts:
            self.restarts += 1
        self.starts += 1
        env = _construct_env()
        if self._test_hooks:
            env['MIRUM_CONSTRUCT_CACHE_TEST_HOOKS'] = '1'
        token = secrets.token_hex(16)
        env['MIRUM_PROCESS_TOKEN'] = token
        owner = process_owner.get() or self._owner
        if owner:
            env['MIRUM_ENGINEERING_OWNER'] = owner
        self._environment = None  # a new process reports its environment again
        self._state.token = token
        self._state.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, cwd=self._cwd, env=env,
                                            start_new_session=True)

    def _kill(self):
        self._state.kill()

    def request(self, payload: bytes):
        """Send one request line and read one result line. Returns the parsed report, or None (the process
        was killed; the caller reports MEL-X005)."""
        import selectors
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._kill()
                self._start()
            proc = self._proc
            try:
                proc.stdin.write(payload.replace(b'\n', b' ') + b'\n')
                proc.stdin.flush()
            except OSError:
                self._kill()
                return None
            line = b''
            deadline = time.monotonic() + self._timeout
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout, selectors.EVENT_READ)
                fd = proc.stdout.fileno()
                while not line.endswith(b'\n'):
                    left = deadline - time.monotonic()
                    if left <= 0 or not sel.select(timeout=left):
                        self._kill()
                        return None
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        self._kill()
                        return None
                    line += chunk
                    if len(line) > _WORKER_OUTPUT_LIMIT:
                        self._kill()
                        return None
            report = _parse_report(line.decode('utf-8', 'replace'))
            if report is None:
                self._kill()
            return report

    def control(self, message: dict):
        """A control request (environment, cache_clear, cache_tamper); same channel and limits as a build."""
        return self.request(json.dumps(message).encode('utf-8'))

    def build_environment(self):
        """The BuildEnvironment of the current worker process (asked once per process)."""
        from ..step_hash import BuildEnvironment
        if self._environment is None or self.pid is None:
            if self.pid is None:
                with self._lock:
                    self._kill()
                    self._start()
            report = self.control({'control': 'environment'})
            env = report.get('environment') if isinstance(report, Mapping) else None
            if not isinstance(env, Mapping):
                return None
            self._environment = BuildEnvironment(
                adapter_version=f'{CONSTRUCT_ADAPTER_VERSION}+step-cache', ocp_wheel_sha256=str(env['ocp_wheel_sha256']),
                tolerance_policy=str(env['tolerance_policy']), c_library=str(env['c_library']))
        return self._environment

    def cache_clear(self) -> bool:
        report = self.control({'control': 'cache_clear'})
        return bool(isinstance(report, Mapping) and report.get('ok'))

    def cache_tamper(self, step_hash: str, how: str) -> bool:
        report = self.control({'control': 'cache_tamper', 'step_hash': step_hash, 'how': how})
        return bool(isinstance(report, Mapping) and report.get('ok'))

    def close(self):
        """Kill the process and free this worker's slot. The worker cannot be used again."""
        with self._lock:
            self._finalizer()
