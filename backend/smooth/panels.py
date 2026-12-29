"""The quick estimate of how the air holds back a smooth body over a track: a second or less, numpy only.

1. The air outside the thin layer at the skin, without friction: source panels on the body and its mirror images in the track
   and in Y = 0 (a track that moves with the air has no layer of its own, so a mirror image is what it does).
2. The layer at the skin along strips from nose to tail: laminar by Thwaites, transition by Michel, turbulent by Head.
   It gives the friction, and what is left in the wake gives the drag that comes with it (Squire and Young).
3. The flat tail: suction behind it by Hoerner's rule, from the friction in front.

It sees what a body's outline does. It does not see wheel wells, wheels or gaps, and past a separation it is only a warning.
``rans`` is the check on it, and ``docs/smooth-bodies.md`` has how far the two are apart.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .law import Body

NU = 1.5e-5
SEPARATES = 2.6  # shape factor at which a turbulent layer lets go of the wall (Head: 1.8 to 2.8)


@dataclass(frozen=True)
class Air:
    """Areas in mm2 for the whole body: drag / (air density / 2 * speed^2)."""
    drag_area: float
    friction: float
    form: float
    base: float
    separated: float  # estimate of the extra drag of parts where the air lets go
    lift_area: float
    pitch_volume: float  # nose-up moment about the origin, mm3
    wetted: float
    transition_x: float  # mean over the skin, mm
    let_go: float  # share of the skin with separated air
    pressure: np.ndarray  # pressure coefficient on the panels, (along, around)
    x: np.ndarray


def _quads(points: np.ndarray):
    """Corners (n, 4, 3), middles, unit normals out of the body and areas of a structured grid."""
    a, b, c, d = points[:-1, :-1], points[1:, :-1], points[1:, 1:], points[:-1, 1:]
    corners = np.stack([a, b, c, d], axis=2).reshape(-1, 4, 3)
    middle = corners.mean(axis=1)
    normal = np.cross(corners[:, 2] - corners[:, 0], corners[:, 3] - corners[:, 1])
    size = np.linalg.norm(normal, axis=1)
    return corners, middle, normal / np.maximum(size, 1e-30)[:, None], size / 2


def _pull(at: np.ndarray, corners: np.ndarray, middle: np.ndarray, normal: np.ndarray, area: np.ndarray) -> np.ndarray:
    """Velocity at ``at`` (m, 3) from panels of source strength 1, ``(m, n, 3)``: four point sources each, exact enough beyond a panel's size."""
    # 2 x 2 Gauss points of each quad, by its bilinear map
    g = 0.5 / np.sqrt(3)
    out = np.zeros((len(at), len(corners), 3))
    for u in (0.5 - g, 0.5 + g):
        for v in (0.5 - g, 0.5 + g):
            p = (1 - u) * (1 - v) * corners[:, 0] + u * (1 - v) * corners[:, 1] + u * v * corners[:, 2] + (1 - u) * v * corners[:, 3]
            r = at[:, None, :] - p[None]
            out += r / np.maximum((r * r).sum(axis=-1), 1e-18)[..., None] ** 1.5 * (area / 4)[None, :, None]
    return out / (4 * np.pi)


def outer_flow(points: np.ndarray, tail_points: np.ndarray | None):
    """(speed / free speed on the panels, velocity vectors, normals, areas, middles) of the body part of the grid."""
    whole = points if tail_points is None else np.concatenate([points, tail_points], axis=0)
    corners, middle, normal, area = _quads(whole)
    inward = (normal[:, 1] * middle[:, 1]).sum() < 0
    normal = -normal if inward else normal
    real = area > 1e-12
    corners, middle, normal, area = corners[real], middle[real], normal[real], area[real]
    pull = np.zeros((len(middle), len(middle), 3))
    for flip in ((1, 1, 1), (1, -1, 1), (1, 1, -1), (1, -1, -1)):
        sign = np.array(flip, float)
        pull += _pull(middle, corners * sign, middle * sign, normal * sign, area)
    k = np.arange(len(middle))
    pull[k, k] = pull[k, k] - _pull_self(middle, corners, area)  # its own panel pushes with 1/2 along the normal instead
    matrix = np.einsum('mnk,mk->mn', pull, normal)
    matrix[k, k] += 0.5
    stream = np.array([1.0, 0, 0])
    strength = np.linalg.solve(matrix, -normal @ stream)
    velocity = stream + np.einsum('mnk,n->mk', pull, strength)
    velocity -= (velocity * normal).sum(axis=1)[:, None] * normal
    full = np.zeros((len(real), 3))
    full[real] = velocity
    keep = (points.shape[0] - 1) * (points.shape[1] - 1)
    spread = np.zeros((len(real), 3))
    spread[real] = normal
    sizes = np.zeros(len(real))
    sizes[real] = area
    mids = np.zeros((len(real), 3))
    mids[real] = middle
    return full[:keep], spread[:keep], sizes[:keep], mids[:keep]


