"""How stiff one throw of a crankshaft is in twist and in bending, by finite elements in three dimensions: what the formulas in ``twist.py`` and ``shake.py`` are checked with (docs/engines/vibration.md).

The throw is cut out of a block of boxes with eight corners each, and with Wilson's three inner bends, so that a thin web bends as it should. Faces of webs lie between boxes; a box that a round surface cuts
through counts with the share of it that is steel. Both ends are cuts through the middle of a main journal. They turn as stiff discs about the shaft's axis, which their bearings hold, and may move along it.
Nothing else touches the throw. The left half moves as the mirror of the right one with the sign turned, so only the right half is solved. ``python -m engines.tools.throw`` in ``backend`` prints the table of the page."""
from __future__ import annotations

import numpy as np

E, NU, DENSITY = 206e9, 0.30, 7850.0  # steel
G = E / 2 / (1 + NU)
AT = np.array([(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)])


def brick(size) -> np.ndarray:
    """Stiffness of a steel box with the edges ``size``: 8 corners with 3 ways each. Its inner bends (1 - s2 along every axis) are already solved for."""
    size = np.asarray(size, float)
    law = np.diag([2 * G] * 3 + [G] * 3)
    law[:3, :3] += E * NU / (1 + NU) / (1 - 2 * NU)
    out, g = np.zeros((33, 33)), 0.5 + np.array([-1, 1]) / np.sqrt(12)
    for p in np.array(np.meshgrid(g, g, g)).reshape(3, -1).T:
        one = np.where(AT, p, 1 - p)
        slope = np.stack([np.where(AT[:, i], 1, -1) * np.delete(one, i, 1).prod(1) for i in range(3)])
        slope = np.hstack([slope, np.diag(4 - 8 * p)]) / size[:, None]
        B = np.zeros((6, 33))
        for i in range(3):
            B[i, i::3] = slope[i]
        for row, (i, j) in enumerate(((0, 1), (1, 2), (0, 2)), 3):
            B[row, i::3], B[row, j::3] = slope[j], slope[i]
        out += B.T @ law @ B * size.prod() / 8
    return out[:24, :24] - out[:24, 24:] @ np.linalg.solve(out[24:, 24:], out[24:, :24])


def twist(inside, wide: float, low: float, high: float, along, cell: float, *, bend: bool = False, lean: bool = True, fine: int = 4, tol: float = 1e-5, most: int = 4000):
    """Nm/rad between both ends of a body round the axis x = y = 0 that is its own mirror image in x. ``bend``: instead (N/m, kg) for its middle section (z = 0) pushed along y while the middles of its two bearings, the
    ends, stay where they are and, with ``lean``, may lean; the kg are those that would move as far as the middle with the same energy. ``inside(x, y, z)`` says where its steel is, for x from 0 to ``wide`` and y from ``low`` to ``high``; ``along``: the z where
    its shape changes, ends included; ``cell``: m, about the edge of a box."""
    def cuts(a, b):
        return np.linspace(a, b, max(1, int(np.ceil((b - a) / cell - 1e-6))) + 1)
    x, y, parts = cuts(0, wide), cuts(low, high), [cuts(a, b) for a, b in zip(along, along[1:])]
    nx, ny = len(x) - 1, len(y) - 1
    xs, ys = ((e[:-1, None] + (e[1] - e[0]) * (np.arange(fine) + 0.5) / fine).ravel() for e in (x, y))
    slabs, at = [], 0
    for z in parts:  # the same section all along a part
        full = np.broadcast_to(inside(xs[:, None], ys[None], (z[0] + z[-1]) / 2), (len(xs), len(ys))).reshape(nx, fine, ny, fine).mean((1, 3))
        slabs.append((slice(at, at + len(z) - 1), np.where(full < 0.02, 0, full)[..., None, None], brick((x[1], y[1] - y[0], z[1] - z[0]))))
        at += len(z) - 1
    shape = (nx + 1, ny + 1, at + 1, 3)
    corners = [(slice(a, a + nx), slice(b, b + ny), c) for a, b, c in AT]

    def places(rows):
        return [(i, j, slice(rows.start + c, rows.stop + c)) for i, j, c in corners]
    live, middle, u = np.zeros(shape[:3], bool), np.zeros(shape), np.zeros(shape)
    for rows, full, own in slabs:
        for n, b in enumerate(places(rows)):
            live[b] |= full[..., 0] > 0
            middle[b] += full * own.diagonal()[3 * n:3 * n + 3]
    free = np.repeat(live[..., None], 3, axis=3)
    free[:, :, (0, -1), :2] = False
    if bend:
        middle_z = int(np.argmin(abs(np.concatenate([z[:-1] for z in parts] + [parts[-1][-1:]]))))
        u[:, :, middle_z, 1] = live[:, :, middle_z]
        free[:, :, middle_z, 1:] = False  # the middle section stays in its plane, as both halves are alike
        free[0, :, :, 0] = False
        free[:, :, (0, -1), 2] &= lean
    else:
        u[:, :, -1, 0], u[:, :, -1, 1] = -y[None] * live[:, :, -1], x[:, None] * live[:, :, -1]  # one radian
        free[0, :, :, 1:] = False

    def force(v):
        """Forces at the corners for the ways ``v``."""
        out = np.zeros(shape)
        for rows, full, own in slabs:
            b = places(rows)
            f = np.concatenate([v[a] for a in b], axis=3) @ own * full
            for n, a in enumerate(b):
                out[a] += f[..., 3 * n:3 * n + 3]
        return out
    scale = np.where(free, 1 / np.where(middle > 0, middle, 1), 0)
    r = -force(u) * free
    z = scale * r
    p, rz = z.copy(), np.vdot(r, z)
    start = rz
    for _ in range(most if start > 0 else 0):  # conjugate gradients
        f = force(p) * free
        a = rz / np.vdot(p, f)
        u += a * p
        r -= a * f
        z = scale * r
        new = np.vdot(r, z)
        if new < tol**2 * start:
            break
        p, rz = z + new / rz * p, new
    else:
        if start > 0:
            raise RuntimeError('The equations did not settle')
    k = 2 * float(np.vdot(u, force(u)))
    if not bend:
        return k
    weight = np.zeros(shape[:3])
    for (rows, full, _), z in zip(slabs, parts):
        for b in places(rows):
            weight[b] += full[..., 0] * DENSITY * x[1] * (y[1] - y[0]) * (z[1] - z[0]) / 8
    return k, 2 * float((weight[..., None] * u * u).sum())


