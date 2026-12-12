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


def _extend_path():
    # Only when run as the worker process: the adapter imports consumed_summary from this module and must not have
    # the adapters directory appended to its own sys.path.
    for entry in (str(_HERE), str(_BACKEND.parent), str(_BACKEND)):
        if entry not in sys.path:
            sys.path.append(entry)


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
    """Exercise the compiled decision code at the reviewed limit and allowance floor.

    Each contact value (limit -/+ floor, computed with the same float operation the comparator uses) is probed at
    itself and at its adjacent representable doubles, so a strict/inclusive change at either boundary is visible.
    The probed values are returned exactly (and as float.hex): they agree with the boundary to many digits, so a
    rounded rendering cannot show which side was probed."""
    limit, floor = _finite(request['limit_mm']), _finite(request['allowance_floor_mm'])
    length, width = _finite(request['length_mm']), _finite(request['width_mm'])
    lower, upper = limit - floor, limit + floor
    points = (('below_lower', math.nextafter(lower, -math.inf)), ('lower_contact', lower),
              ('above_lower', math.nextafter(lower, math.inf)), ('below_upper', math.nextafter(upper, -math.inf)),
              ('upper_contact', upper), ('above_upper', math.nextafter(upper, math.inf)))
    comparator = {name: model.verdict(value, floor)['status'] for name, value in points}
    primary = [{'mean_tip_displacement_mm': _PROBE_BASE_MM + step * floor} for step in _PRIMARY_STEPS]
    reference = [{'mean_tip_displacement_mm': _PROBE_BASE_MM + step * floor} for step in _REFERENCE_STEPS]
    measurement = replay.qualified_measurement({'dimensions_mm': [length, width, _PROBE_DEPTH_MM]},
                                               primary, reference, {'relative_error': 0.0})
    return {'comparator': comparator, 'points_mm': dict(points),
            'points_hex': {name: value.hex() for name, value in points},
            'boundaries_mm': {'lower': lower, 'upper': upper},
            'allowance_mm': measurement['numerical_uncertainty_mm'],
            'limit_mm': measurement['limit_mm'], 'depth_mm': _PROBE_DEPTH_MM,
            'euler_bernoulli_mm': measurement['euler_bernoulli_mm']}


def _consumed(model, primary, reference, replay):
    """Values each numerical path reads at run time, taken from the module that uses them.

    primary/reference bind FORCE, MODULUS and POISSON by `from .model import`, so patching or editing one path is not
    visible in tools.wide_beam_fea.model; each is read from its own module. The bending load axis is a code literal
    (+Z: primary's unit_traction uses v[2], reference.solve uses axis=2), not a module setting, so the reported
    resultant direction is that fixed axis and is not separately probed."""
    paths = {}
    for name, module in (('primary', primary), ('reference', reference)):
        paths[name] = {'load_resultant_n': [0.0, 0.0, module.FORCE], 'modulus_mpa': module.MODULUS,
                       'poisson_ratio': module.POISSON}
    # model.equilibrium checks the applied load against model.FORCE on both paths.
    paths['equilibrium'] = {'load_resultant_n': [0.0, 0.0, model.FORCE]}
    # replay's tensile-patch calibration and Euler-Bernoulli estimate.
    paths['calibration'] = {'force_n': replay.FORCE, 'modulus_mpa': replay.MODULUS}
    # model.verdict reads model.LIMIT at call time; replay must call that same function.
    paths['decision'] = {'limit_mm': model.LIMIT, 'verdict_bound': replay.verdict is model.verdict}
    return paths


def _common(values):
    """The one value every consumer uses, or None when any two consumers disagree (never a pick of one of them)."""
    values = list(values)
    first = values[0]
    return first if all(v == first for v in values[1:]) else None


def consumed_summary(paths, receipt_settings):
    """Historical top-level keys (modulus_mpa, poisson_ratio, force_n, load_resultant_n, limit_mm,
    settings_limit_mm), derived from the per-path consumed values rather than copied from a settings document.

    A key is None when the paths that consume it disagree, so a single summary number can never hide a split
    between primary, reference, equilibrium, calibration or decision. settings_limit_mm is the limit written in the
    descriptive settings document bound into receipts (it is not consumed by the comparator)."""
    forces = [paths[name]['load_resultant_n'][2] for name in ('primary', 'reference', 'equilibrium')]
    forces.append(paths['calibration']['force_n'])
    vectors = [tuple(paths[name]['load_resultant_n']) for name in ('primary', 'reference', 'equilibrium')]
    resultant = _common(vectors)
    return {'modulus_mpa': _common([paths['primary']['modulus_mpa'], paths['reference']['modulus_mpa'],
                                    paths['calibration']['modulus_mpa']]),
            'poisson_ratio': _common([paths['primary']['poisson_ratio'], paths['reference']['poisson_ratio']]),
            'force_n': _common(forces),
            'load_resultant_n': None if resultant is None or _common(forces) is None else list(resultant),
            'limit_mm': paths['decision']['limit_mm'] if paths['decision']['verdict_bound'] is True else None,
            'settings_limit_mm': receipt_settings['limit_mm']}


def settings(request):
    from cad_evaluations import wide_beam as grader
    from tools.wide_beam_fea import model, primary, reference, replay

    try:
        probe = _probe(model, replay, request['probe'])
    except Exception as exc:  # NumericalError, KeyError, ValueError: the probe itself is the finding
        probe = {'error': f'{type(exc).__name__}: {exc}'}
    try:
        runtime, runtime_error = replay.runtime(), None
    except Exception as exc:
        runtime, runtime_error = None, f'{type(exc).__name__}: {exc}'
    load = model.SETTINGS['load']
    paths = _consumed(model, primary, reference, replay)
    # The descriptive settings document bound into every receipt; it must describe what the paths consume.
    recorded = {'modulus_mpa': model.SETTINGS['modulus_mpa'], 'poisson_ratio': model.SETTINGS['poisson_ratio'],
                'load_resultant_n': list(load['resultant_n']), 'limit_mm': model.SETTINGS['limit_mm']}
    return {'effective': {
        'grader_case': {'contract': grader.CASE['contract'], 'case_id': grader.CASE['case_id'],
                        'receipt_schema': grader.CASE['receipt_schema'], 'case_sha256': grader.CASE_SHA256},
        'settings_sha256': replay.document_sha256(model.SETTINGS),
        'units': model.SETTINGS['units'],
        'paths': paths,
        'receipt_settings': recorded,
        **consumed_summary(paths, recorded),
        'load_distribution': load['distribution'],
        'support': model.SETTINGS['support'], 'readout': model.SETTINGS['readout'],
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
    _extend_path()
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
