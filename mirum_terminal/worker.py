"""Builds one part in its own process: ``python -I worker.py`` with one JSON job on stdin.

Everything here is Mirum's own geometry code; a job is a ready-made shape's sizes or a Reverie design (data). Progress
and the result are JSON lines on stdout. The CAD kernel prints to file descriptor 1, so that is pointed at stderr and
the lines go to a private copy.
"""
from __future__ import annotations

import contextlib
import csv
import json
import os
import re
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

if __package__ in (None, ''):  # run as a script: -I keeps this folder and the current one off sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mirum_terminal import use_backend  # noqa: E402

VIEW_TRIANGLES = 450_000
MOST_TRIANGLES = 3_000_000  # past this a browser struggles, so the part comes without a 3D view
MEMORY_LIMIT = 6 * 1024**3  # the chamber peaks near 2 GB; a runaway design stops here, not the computer
FILE_LIMIT = 2 * 1024**3
SCRIPT_S = 60  # the SolidWorks script needs the part built once more, so a part that took longer comes without it
# Shapes whose inside is the point open cut across Y, this far along: the manifold through its pressure gallery.
CUT = {'rocket-chamber': (1, .5), 'motor-housing': (1, .5), 'valve-manifold': (1, .275)}


class BuildFailed(Exception):
    """The part was not made, in words for the person who asked for it."""


