"""Wide-beam stage worker, run as its own process inside the pinned wide-beam image.

One JSON request on stdin, one JSON object on stdout; OCCT's C-level stdout chatter goes to /dev/null. Operations:

settings  report the constants the solver code actually consumes (tools/wide_beam_fea/model.py and the grader's
          loaded case) and exercise the compiled comparator and allowance at the reviewed limit and floor.
          It does not judge; the adapter compares this report with the reviewed case.
generate  export the uniform 100 x 20 x h prism through the grader's own deterministic fixture path into an empty
          private directory.
inspect   reread one STEP twice: with the product OCCT measurement (_occt_measure.measure_step, independent of the
          grader) and with the grader's admission rules (stiffness_geometry.inspect_beam).

Failures are reported as {"error": "..."} so the adapter can record the reason; a crash exits nonzero.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_BACKEND = _HERE.parents[2]
for _entry in (str(_HERE), str(_BACKEND.parent), str(_BACKEND)):
    if _entry not in sys.path:
        sys.path.append(_entry)

# Synthetic refinement sequences whose only binding allowance term is the floor (see _probe).
_PRIMARY_STEPS = (0.0, 10.0, 10.5, 10.6)
_REFERENCE_STEPS = (0.0, 10.1, 10.59)
_PROBE_BASE_MM = 0.3
_PROBE_DEPTH_MM = 7.0


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _finite(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError('non-finite request value')
    return value


def _probe(model, replay, request):
    """Exercise the compiled decision code at the reviewed limit and allowance floor."""
    limit, floor = _finite(request['limit_mm']), _finite(request['allowance_floor_mm'])
    length, width = _finite(request['length_mm']), _finite(request['width_mm'])
    delta = 1e-9 * max(1.0, abs(limit))
    points = (('below', limit - floor - delta), ('lower_contact', limit - floor),
              ('upper_contact', limit + floor), ('above', limit + floor + delta))
    comparator = {name: model.verdict(value, floor)['status'] for name, value in points}
    primary = [{'mean_tip_displacement_mm': _PROBE_BASE_MM + step * floor} for step in _PRIMARY_STEPS]
    reference = [{'mean_tip_displacement_mm': _PROBE_BASE_MM + step * floor} for step in _REFERENCE_STEPS]
    measurement = replay.qualified_measurement({'dimensions_mm': [length, width, _PROBE_DEPTH_MM]},
                                               primary, reference, {'relative_error': 0.0})
    return {'comparator': comparator, 'allowance_mm': measurement['numerical_uncertainty_mm'],
            'limit_mm': measurement['limit_mm'], 'depth_mm': _PROBE_DEPTH_MM,
            'euler_bernoulli_mm': measurement['euler_bernoulli_mm']}


def settings(request):
    from cad_evaluations import wide_beam as grader
    from tools.wide_beam_fea import model, replay

    try:
        probe = _probe(model, replay, request['probe'])
    except Exception as exc:  # NumericalError, KeyError, ValueError: the probe itself is the finding
        probe = {'error': f'{type(exc).__name__}: {exc}'}
    try:
        runtime, runtime_error = replay.runtime(), None
    except Exception as exc:
        runtime, runtime_error = None, f'{type(exc).__name__}: {exc}'
    load = model.SETTINGS['load']
    return {'effective': {
        'grader_case': {'contract': grader.CASE['contract'], 'case_id': grader.CASE['case_id'],
                        'receipt_schema': grader.CASE['receipt_schema'], 'case_sha256': grader.CASE_SHA256},
        'settings_sha256': replay.document_sha256(model.SETTINGS),
        'units': model.SETTINGS['units'],
        'modulus_mpa': model.MODULUS, 'poisson_ratio': model.POISSON, 'force_n': model.FORCE,
        'load_resultant_n': list(load['resultant_n']), 'load_distribution': load['distribution'],
        'support': model.SETTINGS['support'], 'readout': model.SETTINGS['readout'],
        'limit_mm': model.LIMIT, 'settings_limit_mm': model.SETTINGS['limit_mm'],
        'geometry_tolerance_mm': model.GEOMETRY_TOL,
        'probe': probe, 'runtime': runtime, 'runtime_error': runtime_error,
    }}


def generate(request):
    from tools.wide_beam_fea import replay

    thickness = _finite(request['thickness_mm'])
    directory = Path(request['directory'])
    if not directory.is_dir() or any(directory.iterdir()):
        raise ValueError('generation directory must exist and be empty')
    # Same exporter call and basename as `python -m cad_evaluations.wide_beam fixture`, so bytes are reproducible.
    path = directory / 'fixture.step'
    replay.make_fixture(path, thickness)
    data = path.read_bytes()
    return {'path': path.name, 'step_sha256': _sha256(data), 'bytes': len(data)}


def inspect(request):
    from _occt_measure import measure_step
    from cad_evaluations.stiffness_geometry import InvalidGeometry, inspect_beam
    from cad_evaluations.wide_beam import CASE

    path = Path(request['step'])
    data = path.read_bytes()
    result = {'step_sha256': _sha256(data), 'bytes': len(data)}
    measured = measure_step(str(path))
    table = measured.get('table') if isinstance(measured, dict) else None
    if table is None:
        result['independent'] = {'error': str((measured or {}).get('error', 'native_failed'))}
    else:
        result['independent'] = {'method': 'occt_measure_step_bounds', 'solid_count': table['solid_count'],
                                 'closed_solid_count': table['closed_solid_count'], 'bounds_mm': table['bounds'],
                                 'volume_mm3': table['volume'], 'native_versions': table['native_versions']}
    try:
        result['admission'] = {'geometry': inspect_beam(path, CASE)}
    except InvalidGeometry as exc:
        result['admission'] = {'invalid': str(exc), 'boundary': exc.boundary}
    except Exception as exc:
        result['admission'] = {'error': f'{type(exc).__name__}: {exc}'}
    if _sha256(path.read_bytes()) != result['step_sha256']:
        result = {'error': 'step_changed_during_inspection'}
    return result


OPERATIONS = {'settings': settings, 'generate': generate, 'inspect': inspect}


def main():
    real_stdout = os.dup(1)
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.close(devnull)
    try:
        request = json.loads(sys.stdin.read())
        handler = OPERATIONS.get(request.get('operation'))
        if handler is None:
            raise ValueError(f"unsupported operation {request.get('operation')!r}")
        response = handler(request)
        payload = json.dumps(response, sort_keys=True, allow_nan=False)
    except Exception as exc:
        payload = json.dumps({'error': f'{type(exc).__name__}: {exc}'}, sort_keys=True)
    data = (payload + '\n').encode('utf-8')
    while data:
        data = data[os.write(real_stdout, data):]
    os.close(real_stdout)


if __name__ == '__main__':
    main()
