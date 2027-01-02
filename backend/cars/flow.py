"""The slow answer on the air: the finished skin with turning wheels on a moving road, solved in 3D by OpenFOAM through ``smooth.rans``.

``smooth.rans`` was written for bodies some 300 mm long, with cells in millimetres. A car goes in as a model of 1 to 16 in air sixteen times as fast. For air that does not compress that is the same flow, number
for number: the same Reynolds number, and forces that scale with the square of the size."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import numpy as np

SCALE = 16.0
SPEED = 70.0  # m/s at full size
ROUGH = {'cell': 28.0, 'layers': 4, 'steps': 150}  # what the learned air learns from: a minute or two
SORTING = {'cell': 28.0, 'layers': 4, 'steps': 150}  # what sorts the leaders of a search: a third of the time, and within 2 to 6 % in drag of the long one
SETTLED = {'cell': 28.0, 'layers': 4, 'steps': 600}  # what decides between finalists: the mean of many steps, within 3 % in drag of a grid with nearly three times the cells


def mesh(shell, along=260, around=140):
    """Closed triangles of both halves, mm at full size: (points, faces)."""
    s = np.concatenate([np.linspace(0, 0.12, 40, endpoint=False), np.linspace(0.12, 1, along - 40)])
    g = shell.grid(along, around, s)
    g[..., 1] = np.maximum(g[..., 1], 0.0)
    n, m, _ = g.shape
    points = np.concatenate([g.reshape(-1, 3), (g * [1, -1, 1]).reshape(-1, 3)])
    i, j = np.meshgrid(np.arange(n - 1), np.arange(m - 1), indexing='ij')
    a, b, c, d = i * m + j, (i + 1) * m + j, (i + 1) * m + j + 1, i * m + j + 1
    left = np.concatenate([np.stack([a, b, c], -1).reshape(-1, 3), np.stack([a, c, d], -1).reshape(-1, 3)])
    right = left[:, ::-1] + n * m
    # the flat tail: strips between the two halves
    e = (n - 1) * m + np.arange(m)
    tail = np.concatenate([np.stack([e[:-1], e[:-1] + n * m, e[1:]], -1), np.stack([e[1:], e[:-1] + n * m, e[1:] + n * m], -1)])
    faces = np.concatenate([left, right, tail])
    # points on the middle plane belong to both halves
    key = np.round(points, 4)
    _, first, back = np.unique(key, axis=0, return_index=True, return_inverse=True)
    points, faces = points[first], back.reshape(-1)[faces]
    good = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    return points, faces[good]


def wheel(x, y, tyre, count=120, bevel=0.018):
    """A tyre as a turned shape, mm."""
    R, w, b = tyre.outer / 2, tyre.width / 2, bevel
    rim = [(R * 0.0, -w * 0.94), (R * 0.70, -w * 0.94), (R * 0.93, -w), (R - b * 0.3, -w + b), (R, -w + 2 * b), (R, w - 2 * b), (R - b * 0.3, w - b), (R * 0.93, w), (R * 0.70, w * 0.94), (0.0, w * 0.94)]
    t = np.linspace(0, 2 * np.pi, count, endpoint=False)
    points, faces = [], []
    for r, yy in rim:
        points.append(np.stack([x + r * np.cos(t), np.full(count, y + yy), tyre.outer / 2 + r * np.sin(t)], -1))
    points = np.concatenate(points) * 1e3
    for k in range(len(rim) - 1):
        a, b_ = k * count + np.arange(count), k * count + (np.arange(count) + 1) % count
        c, d = b_ + count, a + count
        faces += [np.stack([a, b_, c], -1), np.stack([a, c, d], -1)]
    return points, np.concatenate(faces)


def dam(car, x) -> np.ndarray:
    """m from the middle to the wall under the nose. With ``keel`` 1 it runs just inside of the skin and of the front wheels; with 0 it is a bow that parts the wind and leads it under the outer floor, where it pulls the car down."""
    t, q, x = car.tyres[0], car.fan, np.asarray(x, float)
    wheel = np.abs(x - car.at['front']) < t.outer / 2 + 0.06
    most = np.maximum(np.minimum(car.shell().hull(x)['half'] * 0.95 - 0.02, np.where(wheel, car.tracks[0] / 2 - t.width / 2 - 0.10, 9.0)), 0.05)
    ends = q['middle'] - q['long'] / 2
    bow = 0.05 + (q['wide'] / 2 - 0.05) * np.clip((x - 0.05) / max(ends - 0.05, 0.1), 0, 1) ** 0.8
    return np.minimum(bow, most) + car.v['keel'] * np.maximum(most - bow, 0.0)


def skirts(car):
    """The chamber that a fan empties, as a closed block from under the road into the car's belly, mm: the air of the track goes round it. What the chamber's own pressure does to the car is the fan's force, which ``air.fan`` counts."""
    q, n = car.fan, 24
    x = np.linspace(q['middle'] - q['long'] / 2, q['middle'] + q['long'] / 2, n)
    half = np.full(n, q['wide'] / 2)
    if car.plan.dam:  # and the room under the nose, which its own wall keeps the wind out of; the air in there is still, so it neither lifts nor pulls
        ahead = np.linspace(0.05, x[0] - 0.02, 30)
        half = np.concatenate([dam(car, ahead), half])
        x = np.concatenate([ahead, x])
        n = len(x)
    low, high = np.full(n, -0.08), np.maximum(car.under(x, half) + 0.012, car.floor_at(x) + 0.03)  # up into the skin where the wall stands, so that no air finds a way over it
    ring = np.stack([np.stack([x, y * half, z], -1) for y, z in ((-1, low), (1, low), (1, high), (-1, high))], 1)  # (n, 4, 3)
    points = ring.reshape(-1, 3) * 1e3
    i = np.arange(n - 1)[:, None] * 4
    k = np.arange(4)[None]
    a, b = i + k, i + (k + 1) % 4
    sides = np.concatenate([np.stack([a, b, b + 4], -1).reshape(-1, 3), np.stack([a, b + 4, a + 4], -1).reshape(-1, 3)])
    last = 4 * (n - 1)
    return points, np.concatenate([sides, [[0, 2, 1], [0, 3, 2], [last, last + 1, last + 2], [last, last + 2, last + 3]]])


