"""Wide-beam stage worker, run as its own process inside the pinned wide-beam image.

One JSON request on stdin, one JSON object on stdout; OCCT's C-level stdout chatter goes to /dev/null. Operations:

settings  report the constants the solver code actually consumes (tools/wide_beam_fea/model.py and the grader's
          loaded case), run the coarsest solve of each path and report the loads, clamp and readout it applied,
          and exercise the compiled comparator and allowance at the reviewed limit and floor.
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


def _sections(text):
    """CalculiX deck as (upper-case keyword line, data rows)."""
    found = []
    for line in text.splitlines():
        if line.startswith('**') or not line.strip():
            continue
        if line.startswith('*'):
            found.append((line.replace(' ', '').upper(), []))
        elif found:
            found[-1][1].append([cell.strip() for cell in line.split(',') if cell.strip()])
    return found


def _face_fractions(points, grid, serendipity):
    """Share of a uniform face traction carried by each node, from node positions only (not solver weights)."""
    import numpy as np

    yz = points[:, 1:]
    lower, upper = yz.min(axis=0), yz.max(axis=0)
    cells = np.asarray(grid[1:])
    key = np.rint((yz - lower) / (upper - lower) * 2 * cells).astype(int)
    odd = key % 2 == 1
    ends = (key == 0) | (key == 2 * cells)
    if serendipity:
        shared = np.prod(np.where(odd | ends, 1, 2), axis=1)
        factor = np.where(odd.any(axis=1), 1 / 3, -1 / 12)
        return factor * shared / cells.prod()
    return np.prod(np.where(odd, 4., np.where(ends, 1., 2.)) / (6 * cells), axis=1)


def _measured_path(points, loads, displacements, clamped, loaded, grid, reported, *, serendipity):
    """What one path applied and read out, reduced from its own output fields."""
    import numpy as np

    x = points[:, 0]
    root, tip = np.abs(x - x.min()) <= 1e-6, np.abs(x - x.max()) <= 1e-6
    face = points[tip]
    fraction = _face_fractions(face, grid, serendipity)
    total = loads.sum(axis=0)
    center = (face.min(axis=0) + face.max(axis=0)) / 2
    expected = np.zeros_like(loads)
    expected[tip] = fraction[:, None] * total
    return {'force_n': total.tolist(), 'couple_n_mm': np.cross(points - center, loads).sum(axis=0).tolist(),
            'clamp_max_displacement_mm': float(np.abs(displacements[root]).max()),
            'clamp_full_face': bool(np.array_equal(clamped, root)),
            'load_full_face': bool(np.array_equal(loaded, tip)),
            'load_distribution_error_n': float(np.abs(loads - expected).sum()),
            'readout_error_mm': abs(float(fraction @ displacements[tip, 2]) - reported)}


def _primary_applied(primary, geometry, grid, directory):
    import numpy as np

    result = primary.solve(geometry, grid, directory / 'primary.npz')
    with np.load(directory / 'primary.npz', allow_pickle=False) as fields:
        n = fields['dof_locations'].shape[1] // 3
        nodes = fields['dof_locations'].T.reshape(n, 3, 3)
        if not np.array_equal(nodes, np.repeat(nodes[:, :1], 3, axis=1)):
            raise ValueError('primary DOF order')
        masks = []
        for name in ('clamp_dofs', 'tip_dofs'):
            mask = np.zeros(3 * n, dtype=bool)
            mask[fields[name]] = True
            mask = mask.reshape(n, 3)
            if not np.array_equal(mask.any(axis=1), mask.all(axis=1)):
                raise ValueError(name + ' omits a component')
            masks.append(mask.all(axis=1))
        return _measured_path(nodes[:, 0], fields['forces'].reshape(n, 3), fields['displacements'].reshape(n, 3),
                              *masks, grid, result['mean_tip_displacement_mm'], serendipity=False)


def _deck(path):
    """Nodes, clamp and load sets, summed nodal loads and elastic constants of a written reference deck."""
    nodes = {int(row[0]): [float(v) for v in row[1:4]]
             for name, rows in _sections(path.with_name(path.stem + '-mesh.inp').read_text(encoding='ascii'))
             if name.split(',')[0] == '*NODE' for row in rows}
    deck = _sections(path.read_text(encoding='ascii'))

    def rows_of(keyword):
        found, = [rows for name, rows in deck if name == keyword]
        return found

    sets = {name: {int(cell) for row in rows_of('*NSET,NSET=' + name) for cell in row} for name in ('CLAMP', 'TIP')}
    loads = {}
    for node, axis, value in rows_of('*CLOAD'):
        loads.setdefault(int(node), [0., 0., 0.])[int(axis) - 1] += float(value)
    (modulus, poisson), = rows_of('*ELASTIC')
    return nodes, sets, loads, float(modulus), float(poisson)


def _applied(grader, model, primary, reference, replay):
    """Coarsest solve of each path on the registered 8 mm calibration STEP: what is applied, not what is described."""
    from tempfile import TemporaryDirectory
    import numpy as np

    step = grader.PATCH_STEP
    if replay.file_sha256(step) != grader.CASE['reference_patch_sha256']:
        raise ValueError('reference_patch_digest')
    geometry = model.geometry_from_step(step)
    with TemporaryDirectory(prefix='wide-beam-applied-') as work:
        directory = Path(work)
        found = {'primary': _primary_applied(primary, geometry, model.PRIMARY_GRIDS[0], directory)}
        grid, path = model.REFERENCE_GRIDS[0], directory / 'reference.inp'
        result = reference.solve(step, geometry, grid, path)
        nodes, sets, loads, _modulus, _poisson = _deck(path)
        fields = reference.read_dat(path.with_suffix('.dat'))
        moved = {**fields['displacements', 'CLAMP'], **fields['displacements', 'TIP']}
        tags = sorted(nodes)
        points = np.asarray([nodes[tag] for tag in tags])
        missing = [float('nan')] * 3  # a face node without output must not read as fixed
        found['reference'] = _measured_path(
            points, np.asarray([loads.get(tag, [0., 0., 0.]) for tag in tags]),
            np.asarray([moved.get(tag, missing) for tag in tags]),
            np.asarray([tag in sets['CLAMP'] for tag in tags]), np.asarray([tag in sets['TIP'] for tag in tags]),
            grid, result['mean_tip_displacement_mm'], serendipity=True)
        patch = directory / 'tensile-patch.inp'
        reference.solve(step, geometry, grid, patch, tensile=True)
        _nodes, _sets, loads, modulus, poisson = _deck(patch)
        found['tensile_patch'] = {'force_n': np.sum(list(loads.values()), axis=0).tolist(), 'modulus_mpa': modulus,
                                  'poisson_ratio': poisson}
    json.dumps(found, allow_nan=False)  # an unreadable value is a failure, not a setting
    return found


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
    try:
        applied = ({'error': 'pinned runtime unavailable'} if runtime is None
                   else _applied(grader, model, primary, reference, replay))
    except Exception as exc:  # a path that cannot complete its coarse solve is the finding
        applied = {'error': f'{type(exc).__name__}: {exc}'[:500]}
    load = model.SETTINGS['load']
    paths = _consumed(model, primary, reference, replay)
    # The descriptive settings document bound into every receipt; it must describe what the paths consume.
    recorded = {'modulus_mpa': model.SETTINGS['modulus_mpa'], 'poisson_ratio': model.SETTINGS['poisson_ratio'],
                'load_resultant_n': list(load['resultant_n']), 'limit_mm': model.SETTINGS['limit_mm']}
    return {'effective': {
        'grader_case': {'contract': grader.CASE['contract'], 'case_id': grader.CASE['case_id'],
                        'receipt_schema': grader.CASE['receipt_schema'], 'case_sha256': grader.CASE_SHA256},
        'solver_version': replay.SOLVER_VERSION,
        'settings_sha256': replay.document_sha256(model.SETTINGS),
        'units': model.SETTINGS['units'],
        'paths': paths,
        'applied': applied,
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
