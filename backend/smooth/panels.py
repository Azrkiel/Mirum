"""The quick estimate of how the air holds back a smooth body over a track: a second or less, numpy only.

1. The air outside the thin layer at the skin, without friction: source panels on the body and its mirror images in the track
   and in Y = 0 (a track that moves with the air has no layer of its own, so a mirror image is what it does).
2. The layer at the skin along strips from nose to tail: laminar by Thwaites, transition by Michel, turbulent by Head.
   It gives the friction. Its thickness pushes the outer air away, and 1 and 2 take turns until they agree. That is what
   keeps the pressure at the tail from coming back in full, which is the other half of the drag of a body.
3. What no source panel can know, by rule, each with one number fitted to 3D solutions (``docs/smooth-bodies.md``): the suction behind a
   flat tail follows the pressure at its rim, and air that a body pushes up or down leaves in two vortices that cost lift^2 / (pi width^2).

It sees what a body's outline does. It does not see wheel wells, wheels or gaps, and past a separation it is only a warning.
``rans`` is the check on it, and ``docs/smooth-bodies.md`` has how far the two are apart.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.linalg import lu_factor, lu_solve

from . import loops
from .law import Body

NU = 1.5e-5
BEHIND = -0.05  # pressure coefficient behind a flat tail whose rim feels none
LIFTS = 1.35  # lift in the 3D solutions against the panels' own
LIFT_BACK = 0.16  # of the length: how much further back the lift acts in the 3D solutions, on all four bodies
VORTEX = 0.9  # of the ideal drag of a pair of vortices
LEAST_FORM = 0.15  # of the friction: no closed body gets its pressure back in full
SEPARATES = 1.65  # shape factor past which a layer this thin stops following the skin: where the 3D solutions flatten out
RECOVERS = 0.3  # part of the outer pressure rise that still arrives after that
ROUNDS = 5  # of layer and outer air, each for the other
FASTEST = 10.0  # times the free speed: past this the air at a panel is the panels' own mistake, at slivers thinner than their point sources can stand for
THICKEST, MOST_BLOWING = 2.8, 0.12  # past these the layer has let go and the two no longer hold each other


@dataclass(frozen=True)
class Air:
    """Areas in mm2 for the whole body: drag / (air density / 2 * speed^2)."""
    drag_area: float
    friction: float
    form: float
    base: float
    vortex: float
    width: float  # that the vortices are apart, mm
    lift_area: float
    pitch_volume: float  # nose-up moment about the origin, mm3
    wetted: float
    transition_x: float  # mean over the skin, mm
    let_go: float  # share of the skin with separated air
    pressure: np.ndarray  # pressure coefficient on the panels, (along, around)
    x: np.ndarray
    shape_factor: np.ndarray  # of the layer; it lets go near ``SEPARATES``


def _quads(points: np.ndarray):
    """Corners (n, 4, 3), middles, unit normals out of the body and areas of a structured grid."""
    a, b, c, d = points[:-1, :-1], points[1:, :-1], points[1:, 1:], points[:-1, 1:]
    corners = np.stack([a, b, c, d], axis=2).reshape(-1, 4, 3)
    middle = corners.mean(axis=1)
    normal = np.cross(corners[:, 2] - corners[:, 0], corners[:, 3] - corners[:, 1])
    size = np.linalg.norm(normal, axis=1)
    return corners, middle, normal / np.maximum(size, 1e-30)[:, None], size / 2


def _points(corners: np.ndarray):
    """The 2 x 2 Gauss points of each quad, by its bilinear map."""
    g = 0.5 / np.sqrt(3)
    for u in (0.5 - g, 0.5 + g):
        for v in (0.5 - g, 0.5 + g):
            yield (1 - u) * (1 - v) * corners[:, 0] + u * (1 - v) * corners[:, 1] + u * v * corners[:, 2] + (1 - u) * v * corners[:, 3]


def _pull(at: np.ndarray, corners: np.ndarray, area: np.ndarray) -> np.ndarray:
    """Velocity at ``at`` (m, 3) from panels of source strength 1, ``(3, m, n)``: four point sources each, exact enough beyond a panel's size."""
    out = np.zeros((3, len(at), len(corners)))
    share = area / (16 * np.pi)
    for p in _points(corners):
        r = [at[:, k, None] - p[None, :, k] for k in range(3)]
        far = r[0] * r[0] + r[1] * r[1] + r[2] * r[2]
        np.maximum(far, 1e-18, out=far)
        weight = share / (far * np.sqrt(far))
        for k in range(3):
            out[k] += r[k] * weight
    return out