def _pull_self(middle, corners, area):
    out = np.zeros((len(middle), 3))
    g = 0.5 / np.sqrt(3)
    for u in (0.5 - g, 0.5 + g):
        for v in (0.5 - g, 0.5 + g):
            p = (1 - u) * (1 - v) * corners[:, 0] + u * (1 - v) * corners[:, 1] + u * v * corners[:, 2] + (1 - u) * v * corners[:, 3]
            r = middle - p
            out += r / np.maximum((r * r).sum(axis=-1), 1e-18)[:, None] ** 1.5 * (area / 4)[:, None]
    return out / (4 * np.pi)


def layer(along: np.ndarray, speed: np.ndarray, width: np.ndarray, nu: float = NU, trip: float | None = None):
    """The layer at the skin of many strips at once. ``along`` (metres), ``speed`` (m/s) and strip ``width`` are ``(steps, strips)``.

    Returns momentum thickness, shape factor, friction coefficient (of the local speed), where it turned turbulent (index) and
    where it lets go (index; the number of steps when it does not).
    """
    steps, strips = along.shape
    u = np.maximum(speed, 1e-3)
    ds = np.diff(along, axis=0)
    grad = np.gradient(u, axis=0) / np.maximum(np.gradient(along, axis=0), 1e-9)
    theta, shape, rub = np.zeros((steps, strips)), np.full((steps, strips), 2.59), np.zeros((steps, strips))
    # laminar: theta^2 = 0.45 nu / (u^6 w^2) * integral of u^5 w^2
    grown = np.concatenate([np.zeros((1, strips)), np.cumsum((u[1:] ** 5 * width[1:] ** 2 + u[:-1] ** 5 * width[:-1] ** 2) / 2 * ds, axis=0)])
    thin = np.sqrt(0.45 * nu * grown / (u**6 * np.maximum(width, 1e-9) ** 2) + 1e-14)
    lam = np.clip(thin**2 * grad / nu, -0.09, 0.1)
    h_lam = np.where(lam >= 0, 2.61 - 3.75 * lam + 5.24 * lam**2, 2.088 + 0.0731 / (lam + 0.14))
    l_lam = np.where(lam >= 0, 0.22 + 1.57 * lam - 1.8 * lam**2, 0.22 + 1.402 * lam + 0.018 * lam / (lam + 0.107))
    re_x, re_t = u * along / nu, u * thin / nu
    michel = re_t > 1.174 * (1 + 22400 / np.maximum(re_x, 1)) * np.maximum(re_x, 1) ** 0.46
    bubble = thin**2 * grad / nu < -0.09  # laminar air that lets go turns turbulent just after, at this size and speed
    change = michel | bubble
    if trip is not None:
        change |= along >= trip
    change[0] = False
    turned = np.where(change.any(axis=0), change.argmax(axis=0), steps)
    let_go = np.full(strips, steps)

    def h1_of(h):
        return np.where(h <= 1.6, 3.3 + 0.8234 * np.maximum(h - 1.1, 1e-3) ** -1.287, 3.3 + 1.5501 * np.maximum(h - 0.6778, 1e-3) ** -3.064)

    def h_of(h1):
        h1 = np.maximum(h1, 3.32)
        return np.where(h1 >= 5.3, 1.1 + 0.86 * (h1 - 3.3) ** -0.777, 0.6778 + 1.1536 * (h1 - 3.3) ** -0.326)
    t, h1 = thin[0].copy(), np.full(strips, h1_of(1.4))
    for k in range(steps):
        turbulent = k >= turned
        if k and turbulent.any():
            first = k == turned
            t = np.where(first, np.maximum(thin[k], 320 * nu / u[k]) if False else thin[k], t)
            h1 = np.where(first, h1_of(1.45), h1)
            go_on = turbulent & ~first
            if go_on.any():
                n = 4
                h = ds[k - 1] / n
                for j in range(n):
                    f = (j + .5) / n
                    ue, w = u[k - 1] + (u[k] - u[k - 1]) * f, width[k - 1] + (width[k] - width[k - 1]) * f
                    du, dw = (u[k] - u[k - 1]) / np.maximum(ds[k - 1], 1e-9), (width[k] - width[k - 1]) / np.maximum(ds[k - 1], 1e-9)
                    hh = h_of(h1)
                    rt = np.maximum(ue * t / nu, 50)
                    cf = 0.246 * 10 ** (-0.678 * hh) * rt**-0.268
                    pull_in = 0.0306 * np.maximum(h1 - 3.0, 1e-3) ** -0.6169
                    dt = cf / 2 - (hh + 2) * t / ue * du - t / np.maximum(w, 1e-9) * dw
                    dm = pull_in - t * h1 * (du / ue + dw / np.maximum(w, 1e-9))
                    t_new = np.maximum(t + h * dt, 1e-7)
                    h1_new = np.clip((t * h1 + h * dm) / t_new, 3.32, 14)
                    held = let_go < steps  # after it lets go the layer is frozen: nothing below means anything there
                    t, h1 = np.where(go_on & ~held, t_new, t), np.where(go_on & ~held, h1_new, h1)
            hh = h_of(h1)
            gone = turbulent & (hh > SEPARATES) & (let_go == steps)
            let_go = np.where(gone, k, let_go)
            rt = np.maximum(u[k] * t / nu, 50)
            theta[k], shape[k] = np.where(turbulent, t, thin[k]), np.where(turbulent, hh, h_lam[k])
            rub[k] = np.where(turbulent, np.where(k >= let_go, 0.0, 0.246 * 10 ** (-0.678 * hh) * rt**-0.268), 2 * l_lam[k] / np.maximum(re_t[k], 1))
        else:
            theta[k], shape[k], rub[k] = thin[k], h_lam[k], 2 * l_lam[k] / np.maximum(re_t[k], 1)
    return theta, shape, np.maximum(rub, 0), turned, let_go


