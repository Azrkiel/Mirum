"""Offline integration witness for the single Uyan example; not an aircraft grade."""
import argparse
import copy
import hashlib
import json
import math
import os
import platform
import subprocess
import uuid
from importlib import metadata

from uyan.benches import gliders
from pathlib import Path

from engineering.language.semantic import compile_construction
from engineering.program.adapters import morpheus_construct

HERE = Path(__file__).resolve().parent


def construct(binary):
    ir = compile_construction((HERE / 'wing.mir').read_bytes())
    built = morpheus_construct.build(json.loads(ir.ir_bytes), binary=binary)
    if not built.ok:
        raise ValueError('construct_refused')
    return built


def measure(path):
    from OCP.BRep import BRep_Tool
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    reader = STEPControl_Reader()
    if (reader.ReadFile(str(path)) != IFSelect_RetDone or reader.NbRootsForTransfer() != 1
            or reader.TransferRoots() != 1 or reader.NbShapes() != 1):
        raise ValueError('step_transfer')
    shape = reader.OneShape()
    if shape.ShapeType() != TopAbs_SOLID or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError('solid')
    exp = TopExp_Explorer(shape, TopAbs_VERTEX)
    vertices = set()
    while exp.More():
        point = BRep_Tool.Pnt_s(TopoDS.Vertex_s(exp.Current()))
        vertices.add(tuple(round(v, 6) for v in point.Coord()))
        exp.Next()
    expected = {(x, y, z) for x, y in [(0, 0), (150, 0), (105, 550), (15, 550)] for z in (0, 1)}
    if vertices != expected:
        raise ValueError('planform')
    half = max(y for _, y, _ in vertices)
    root = max(x for x, y, _ in vertices if y == 0)
    tip = [x for x, y, _ in vertices if y == half]
    return {'span': 2 * half / 1000, 'root_chord': root / 1000, 'taper': (max(tip) - min(tip)) / root}

SOURCES = {
    'mirum': 'd623590afaaf62959c6d76dc1427c75d6292f5b1',
    'uyan': '5ac2aad534f85d7f04f6392bcd1df83c087ccefc',
    'kernel': '4cd5dfca30c7b89e438020532e278a00dfe16770',
}
UNITS = {'geometry': 'mm', 'length': 'm', 'angle': 'deg', 'mass': 'kg', 'time': 's', 'taper': '1'}
FRAME = 'wing-root-LE; +X aft; +Y starboard; +Z up; projected right half'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def runtime(binary):
    lock = json.loads((HERE / 'runtime.json').read_bytes())
    if digest(binary.read_bytes()) != lock['binary']:
        raise ValueError('binary_pin')
    mirum = HERE.parents[1]
    uyan = Path(gliders.__file__).resolve().parents[3]
    kernel = binary.resolve().parents[3]
    for key, root in [('mirum', mirum), ('uyan', uyan), ('kernel', kernel)]:
        def git(*args):
            return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()
        scope = {'mirum': 'backend/engineering', 'uyan': 'src/uyan', 'kernel': 'native'}[key]
        if (git('rev-parse', 'HEAD:' + scope) != git('rev-parse', SOURCES[key] + ':' + scope)
                or git('status', '--porcelain', '--untracked-files=all', '--', scope)):
            raise ValueError('source_' + key)
    if not Path(morpheus_construct.__file__).resolve().is_relative_to(mirum / 'backend'):
        raise ValueError('adapter_path')
    current = {'sources': SOURCES, 'python': platform.python_version(),
            'packages': {p.name: p.version for p in metadata.distributions()},
            'binary': digest(binary.read_bytes()),
            'reverie': digest((HERE / 'wing.mir').read_bytes())}

    if current != lock:
        raise ValueError('runtime_pin')
    return current | {'adapter': digest(Path(__file__).read_bytes())}


def produce(folder, binary):
    folder.mkdir(exist_ok=False)
    identity = runtime(binary)
    built = construct(binary)
    if built.version['commit'] != SOURCES['kernel'] or built.binary_sha256 != identity['binary']:
        raise ValueError('kernel_identity')
    step = folder / 'wing.step'
    step.write_bytes(built.step)
    measured = measure(step)
    design = copy.deepcopy(gliders.EXAMPLE)
    design['parameters']['wing'].update(measured)
    if design != gliders.EXAMPLE:
        raise ValueError('example_mismatch')
    report = gliders.glider(design, None, lambda _: None).plain()
    if identity != runtime(binary):
        raise ValueError('source_drift')
    record = {'schema': 'mirum.glider.m0/1', 'run': uuid.uuid4().hex, 'units': UNITS,
              'frame': FRAME, 'runtime': identity, 'version': built.version,
              'geometry': digest(built.step), 'measured': measured, 'design': design,
              'report': report, 'scope': 'planform interface only'}
    payload = encode(record)
    (folder / 'record.json').write_bytes(payload)
    return digest(payload)