class Outer:
    """The air outside the layer at the skin, for one shape: solve it once, then again for a skin that the layer has thickened."""

    def __init__(self, points: np.ndarray, tail_points: np.ndarray | None):
        whole = points if tail_points is None else np.concatenate([points, tail_points], axis=0)
        corners, middle, normal, area = _quads(whole)
        normal = -normal if (normal[:, 1] * middle[:, 1]).sum() < 0 else normal
        self.real = area > 1e-12
        self.keep = (points.shape[0] - 1) * (points.shape[1] - 1)
        self.all = middle, normal, area
        corners, middle, self.normal, self.area = corners[self.real], middle[self.real], normal[self.real], area[self.real]
        quick = loops.here()
        pull = np.zeros((3, len(middle), len(middle))) if quick is None else quick('pull', len(middle), len(middle), middle, corners, area, (3, len(middle), len(middle)))
        for flip in ((1, 1, 1), (1, -1, 1), (1, 1, -1), (1, -1, -1)) if quick is None else ():
            sign = np.array(flip, float)
            pull += _pull(middle, corners * sign, area)
        k = np.arange(len(middle))
        pull[:, k, k] -= _pull_self(middle, corners, area).T  # its own panel pushes with 1/2 along the normal instead
        self.pull = pull
        matrix = sum(pull[k] * self.normal[:, k, None] for k in range(3))
        here = np.arange(len(middle))
        matrix[here, here] += 0.5
        self.solver = lu_factor(matrix)

    def flow(self, blowing: np.ndarray | None = None):
        """(speed vectors on every panel, pressure coefficients), with air pushed out of the skin at ``blowing`` (parts of the free speed)."""
        stream = np.array([1.0, 0, 0])
        out = -self.normal @ stream
        if blowing is not None:
            full = np.zeros(len(self.real))
            full[:self.keep] = blowing
            out = out + full[self.real]
        strength = lu_solve(self.solver, out)
        velocity = stream + np.stack([part @ strength for part in self.pull], axis=1)
        velocity -= (velocity * self.normal).sum(axis=1)[:, None] * self.normal
        velocity *= np.minimum(1.0, FASTEST / np.maximum(np.linalg.norm(velocity, axis=1), 1e-9))[:, None]
        full = np.zeros((len(self.real), 3))
        full[self.real] = velocity
        return full, 1 - (full**2).sum(axis=1)


def _pull_self(middle, corners, area):
    out = np.zeros((len(middle), 3))
    for p in _points(corners):
        r = middle - p
        out += r / np.maximum((r * r).sum(axis=-1), 1e-18)[:, None] ** 1.5 * (area / (16 * np.pi))[:, None]
    return out


