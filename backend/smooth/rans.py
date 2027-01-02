"""The second opinion on the air: a 3D flow solution around a shape with OpenFOAM, on a track that moves and with wheels that turn.

Optional. It needs OpenFOAM (``simpleFoam`` and ``snappyHexMesh`` on the PATH; Ubuntu has it as ``openfoam``) and takes
minutes on four cores. ``panels`` gives the quick estimate that the search uses and needs none of that.

Steady, incompressible, k-omega SST, with half of a shape that is its own mirror image in Y = 0.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

NU = 1.5e-5  # m2/s, air at 20 C
RHO = 1.204
TOOLS = ('blockMesh', 'surfaceFeatureExtract', 'snappyHexMesh', 'simpleFoam', 'decomposePar', 'reconstructPar', 'reconstructParMesh', 'mpirun')
ETC = ('/usr/share/openfoam/etc', '/usr/lib/openfoam/openfoam/etc')


@dataclass(frozen=True)
class Piece:
    """One closed surface in the air, from an STL file in millimetres. ``axle`` (x, z) and ``radius`` for one that rolls."""
    name: str
    stl: Path
    axle: tuple | None = None
    radius: float = 0.0
    level: tuple = (4, 5)  # cells of 1.25 mm on the skin, half that where it bends or meets something


def available() -> bool:
    return all(shutil.which(t) for t in TOOLS)


def _env() -> dict:
    env = dict(os.environ)
    for path in ETC:
        if Path(path, 'controlDict').is_file():
            env.setdefault('WM_PROJECT_DIR', str(Path(path).parent))
    env.update(OMPI_ALLOW_RUN_AS_ROOT='1', OMPI_ALLOW_RUN_AS_ROOT_CONFIRM='1', OMP_NUM_THREADS='1')
    return env


HEAD = 'FoamFile\n{{ version 2.0; format ascii; class {cls}; object {obj}; }}\n'


def _write(case: Path, name: str, text: str, cls: str = 'dictionary') -> None:
    path = case / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEAD.format(cls=cls, obj=path.name) + text)


def write_case(case: Path, pieces, *, box, speed: float = 20.0, cores: int = 4, steps: int = 300, every: int = 30, layers: int = 5, cell: float = 20.0, sink: float = 0.4,
               transition: bool = False) -> None:
    """``box`` is (x0, x1, half width, top) of the shape in mm. The track is ``sink`` mm above Z = 0 so that wheels stand on a patch, not a line."""
    x0, x1, half, top = box
    length = x1 - x0
    lo = (x0 - 2.2 * length, 0.0, sink)
    n = [math.ceil(v / cell) for v in (2.2 * length + length + 4.5 * length, max(1.4 * length, 8 * half), max(1.4 * length, 6 * top))]
    hi = tuple(lo[k] + n[k] * cell for k in range(3))
    corners = [(lo[0], lo[1], lo[2]), (hi[0], lo[1], lo[2]), (hi[0], hi[1], lo[2]), (lo[0], hi[1], lo[2]),
               (lo[0], lo[1], hi[2]), (hi[0], lo[1], hi[2]), (hi[0], hi[1], hi[2]), (lo[0], hi[1], hi[2])]
    _write(case, 'system/blockMeshDict', 'scale 0.001;\nvertices (' + ' '.join('(%g %g %g)' % c for c in corners) + f');\nblocks (hex (0 1 2 3 4 5 6 7) ({n[0]} {n[1]} {n[2]}) simpleGrading (1 1 1));\nedges ();\n' + '''boundary (
 inlet { type patch; faces ((0 4 7 3)); }
 outlet { type patch; faces ((1 2 6 5)); }
 middle { type symmetryPlane; faces ((0 1 5 4)); }
 far { type patch; faces ((3 7 6 2) (4 5 6 7)); }
 track { type wall; faces ((0 3 2 1)); }
);
mergePatchPairs ();
''')
    tri = case / 'constant/triSurface'
    tri.mkdir(parents=True, exist_ok=True)
    for p in pieces:
        shutil.copyfile(p.stl, tri / f'{p.name}.stl')
    _write(case, 'system/surfaceFeatureExtractDict', ''.join(f'{p.name}.stl {{ extractionMethod extractFromSurface; includedAngle 150; writeObj no; }}\n' for p in pieces))
    near = f'({(x0 - 12) / 1e3} -1 -1) ({(x1 + 0.3 * length) / 1e3} {(half + 9) / 1e3} {(top + 9) / 1e3})'
    wide = f'({(x0 - 60) / 1e3} -1 -1) ({(x1 + 0.9 * length) / 1e3} {(half + 40) / 1e3} {(top + 40) / 1e3})'
    under = f'({(x0 - 5) / 1e3} -1 -1) ({(x1 + 10) / 1e3} {(half + 4) / 1e3} 0.009)'
    geometry = ''.join(f' {p.name}.stl {{ type triSurfaceMesh; name {p.name}; scale 0.001; }}\n' for p in pieces)
    boxes = ''.join(f' {name} {{ type searchableBox; min {b.split(") (")[0]}); max ({b.split(") (")[1]}; }}\n' for name, b in (('near', near), ('wide', wide), ('under', under)))
    inside = f'({(lo[0] + 7.3) / 1e3} {(hi[1] - 7.7) / 1e3} {(hi[2] - 8.9) / 1e3})'
    _write(case, 'system/snappyHexMeshDict', f'''castellatedMesh true; snap true; addLayers {'true' if layers else 'false'};
geometry {{
{geometry}{boxes}}}
castellatedMeshControls {{
 maxLocalCells 4000000; maxGlobalCells 6000000; minRefinementCells 10; maxLoadUnbalance 0.1; nCellsBetweenLevels 3;
 features ({' '.join(f'{{ file "{p.name}.eMesh"; level {p.level[0]}; scale 0.001; }}' for p in pieces)});
 refinementSurfaces {{ {' '.join(f'{p.name} {{ level ({p.level[0]} {p.level[1]}); patchInfo {{ type wall; }} }}' for p in pieces)} }}
 resolveFeatureAngle 30;
 refinementRegions {{ near {{ mode inside; levels ((1e15 3)); }} wide {{ mode inside; levels ((1e15 2)); }} under {{ mode inside; levels ((1e15 4)); }} }}
 locationInMesh {inside}; allowFreeStandingZoneFaces true;
}}
snapControls {{ nSmoothPatch 3; tolerance 2.0; nSolveIter 40; nRelaxIter 5; nFeatureSnapIter 10; implicitFeatureSnap false; explicitFeatureSnap true; multiRegionFeatureSnap false; }}
addLayersControls {{
 relativeSizes true; layers {{ {' '.join(f'{p.name} {{ nSurfaceLayers {layers}; }}' for p in pieces if p.axle is None)} }}
 expansionRatio 1.3; finalLayerThickness 0.45; minThickness 0.03; nGrow 0; featureAngle 130; slipFeatureAngle 30; nRelaxIter 5; nSmoothSurfaceNormals 1; nSmoothNormals 3;
 nSmoothThickness 10; maxFaceThicknessRatio 0.5; maxThicknessToMedialRatio 0.3; minMedialAxisAngle 90; nBufferCellsNoExtrude 0; nLayerIter 14; nRelaxedIter 6;
}}
meshQualityControls {{
 maxNonOrtho 65; maxBoundarySkewness 20; maxInternalSkewness 4; maxConcave 80; minVol 1e-16; minTetQuality 1e-30; minArea -1; minTwist 0.02; minDeterminant 0.001;
 minFaceWeight 0.05; minVolRatio 0.01; minTriangleTwist -1; nSmoothScale 4; errorReduction 0.75; relaxed {{ maxNonOrtho 75; }}
}}
writeFlags (); mergeTolerance 1e-6;
''')
    walls = '|'.join(p.name for p in pieces)
    k, omega = 1.5 * (0.005 * speed) ** 2, 1.5 * (0.005 * speed) ** 2 / (2 * NU)
    turning = ''
    for p in pieces:
        if p.axle:
            turning += f'''{p.name} {{ type rotatingWallVelocity; origin ({p.axle[0] / 1e3} 0 {p.axle[1] / 1e3}); axis (0 1 0); omega {-speed / (p.radius / 1e3)}; value uniform (0 0 0); }}\n'''
    # The air comes along +X (nose at x = 0), so the track moves along +X too and the foot of a wheel moves with it.
    _write(case, '0/U', f'''dimensions [0 1 -1 0 0 0 0]; internalField uniform ({speed} 0 0);
boundaryField {{
 inlet {{ type fixedValue; value uniform ({speed} 0 0); }} outlet {{ type inletOutlet; inletValue uniform (0 0 0); value uniform ({speed} 0 0); }}
 middle {{ type symmetryPlane; }} far {{ type slip; }} track {{ type fixedValue; value uniform ({speed} 0 0); }}
 "({walls})" {{ type noSlip; }}
 {turning}}}
''', 'volVectorField')
    _write(case, '0/p', f'''dimensions [0 2 -2 0 0 0 0]; internalField uniform 0;
boundaryField {{ inlet {{ type zeroGradient; }} outlet {{ type fixedValue; value uniform 0; }} middle {{ type symmetryPlane; }} far {{ type slip; }} track {{ type zeroGradient; }} "({walls})" {{ type zeroGradient; }} }}
''', 'volScalarField')

    def scalar(name, dims, value, wall):
        _write(case, f'0/{name}', f'''dimensions {dims}; internalField uniform {value};
boundaryField {{ inlet {{ type fixedValue; value uniform {value}; }} outlet {{ type inletOutlet; inletValue uniform {value}; value uniform {value}; }} middle {{ type symmetryPlane; }}
 far {{ type slip; }} track {{ {wall} }} "({walls})" {{ {wall} }} }}
''', 'volScalarField')
    scalar('k', '[0 2 -2 0 0 0 0]', k, 'type kLowReWallFunction; value uniform 1e-8;')
    scalar('omega', '[0 0 -1 0 0 0 0]', omega, f'type omegaWallFunction; blended true; value uniform {omega};')
    scalar('nut', '[0 2 -1 0 0 0 0]', k / omega, 'type nutUSpaldingWallFunction; value uniform 0;')
    if transition:
        scalar('gammaInt', '[0 0 0 0 0 0 0]', 1, 'type zeroGradient;')
        scalar('ReThetat', '[0 0 0 0 0 0 0]', 584, 'type zeroGradient;')
    _write(case, 'constant/transportProperties', f'transportModel Newtonian; nu {NU};\n')
    _write(case, 'constant/turbulenceProperties', f'simulationType RAS; RAS {{ RASModel {"kOmegaSSTLM" if transition else "kOmegaSST"}; turbulence on; printCoeffs off; }}\n')
    more = ' gammaInt ReThetat' if transition else ''
    _write(case, 'system/fvSchemes', '''ddtSchemes { default steadyState; } gradSchemes { default cellLimited Gauss linear 1; }
divSchemes { default none; div(phi,U) bounded Gauss linearUpwind grad(U); div(phi,k) bounded Gauss limitedLinear 1; div(phi,omega) bounded Gauss limitedLinear 1;
 div(phi,gammaInt) bounded Gauss limitedLinear 1; div(phi,ReThetat) bounded Gauss limitedLinear 1; div((nuEff*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear limited 0.5; } interpolationSchemes { default linear; } snGradSchemes { default limited 0.5; } wallDist { method meshWave; }
''')
    _write(case, 'system/fvSolution', f'''solvers {{
 "p" {{ solver GAMG; smoother GaussSeidel; tolerance 1e-8; relTol 0.05; }}
 "(U|k|omega{''.join('|' + m for m in more.split())})" {{ solver smoothSolver; smoother symGaussSeidel; tolerance 1e-9; relTol 0.1; }}
}}
SIMPLE {{ consistent yes; nNonOrthogonalCorrectors 0; residualControl {{ p 1e-6; U 1e-7; }} }}
relaxationFactors {{ equations {{ U 0.8; "(k|omega{''.join('|' + m for m in more.split())})" 0.7; }} fields {{ p 0.8; }} }}
''')
    _write(case, 'system/controlDict', f'''application simpleFoam; startFrom latestTime; startTime 0; stopAt endTime; endTime {steps}; deltaT 1; writeControl timeStep; writeInterval {every};
purgeWrite 3; writeFormat ascii; writePrecision 8; runTimeModifiable false;
''')
    _write(case, 'system/decomposeParDict', f'numberOfSubdomains {cores}; method hierarchical; coeffs {{ n ({cores} 1 1); order xyz; }}\n')


def _run(case: Path, *command, log: str) -> None:
    with open(case / f'log.{log}', 'wb') as out:
        done = subprocess.run(command, cwd=case, stdout=out, stderr=subprocess.STDOUT, env=_env(), check=False)
    if done.returncode:
        tail = (case / f'log.{log}').read_text(errors='replace')[-1500:]
        raise RuntimeError(f'{log} stopped: {tail}')


def solve(case: Path, cores: int = 4) -> None:
    parallel = ['mpirun', '--oversubscribe', '-np', str(cores)]
    _run(case, 'blockMesh', log='blockMesh')
    _run(case, 'surfaceFeatureExtract', log='features')
    _run(case, 'decomposePar', '-force', log='decompose')
    _run(case, *parallel, 'snappyHexMesh', '-overwrite', '-parallel', log='mesh')
    # The fields were spread over the plain box: gather the mesh and spread both again.
    _run(case, 'reconstructParMesh', '-constant', log='gather')
    for part in case.glob('processor*'):
        shutil.rmtree(part)
    _run(case, 'decomposePar', '-force', log='decompose2')
    _run(case, *parallel, 'simpleFoam', '-parallel', log='solve')
    _run(case, 'reconstructPar', log='gather2')
    for part in case.glob('processor*'):
        shutil.rmtree(part)


def _numbers(path: Path, width: int, after: str | None = None):
    """The list of numbers in an OpenFOAM ASCII file: ``width`` per row (0: faces, as corner count and corners)."""
    import numpy as np
    text = path.read_bytes()
    start = text.index(after.encode()) if after else text.index(b'\n(')
    if after:
        rest = text[start:start + 200]
        if b'nonuniform' not in rest[:60]:
            return None
    begin = text.index(b'(', text.index(b'\n', start) if after else start)
    end = text.index(b'\n)', begin)
    block = text[begin + 1:end].replace(b"(", b" ").replace(b")", b" ")
    data = np.array(block.split(), dtype=float if width else np.int64)
    return data.reshape(-1, width) if width > 1 else data


def _face_rows(path: Path) -> list:
    """The faces of a mesh, each as ``n(c1 .. cn)``. OpenFOAM writes a face with more than ten corners over many lines, one for each corner, with an empty line before and after."""
    body = b'\n' + path.read_bytes().split(b'\n(\n', 1)[1].rsplit(b'\n)', 1)[0] + b'\n'
    body = re.sub(rb'\n+(\d+)\n\(\n([\d\n]+)\n\)\n+', lambda m: b'\n' + m[1] + b'(' + m[2].replace(b'\n', b' ') + b')\n', body)
    return body.strip().split(b'\n')


def _faces(path: Path, first: int, count: int):
    return [[int(v) for v in row[row.index(b'(') + 1:-1].split()] for row in _face_rows(path)[first:first + count]]


def read_forces(case: Path, names, speed: float = 20.0) -> dict:
    """Per piece, for the whole shape and in mm2: drag and lift areas split into pressure and friction, taken from the pressure and the wall
    friction on every face. ``swing`` is how much the drag still moved over the last three saved steps. ``along`` is where the drag comes from."""
    import numpy as np
    mesh = case / 'constant/polyMesh'
    text = (mesh / 'boundary').read_text()
    points, owner = _numbers(mesh / 'points', 3), _numbers(mesh / 'owner', 1).astype(int)
    times = sorted((p for p in case.iterdir() if p.name.isdigit() and p.name != '0'), key=lambda p: int(p.name))
    patches = {}
    for name in names:
        found = re.search(rf'\b{name}\s*\{{([^}}]*)\}}', text)[1]
        first, count = int(re.search(r'startFace\s+(\d+)', found)[1]), int(re.search(r'nFaces\s+(\d+)', found)[1])
        area, middle = np.zeros((count, 3)), np.zeros((count, 3))
        for k, corners in enumerate(_faces(mesh / 'faces', first, count)):
            p = points[corners]
            c = p.mean(axis=0)
            fan = np.cross(p - c, np.roll(p, -1, axis=0) - c) / 2
            size = np.linalg.norm(fan, axis=1)
            area[k], middle[k] = fan.sum(axis=0), ((p + np.roll(p, -1, axis=0) + c) / 3 * size[:, None]).sum(axis=0) / max(size.sum(), 1e-30)
        patches[name] = (first, count, area, middle, owner[first:first + count])
    # Cell middles: the average of the middles of a cell's faces is close enough for the distance to the wall of a layer cell.
    cells = {n for p in patches.values() for n in p[4]}
    total, seen = _cell_middles(mesh, points, owner, cells)
    q = speed**2 / 2
    out = {name: [] for name in names}
    for time in times:
        u, p = _numbers(time / 'U', 3, 'internalField'), _numbers(time / 'p', 1, 'internalField')
        nut_text = (time / 'nut').read_text()
        u_text = (time / 'U').read_text()
        for name, (_, count, area, middle, own) in patches.items():
            size = np.linalg.norm(area, axis=1)
            normal = area / size[:, None]  # out of the air, into the shape
            wall = _patch(u_text, name, count, 3)
            nut = _patch(nut_text, name, count, 1)[:, 0]
            distance = np.abs(((middle - total[own]) * normal).sum(axis=1))
            slip = u[own] - wall
            slip -= (slip * normal).sum(axis=1)[:, None] * normal
            rub = (NU + nut)[:, None] * slip / distance[:, None] * size[:, None]
            push = p[own][:, None] * area
            arm = middle[:, 2:3] * (push + rub)[:, :1] - middle[:, :1] * (push + rub)[:, 2:3]
            out[name].append((push.sum(axis=0), rub.sum(axis=0), arm.sum(), (push + rub)[:, 0], middle[:, 0]))
    scale, record = 2 / q * 1e6, {}
    for name, rows in out.items():
        drags = [(a[0] + b[0]) * scale for a, b, *_ in rows]
        push, rub = np.mean([r[0] for r in rows], axis=0) * scale, np.mean([r[1] for r in rows], axis=0) * scale
        edges = np.linspace(rows[-1][4].min(), rows[-1][4].max(), 25)
        record[name] = {'drag_area': float(push[0] + rub[0]), 'pressure_drag': float(push[0]), 'friction_drag': float(rub[0]), 'lift_area': float(push[2] + rub[2]),
                        'pitch_volume': float(np.mean([r[2] for r in rows]) * scale * 1e3), 'swing': float(max(drags) - min(drags)) / 2,
                        'along': [[float(e) * 1e3 for e in edges], [float(v) * scale for v in np.histogram(rows[-1][4], edges, weights=rows[-1][3])[0]]]}
    return record


def _patch(text: str, name: str, count: int, width: int):
    import numpy as np
    block = text[text.index('boundaryField'):]
    block = block[re.search(rf'\n\s*{name}\s*\n\s*\{{', block).end():]
    block = block[:block.index('\n    }')]
    if not re.search(r'\n\s*value\s', block):  # a wall that stands still
        return np.zeros((count, width))
    value = block[re.search(r'\n\s*value\s', block).start():].lstrip()
    if value[:40].split()[1] == 'uniform':
        numbers = re.sub(r'[()]', ' ', value[:value.index(';')]).split()[2:]
        return np.tile(np.array(numbers, float), (count, 1))
    begin = value.index('(')
    return np.array(re.sub(r'[()]', ' ', value[begin:value.rindex(')')]).split(), float).reshape(-1, width)


def _cell_middles(mesh: Path, points, owner, wanted):
    import numpy as np
    neighbour = _numbers(mesh / 'neighbour', 1).astype(int)
    rows = _face_rows(mesh / 'faces')
    flat = np.array(b' '.join(rows).replace(b'(', b' ').replace(b')', b' ').split(), dtype=np.int64)
    # rows are "n c1 .. cn": walk them by their counts
    lines = len(rows)
    starts = np.empty(lines, np.int64)
    counts = np.array([int(r[:r.index(b'(')]) for r in rows], np.int64)
    starts = np.concatenate([[0], np.cumsum(counts + 1)[:-1]]) + 1
    face_of = np.repeat(np.arange(lines), counts)
    index = np.repeat(starts - np.concatenate([[0], np.cumsum(counts)[:-1]]), counts) + np.arange(counts.sum())
    middle = np.stack([np.bincount(face_of, points[flat[index], k], minlength=lines) for k in range(3)], axis=1) / counts[:, None]
    size = int(max(owner.max(), neighbour.max(initial=0))) + 1  # the last cell can be the neighbour of all its faces and own none
    total, seen = np.zeros((size, 3)), np.zeros(size)
    for cells, faces in ((owner, np.arange(lines)), (neighbour, np.arange(len(neighbour)))):
        seen += np.bincount(cells, minlength=size)
        for k in range(3):
            total[:, k] += np.bincount(cells, middle[faces, k], minlength=size)
    return total / seen[:, None], seen