def write_stl(path: Path, points, faces, scale=1 / SCALE):
    import trimesh
    trimesh.Trimesh(points * scale, faces, process=False).export(str(path))


def skirted(car, fast=False) -> bool:
    """Does the body stand over a fan's chamber in this setting?"""
    return bool(car.plan.fan and not fast and car.v['suck'] > 0.5)


def pieces(car, folder: Path, fast=False, level=(4, 5)):
    from smooth.rans import Piece
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    write_stl(folder / 'shell.stl', *mesh(car.shell(fast)))
    out.append(Piece('shell', folder / 'shell.stl', level=level))
    for name, t, x, track in (('fronts', car.tyres[0], car.at['front'], car.tracks[0]), ('rears', car.tyres[1], car.at['rear'], car.tracks[1])):
        write_stl(folder / f'{name}.stl', *wheel(x, track / 2, t))
        out.append(Piece(name, folder / f'{name}.stl', axle=(x * 1e3 / SCALE, t.outer / 2 * 1e3 / SCALE), radius=t.outer / 2 * 1e3 / SCALE, level=level))
    if skirted(car, fast):
        write_stl(folder / 'skirts.stl', *skirts(car))
        out.append(Piece('skirts', folder / 'skirts.stl', level=level))
    return out


LOST = 5.0  # m2 of drag: far above any car, so a solution above it, or below none, has run away


def _average(case: Path, steps: int, saves=12):
    """The air behind a blunt car never comes to rest, and a single step can be off by a third in downforce. So a long run saves many steps of its last six tenths, and ``rans.read_forces`` takes the mean of all of them."""
    file = case / 'system/controlDict'
    text = re.sub(r'writeInterval \d+', f'writeInterval {max(round(0.6 * steps / saves), 1)}', file.read_text())
    file.write_text(re.sub(r'purgeWrite \d+', f'purgeWrite {saves}', text))


def solve(car, folder: Path, *, fast=False, cores=4, steps=600, keep=False, cell=24.0, layers=5) -> dict:
    """m2 of drag and downforce of the shell with its wheels, and where the downforce acts (m from the nose). ``cell``: mm of the widest cells at model size.
    ``swing``: half the range of the drag over the steps that were averaged."""
    from smooth import rans
    folder = Path(folder)
    if folder.exists():
        shutil.rmtree(folder)
    bits = pieces(car, folder / 'stl', fast)
    size = car.shell(fast).sized
    box = (0.0, size['length'] * 1e3 / SCALE, size['width'] / 2 * 1e3 / SCALE, size['height'] * 1e3 / SCALE)
    for again in (False, True):  # air that stands still before a wall can run away on one mesh and not on the next
        rans.write_case(folder / 'case', bits, box=box, speed=SPEED * SCALE, cores=cores, steps=steps, every=max(steps // 10, 10), cell=cell * (27 / 28 if again else 1), layers=layers)
        if steps >= 300:
            _average(folder / 'case', steps)
        try:
            rans.solve(folder / 'case', cores=cores)
            found = rans.read_forces(folder / 'case', [p.name for p in bits], speed=SPEED * SCALE)
            if not 0 < sum(f['drag_area'] for f in found.values()) * SCALE**2 / 1e6 < LOST:
                raise RuntimeError('The air ran away: its drag is not that of a car.')
            break
        except RuntimeError:
            if again:
                raise
            shutil.rmtree(folder / 'case')
    k = SCALE**2 / 1e6
    drag, down = sum(f['drag_area'] for f in found.values()) * k, -sum(f['lift_area'] for f in found.values()) * k
    pitch = sum(f['pitch_volume'] for f in found.values()) * k * SCALE / 1e3
    middle, wb = (car.at['front'] + car.at['rear']) / 2, car.at['wheelbase']
    turn = (pitch - down * middle) / wb
    if not keep:
        shutil.rmtree(folder / 'case', ignore_errors=True)
    return {'skirts': skirted(car, fast), 'drag': drag, 'down': down, 'turn': turn, 'front': down / 2 - turn, 'rear': down / 2 + turn, 'at': pitch / down if abs(down) > 1e-3 else size['length'] / 2, 'pitch': pitch, 'swing': max(f['swing'] for f in found.values()) * k,
            'pieces': {n: {'drag': f['drag_area'] * k, 'pressure': f['pressure_drag'] * k, 'friction': f['friction_drag'] * k, 'down': -f['lift_area'] * k} for n, f in found.items()}}