def throw(s: dict, *, web_width: float = 1.75, heavy: bool = False, across: float = 12, **how):
    """Nm/rad (or with ``bend=True`` N/m and kg, see ``twist``) of a throw from the middle of one main journal to that of the next, with the sizes ``s`` (m: pin, main, web, pin_width, pitch, stroke and, for ``heavy``, swing) and ``across`` boxes to the pin's diameter.
    ``web_width`` in pin diameters; ``heavy``: with the half discs of the counterweights."""
    r, pin, main, half, t = s['stroke'] / 2, s['pin'] / 2, s['main'] / 2, s['pin_width'] / 2, s['web']
    wide, top = web_width * pin, r + max(pin, main / 2)

    def inside(x, y, z):
        on_main, on_pin = x * x + y * y < main**2, x * x + (y - r) ** 2 < pin**2
        if abs(z) < half:
            return on_pin
        if abs(z) > half + t:
            return on_main
        web = (x < wide) & (y > -main / 2) & (y < r + pin / 2) | on_main | on_pin  # main and pin are radii here
        return web | (y < 0) & (x * x + y * y < s['swing'] ** 2) if heavy else web
    low = max(main, s['swing'] if heavy else 0)
    end = s['pitch'] / 2
    return twist(inside, max(wide, low), -low, top, [-end, -half - t, -half, 0, half, half + t, end], 2 * pin / across, **how)


# the throws that parts.py gives real engines in published.py, mm: pin, main, web, width of the pin, distance between throws, stroke, radius of the counterweights
SHAFTS = {'Honda RA005E': (39.3, 49.2, 11.3, 30.5, 103.9, 40.52, 42), 'Cosworth GMA V12': (43.6, 54.5, 12.9, 27.9, 87.7, 63.8, 59), 'BMW S54': (47.3, 59.1, 14.0, 15.0, 93.2, 91.0, 79),
          'Ferrari 458': (49.8, 62.2, 15.3, 30.7, 101.0, 81.0, 72), 'Koenigsegg Jesko': (62.5, 78.1, 18.7, 34.7, 100.4, 95.25, 82), 'Toyota A25A': (51.3, 64.1, 15.7, 16.7, 94.2, 103.4, 89)}


def sizes(name: str) -> dict:
    return dict(zip(('pin', 'main', 'web', 'pin_width', 'pitch', 'stroke', 'swing'), (x / 1e3 for x in SHAFTS[name])))


def _row(task) -> tuple:
    name, web, heavy, across = task
    return task, throw(sizes(name), web_width=web, heavy=heavy, across=across)


def main(across=(10, 15)) -> None:
    """The formula beside the elements, for webs as weighed and as drawn in the STEP file."""
    from concurrent.futures import ProcessPoolExecutor

    from .. import twist as formula
    tasks = [(name, web, heavy, n) for n in across for name in SHAFTS for web, heavy in ((1.75, False), (1.24, True))]
    with ProcessPoolExecutor() as pool:
        found = dict(pool.map(_row, tasks))
    print('| Shaft | Web | Formula, kNm/rad | ' + ' | '.join(f'Elements, {n} across the pin' for n in across) + ' |\n|---|---|---|' + '---|' * len(across))
    for name in SHAFTS:
        s = sizes(name)
        for web, heavy in ((1.75, False), (1.24, True)):
            k = formula.spring(*(s[x] for x in ('pin', 'main', 'web', 'pin_width', 'pitch', 'stroke')), web_width=web) * G / formula.G
            print(f'| {name} | {"as drawn" if heavy else "as weighed"} | {k / 1e3:.0f} | ' + ' | '.join(f'{found[name, web, heavy, n] / 1e3:.0f} ({k / found[name, web, heavy, n] - 1:+.1%})' for n in across) + ' |')


if __name__ == '__main__':
    main()