def _limit_memory(memory: int) -> None:
    """Caps this process. Linux and Windows enforce it; macOS accepts it at best."""
    if os.name != 'nt':
        import resource
        for what, limit in ((resource.RLIMIT_AS, memory), (resource.RLIMIT_FSIZE, FILE_LIMIT)):
            with contextlib.suppress(OSError, ValueError):
                resource.setrlimit(what, (limit, limit))
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [('times', ctypes.c_int64 * 2), ('flags', wintypes.DWORD), ('low', ctypes.c_size_t),
                    ('high', ctypes.c_size_t), ('processes', wintypes.DWORD), ('affinity', ctypes.c_size_t),
                    ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [('basic', Basic), ('io', ctypes.c_uint64 * 6), ('process_memory', ctypes.c_size_t),
                    ('job_memory', ctypes.c_size_t), ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    limits = Extended()
    limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.process_memory = memory
    job = kernel.CreateJobObjectW(None, None)  # kept open for the life of the process
    if not (job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        print('no memory limit:', ctypes.get_last_error(), file=sys.stderr)


def _stop_with_parent() -> None:
    """The parent keeps our stdin open. When it closes, the parent is gone or done with us."""
    if os.name == 'nt':
        import ctypes
        import msvcrt
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD] + [ctypes.c_void_p] * 3
        handle = msvcrt.get_osfhandle(0)

    def wait():
        if os.name == 'nt':
            # A waiting read would hold the pipe, and loading any library that looks at stdin would then hang.
            while kernel.PeekNamedPipe(handle, None, 0, None, None, None):
                time.sleep(0.5)
        else:
            while os.read(0, 4096):  # not sys.stdin, whose lock would be held as Python shuts down
                pass
        os._exit(1)
    threading.Thread(target=wait, daemon=True).start()


def _write_json(path: Path, record) -> None:
    text = json.dumps(record, indent=2, sort_keys=True, allow_nan=False)
    text = re.sub(r'\[\n[-+.\deE,\s]+\]', lambda m: ' '.join(m[0].split()).replace('[ ', '[').replace(' ]', ']'), text)  # a row of numbers on one line
    path.write_text(text + '\n', encoding='utf-8')


def _f(value: float, digits: int = 1) -> str:
    return f'{value:,.{digits}f}'


# ------------------------------------------------------------------ meshes for the 3D view

def _index(tris):
    """(positions, triangle indices) with shared corners merged."""
    import numpy as np
    flat = np.ascontiguousarray(tris, dtype=np.float32).reshape(-1, 3)
    points, index = np.unique(flat, axis=0, return_inverse=True)
    return points, index.reshape(-1, 3).astype(np.uint32)


def _simplify(points, faces, target: int):
    import numpy as np
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkDecimatePro
    corners, cells, poly = vtkPoints(), vtkCellArray(), vtkPolyData()
    corners.SetData(numpy_to_vtk(points, deep=True))
    packed = np.hstack([np.full((len(faces), 1), 3, dtype=np.int64), faces.astype(np.int64)]).ravel()
    cells.SetCells(len(faces), numpy_to_vtkIdTypeArray(packed, deep=True))
    poly.SetPoints(corners)
    poly.SetPolys(cells)
    shrink = vtkDecimatePro()
    shrink.SetInputData(poly)
    shrink.SetTargetReduction(1 - target / len(faces))
    shrink.PreserveTopologyOn()
    shrink.Update()
    out = shrink.GetOutput()
    return (vtk_to_numpy(out.GetPoints().GetData()).astype(np.float32),
            vtk_to_numpy(out.GetPolys().GetConnectivityArray()).reshape(-1, 3).astype(np.uint32))


def _solid_mesh(solid, name: str, diagonal: float):
    from mirum_terminal.mesh import triangles
    points, faces = triangles(solid, max(diagonal / 4000, 0.01), 0.15)
    return name, points.astype('float32'), faces.astype('uint32')


def _step_meshes(path: Path, name: str):
    """Meshes of the STEP file on disk, read back, so the view shows what was delivered."""
    import cadquery as cq
    solids = cq.importers.importStep(str(path)).solids().vals()
    diagonal = max(s.BoundingBox().DiagonalLength for s in solids)
    return [_solid_mesh(s, name if len(solids) == 1 else f'{name} {i}', diagonal) for i, s in enumerate(solids, 1)]


# ------------------------------------------------------------------ one function per kind of part

def _chamber(spec, out: Path, say):
    from engineering import regen_mesh
    from mirum_terminal import chamber
    say('Shaping the wall and the cooling channels')
    tris = chamber.build_mesh(spec)
    say(f'Checking {len(tris):,} triangles against the sizes you gave; this is the long part')
    report, cleaned = regen_mesh.verify(spec, tris)
    report['geometry_source'] = 'mirum_terminal_numpy_vtk'
    if not report['passed']:
        raise BuildFailed('The mesh did not match the sizes: ' + '; '.join(report['failures'][:3]))
    regen_mesh.write_stl(out / 'rocket-chamber.stl', cleaned)
    _write_json(out / 'report.json', report)
    say('Preparing the 3D view')
    points, faces = _index(cleaned)
    simplified = len(faces) > VIEW_TRIANGLES
    if simplified:
        points, faces = _simplify(points, faces, VIEW_TRIANGLES)
    names = {'channel_count': 'Channel count along the length', 'hot_wall': 'Wall on the hot side',
             'cold_wall': 'Wall on the outside', 'rib': 'Ribs between channels', 'volume': 'Volume',
             'circuit_fidelity': 'Whole surface matches the design', 'circuit_coverage': 'Every channel is open',
             'wall_thickness': 'Wall thickness everywhere', 'edge_manifold': 'Closed surface'}
    checks = [{'name': label, 'passed': report['checks'][key]['state'] == 'pass'} for key, label in names.items()]
    m = report['measurements']
    facts = [['Metal volume', f'{_f(m["signed_volume_mm3"] / 1000)} cm3'],
             ['Length', f'{_f(spec.total_length_mm)} mm'],
             ['Thinnest rib measured', f'{_f(report["checks"]["rib"]["minimum"], 2)} mm'],
             ['Triangles', f'{len(cleaned):,}']]
    notes = ['There is no 2D drawing: this part is a mesh, which has no exact edges to measure.',
             'Geometry only: no gas flow, heat or strength was calculated. Do not make or fire hardware from it.']
    if simplified:
        notes.append('The 3D view is simplified; the STL has every triangle.')
    return {'simplified': simplified, 'files': [['rocket-chamber.stl', 'the part, as a mesh'], ['report.json', 'every measurement and check']],
            'checks': checks, 'facts': facts, 'notes': notes, 'meshes': [('Chamber', points, faces)]}


def _glider(spec, out: Path, say):
    os.environ.setdefault('MPLCONFIGDIR', str(out.parent / f'{out.name}-matplotlib'))
    from gliders.search import search
    found = out.parent / f'{out.name}-search'

    def progress(p):
        say(f'Tried {p["evaluated"]} of {p["budget"]} designs, {p["feasible"]} can fly')
    say('Loading the flight model')
    report = search(spec, found, progress)
    if not report['candidates']:
        reasons = ', '.join(list(report['rejections'])[:3])
        raise BuildFailed(f'None of the {report["evaluated"]} designs met your limits ({reasons}). '
                          'Allow more span or mass, or try more designs.')
    best = report['candidates'][0]
    folder = found / best['id']
    keep = {'assembly.stl': 'the whole glider', 'three_view.png': 'drawing with the balance point',
            'design.json': 'every number behind the design'}
    files = []
    for path in sorted(folder.iterdir()):
        what = keep.get(path.name) or ('one part, as a mesh' if path.suffix == '.stl' else
                                       'cutting template, full size' if path.suffix == '.svg' else None)
        if what:
            path.replace(out / path.name)
            files.append([path.name, what])
    files.sort(key=lambda f: f[0] not in keep)
    from engineering.regen_mesh import read_stl
    meshes = []
    for path in sorted(out.glob('part_*.stl')):
        meshes.append((path.stem[5:].replace('_', ' ').capitalize(), *_index(read_stl(path))))
    checks = [{'name': n, 'passed': True} for n in ('Balances and trims', 'Stable in pitch, roll and yaw',
                                                    'Below the stall limit', 'Within your size and mass limits')]
    facts = [['Glide ratio', _f(best['L_over_D'])], ['Glide from launch height', f'{_f(best["glide_distance_m"])} m'],
             ['Speed', f'{_f(best["glide_speed_m_s"])} m/s'], ['Mass', f'{_f(best["mass_kg"] * 1000, 0)} g'],
             ['Span', f'{_f(best["overall_span_m"] * 1000, 0)} mm'],
             ['Designs that can fly', f'{report["feasible"]} of {report["evaluated"]}']]
    return {'files': files, 'checks': checks, 'facts': facts, 'meshes': meshes,
            'notes': ['These are predictions from a flight model, not flight tests. Strength was not checked.']}


def _bay(spec, out: Path, say):
    import cadquery as cq
    from engineering.equipment_bay import kernel_inputs, selected_rotation
    from vendor.mirum_kernel import build_delivery, inspect_delivery, parse_design, search_layout
    from vendor.mirum_kernel.exchange import read_step
    design_json, supplier = kernel_inputs(spec.model_dump(mode='json'))
    layout = search_layout(design_json, substitution=supplier)
    angle = selected_rotation(layout)
    design = parse_design(design_json, substitution=supplier, rotation_deg=angle)
    if layout['selected_rotation_deg'] is None:
        need = min((c['predicted_envelope_mm'] for c in layout['candidates']), key=lambda e: e[0] * e[1])
        raise BuildFailed(f'{spec.module_count} modules do not fit in {_f(spec.length_mm, 0)} x '
                          f'{_f(spec.width_mm, 0)} mm. They need about {_f(need[0], 0)} x {_f(need[1], 0)} mm.')
    say('Building the tray and the modules')
    delivery = out.parent / f'{out.name}-delivery'
    build_delivery(design, delivery)
    say('Reading the file back and measuring it')
    report = inspect_delivery(design, delivery)
    if report['outcome'] != 'pass':
        raise BuildFailed('The finished assembly did not pass its own checks')
    (delivery / 'assembly.step').replace(out / 'equipment-bay.step')
    bom = json.loads((delivery / 'bom.json').read_text(encoding='utf-8'))
    _write_json(out / 'parts-list.json', bom)
    _write_json(out / 'report.json', report)
    parts, _ = read_step((out / 'equipment-bay.step').read_bytes(), design.id)
    cq.exporters.export(next(p.solid for p in parts if p.id == 'tray'), str(out / 'tray.step'))
    meshes = []
    for part in parts:
        solid = part.solid.moved(_location(part.location))
        meshes.append(_solid_mesh(solid, (part.id or 'part').replace('-', ' ').capitalize(), spec.length_mm))
    size = report['envelope']['measured_mm']
    rows = report['mounting']['correspondences']
    return {'draw': 'tray.step', 'draw_title': 'Equipment bay tray', 'files': [['equipment-bay.step', 'the assembly'], ['tray.step', 'the tray alone'], ['parts-list.json', 'parts and quantities'],
                      ['report.json', 'every measurement and check']],
            'checks': [{'name': 'Fits the bay', 'passed': True},
                       {'name': f'All {len(rows)} mounting holes line up', 'passed': True},
                       {'name': 'Every part found in the file', 'passed': True}],
            'facts': [['Size', f'{_f(size[0])} x {_f(size[1])} mm'], ['Modules', str(spec.module_count)],
                      ['Modules turned', f'{angle} degrees']], 'notes': [], 'meshes': meshes}


def _location(loc):
    import cadquery as cq
    return cq.Location(loc)


def _dragster(spec, out: Path, say):
    from dragsters.local import generate_result_v2
    say('Building the body, then reading it back and measuring it')
    made = generate_result_v2(spec, out.parent / f'{out.name}-body')
    name = f'dragster-{spec.style.replace("_", "-")}.step'
    (made / 'body.step').replace(out / name)
    (made / 'report.json').replace(out / 'report.json')
    report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
    meshes = _step_meshes(out / name, 'Body')
    checks = [{'name': str(k).replace('_', ' ').capitalize(), 'passed': True} for k in report.get('checks', {})]
    return {'draw': name, 'files': [[name, 'the body'], ['report.json', 'every measurement and check']],
            'checks': checks or [{'name': 'STEP file matches the sizes', 'passed': True}],
            'facts': _solid_facts(out / name),
            'notes': ['Wheels and the CO2 cartridge are not in the file.'], 'meshes': meshes}


def _race_car(car, out: Path, say, beat: float | None = None):
    from dragsters.race import deliver
    try:
        made = deliver.write(car, out, beat=beat, say=say)
    except deliver.CarFailed as exc:
        raise BuildFailed(str(exc)) from None
    spread = made['spread']
    facts = [['Time over 20 m, predicted', f'{made["time_s"]:.3f} s'], ['Likely between', f'{spread["low_s"]:.3f} and {spread["high_s"]:.3f} s'],
             ['Mass without cartridge', f'{_f(made["mass_g"])} g'], ['Drag at 20 m/s', f'{made["drag_n_at_20"]:.3f} N'], ['Lift at 20 m/s', f'{made["lift_n_at_20"]:+.3f} N'],
             ['Top speed', f'{_f(made["top_speed_m_s"])} m/s'], ['Body', f'{made["material"]}, {made["density_g_cm3"]:.3f} g/cm3']]
    if beat is not None:
        facts.insert(2, [f'Faster than {beat:.3f} s', f'{spread["races_won"]:.1%} of simulated races'])
    notes = ['The time is a prediction, not a race. Weigh the finished car and look at the cartridge: 1 g is about 0.01 s.']
    if made['unsure']:
        notes.append(made['unsure'])
    rules = made['rules']
    checks = [{'name': f'All {len(rules)} rules of TSA {made["season"]} are met', 'passed': all(r['passed'] for r in rules)}, *({'name': c['name'], 'passed': c['passed']} for c in made['checks'])]
    meshes = [_solid_mesh(shape, name, 300.0) for name, shape in made['solids']]
    return {'draw': 'race-car-body.step', 'draw_title': 'Race car body', 'draw_known': {'material': f'{made["material"].capitalize()}, {made["density_g_cm3"]:.3f} g/cm3'}, 'files': [['race-car.step', 'the whole car, every part named'], ['race-car-body.step', 'the body alone, to machine or print'],
                      ['scorecard.md', 'every rule, weight, drag and the race'], ['race-car.json', 'the design as numbers, to score or search on from']],
            'checks': checks, 'facts': facts, 'notes': notes, 'meshes': meshes}


def _solid_facts(path: Path):
    import cadquery as cq
    shape = cq.importers.importStep(str(path)).val()
    b = shape.BoundingBox()
    return [['Size', f'{_f(b.xlen)} x {_f(b.ylen)} x {_f(b.zlen)} mm'],
            ['Volume', f'{_f(shape.Volume() / 1000)} cm3']]


def _known(design, result: dict, out: Path) -> dict:
    """Adds what Mirum knows about an electrical component to ``result``: its terminals, its model and what it stands."""
    from mirum_terminal.electrical import component
    if (found := component.of_design(design)) is None:
        return result
    _write_json(out / 'component.json', component.record(found))
    result['files'].append(['component.json', 'its terminals, its model for a simulation, what it stands and where that comes from'])
    result['facts'] += [list(f) for f in found.facts if f[0] != 'ah']
    if found.typical:
        result['notes'].append(f'Differs from maker to maker, and is a typical value here: {_and(list(found.typical))}. Check the data sheet of the one that you buy.')
    return result


def _environment() -> dict:
    """What made a part, for the record of its run."""
    import platform
    from importlib import metadata
    from engineering.program.adapters._occt_construct_worker import environment
    from engineering.program.adapters.occt import CONSTRUCT_ADAPTER_VERSION
    from mirum_terminal import __version__, update
    kernel = next((f'{n} {v}' for n in ('cadquery-ocp', 'cadquery-ocp-novtk') if (v := _version(metadata, n))), 'unknown')
    return {**environment(), 'kernel': kernel, 'adapter': CONSTRUCT_ADAPTER_VERSION, 'python': platform.python_version(),
            'platform': f'{platform.system()} {platform.machine()}', 'mirum': update.version_text(__version__)}


def _version(metadata, name: str) -> str | None:
    with contextlib.suppress(metadata.PackageNotFoundError):
        return metadata.version(name)
    return None


def _reverie(source: bytes, name: str, out: Path, say):
    from mirum_terminal import reverie, steps
    from mirum_terminal.electrical import component
    compiled = reverie.compile_design(source)
    say(f'Building {len(compiled.ir.construction.steps)} steps, then reading the file back and measuring it')
    built = _part(compiled, out)
    if not built.ok:
        d = built.diagnostics[0]
        raise BuildFailed(f'{d.message} ({d.code})')
    built.step_path.replace(out / f'{name}.step')
    (out / f'{name}.mir').write_bytes(source)
    _write_json(out / 'report.json', {'measured': dict(built.measured), 'reread': dict(built.reread),
                                      'requirements': list(built.predicates), 'step_sha256': built.step_sha256})
    a, b = built.measured['volume'], built.reread['volume']
    from engineering.program.run_record import run_record
    _write_json(out / 'run.json', run_record(compiled, source, measured=built.measured, predicates=built.predicates, step_sha256=built.step_sha256,
                                             environment=_environment()))
    asked = [[f'{a["what"][:1].upper()}{a["what"][1:]}, {a["type"]}', a['answer'].replace('_per_', '/')] for a in compiled.asked]
    if asked:
        _write_json(out / reverie.ANSWERS, reverie.answers().record())
    checks = [{'name': 'One closed, valid solid', 'passed': True},
              {'name': 'File reads back with the same volume', 'passed': abs(a - b) <= 1e-6 * abs(a)}]
    labels = {'mass_le': 'Mass limit', 'envelope_le': 'Overall size limit', 'clearance_ge': 'Clearance'}
    notes = []
    for p in built.predicates:
        label = labels.get(p['kind'], p['kind'].replace('_', ' ').capitalize())
        if p['state'] == 'not_evaluated':
            notes.append(f'{p["id"].removeprefix("require.").replace("_", " ").capitalize()} was asked for but '
                         'Mirum cannot measure it here.')
        else:
            checks.append({'name': label, 'passed': p['state'] == 'passed'})
    return {'draw': f'{name}.step', 'files': [[f'{name}.step', 'the part'], [f'{name}.mir', 'the design, which you can edit and build again'],
                      ['report.json', 'every measurement and check'], ['run.json', 'what went in and what came out, for "mirum compare"'],
                      *([[reverie.ANSWERS, 'the table that answered what the design asks']] if asked else [])],
            'checks': checks, 'facts': [*_solid_facts(out / f'{name}.step'), *asked], 'notes': notes, 'steps': steps.listed(source),
            'meshes': _step_meshes(out / f'{name}.step', name.replace('-', ' ').capitalize()), 'colors': [component.color_of(source)]}


def _solid(compiled, part: str) -> tuple:
    """(the shape, what was measured) of a bought part, from the STEP file that its maker gives."""
    from engineering.program import solid_build
    from mirum_terminal import solids
    from mirum_terminal.assembly import label
    digest = compiled.unit(part).file_sha256
    path = solids.file(digest)
    if path is None:
        raise BuildFailed(f'{label(part)}: its STEP file is not there any more. Add it again from its file')
    try:
        return solid_build.read(path, digest)
    except solid_build.Refused as exc:
        raise BuildFailed(f'{label(part)} cannot be used. {exc} ({solid_build.CODE})') from None


def _cell(text: str | None) -> str:
    """Text from a design in a table: never the start of a formula."""
    return '' if text is None else f"'{text}" if text[:1] in '=+-@\t' else text


def _part(compiled, folder: Path):
    """One Reverie part built, saved as ``model.step`` in ``folder``, read back and measured."""
    from engineering.program.adapters import _occt_construct_worker as occt
    from engineering.program.adapters.occt import _construct_result
    from engineering.program.ir_v0_2 import canonical_json_v2
    occt._load_occ()
    report = occt.run_request({'ir': json.loads(canonical_json_v2(compiled.ir)), 'out_dir': str(folder)})
    return _construct_result(report, compiled.ir, folder, 'occt', 0)


def _assembly(model, name: str, out: Path, say, *, strict: bool = False, wires=None, joined=()):
    """Every part built once, placed, checked against all the others, and written as one STEP file."""
    import cadquery as cq
    from engineering.program import assembly_build, assembly_tree, solid_build
    from engineering.program.assembly_certificate import certificate
    from engineering.program.certificate import certificate as part_certificate
    from engineering.program.source_map import source_map
    from mirum_terminal import assembly
    from mirum_terminal.electrical import component
    compiled = assembly.compile_model(model)
    label, names = assembly.label, compiled.names
    parts, work = out / assembly.PARTS, out.parent / f'{out.name}-parts'
    parts.mkdir()
    shapes, certificates, built, bought = {}, {}, {}, {}
    on, boards = model.on_board, dict(model.boards)
    for n, part in enumerate(compiled.parts, 1):
        if part in compiled.bought:
            say(f'Reading and measuring {label(part)}, part {n} of {len(compiled.parts)}')
            shapes[compiled.hashes[part]], bought[part] = _solid(compiled, part)
            certificates[compiled.hashes[part]] = solid_build.certificate(compiled.unit(part), bought[part])
            continue
        what = f'what lies on the {assembly.board_title(on[part])}' if part in on else label(part)
        say(f'Building {what}, part {n} of {len(compiled.parts)}')
        folder, unit, h = work / part, compiled.unit(part), compiled.hashes[part]
        folder.mkdir(parents=True)
        made = built[part] = _part(unit, folder)
        if not made.ok:
            d = made.diagnostics[0]
            raise BuildFailed(f'{label(part)}: {d.message} ({d.code})')
        file = made.step_path
        if part not in on:  # what lies on a board is a block that stands for it, and nobody makes that
            file = made.step_path.replace(parts / f'{assembly.file_name(part)}.step')
        shapes[h] = assembly_build.part_shape(file)
        certificates[h] = part_certificate(unit, source_map(compiled.linked[part]), measurement={
            'ok': True, 'measured': dict(made.measured), 'reread': dict(made.reread),
            'predicates': [dict(p) for p in made.predicates], 'step_sha256': made.step_sha256})
    for path, text in assembly.files(compiled, name).items():
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        (out / path).write_bytes(text)
    say(f'Putting {compiled.placed} parts together and measuring between them')
    found, root, going = {}, compiled.hashes[model.root], _Going(say)
    for h, unit in compiled.graph.units.items():  # every assembly after the ones inside it
        if unit.compiled.unit_kind != 'assembly':
            continue
        measured = found[h] = assembly_build.run(
            compiled.graph, unit=h, shapes=shapes, names=names, step_path=out / f'{name}.step' if h == root else
            parts / f'{assembly.file_name(names[h])}.step' if names[h] in boards else None, going=going)
        measured['parts_built'] = len(built)
        certificates[h] = certificate(unit.compiled, measurement=measured, children=certificates)
    step, (top, nodes) = found[root]['step'], assembly_tree.load(compiled.graph)
    in_file = sum(bought[p]['bodies'] if (p := names[leaf.content_sha256]) in bought else 1 for _, leaf, _ in assembly_tree.leaves(top))
    if not step['matches'] or step['brep']['solids'] != in_file or not step['brep']['max_placement_error_mm'] <= 1e-6:
        raise BuildFailed('The finished file does not hold every part where the design puts it')
    for h, part in assembly_tree.parts_of(top).items():
        part.box = tuple(found[root]['boxes'][h])
    called = {item.name: item.index for item in top.items}
    between = Between(top, compiled, shapes, assembly_build, found[root]['checks'])
    between.wired = {(called[wire], called[there]) for wire, there, _ in joined}
    fits, misfits = [], []
    if boards:
        from mirum_terminal.circuits import fit
        say('Looking whether the circuit board fits' if len(boards) == 1 else 'Looking whether the circuit boards fit')
        fits, misfits = fit.check(between.leaves, between.touching, compiled, shapes, assembly_build, between.box, wires and [
            {'plug': w['plug'], **{k: called.get(w[k], w[k]) for k in ('board', 'to')}} for w in wires], {
            (called[there], plug, called[wire]) for wire, there, plug in joined})
    if strict and (between.overlaps or any(not c['passed'] for c in fits)):  # everything at once: each repair is one request
        raise BuildFailed('. '.join([f'{assembly.OVERLAP}: ' + '; '.join([c['name'] for c in between.checks()] + between.notes())] * bool(between.overlaps) + [
            f'{assembly.MISFIT}: ' + '; '.join(c['name'] for c in fits if not c['passed'])] * any(not c['passed'] for c in fits)))
    listed, notes_on_ways, joints = assembly.parts_list(compiled), [], []
    checks = [{'name': f'{len(listed)} different parts, each {"made of closed, valid solids" if any(b["bodies"] > 1 for b in bought.values()) else "one closed, valid solid"}', 'passed': all(
                   abs(b.measured['volume'] - b.reread['volume']) <= 1e-6 * abs(b.measured['volume']) for b in built.values())},
              {'name': f'All {compiled.things} parts are in the file, each where the design puts it', 'passed': True},
              *between.checks(), *_asked(compiled, found), *_boards(model), *fits]
    for h, measured in found.items():
        rows, said = _ways(measured['checks'], between if h == root else Between.placed(nodes[h], compiled))
        checks += rows
        notes_on_ways += said
        if h == root:
            joints = _joints(compiled.unit(model.root).record, measured['checks'], between)
        if strict and (hit := [r['name'] for r in rows if not r['passed']]):
            raise BuildFailed(f'{assembly.OVERLAP}: on the way of what moves, ' + '; '.join(hit))
    if joints:
        notes_on_ways.append(f'{name}.step has {_and([_position(j) for j in joints])}. A STEP file does not carry the movement; the 3D view does.')
    notes = between.notes() + misfits + notes_on_ways + [f'{assembly.board_title(n)}: {text}' for n, b in model.boards for text in b.record().get('notes', ())]
    for part, made in built.items():
        for p in made.predicates:
            if p['state'] == 'not_evaluated':
                notes.append(f'{label(part)}: {p["id"]} was asked for, but Mirum cannot measure it here.')
            else:
                checks.append({'name': f'{label(part)}: {p["kind"].replace("_", " ")}', 'passed': p['state'] == 'passed'})
    sizes = {part: made.measured['bbox'] for part, made in built.items()} | {part: m['bbox'] for part, m in bought.items()}
    volumes = {part: made.measured['volume'] for part, made in built.items()} | {part: m['volume'] for part, m in bought.items()}
    for board in boards:
        inside = [(assembly_tree.box_of(t, part.box), volumes[names[part.content_sha256]]) for _, part, t in assembly_tree.leaves(nodes[compiled.hashes[board]])]
        sizes[board] = [*(min(b[k] for b, _ in inside) for k in range(3)), *(max(b[k + 3] for b, _ in inside) for k in range(3))]
        volumes[board] = sum(v for _, v in inside)
    with open(out / 'parts-list.csv', 'w', encoding='utf-8', newline='') as handle:
        rows = csv.writer(handle)
        rows.writerow(['part', 'quantity', 'length x (mm)', 'width y (mm)', 'height z (mm)', 'volume of one (cm3)', 'file', *(['bought', 'maker', 'number'] if bought else [])])
        for part, count in listed:
            b = sizes[part]
            rows.writerow([assembly.board_title(part) if part in boards else label(part), count, *(f'{b[k + 3] - b[k]:.2f}' for k in range(3)),
                           f'{volumes[part] / 1000:.3f}', f'{assembly.PARTS}/{assembly.file_name(part)}.step',
                           *(['yes' if part in bought else 'no', _cell(compiled.unit(part).maker), _cell(compiled.unit(part).number)] if part in bought else ['no', '', ''] if bought else [])])
    strange = [p for p in bought if not (compiled.unit(p).number or '').startswith(WIRE)]  # a wire of a device is cut to length, and Mirum drew it
    if strange:
        notes.append(f'Bought, not made: {_and([label(p) for p in strange])}. Mirum measured {"its file" if len(strange) == 1 else "their files"} and knows nothing else about '
                     f'{"it" if len(strange) == 1 else "them"}.')
    _write_json(out / 'report.json', {'touching': between.record(), 'certificates': {names[h]: c for h, c in certificates.items()}})
    low, high = between.box
    volume = sum(volumes[p] * n for p, n in listed)
    say('Preparing the 3D view')
    index = {compiled.hashes[p]: k for k, p in enumerate(compiled.parts)}
    diagonal = max(cq.Shape(s).BoundingBox().DiagonalLength for s in shapes.values())
    meshes = [_solid_mesh(cq.Shape(shapes[h]), label(names[h]), diagonal) for h in index]
    placed = [{'name': label(top.items[leaf.item].name), 'mesh': index[leaf.part], 'group': leaf.item, 'place': leaf.matrix, **({'board': True} if leaf.board else {})} for leaf in between.leaves]
    for j in joints:
        for p in placed:
            if top.items[p['group']].name in j['moves']:
                p['joint'] = j['name']
    return {'draw': f'{name}.mir', 'files': [[f'{name}.step', 'all the parts in place, as one assembly'], [f'{name}.mir', 'the design, which you can edit and build again'],
                      [f'{assembly.PARTS}{os.sep}', f'the design and a STEP file of each of the {len(listed)} parts'],
                      *([[f'{assembly.BOARDS}{os.sep}', 'the design of each circuit board and what Mirum found out about it']] if boards else []),
                      ['parts-list.csv', 'parts, quantities and sizes'], [assembly.LOCK, 'keeps the designs together'],
                      ['report.json', 'every measurement and check']],
            'checks': checks, 'notes': notes, 'meshes': meshes, 'placed': placed, 'joints': joints,
            'colors': [component.color_of(dict(compiled.model.units)[p]) for p in compiled.parts],
            'facts': [['Size', ' x '.join(_f(b - a) for a, b in zip(low, high)) + ' mm'], ['Parts', str(compiled.things)],
                      ['Different parts', str(len(listed))], ['Volume', f'{_f(volume / 1000)} cm3']]}


WIRE = 'Wire '  # what the number of a solid starts with that is a wire of a device


def _routes(job: dict, say) -> dict:
    """Only the ways of the wires of a device, each wire as a STEP file, for ``electrical/finish.py``."""
    from engineering.program import assembly_build, assembly_tree
    from mirum_terminal import assembly
    from mirum_terminal.electrical import routes
    out = Path(job['out'])
    compiled = assembly.compile_model(assembly.Model.of(job['model']))
    shapes, (top, _) = {}, assembly_tree.load(compiled.graph)
    for n, part in enumerate(compiled.parts, 1):
        h = compiled.hashes[part]
        say(f'Building {assembly.label(part)}, part {n} of {len(compiled.parts)}')
        if part in compiled.bought:
            shapes[h] = _solid(compiled, part)[0]
            continue
        folder = out / 'built' / part
        folder.mkdir(parents=True)
        made = _part(compiled.unit(part), folder)
        if not made.ok:
            d = made.diagnostics[0]
            raise BuildFailed(f'{assembly.label(part)}: {d.message} ({d.code})')
        shapes[h] = assembly_build.part_shape(made.step_path)
    import cadquery as cq
    for h, part in assembly_tree.parts_of(top).items():
        b = cq.Shape(shapes[h]).BoundingBox()
        part.box = (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)
    between = Between.placed(top, compiled)
    try:
        found = routes.find(between.leaves, shapes, between.box, job['routes'], say)
    except routes.NoWay as exc:
        raise BuildFailed(f'Wire {exc.wire}: {exc}') from None
    rows = []
    for w in found:
        name = f'{w["name"].lower()}.step'
        cq.exporters.export(cq.Workplane(obj=w.pop('solid')), str(out / name))
        rows.append({**w, 'file': name})
    return {'wires': rows}


def _boards(model) -> list:
    """What the circuit engine found when it made the boards. A board that does not hold is no good in its case either."""
    from mirum_terminal.assembly import board_title
    out = []
    for name, board in model.boards:
        rows, title = board.record()['checks'], board_title(name)
        if board.good:
            out.append({'name': f'{title}: its {len(rows)} checks hold' if len(rows) > 1 else f'{title}: {rows[0]["says"]}', 'passed': True})
        out += [{'name': f'{title}: {r["text"]} {"does not hold" if r["verdict"] == "failed" else "could not be decided"} ({r["says"]})', 'passed': False}
                for r in rows if r['verdict'] != 'passed']
    return out


def _asked(compiled, found: dict) -> list:
    """The gaps that the design itself asks for, as they were measured."""
    from mirum_terminal.assembly import label
    out = []
    for h, measured in found.items():
        record = {c['id']: c for c in compiled.graph.units[h].compiled.record['checks']}
        for check in measured['checks']:
            if check['kind'] != 'clearance':
                continue
            asked = record[check['id']]
            between = ' and '.join(label(s).lower() for s in asked['subjects']) if len(asked['subjects']) > 1 else f'the parts of {label(asked["subjects"][0]).lower()}'
            least = check['min_distance']
            text = f'At least {float(asked["limit"]):g} mm between {between}' + ('' if least is None else f' ({least:.3g} mm)')
            out.append({'name': text, 'passed': check['state'] == 'passed'})
    return out


def _position(joint: dict) -> str:
    return f'{joint["label"].lower()} at {round(joint["at"], 3):g} {"deg" if joint["kind"] == "hinge" else "mm"}'


def _and(said: list) -> str:
    return said[0] if len(said) == 1 else f'{", ".join(said[:-1])} and {said[-1]}'


def _joints(record: dict, measured: list, between) -> list:
    """The joints of an assembly for a picture that moves: each after the one that it rides on, with what it hits and where."""
    from mirum_terminal.assembly import label
    names, hits, nth = (between.names(), {}, {leaf.name: k for k, leaf in enumerate(between.leaves)}) if measured else ({}, {}, {})
    for check in (c for c in measured if c['kind'] == 'moves'):
        for j in check['joints']:
            hits[j['name']] = [{'parts': [names[p] for p in reversed(h['pair'])], 'leaves': [nth[names[p]] for p in h['pair']], 'from': h['from'], 'to': h['to']} for h in j['hits']]
    out, left = [], list(record.get('joints', ()))
    while left:
        j = next(j for j in left if j['on'] is None or j['on'] in {o['name'] for o in out})
        left.remove(j)
        out.append({'name': j['name'], 'label': label(j['name']), 'kind': j['kind'], 'axis': 'XYZ'.index(j['axis']), 'on': j['on'], 'moves': j['moves'],
                    'through': [float(Fraction(x)) for x in j.get('through', '000')], 'from': float(Fraction(j['from'])), 'to': float(Fraction(j['to'])),
                    'at': float(Fraction(j['at'])), 'hits': hits.get(j['name'])})  # None: nobody asked for a check of it
    return out


class _Going:
    """Says which way is being checked, and ends it when it takes more than ``MOST`` seconds in all."""
    MOST = 480

    def __init__(self, say):
        self.say, self.now, self.spent, self.since = say, None, 0.0, 0.0

    def __call__(self, check) -> bool:
        from mirum_terminal.assembly import label
        if check is not self.now:
            self.now, self.since = check, time.monotonic()
            self.say(f'Moving {" and ".join(label(j).lower() for j in check["joints"])} and looking for parts that collide')
        now = time.monotonic()
        self.spent, self.since = self.spent + now - self.since, now
        return self.spent < self.MOST


def _ways(measured: list, between) -> tuple[list, list]:
    """(checks, notes) of what the joints of one assembly hit on their way."""
    from engineering.program.motion import OVERLAP
    from mirum_terminal.assembly import label
    rows, notes, names = [], [], between.names()

    def at(value, unit) -> str:
        return f'{round(float(value), 1) + 0.0:g} {unit}'
    for check in (c for c in measured if c['kind'] == 'moves'):
        if check['state'] == 'not_evaluated':
            rows.append({'name': f'{" and ".join(label(s) for s in check["text"][12:-2].split(", "))}: the way could not be checked, because {check["why"]}', 'passed': False})
            continue
        units, bad = {}, []
        for j in check['joints']:
            unit = units[j['name']] = 'deg' if j['kind'] == 'hinge' else 'mm'
            hits = [f'{label(j["name"])}: {names[h["pair"][1]]} hits {names[h["pair"][0]]} ' + (
                f'from {at(h["from"], unit)} to {at(h["to"], unit)}' if h['to'] > h['from'] else f'at {at(h["at"], unit)}') for h in j['hits']]
            bad += hits
            if not hits:
                near = j['nearest']
                rows.append({'name': f'{label(j["name"])}: nothing in the way from {at(j["from"], unit)} to {at(j["to"], unit)}' + (
                    f' ({near["distance"]:.3g} mm to spare)' if near and j['proven'] else ''), 'passed': True})
                if not j['proven']:
                    notes.append(f'{label(j["name"])}: some parts touch or nearly touch on the way. There Mirum looked every 0.1 mm, so a collision smaller than that can be missed.')
        alone = len(bad)
        for end in check['ends']:
            there = ' and '.join(f'{label(n)} at {at(v, units[n])}' for n, v in end['values'].items())
            bad += [f'{there}: {names[a]} hits {names[b]}' for a, b, shared in end['pairs'] if shared > OVERLAP]
        if len(check['joints']) > 1 and len(bad) == alone:
            rows.append({'name': f'{" and ".join(label(j["name"]) for j in check["joints"])}: nothing collides at any of their ends together', 'passed': True})
        rows += [{'name': text, 'passed': False} for text in bad[:8]]
        if len(bad) > 8:
            rows.append({'name': f'{len(bad) - 8} more collisions on the way; report.json has them', 'passed': False})
    return rows, notes


class Between:
    """How the placed parts lie to each other: which overlap, and which hold on to nothing."""
    TOUCH = 0.01  # mm
    wired = frozenset()  # (a wire, what it is soldered or plugged to), by the places of the two in the assembly

    def __init__(self, top, compiled, shapes: dict, build, measured=()):
        """``measured``: what the design's own checks measured, so that no pair is measured twice."""
        self.place(top, compiled)
        self.strictly = any(check['kind'] == 'no_interference' for check in measured)
        known = {row['key']: (row['distance'], row['overlap']) for check in measured if check['kind'] == 'no_interference' for row in check['classes']}
        for _ in self.measure(shapes, build, known):
            pass

    @classmethod
    def placed(cls, top, compiled) -> 'Between':
        """Only where the parts are and what they are called, with nothing measured."""
        out = cls.__new__(cls)
        out.place(top, compiled)
        return out

    def names(self) -> dict:
        """{where a part is in the assembly, as a check says it: its name}"""
        from engineering.program.spatial import path_text
        return {path_text(leaf.path): leaf.name for leaf in self.leaves}

    def place(self, top, compiled) -> None:
        from collections import namedtuple
        from engineering.program import assembly_tree
        from mirum_terminal.assembly import label
        Leaf = namedtuple('Leaf', 'path part item matrix box name t board')
        self.leaves, counts, self.called, self.strictly = [], {}, [item.name for item in top.items], False
        boards = dict(compiled.model.boards)

        def on_board(path):
            """(the way to the circuit board that this lies on, what the board calls it), or nothing."""
            node = top
            for k, (i, _) in enumerate(path):
                if compiled.names.get(node.content_sha256) in boards:
                    return path[:k] or ((0, 0),), node.items[i].name
                node = node.items[i].child
            return None, None
        for path, part, t in assembly_tree.leaves(top):
            r, v = t
            item = top.items[path[0][0]]
            called = label(item.name)
            board, there = on_board(path)
            if board and there != item.name:
                called += f': {label(there)}'
            elif len(path) > 1:
                called += f': {label(compiled.names[part.content_sha256])}'
            counts[called] = counts.get(called, 0) + 1
            self.leaves.append(Leaf(path, part.content_sha256, path[0][0], [float(x) for i in range(3) for x in (*r[i], v[i])],
                                    assembly_tree.box_of(t, part.box), (called, counts[called]), t, board))
        self.leaves = [leaf._replace(name=f'{leaf.name[0]} {leaf.name[1]}' if counts[leaf.name[0]] > 1 else leaf.name[0]) for leaf in self.leaves]
        self.box = ([min(leaf.box[k] for leaf in self.leaves) for k in range(3)], [max(leaf.box[k + 3] for leaf in self.leaves) for k in range(3)])
        self.overlaps, self.inside, self.touching = [], [], []  # inside: of two parts on the same circuit board

    def measure(self, shapes: dict, build, known: dict):
        """Measures every pair of neighbours and stops after each. ``known`` keeps what was measured, by the two parts and
        how one lies to the other, so that the same pair is never measured again."""
        from engineering.program import assembly_tree, spatial
        for a, b in self._near(self.leaves):
            key = spatial.pose_of(a.part, a.t, b.part, b.t) or ('single', *sorted((spatial.path_text(a.path), spatial.path_text(b.path))))
            if key not in known:
                rel = assembly_tree.compose(assembly_tree.inverse(a.t), b.t)
                apart = build.distance(shapes[a.part], shapes[b.part], rel)
                known[key] = apart, build.overlap(shapes[a.part], shapes[b.part], rel) if apart <= build.TOL else 0.0
            apart, shared = known[key]
            if shared > build.OVERLAP:
                (self.inside if a.board and a.board == b.board else self.overlaps).append((a.name, b.name, shared))
            if apart <= self.TOUCH:
                self.touching.append((a, b))
            yield

    def _near(self, leaves):
        """The pairs whose boxes meet, by a sweep along the longest side."""
        low, high = self.box
        along = max(range(3), key=lambda k: high[k] - low[k])
        open_, near = [], self.TOUCH
        for leaf in sorted(leaves, key=lambda x: x.box[along]):
            open_ = [o for o in open_ if o.box[along + 3] + near >= leaf.box[along]]
            for o in open_:
                if all(o.box[k + 3] + near >= leaf.box[k] and leaf.box[k + 3] + near >= o.box[k] for k in range(3)):
                    yield o, leaf
            open_.append(leaf)

    def items(self, *names) -> list:
        """What the design calls the placements that parts of these names belong to."""
        return [next(self.called[leaf.item] for leaf in self.leaves if leaf.name == name) for name in names]

    def checks(self) -> list:
        overlaps = self.overlaps + self.inside if self.strictly else self.overlaps
        if not overlaps:
            return [{'name': 'No two parts overlap', 'passed': True}]
        worst = sorted(overlaps, key=lambda o: -o[2])
        rows = [{'name': f'{a} and {b} overlap by {shared:,.3g} mm3', 'passed': False} for a, b, shared in worst[:6]]
        if len(worst) > 6:
            rows.append({'name': f'{len(worst) - 6} more pairs overlap; report.json has them', 'passed': False})
        return rows

    def loose(self) -> list:
        """The parts that no chain of touching parts joins to the largest group, as groups of names."""
        at = {id(leaf): k for k, leaf in enumerate(self.leaves)}
        parent = list(range(len(self.leaves)))

        def top(k):
            while parent[k] != k:
                parent[k] = k = parent[parent[k]]
            return k
        for a, b in self.touching:
            parent[top(at[id(a)])] = top(at[id(b)])
        items: dict = {}
        for k, leaf in enumerate(self.leaves):
            items.setdefault(leaf.item, k)
        for a, b in self.wired:
            parent[top(items[a])] = top(items[b])
        first: dict = {}
        for k, leaf in enumerate(self.leaves):  # what is on a board is soldered to it
            if leaf.board:
                parent[top(k)] = top(first.setdefault(leaf.board, k))
        groups: dict = {}
        for k, leaf in enumerate(self.leaves):
            groups.setdefault(top(k), []).append(leaf)
        names = [list(dict.fromkeys(leaf.name.partition(': ')[0] if leaf.board else leaf.name for leaf in g))
                 for g in sorted(groups.values(), key=len, reverse=True)[1:]]
        return names

    def adrift(self, most: int = 5) -> list:
        """``loose`` in words, for a person."""
        loose = self.loose()
        names = [' with '.join(g[:3]) + (f' and {len(g) - 3} more' if len(g) > 3 else '') for g in loose[:most]]
        return [*names, f'{len(loose) - most} more'] if len(loose) > most else names

    def notes(self) -> list:
        adrift = self.adrift()
        out = [f'Not touching the rest: {", ".join(adrift)}. Check that something holds them.'] if adrift else []
        if self.inside and not self.strictly:
            few = '; '.join(f'{a} and {b}' for a, b, _ in self.inside[:4]) + (f' and {len(self.inside) - 4} more pairs' if len(self.inside) > 4 else '')
            out.append(f'On a circuit board the blocks that stand for parts overlap: {few}. They are as large as the room each part keeps free.')
        return out

    def record(self) -> dict:
        return {'overlaps': [{'parts': [a, b], 'volume_mm3': shared} for a, b, shared in self.overlaps + self.inside],
                'touching': [[a.name, b.name] for a, b in self.touching], 'not_touching_the_rest': self.loose()}


def _with_solidworks(result: dict, source: bytes, name: str, out: Path, say, *, took: float) -> dict:
    """``result`` with the script that rebuilds the part in SolidWorks. The part never fails because of it."""
    from mirum_terminal import reverie, solidworks
    if took > SCRIPT_S:
        result['notes'].append('There is no SolidWorks script, because this part takes long to build. '
                               f'"mirum solidworks" on {name}.mir makes it.')
        return result
    if reverie.has_components(source):
        result['notes'].append('There is no SolidWorks script, because the design uses components.')
        return result
    say('Writing the steps for SolidWorks')
    try:
        made = solidworks.make(reverie.compile_design(source), source, name, out)
    except Exception as exc:  # noqa: BLE001 - the part is good without it
        import traceback
        traceback.print_exc()
        result['notes'].append(f'There is no SolidWorks script: {str(exc)[:200] or type(exc).__name__}')
        return result
    result['files'].insert(2, [f'{name}{solidworks.SUFFIX}', 'rebuilds the part in SolidWorks, with steps you can edit'])
    result['notes'] += [f'In SolidWorks: {line}' for line in made.left_out]
    return result


def _script(job: dict, say) -> dict:
    """Only the SolidWorks script, for ``mirum solidworks``."""
    from mirum_terminal import reverie, solidworks
    from mirum_terminal.shapes import SizeError
    from engineering.program.adapters._occt_construct_worker import StepFailure
    source = job['script'].encode()
    try:
        compiled = reverie.compile_design(source)
        if reverie.has_components(source):
            raise BuildFailed('A design that uses components has no SolidWorks script yet. Write their steps out')
        say(f'Building {len(compiled.ir.construction.steps)} steps, to measure each of them')
        made = solidworks.make(compiled, source, job['name'], Path(job['out']))
    except (SizeError, StepFailure) as exc:
        raise BuildFailed(str(exc)) from None
    return {'file': f'{job["name"]}{solidworks.SUFFIX}', 'steps': made.steps, 'left_out': list(made.left_out),
            'tips': list(made.tips)}


def _things(node, compiled, boards, path=(), base=None):
    """(name, where it is, which copies it was made with) of everything that is placed, a circuit board as one thing."""
    from engineering.program import assembly_tree
    base = assembly_tree.IDENTITY if base is None else base
    for it in node.items:
        if getattr(it.child, 'wraps', False):
            yield from _things(it.child, compiled, boards, path, assembly_tree.compose(base, it.base))
            continue
        name = compiled.names[it.child.content_sha256]
        whole = isinstance(it.child, assembly_tree.Part) or name in boards
        for e in assembly_tree._elements(it):
            t = assembly_tree.compose(base, it.element(e))
            if whole:
                yield name, [[*map(float, t[0][i]), float(t[1][i])] for i in range(3)], (*path, it.index)
            else:
                yield from _things(it.child, compiled, boards, (*path, it.index, e), t)


def _whole_drawing(model, folder: Path, *, title: str, name: str, given: dict, own: dict, date: str, paper: str, first_angle: bool,
                   say, more=lambda: True):
    """The drawing of an assembly from the STEP files of its parts. ``own``: what was said for single parts, by design."""
    import numpy as np
    from engineering.program import assembly_tree
    from mirum_terminal import assembly
    from mirum_terminal.drawing import Given, solid, whole
    from mirum_terminal.electrical import component
    compiled, boards = assembly.compile_model(model), dict(model.boards)
    listed, record = [(part, n) for part, n in assembly.parts_list(compiled) if n], compiled.unit(model.root).record
    index, kinds = {part: k for k, (part, _) in enumerate(listed)}, []
    ours = component.within(model.units)  # a battery is bought, whoever drew it
    for part, n in listed:
        board, file = part in boards, assembly.file_name(part)
        kinds.append(whole.Kind(assembly.label(part), n, f'{assembly.BOARDS}/{file}' if board else f'{assembly.PARTS}/{file}.step',
                                solid.load(folder / assembly.PARTS / f'{file}.step'), board, Given(**{**given, **own.get(part, {}), 'notes': ()}),
                                'CIRCUIT BOARD' if board else f'BOUGHT {compiled.bought[part].number or compiled.bought[part].maker or ""}'.strip() if part in compiled.bought
                                else f'BOUGHT: {ours[part]}' if part in ours else '', part in compiled.bought or part in ours))
    loose, _ = assembly_tree.load(compiled.graph, loose=compiled.graph.root)

    def at(values=None):
        return [whole.Placed(index[part], np.array(place), group)
                for part, place, group in _things(assembly_tree.with_joints(loose, record, values), compiled, boards)]
    joints = _joints(record, [], None)
    placed, moves = at(), []
    for j in joints:
        rides = {j['name']}
        while more_ := {o['name'] for o in joints if o['on'] in rides} - rides:
            rides |= more_
        items = {it.index for it in loose.items if any(it.name in o['moves'] for o in joints if o['name'] in rides)}
        ends = {}
        for end in (j['from'], j['to']):
            there = at({**{o['name']: Fraction(o['at']) for o in joints}, j['name']: Fraction(end)})
            ends[end] = {k: p.place for k, p in enumerate(there) if p.group[0] in items}
        moves.append(whole.Move(j['label'], j['kind'] == 'slide', j['axis'], j['from'], j['to'], j['at'], ends))
    shut = at({j['name']: Fraction(0 if j['from'] <= 0 <= j['to'] else j['at']) for j in joints})
    return whole.draw(kinds, placed, shut, moves, title=title, model=f'{name}.step', date=date, given=Given(**given), paper=paper,
                      first_angle=first_angle, say=say, more=more), kinds


def _draw(job: dict, say) -> dict:
    """The 2D drawing of a STEP file. A job of its own, so that a drawing that goes wrong never costs the part."""
    from mirum_terminal import drawing
    from mirum_terminal.drawing import fits, solid, threads
    say('Drawing it for the workshop')
    path, given = Path(job['draw']), job['given']
    if path.suffix.lower() == '.mir':
        return _draw_whole(job, path, given, say)
    if given['own']:
        raise BuildFailed(f'{given["own"][0][1]}= names one part of an assembly, and this is a single part. Leave it out')
    try:
        made = drawing.draw(solid.load(path), title=job['title'], model=path.name, date=job['date'],
                            given=drawing.Given(given['material'], given['finish'], given['tolerance'],
                                                tuple(threads.parse(t) for t in given['threads']), tuple(given['notes']),
                                                tuple(fits.parse(t) for t in given['fits'])),
                            paper=given['paper'], first_angle=given['first_angle'])
    except (drawing.CannotDraw, threads.ThreadError, fits.FitError) as exc:
        raise BuildFailed(str(exc)) from None
    notes = []
    if not made.complete:
        notes.append(f'The drawing does not give every size of this part, such as those of curved surfaces. Send {path.name} with it.')
    return {'files': drawing.write(made, Path(job['out']), f'{path.stem}-drawing'), 'notes': notes,
            'sizes': [s.record() for s in made.sizes],
            'fitted': [f'{s.name} has {held.text}' + (f': {s.where}' if s.where else '') for s, held in made.fitted]}


DRAWING_PARTS_S = 540  # after this no more parts are begun, so that what is drawn by then is kept


def _draw_whole(job: dict, path: Path, given: dict, say) -> dict:
    """The drawing of an assembly that Mirum made, from its design and the STEP files beside it."""
    from mirum_terminal import assembly, drawing
    from mirum_terminal.drawing import whole
    if given['threads'] or given['fits']:
        raise BuildFailed(f'A thread or the tolerance of one size belongs to one part. Give it with that part\'s file in {assembly.PARTS}')
    began, name = time.monotonic(), path.stem
    model, _ = assembly.load(path)
    if not assembly.as_made(model, path.parent):
        raise BuildFailed(f'{path.name} or a design beside it was changed after its parts were made. Make it again, and the drawing comes with it')
    listed, own = [part for part, n in assembly.parts_list(assembly.compile_model(model)) if n], {}
    called = {key: part for k, part in reversed([*enumerate(listed, 1)]) for key in (str(k), part, assembly.label(part).lower(), assembly.file_name(part))}
    for what, part, text in given['own']:
        if part.strip().lower() not in called:
            raise BuildFailed(f'No part is called {part.strip()}. The parts are ' + ', '.join(f'{k} {assembly.label(p)}' for k, p in enumerate(listed, 1)))
        own.setdefault(called[part.strip().lower()], {})[what] = text
    try:
        made, kinds = _whole_drawing(model, path.parent, title=job['title'], name=name, own=own, date=job['date'], paper=given['paper'],
                                     given={k: given[k] for k in ('material', 'tolerance', 'finish')} | {'notes': tuple(given['notes'])},
                                     first_angle=given['first_angle'], say=say, more=lambda: time.monotonic() - began < DRAWING_PARTS_S)
    except drawing.CannotDraw as exc:
        raise BuildFailed(str(exc)) from None
    notes = [f'{kinds[k].name} has no drawing of its own: {why}. Send {kinds[k].file} for it.' for k, why in made.left_out]
    if rough := [kinds[k].name for k, d in made.drawn.items() if not d.complete]:
        notes.append(f'The drawing does not give every size of {_and(rough)}, such as those of curved surfaces. Send {"its file" if len(rough) == 1 else "their files"} in {assembly.PARTS} with it.')
    stems = {k: f'{assembly.PARTS}/{assembly.file_name(listed[k])}-drawing' for k in made.drawn}
    files = whole.write(made, Path(job['out']), f'{name}-assembly', stems)
    if made.drawn:
        files.append((f'{assembly.PARTS}{os.sep}', 'the design, a STEP file and a drawing (DXF) of each part'))
    return {'files': files, 'notes': notes, 'sizes': [], 'fitted': [],
            'parts': [{'number': n, 'name': k.name, 'board': k.board or k.bought, 'material': k.given.material} for n, k in enumerate(kinds, 1)]}


def _compare(wanted: dict, result: dict, out: Path) -> None:
    """Adds how the part's own STEP file agrees with the files it was made from."""
    if not any(wanted.values()):
        return
    step = next((out / name for name, _ in result['files'] if name.endswith('.step')), None)
    if step is None:
        result['notes'].append('This kind of part was not compared with the file it was made from.')
        return
    from mirum_terminal import files
    checks, notes = files.compare(step, wanted)
    result['checks'] += checks
    result['notes'] += notes


# ------------------------------------------------------------------ the job

def run(job: dict, say) -> dict:
    use_backend()
    if 'answers' in job:
        from mirum_terminal import reverie
        reverie.use_answers(job['answers'])
    if 'draw' in job:
        return _draw(job, say)
    if 'script' in job:
        return _script(job, say)
    if 'routes' in job:
        return _routes(job, say)
    from mirum_terminal import assembly, preview, shapes
    out = Path(job['out'])
    title = job['title']
    began = time.monotonic()
    if 'model' in job:
        result = _assembly(assembly.Model.of(job['model']), job['name'], out, say, strict=job.get('strict') is True, wires=job.get('wires'), joined=job.get('joined', ()))
        sizes = job.get('sizes', [])
    elif 'source' in job:
        source = job['source'].encode()
        result = _with_solidworks(_reverie(source, job['name'], out, say), source, job['name'], out, say,
                                  took=time.monotonic() - began)
        sizes = job.get('sizes', [])
    elif 'race' in job:
        from dragsters.race.car import CarSpec
        result, sizes = _race_car(CarSpec.read(job['race']), out, say, job.get('beat')), job.get('sizes', [])
    else:
        shape = shapes.get(job['shape'])
        spec = shape.spec(job['values'])
        values = {**shape.defaults(), **job['values']}
        sizes = [[s.label, f'{values[s.key]} {s.unit}'.strip()] for s in shape.sizes]
        if isinstance(spec, assembly.Model):
            result = _assembly(spec, shape.id, out, say)
        elif isinstance(spec, bytes):
            result = _with_solidworks(_reverie(spec, shape.id, out, say), spec, shape.id, out, say,
                                      took=time.monotonic() - began)
        else:
            build = {'rocket-chamber': _chamber, 'glider': _glider, 'equipment-bay': _bay, 'race-car': _race_car}.get(shape.id, _dragster)
            result = build(spec, out, say)
    if 'model' in job or 'source' in job:
        result = _known(assembly.Model.of(job['model']) if 'model' in job else source, result, out)
    if wanted := job.get('wanted'):
        _compare(wanted, result, out)
    for key, rows in (job.get('more') or {}).items():  # what is known about a device from its simulation
        result[key] = [*result[key], *rows] if key != 'facts' else [*rows, *result[key]]
    result['notes'] = [*job.get('notes', []), *result['notes']]
    meshes, simplified = result.pop('meshes'), result.pop('simplified', False)
    draw = {'draw': result.pop('draw', None), 'draw_title': result.pop('draw_title', title), 'draw_known': result.pop('draw_known', {})}
    with open(out / 'sizes.csv', 'w', encoding='utf-8', newline='') as handle:
        csv.writer(handle).writerows([['size', 'value'], *sizes])
    drawn = [len(faces) for _, _, faces in meshes]
    if max(sum(drawn), sum(drawn[p['mesh']] for p in result.get('placed', ()))) > MOST_TRIANGLES:
        for key in ('placed', 'joints', 'colors'):
            result.pop(key, None)
        result['notes'].append('This part has too much surface detail for the 3D view. The CAD file is complete.')
        return {**result, **draw}
    preview.write_view(out / 'view.html', title, meshes, sizes=sizes, cut=CUT.get(job.get('shape')),
                       simplified=simplified, **result)
    for key in ('placed', 'joints', 'colors'):
        result.pop(key, None)
    result['files'].append(['view.html', 'the 3D view'])
    return {**result, **draw}


def serve(work, *, memory: int, too_big: str) -> int:
    """One job from stdin to ``work(job, say)``, its result to stdout. Shared with ``read_worker.py``."""
    lines = os.fdopen(os.dup(1), 'w', encoding='utf-8', buffering=1)
    os.dup2(2, 1)
    _limit_memory(memory)
    job = json.loads(sys.stdin.buffer.readline())
    _stop_with_parent()

    def say(text: str) -> None:
        lines.write(json.dumps({'progress': text}) + '\n')
    try:
        result = work(job, say)
    except BuildFailed as exc:
        lines.write(json.dumps({'failed': str(exc)}) + '\n')
        return 0
    except MemoryError:
        lines.write(json.dumps({'failed': too_big}) + '\n')
        return 0
    except Exception as exc:  # noqa: BLE001 - one line for the person, the traceback to the log
        import traceback
        traceback.print_exc()
        text = str(exc).strip().splitlines()
        lines.write(json.dumps({'failed': (text[0] if text else type(exc).__name__)[:300], 'unexpected': True}) + '\n')
        return 0
    lines.write(json.dumps({'result': result}, allow_nan=False) + '\n')
    return 0


def main() -> int:
    return serve(run, memory=MEMORY_LIMIT, too_big='The part needs more memory than Mirum allows. Make it simpler.')


if __name__ == '__main__':
    code = main()
    sys.stderr.flush()
    os._exit(code)  # everything is written; leaves without waiting for the thread above