def layer(along: np.ndarray, speed: np.ndarray, width: np.ndarray, nu: float = NU, trip=None):
    """The layer at the skin of many strips at once. ``along`` (metres), ``speed`` (m/s) and strip ``width`` are ``(steps, strips)``.

    Returns momentum thickness, shape factor, friction coefficient (of the local speed), where it turned turbulent (index) and
    where it lets go (index; the number of steps when it does not). ``trip`` (metres; one, or one per strip) makes it turbulent from there on.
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
    quick = loops.here()
    if quick is not None:  # from where a strip turns turbulent the compiled loop goes on
        theta, shape, rub, let_go = quick('march', steps, strips, float(nu), SEPARATES, ds, u, np.asarray(width, float), thin, turned.astype(np.int64), [thin], [h_lam], [np.maximum(2 * l_lam / np.maximum(re_t, 1), 0)], [let_go.astype(np.int64)])
        return theta, shape, rub, turned, let_go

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
            t = np.where(first, thin[k], t)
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


def vortices(lift_area: float, width: float) -> float:
    """Drag area (mm2) of the two vortices that a body of this width leaves behind when the air lifts it or presses it down."""
    return VORTEX * lift_area**2 / (np.pi * width**2)


def air(body: Body, *, trip_mm: float | None = None, **options) -> Air:
    """The estimate for one body, its layer turbulent from ``trip_mm`` on, or as late as theory allows. Options as in ``airs``."""
    return airs(body, (trip_mm,), **options)[0]


def airs(body: Body, trips, *, speed: float = 20.0, along: int = 56, around: int = 15, tail_open: float = 0.0, rounds: int = ROUNDS) -> list[Air]:
    """The estimate for each of several trip places. ``tail_open`` is the area (mm2) of a flat tail that something fills, such as a cartridge."""
    s = np.linspace(0, 1, along)
    points = body.grid(along, around, s) / 1e3
    tail = None
    if not body.round_tail:  # dead air behind a flat tail closes over about two and a half of its heights
        end = points[-1]
        middle = np.array([0.0, 0.0, (end[0, 2] + end[-1, 2]) / 2])
        reach = 1.25 * np.sqrt(4 * float(body.areas(body.length)[0]) / np.pi) * 2 / 1e3
        tail = np.stack([np.stack([end[:, 0] + reach * f, end[:, 1] * (1 - f), middle[2] + (end[:, 2] - middle[2]) * (1 - f)], axis=-1) for f in (.12, .3, .55, .8, 1.0)])
    outer = Outer(points, tail)
    middle, normal, area = (v[:outer.keep] for v in outer.all)
    shape = (along - 1, around - 1)
    size, n, m = area.reshape(shape), normal.reshape(*shape, 3), middle.reshape(*shape, 3)
    path = np.concatenate([np.zeros((1, shape[1])), np.cumsum(np.linalg.norm(np.diff(m, axis=0), axis=-1), axis=0)]) + np.linalg.norm(m[0] - points[0, :1], axis=-1)
    width = size / np.maximum(np.gradient(path, axis=0), 1e-9)
    first, still = outer.flow()
    # All trips go through the layer side by side, as more strips of one skin: that costs little more than one of them.
    ways, strips = len(trips), shape[1]
    trip = np.repeat([np.inf if t is None else t / 1e3 for t in trips], strips)
    paths, widths = np.tile(path, (1, ways)), np.tile(width, (1, ways))
    states = [(first, still)] * ways
    blowing = np.zeros((shape[0], strips * ways))
    for _ in range(rounds):
        fast = np.concatenate([np.maximum(np.linalg.norm(vel[:outer.keep], axis=1).reshape(shape), 0.02) for vel, _ in states], axis=1)
        layers = layer(paths, fast * speed, widths, trip=trip)
        # The layer pushes the air outside away from the skin: the same as air that seeps out of it.
        thick = layers[0] * np.minimum(layers[1], THICKEST) * fast * widths
        wanted = np.gradient(thick, axis=0) / np.maximum(np.gradient(paths, axis=0), 1e-9) / np.maximum(widths, 1e-9)
        blowing = blowing + 0.6 * (np.clip(wanted, -0.05, MOST_BLOWING) - blowing)
        states = [outer.flow(blowing[:, k * strips:(k + 1) * strips].ravel()) for k in range(ways)]
    out = []
    for way, (velocity, whole) in enumerate(states):
        here = slice(way * strips, (way + 1) * strips)
        theta, factor, rub, turned, let_go = (v[..., here] for v in layers)
        gone = np.arange(shape[0])[:, None] >= let_go[None, :]
        cp = whole[:outer.keep].reshape(shape)
        held = cp[np.minimum(let_go, shape[0] - 1), np.arange(shape[1])]
        cp = np.where(gone & (cp > held), held + RECOVERS * (cp - held), cp)
        v = np.linalg.norm(velocity[:outer.keep], axis=1).reshape(shape)
        lean = velocity[:outer.keep].reshape(*shape, 3)[..., 0] / np.maximum(v, 1e-6)
        # Air that has let go still rubs. Theory says nothing about it here, so it counts as a plain turbulent plate would.
        plate = 0.0592 * np.maximum(path * speed / NU, 1e3) ** -0.2
        friction = 2 * float((np.where(gone, plate, rub) * v**2 * size * np.where(gone, np.abs(lean), lean)).sum()) * 1e6
        # Without friction the push on nose and tail cancels out. What is left is what the layer took from the tail.
        rest = np.arange(len(whole)) >= outer.keep
        ideal = still[:outer.keep].reshape(shape)
        lost = (ideal - cp) * n[..., 0] * size
        # Where the air has let go, the suction that is missing on a face that looks forward is no gift: only losses count there.
        lost = np.where(gone, np.maximum(lost, 0), lost)
        form = 2e6 * float(lost.sum() + (still * outer.all[1][:, 0] * outer.all[2])[rest].sum())
        # The air that the layer slowed down leaves at the tail (Squire and Young). No body drags less than that.
        last = np.minimum(let_go, shape[0] - 1), np.arange(shape[1])
        wake = 4e6 * float((theta[last] * width[last] * v[last] ** ((np.minimum(factor[last], 2.5) + 5) / 2)).sum())
        form = max(form, wake - friction, LEAST_FORM * friction)
        back = float(body.areas(body.length)[0]) if not body.round_tail else 0.0
        left = max(back - tail_open, 0.0)
        rim = np.linalg.norm(np.diff(points[-1], axis=0), axis=1)
        edge = float((cp[-1] * rim).sum() / rim.sum())
        base = -min(BEHIND + edge, BEHIND) * left if left > 0 else 0.0
        lift = -2 * LIFTS * float((cp * n[..., 2] * size).sum()) * 1e6
        wide = 2e3 * float(points[..., 1].max())
        pitch = 2 * LIFTS * float((cp * (n[..., 2] * m[..., 0] - n[..., 0] * m[..., 2]) * size).sum()) * 1e9 - lift * LIFT_BACK * body.length
        at_x = m[np.minimum(turned, shape[0] - 1), np.arange(shape[1]), 0]
        vortex = vortices(lift, wide)
        out.append(Air(friction + form + base + vortex, friction, form, base, vortex, wide, lift, pitch, 2 * float(size.sum()) * 1e6, float(at_x.mean()) * 1e3,
                   float((gone * size).sum() / size.sum()), cp, m[..., 0] * 1e3, factor))
    return out