def air(body: Body, *, speed: float = 20.0, along: int = 56, around: int = 15, trip_mm: float | None = None, tail_open: float = 0.0) -> Air:
    """The estimate for one body. ``tail_open`` is the area (mm2) of a flat tail that something fills, such as a cartridge."""
    s = np.linspace(0, 1, along)
    points = body.grid(along, around, s) / 1e3
    tail = None
    if not body.round_tail:  # dead air behind a flat tail closes over about two and a half of its heights
        end = points[-1]
        middle = np.array([0.0, 0.0, (end[0, 2] + end[-1, 2]) / 2])
        reach = 1.25 * np.sqrt(4 * float(body.areas(body.length)[0]) / np.pi) * 2 / 1e3
        tail = np.stack([np.stack([end[:, 0] + reach * f, end[:, 1] * (1 - f), middle[2] + (end[:, 2] - middle[2]) * (1 - f)], axis=-1) for f in (.12, .3, .55, .8, 1.0)])
    velocity, normal, area, middle = outer_flow(points, tail)
    shape = (along - 1, around - 1)
    v = np.linalg.norm(velocity, axis=1).reshape(shape)
    cp = 1 - v**2
    size, n, m = area.reshape(shape), normal.reshape(*shape, 3), middle.reshape(*shape, 3)
    path = np.concatenate([np.zeros((1, shape[1])), np.cumsum(np.linalg.norm(np.diff(m, axis=0), axis=-1), axis=0)]) + np.linalg.norm(m[0] - points[0, :1], axis=-1)
    step = np.gradient(path, axis=0)
    width = size / np.maximum(step, 1e-9)
    theta, factor, rub, turned, let_go = layer(path, v * speed, width, trip=None if trip_mm is None else trip_mm / 1e3)
    q = v**2
    lean = velocity.reshape(*shape, 3)[..., 0] / np.maximum(v, 1e-6)
    friction = 2 * float((rub * q * size * lean).sum()) * 1e6
    rows, cols = np.indices(shape)
    gone = rows >= let_go[None, :]
    last = np.minimum(let_go, shape[0] - 1)
    end = (last, np.arange(shape[1]))
    wake = 2 * float((2 * theta[end] * width[end] * v[end] ** ((np.minimum(factor[end], 2.4) + 5) / 2)).sum()) * 1e6
    form = max(wake - friction, 0.0)
    back = float(body.areas(body.length)[0]) if not body.round_tail else 0.0
    left = max(back - tail_open, 0.0)
    base = 0.0
    if left > 0:
        base = 0.029 * (back / max(friction, 1e-6)) ** 0.5 * left
        base = min(base, 0.25 * left)
    # where the air has let go the pressure stays near what it was there instead of rising again
    held = cp[end][None, :]
    separated = 2 * float((np.where(gone, np.maximum(cp - np.minimum(held, 0.0), 0), 0) * np.maximum(n[..., 0], 0) * size).sum()) * 1e6
    lift = -2 * float((cp * n[..., 2] * size).sum()) * 1e6
    pitch = 2 * float((cp * (n[..., 2] * m[..., 0] - n[..., 0] * m[..., 2]) * size).sum()) * 1e9
    at_x = m[np.minimum(turned, shape[0] - 1), np.arange(shape[1]), 0]
    return Air(friction + form + base + separated, friction, form, base, separated, lift, pitch, 2 * float(size.sum()) * 1e6, float(at_x.mean()) * 1e3,
               float((gone * size).sum() / size.sum()), cp, m[..., 0] * 1e3)
