"""Build and independently reread a reviewed private wide-beam STEP."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engineering.contracts import (ArtifactIdentity, AttemptRecord, EngineeringBrief, Measurement, Outcome,
                                   WideBeamGeometryCheck, wide_beam_geometry_limits)
from engineering.program import wide_beam_bridge as bridge
from process_runner import ProcessRunner


@dataclass(frozen=True)
class PrivateWideBeamBuild:
    attempt: AttemptRecord
    step: bytes


def _step_bytes(path, limit):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing regular wide-beam STEP file')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError('Wide-beam STEP is outside the byte budget')
    return data


async def build_wide_beam(brief: EngineeringBrief) -> PrivateWideBeamBuild:
    brief = EngineeringBrief.model_validate(brief.model_dump())
    if not bridge.study_enabled() or not isinstance(brief.content, bridge.WideBeamBriefContent):
        raise ValueError('Wide-beam private build requires an enabled and finalized wide-beam brief')
    candidate, = bridge.candidates(brief.content)
    case, case_sha256 = bridge._document()
    if case_sha256 != candidate.content.specification.case_sha256:
        raise ValueError('Wide-beam build case differs from the reviewed case')
    limit = case['max_step_bytes']
    request = candidate.model_dump_json().encode()

    with TemporaryDirectory(prefix='mirum-wide-beam-build-') as work:
        workspace = Path(work)
        runner = ProcessRunner(max_processes=1, timeout=30, output_limit=65536, memory_mb=1536)

        async def run(operation):
            command = [sys.executable, '-I', str(Path(__file__).resolve()), operation]
            result = await runner.run(command, input=request, cwd=workspace)
            if result.get('code') or result.get('returncode') != 0:
                raise RuntimeError(f'Wide-beam STEP {operation} worker unavailable')
            return result['stdout']

        try:
            await run('generate')
            step = _step_bytes(workspace / 'generated.step', limit)
            identity = ArtifactIdentity(path='model.step', sha256=sha256(step).hexdigest(), bytes=len(step))
            # Snapshot the exact bytes retained by the parent for the independent reread.
            with (workspace / 'inspect.step').open('xb') as file:
                file.write(step)
            evidence = json.loads(await run('inspect'))
        finally:
            await runner.close()

    if evidence['step_sha256'] != identity.sha256 or evidence['step_bytes'] != identity.bytes:
        raise ValueError('Wide-beam inspection did not bind to the retained STEP bytes')
    geometry = evidence['geometry']
    xmin, ymin, zmin, xmax, ymax, zmax = geometry['bounds_mm']
    origins = (xmin, ymin, zmin)
    dimensions = (xmax - xmin, ymax - ymin, zmax - zmin)
    measurements = (
        *(Measurement(name=f'origin_{axis}_mm', value=value, unit='mm')
          for axis, value in zip('xyz', origins, strict=True)),
        *(Measurement(name=name, value=value, unit='mm')
          for name, value in zip(('length_mm', 'width_mm', 'thickness_mm'), dimensions, strict=True)),
        Measurement(name='max_topology_tolerance_mm', value=geometry['max_topology_tolerance_mm'], unit='mm'),
        Measurement(name='volume_mm3', value=geometry['volume_mm3'], unit='mm3'),
    )
    check = WideBeamGeometryCheck(brief_sha256=candidate.brief_sha256, candidate_sha256=candidate.candidate_sha256,
                                  measurements=measurements, limits=wide_beam_geometry_limits(candidate),
                                  artifacts=(identity,))
    attempt = AttemptRecord(ordinal=0, candidate=candidate, outcome=Outcome.GEOMETRY_BUILT, checks=(check,))
    return PrivateWideBeamBuild(attempt=attempt, step=step)


def _worker(operation):
    candidate = bridge.WideBeamCandidate.model_validate_json(sys.stdin.buffer.read(65536))
    case, case_sha256 = bridge._document()
    spec = candidate.content.specification
    if case_sha256 != spec.case_sha256:
        raise ValueError('Worker case differs from the reviewed case')
    limit = case['max_step_bytes']

    if operation == 'generate':
        import cadquery as cq

        path = Path('generated.step')
        solid = cq.Solid.makeBox(spec.length_mm, spec.width_mm, candidate.thickness_mm)
        cq.exporters.export(solid, str(path), exportType='STEP')
        # OCCT inserts the wall clock in the header. Normalize before snapshotting, then inspect those bytes.
        normalized, count = re.subn(rb"(FILE_NAME\('[^']*',')[0-9T:\-]+(')",
                                    rb"\g<1>2000-01-01T00:00:00\2", _step_bytes(path, limit), count=1)
        if count != 1:
            raise ValueError('Unrecognized wide-beam STEP header')
        path.write_bytes(normalized)
    elif operation == 'inspect':
        from cad_evaluations.stiffness_geometry import inspect_beam

        path = Path('inspect.step')
        step = _step_bytes(path, limit)
        geometry = inspect_beam(path, case)
        if _step_bytes(path, limit) != step:
            raise ValueError('Wide-beam STEP changed during inspection')
        print(json.dumps(dict(step_sha256=sha256(step).hexdigest(), step_bytes=len(step),
                              geometry=geometry), allow_nan=False))
    else:
        raise ValueError('Unsupported wide-beam worker operation')


if __name__ == '__main__':
    _worker(sys.argv[1])