def read(folder, pin):
    payload = (folder / 'record.json').read_bytes()
    if digest(payload) != pin:
        raise ValueError('record_digest')
    record = json.loads(payload)
    if encode(record) != payload:
        raise ValueError('noncanonical')
    validate(record, folder)
    return record


def check_units(units):
    if units != UNITS:
        raise ValueError('units')


def validate(record, folder):
    required = {'schema', 'run', 'units', 'frame', 'runtime', 'version', 'geometry',
                'measured', 'design', 'report', 'scope'}
    if not isinstance(record, dict) or required - record.keys():
        raise ValueError('missing_field')
    if (set(record) != required or record['schema'] != 'mirum.glider.m0/1'
            or record['scope'] != 'planform interface only'
            or not isinstance(record['run'], str) or uuid.UUID(record['run']).hex != record['run']):
        raise ValueError('schema')
    check_units(record['units'])
    if record['frame'] != FRAME:
        raise ValueError('frame')
    binary = Path(os.environ['MIRUM_MORPHEUS_BIN'])
    if (record['runtime'] != runtime(binary)
            or record['version'] != json.loads(subprocess.check_output([str(binary), 'version'], timeout=10))
            or record['version'].get('commit') != SOURCES['kernel']):
        raise ValueError('runtime')
    step = folder / 'wing.step'
    if not step.is_file() or digest(step.read_bytes()) != record['geometry']:
        raise ValueError('stale_geometry')
    measured = measure(step)
    if (encode(record['design']) != encode(gliders.EXAMPLE) or record['measured'] != measured
            or any(record['design']['parameters']['wing'][k] != x for k, x in measured.items())):
        raise ValueError('design')
    report = record['report']
    if not isinstance(report, dict) or not isinstance(report.get('data'), dict):
        raise ValueError('report')
    checks, data = report.get('checks'), report['data']
    if (report.get('passed') is not True or not isinstance(checks, list) or len(checks) != 14
            or any(not isinstance(c, dict) or c.get('passed') is not True or not isinstance(c.get('name'), str)
                   for c in checks) or len({c['name'] for c in checks}) != 14
            # AeroSandbox reports a 3D reference span, not the projected CAD span.
            or data.get('wing_span_m') != gliders.known(record['design']).build().wing_ref()['b']
            or any(type(data.get(k)) not in (int, float) or not math.isfinite(data[k]) or data[k] <= 0
                   for k in ('glide_distance_m', 'L_over_D'))
            or not math.isclose(data['glide_distance_m'], 10 * data['L_over_D'], rel_tol=1e-8)
            or abs(data['glide_distance_m'] - 115.4) > 0.05):
        raise ValueError('report')

def controls(folder, pin):
    import tempfile

    original = read(folder, pin)
    results = {}
    for label, expected in [('wrong_units', 'units'), ('missing_design', 'missing_field'),
                            ('changed_step', 'stale_geometry')]:
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            record = copy.deepcopy(original)
            step = (folder / 'wing.step').read_bytes()
            if label == 'wrong_units':
                record['units']['geometry'] = 'm'
            elif label == 'missing_design':
                del record['design']
            else:
                step = step.replace(b'550.', b'551.', 1)
                if step == (folder / 'wing.step').read_bytes():
                    raise ValueError('mutation_not_applied')
            payload = encode(record)
            (target / 'record.json').write_bytes(payload)
            (target / 'wing.step').write_bytes(step)
            try:
                read(target, digest(payload))
            except ValueError as exc:
                if str(exc) != expected:
                    raise
                results[label] = str(exc)
            else:
                raise ValueError('accepted_' + label)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--replay', metavar='TRUSTED_RECORD_SHA256')
    args = parser.parse_args()
    pin = args.replay if args.replay is not None else produce(
        args.folder, Path(os.environ['MIRUM_MORPHEUS_BIN']))
    record = read(args.folder, pin)
    summary = {'run': record['run'], 'record_sha256': pin, 'step_sha256': record['geometry'],
               'controls': controls(args.folder, pin), 'contract': 'PASS',
               'flight_validation': 'NOT_RUN', 'scope': record['scope']}
    if args.replay is None:
        with (args.folder / 'summary.json').open('xb') as stream:
            stream.write(encode(summary))
    elif (args.folder / 'summary.json').read_bytes() != encode(summary):
        raise ValueError('summary')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()