"""Checks ``heat.py`` with OpenFOAM: ``python -m engines.tools.openfoam FOLDER`` in ``backend``, with OpenFOAM installed (written for v1912, as ``apt install openfoam`` gives it on Ubuntu).

1. The setup first proves itself on a published case: SimScale's "Convective heat transfer of a sphere", which is TTLV01 of Code_Aster and of the French guide VPCS.
2. Then a piston's section, the same cells and films as ``heat.Piston``, by ``chtMultiRegionSimpleFoam`` with one solid region and ``externalWallHeatFluxTemperature`` on every wall.

3. ``--burned CASE`` reads a finished run of OpenFOAM's own burning engine, the tutorial ``combustion/XiEngineFoam/kivaTest``, and sets the heat that its wall functions give beside Woschni's for the same gas.

Nothing of Mirum needs OpenFOAM to run; docs/engines/heat.md keeps what came out."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

from engines import heat

HEAD = 'FoamFile {{ version 2.0; format ascii; class {0}; object {1}; }}\n'
SOLID = 'solid'


def _put(path: Path, kind: str, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEAD.format(kind, path.name) + text, encoding='utf-8')


def _case(case: Path, *, k: float, rho: float, cp: float, start: float, patches: dict, steady: bool, end: float, step: float, every: float) -> None:
    """Everything but the mesh. ``patches``: name -> (h, T), or None for a wall that nothing passes, or 'wedge'."""
    _put(case / 'constant/regionProperties', 'dictionary', f'regions ( fluid () solid ({SOLID}) );\n')
    _put(case / 'constant/g', 'uniformDimensionedVectorField', 'dimensions [0 1 -2 0 0 0 0]; value (0 0 0);\n')
    _put(case / f'constant/{SOLID}/thermophysicalProperties', 'dictionary', 'thermoType { type heSolidThermo; mixture pureMixture; transport constIso; thermo hConst; equationOfState rhoConst; specie specie; energy sensibleEnthalpy; }\n'
         f'mixture {{ specie {{ molWeight 27; }} transport {{ kappa {k}; }} thermodynamics {{ Hf 0; Cp {cp}; }} equationOfState {{ rho {rho}; }} }}\n')
    _put(case / 'system/controlDict', 'dictionary', f'application chtMultiRegion; startFrom startTime; startTime 0; stopAt endTime; endTime {end}; deltaT {step}; writeControl runTime; writeInterval {every}; purgeWrite 0; writeFormat ascii; '
         'writePrecision 10; timeFormat general; timePrecision 8; runTimeModifiable false; maxCo 1; maxDi 1e9; adjustTimeStep no;\n')
    schemes = f"ddtSchemes {{ default {'steadyState' if steady else 'backward'}; }} gradSchemes {{ default Gauss linear; }} divSchemes {{ default none; }} laplacianSchemes {{ default Gauss linear corrected; }} interpolationSchemes {{ default linear; }} snGradSchemes {{ default corrected; }}\n"
    solution = 'solvers { h { solver PCG; preconditioner DIC; tolerance 1e-12; relTol 0; } hFinal { $h; } } SIMPLE { nNonOrthogonalCorrectors 0; } PIMPLE { nNonOrthogonalCorrectors 0; nOuterCorrectors 1; } relaxationFactors { equations { h 1; } }\n'
    for place in ('system', f'system/{SOLID}'):
        _put(case / place / 'fvSchemes', 'dictionary', schemes)
        _put(case / place / 'fvSolution', 'dictionary', solution)
    walls = {}
    for name, film in patches.items():
        walls[name] = ('type wedge;' if film == 'wedge' else 'type zeroGradient;' if film is None else
                       f'type externalWallHeatFluxTemperature; mode coefficient; h uniform {film[0]}; Ta constant {film[1]}; kappaMethod solidThermo; value uniform {start};')
    _put(case / f'0/{SOLID}/T', 'volScalarField', f'dimensions [0 0 0 1 0 0 0]; internalField uniform {start}; boundaryField {{ ' + ' '.join(f'{n} {{ {t} }}' for n, t in walls.items()) + ' }\n')
    _put(case / f'0/{SOLID}/p', 'volScalarField', 'dimensions [1 -1 -2 0 0 0 0]; internalField uniform 1e5; boundaryField { ' + ' '.join(f"{n} {{ type {'wedge' if f == 'wedge' else 'calculated'}; value uniform 1e5; }}" for n, f in patches.items()) + ' }\n')


def _run(case: Path, *command: str) -> str:
    env = {'WM_PROJECT_DIR': '/usr/share/openfoam', **os.environ}
    done = subprocess.run([*command], cwd=case, env=env, capture_output=True, text=True)
    (case / f'log.{command[0]}').write_text(done.stdout + done.stderr, encoding='utf-8')
    if done.returncode:
        raise SystemExit(f'{command[0]} failed, see {case}/log.{command[0]}')
    return done.stdout


def _field(path: Path) -> np.ndarray:
    text = path.read_text(encoding='utf-8')
    return np.array([float(x) for x in re.search(r'internalField\s+nonuniform List<scalar>\s*\d+\s*\((.*?)\)', text, re.S)[1].split()])


# ---- the sphere

VPCS = {400: (334, 461), 800: (618, 696), 1200: (774, 828), 1600: (872, 902), 2000: (923, 942), 2400: (956, 962)}  # s: K in the middle and at the surface, the reference on SimScale's page
SPHERE = {'radius': 0.1, 'k': 48.822, 'rho': 7200.0, 'cp': 669.0, 'h': 232.5, 'outside': 1000.0, 'start': 20.0}


def series(r: float, t: float) -> float:
    """The exact answer for the sphere (Carslaw and Jaeger)."""
    s = SPHERE
    a, bi = s['k'] / s['rho'] / s['cp'], s['h'] * s['radius'] / s['k']
    total = 0.0
    for n in range(1, 40):
        low, high = (n - 1) * np.pi + 1e-9, n * np.pi - 1e-9
        for _ in range(80):  # x cot x = 1 - Bi
            x = 0.5 * (low + high)
            low, high = (x, high) if x / np.tan(x) > 1 - bi else (low, x)
        share = 4 * (np.sin(x) - x * np.cos(x)) / (2 * x - np.sin(2 * x))
        y = x * r / s['radius']
        total += share * np.exp(-x * x * a * t / s['radius'] ** 2) * (np.sin(y) / y if y > 1e-9 else 1.0)
    return s['outside'] + (s['start'] - s['outside']) * total


def sphere(root: Path, cells: int = 100, step: float = 2.0) -> list[dict]:
    s, case = SPHERE, root / 'sphere'
    _case(case, k=s['k'], rho=s['rho'], cp=s['cp'], start=s['start'], patches={'outside': (s['h'], s['outside']), 'sides': None}, steady=False, end=2400, step=step, every=400)
    slope, corners = np.tan(np.radians(1.0)), []
    for r in (1e-4, s['radius']):  # a thin pyramid cut from the ball
        z = r / np.sqrt(1 + 2 * slope**2 / 3)
        corners += [(sx * z * slope, sy * z * slope, z) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    _put(case / 'system/blockMeshDict', 'dictionary', 'convertToMeters 1; vertices ( ' + ' '.join('(%.12g %.12g %.12g)' % c for c in corners) + f' ); blocks ( hex (0 1 2 3 4 5 6 7) (1 1 {cells}) simpleGrading (1 1 1) ); edges ();'
         ' boundary ( outside { type wall; faces ((4 5 6 7)); } sides { type wall; faces ((0 3 2 1) (0 1 5 4) (1 2 6 5) (2 3 7 6) (3 0 4 7)); } ); mergePatchPairs ();\n')
    _run(case, 'blockMesh')
    (case / 'constant/polyMesh').rename(case / f'constant/{SOLID}/polyMesh')
    _run(case, 'chtMultiRegionFoam')
    rows = []
    for t, (middle, surface) in VPCS.items():
        T = _field(case / f'{t}/{SOLID}/T')
        half = s['radius'] / cells / 2
        face = (T[-1] * s['k'] / half + s['outside'] * s['h']) / (s['k'] / half + s['h'])
        rows.append({'time_s': t, 'middle_K': float(T[0]), 'middle_exact_K': series(0, t), 'middle_vpcs_K': middle, 'surface_K': float(face), 'surface_exact_K': series(s['radius'], t), 'surface_vpcs_K': surface})
    return rows


# ---- the piston

def _wedge(mesh: Path, solid: np.ndarray, cell: float, sides: list, half: float = np.radians(2.5)) -> np.ndarray:
    """Writes the cells of ``solid`` (radius, depth) as a wedge of 5 degrees. ``sides``: (name, test) for the open faces, asked with (i, j, way). Returns the number of every cell."""
    nr, nz = solid.shape
    number = np.full(solid.shape, -1)
    number[solid] = np.arange(solid.sum())
    label, points = {}, []

    def point(i, j, s):
        key = (i, j, 0 if i == 0 else s)
        if key not in label:
            label[key] = len(points)
            r = i * cell
            points.append((r * np.cos(half), r * np.sin(half) * key[2], -j * cell))
        return label[key]
    inner, open_ = [], {name: [] for name, _ in sides}
    wedges = {-1: [], 1: []}

    def face(corners, out):  # corners in a round; turned so that its normal looks along ``out``
        ids = list(dict.fromkeys(point(*c) for c in corners))
        p = np.array([points[k] for k in ids])
        normal = np.cross(p[1] - p[0], p[2] - p[0])
        return ids if normal @ np.array(out) > 0 else ids[::-1]
    for i, j in zip(*np.nonzero(solid)):
        me = number[i, j]
        for way, (di, dj), corners, out in (('out', (1, 0), [(i + 1, j, -1), (i + 1, j + 1, -1), (i + 1, j + 1, 1), (i + 1, j, 1)], (1, 0, 0)), ('in', (-1, 0), [(i, j, -1), (i, j + 1, -1), (i, j + 1, 1), (i, j, 1)], (-1, 0, 0)),
                                            ('down', (0, 1), [(i, j + 1, -1), (i + 1, j + 1, -1), (i + 1, j + 1, 1), (i, j + 1, 1)], (0, 0, -1)), ('up', (0, -1), [(i, j, -1), (i + 1, j, -1), (i + 1, j, 1), (i, j, 1)], (0, 0, 1))):
            a, b = i + di, j + dj
            if a < 0:
                continue  # the axis has no face
            other = number[a, b] if 0 <= a < nr and 0 <= b < nz else -1
            if other > me:
                inner.append((me, other, face(corners, out)))
            elif other < 0:
                name = next(n for n, test in sides if test(i, j, way))
                open_[name].append((me, face(corners, out)))
        for s in (-1, 1):
            wedges[s].append((me, face([(i, j, s), (i + 1, j, s), (i + 1, j + 1, s), (i, j + 1, s)], (-np.sin(half), s * np.cos(half), 0))))
    inner.sort()
    faces, owner, near, table = [f for *_, f in inner], [a for a, *_ in inner], [b for _, b, _ in inner], []
    for name, rows in [*open_.items(), ('front', wedges[-1]), ('back', wedges[1])]:
        table.append(f"{name} {{ type {'wedge' if name in ('front', 'back') else 'wall'}; nFaces {len(rows)}; startFace {len(faces)}; }}")
        faces += [f for _, f in rows]
        owner += [a for a, _ in rows]
    _put(mesh / 'points', 'vectorField', f'{len(points)}\n(\n' + '\n'.join('(%.12g %.12g %.12g)' % p for p in points) + '\n)\n')
    _put(mesh / 'faces', 'faceList', f'{len(faces)}\n(\n' + '\n'.join(f'{len(f)}({" ".join(map(str, f))})' for f in faces) + '\n)\n')
    _put(mesh / 'owner', 'labelList', f'{len(owner)}\n(\n' + '\n'.join(map(str, owner)) + '\n)\n')
    _put(mesh / 'neighbour', 'labelList', f'{len(near)}\n(\n' + '\n'.join(map(str, near)) + '\n)\n')
    _put(mesh / 'boundary', 'polyBoundaryMesh', f'{len(table)}\n(\n' + '\n'.join(table) + '\n)\n')
    return number


def piston(root: Path, name: str, h: float, T: float, bore: float, p_max: float) -> dict:
    """The same piston by both."""
    ours = heat.Piston(bore, float(heat.crown_thickness(bore, p_max)))
    gas = heat.Film(h, T)
    here = ours.solve(gas)
    top, (side_h, side_T), (under, oil), (inner_h, inner_T) = ours.films(gas)
    case, sides, patches = root / name, [('gas', lambda i, j, way: way == 'up' and j == 0)], {'gas': top}
    for n, (a, b) in enumerate(sorted({(a, b) for a, b in zip(side_h.tolist(), side_T.tolist())})):
        sides.append((f'side{n}', lambda i, j, way, a=a, b=b: way == 'out' and i == ours.nr - 1 and side_h[j] == a and side_T[j] == b))
        patches[f'side{n}'] = (a, b)
    sides += [('oil', lambda i, j, way: way == 'down' and j < ours.nz - 1), ('inside', lambda i, j, way: True)]
    patches.update(oil=(float(under[0]), oil), inside=(inner_h, inner_T), front='wedge', back='wedge')
    _case(case, k=heat.ALLOY_K, rho=2760.0, cp=900.0, start=450.0, patches=patches, steady=True, end=3, step=1, every=3)
    number = _wedge(case / f'constant/{SOLID}/polyMesh', ours.solid, ours.cell, sides)
    _run(case, 'checkMesh', '-region', SOLID)
    _run(case, 'chtMultiRegionSimpleFoam')
    found = _field(case / f'3/{SOLID}/T')[number[ours.solid]]
    mine = here['T'][ours.solid]
    quick = heat.crown(np.array([h]), np.array([T]), np.array([bore]), np.array([ours.thick]))
    return {'case': name, 'cells': int(ours.solid.sum()), 'hottest_cell_mirum_K': float(mine.max()), 'hottest_cell_openfoam_K': float(found.max()), 'coldest_mirum_K': float(mine.min()), 'coldest_openfoam_K': float(found.min()),
            'largest_difference_K': float(np.abs(found - mine).max()), 'crown_middle_mirum_K': here['middle'], 'crown_middle_quick_K': float(quick[0][0])}


# ---- the burning engine

KIVA = {'bore': 0.092, 'stroke': 0.08423, 'rpm': 1500.0, 'walls': {'piston': 433.0, 'liner': 373.0, 'cylinderHead': 383.0}}


def burned(case: Path) -> list[dict]:
    """Heat to the walls at every time that was written, W: what the wall functions of the run give, and Woschni's formula for the same pressure, volume and mean temperature."""
    mesh = case / 'constant/polyMesh'

    def rows(path):
        text = path.read_text(encoding='utf-8')
        return text[text.index('\n(\n') + 3:text.rindex('\n)')].split('\n')

    def values(text):
        found = re.search(r'nonuniform List<scalar>\s*\d+\s*\((.*?)\n?\)', text, re.S)
        return np.array(found[1].split(), float) if found else float(re.search(r'uniform\s+([^;]+);', text)[1])
    faces = [[int(x) for x in row[row.index('(') + 1:-1].split()] for row in rows(mesh / 'faces')]
    owner, near = (np.array([int(x) for x in rows(mesh / name)]) for name in ('owner', 'neighbour'))
    table = (mesh / 'boundary').read_text(encoding='utf-8')
    patches = {name: [int(re.search(name + r'\s*\{[^}]*?' + key + r'\s+(\d+)', table)[1]) for key in ('startFace', 'nFaces')] for name in KIVA['walls']}
    wide, inner = max(map(len, faces)), len(near)
    corners = np.array([f + f[:1] * (wide - len(f)) for f in faces])  # a corner said twice adds a triangle of no area
    speed, swept, first, out = 2 * KIVA['stroke'] * KIVA['rpm'] / 60, np.pi / 4 * KIVA['bore'] ** 2 * KIVA['stroke'], None, []
    for t in sorted((d.name for d in case.iterdir() if re.fullmatch(r'-?\d+(\.\d+)?', d.name) and (d / 'rho').exists()), key=float):
        moved = case / t / 'polyMesh/points'
        q = np.array([[float(x) for x in row[1:-1].split()] for row in rows(moved if moved.exists() else mesh / 'points')])[corners]
        centre, turned = q.mean(1, keepdims=True), np.roll(q, -1, 1)
        parts = np.cross(q - centre, turned - centre) / 2
        S, weight = parts.sum(1), np.linalg.norm(parts, axis=2)
        F = (weight[:, :, None] * (q + turned + centre) / 3).sum(1) / weight.sum(1)[:, None]
        count, C, V = np.zeros(owner.max() + 1), np.zeros((owner.max() + 1, 3)), np.zeros(owner.max() + 1)
        for cells, k in ((owner, slice(None)), (near, slice(inner))):
            np.add.at(C, cells, F[k])
            np.add.at(count, cells, 1)
        C /= count[:, None]
        for cells, k, sign in ((owner, slice(None), 1), (near, slice(inner), -1)):
            np.add.at(V, cells, sign * ((F[k] - C[cells]) * S[k]).sum(1) / 3)
        text = {n: (case / t / n).read_text(encoding='utf-8') for n in ('T', 'p', 'rho', 'alphat')}
        T, p, rho = (np.broadcast_to(values(text[n][text[n].index('internalField'):text[n].index('boundaryField')]), V.shape) for n in ('T', 'p', 'rho'))
        volume, mass = V.sum(), (rho * V).sum()
        p_mean, T_mean = (p * V).sum() / volume, (rho * V * T).sum() / mass
        first = first or (p_mean, volume, T_mean)
        gas = 2.28 * speed + 3.24e-3 * swept * first[2] / (first[0] * first[1]) * max(p_mean - first[0] * (first[1] / volume) ** 1.32, 0)
        h = 3.26 * KIVA['bore'] ** -0.2 * (p_mean / 1e3) ** 0.8 * T_mean**-0.55 * gas**0.8
        foam = woschni = 0.0
        for name, wall in KIVA['walls'].items():
            k = slice(patches[name][0], sum(patches[name]))
            area, cell = np.linalg.norm(S[k], axis=1), owner[k]
            away = ((F[k] - C[cell]) * S[k]).sum(1) / area
            cp = 1100 + 0.15 * (T[cell] - 300)  # J/kgK of burned and fresh gas, near enough
            calm = 1.67212e-6 * wall**0.5 / (1 + 170.672 / wall) / 0.71  # Sutherland, as in the tutorial
            tail = text['alphat'][text['alphat'].index('boundaryField'):]
            foam += float(((calm + values(tail[tail.index(name):])) * cp * (T[cell] - wall) / away * area).sum())
            woschni += float(h * area.sum() * (T_mean - wall))
        out.append({'degrees': float(t), 'bar': p_mean / 1e5, 'mean_K': T_mean, 'openfoam_W': foam, 'woschni_W': woschni})
    return out


if __name__ == '__main__':
    if sys.argv[1] == '--burned':
        found = burned(Path(sys.argv[2]).resolve())
        for row in found:
            print({k: round(v, 2) for k, v in row.items()})
        at = [row['degrees'] for row in found]
        print({k: round(float(np.trapezoid([row[k] for row in found], at)) / 6 / KIVA['rpm'], 2) for k in ('openfoam_W', 'woschni_W')}, 'J in all')
        raise SystemExit
    root = Path(sys.argv[1]).resolve()
    for row in sphere(root):
        print({k: round(v, 1) for k, v in row.items()})
    for row in (piston(root, 'mild', 450, 1014, 0.086, 90e5), piston(root, 'strong', 1300, 1250, 0.100, 150e5)):
        print({k: round(v, 2) if isinstance(v, float) else v for k, v in row.items()})
