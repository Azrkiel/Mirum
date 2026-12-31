"""The way of the gas out: a log for every bank, made of one piece a cylinder with slip joints between them, and the pipes to the two turbochargers.

The middle bank's log parts in two, so that each turbocharger gets the gas of half the cylinders."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .air import face_frame, place
from .fasten import Joint
from .head import EX_SCREWS, SIDE, oval
from .mir import Part, at, frame, hull, turn

SHEET = 1.6  # mm wall
FLANGE = 8.0
GASKET = 0.4
SLIP = 38.4  # radius of the inner end of a slip joint
LIP = 42.0  # radius of the rim of a flange for a clamp, over a pipe of 36.6 mm


class Hot:
    def __init__(self, S, heads):
        self.S, self.heads = S, heads
        H = heads[0]
        self.y, self.half, self.r = H.port_out('ex')
        self.pipe = S.pipe_ex / 2  # inside radius of the pipe of one cylinder
        self.log = 35.0 * math.sqrt(S.rows / 6 * S.fuel / S.n / 0.00898)  # inside radius: the gas of a bank at about a fifth of the speed of sound
        self.log = round(self.log * 2) / 2
        self.ports = np.array([SIDE, self.y])
        lean = math.radians(10)
        self.out = np.array([math.cos(lean), math.sin(lean)])
        self.kinds = {}
        self.side = [-s for s in S.inlet]
        self.end_z = S.face + 17.0  # where all logs end
        for m in range(S.spokes):
            mate = [q for q in (m - 1, m + 1) if 0 <= q < S.spokes and self.side[m] == (1 if q > m else -1)]
            if mate:
                half = math.radians(abs(S.dirs[mate[0]] - S.dirs[m]) / 2)
                d, e = np.array([math.sin(half), math.cos(half)]), np.array([math.cos(half), -math.sin(half)])
                c = 1.88 * S.deck * d - 46.0 * e - np.array([0, S.deck])
            else:
                c = self.ports + np.array([58.0, 24.0])  # clear of the cover and of the flanges' screws
            self.kinds[m] = ('valley' if mate else 'side', c)

    def at(self, m, z) -> np.ndarray:
        return place(self.S, m, z, self.side[m], GASKET)

    def end(self, m) -> np.ndarray:
        """Middle of the rear end of a bank's log in the engine."""
        return (self.at(m, 0) @ np.array([*self.kinds[m][1], 0, 1]))[:3] * [1, 1, 0] + [0, 0, self.end_z]


def lip(p, r, m, out=1.0):
    """The rim of a flange for a V-band clamp at the origin of ``m``; its pipe comes from -Z."""
    return p.revolve([(r - 0.5, -9.0), (r + SHEET + 0.25, -9.0), (r + SHEET + 0.25, -5.5), (r + SHEET + 5.4, -2.6), (r + SHEET + 5.4, 0), (r - 0.5, 0)], m)


def plate(p, X: Hot, thick, m=None):
    """The outline of a flange: round the port, with a lug to every screw; the water of the head passes between two of them."""
    (y0, z0), (y1, z1) = EX_SCREWS[1], EX_SCREWS[-1]
    arms = [p.prism(hull([(z1 * s, y1, 6.5), (-z0 * s, y0, 6.5)]), 0, thick, m) for s in (-1, 1)]
    return p.join(p.prism(hull([(-X.half, X.y, X.r + 4.0), (X.half, X.y, X.r + 4.0)]), 0, thick, m), *arms)


def segment(S, X: Hot, m, which) -> Part:
    """``which``: first (closed in front), mid, or last (with the flange at the rear). In the cylinder's frame as in ``air``; Z of the engine runs along -Z of it where the side is -1."""
    kind, c = X.kinds[m]
    back = X.side[m]  # +1: the engine's rear is at +Z of this frame
    z_last = S.bores(m)[-1]
    p = Part(f'exhaust_{which}_{m + 1}' if which == 'last' else f'exhaust_{which}_{kind}' + ('' if back > 0 else '_mirrored'), 'inconel 625', 'loads', f'sheet of {SHEET:g} mm: {S.T_exhaust:.0f} K, {S.p_exhaust:.1f} bar; the slip joints take up 1.4 mm a cylinder when it gets hot', title={'first': 'front piece', 'mid': 'middle piece', 'last': 'rear piece'}[which] + ' of an exhaust log')
    face = face_frame()
    y0, half, r = X.y, X.half, X.r
    flange = plate(p, X, FLANGE, face)
    up = X.out[1] / X.out[0]
    reach = 26.0
    y1 = y0 + reach * up

    def neck(grow, start, end, extra=0.0):
        return p.loft([(SIDE + start, oval(y0 + start * up, half, r + grow)), (SIDE + end, oval(y0 + end * up, 0.4, X.pipe - 0.2 + grow + extra))], 'ruled', 'YZ')
    a = np.array([SIDE + reach - 6.0, y1 - 6.0 * up, 0.0])
    b = np.array([SIDE + reach + 9.0, y1 + 9.0 * up, 0.0])
    c3 = np.array([*c, 0.0])
    outside = [neck(SHEET, 0.0, reach), p.pipe([a, b, c3], 34.0, X.pipe + SHEET)]
    inside = [neck(0.0, -1.0, reach + 0.5), p.pipe([a - (b - a) / 15 * 1.0, b, c3], 34.0, X.pipe)]
    R, half_pitch = X.log, S.pitch / 2
    f = at(*c3) if back > 0 else at(*c3) @ turn('Y', 180)  # its Z to the rear of the engine
    front, rear = -half_pitch - 10.0, half_pitch - 12.0
    parts, holes = [], []
    if which == 'first':
        front = -X.pipe - 9.0
        parts.append(p.cyl(R + SHEET, front - 2.0, front + 0.5, f))
    else:
        parts.append(p.revolve([(R, front), (SLIP, front), (SLIP, front + 3.0), (SLIP - 1.9, front + 3.0), (SLIP - 1.9, front + 5.5), (SLIP, front + 5.5), (SLIP, front + 9.0), (SLIP - 1.9, front + 9.0), (SLIP - 1.9, front + 11.5), (SLIP, front + 11.5), (SLIP, front + 17.0), (R + SHEET - 0.2, front + 20.0), (R, front + 20.0)], f))
    if which == 'last':
        rear = X.end_z - z_last
        parts.append(lip(p, R, f @ at(0, 0, rear)))
    else:
        end = half_pitch + 13.0
        parts.append(p.revolve([(R, rear - 4.0), (R + SHEET - 0.2, rear - 4.0), (SLIP + 0.2 + SHEET, rear), (SLIP + 0.2 + SHEET, end), (SLIP + 0.2, end), (SLIP + 0.2, rear), (R, rear)], f))
    outside.append(p.cyl(R + SHEET, front + 0.2, rear - 0.2, f))
    holes.append(p.cyl(R, front, rear + (1.0 if which == 'last' else 0.0), f))
    body = p.join(flange, *outside, *parts)
    cuts = [*inside, *holes, p.box((SIDE - 20, SIDE), (-20, 90), (-60, 60))]
    cuts += [p.cyl(3.4, -1, FLANGE + 1, face @ at(z, y, 0)) for y, z in EX_SCREWS]
    p.cut(body, *cuts)
    return p


def gasket(S, X: Hot) -> Part:
    p = Part('exhaust_gasket', 'inconel 718', 'loads', '0.4 mm, embossed', title='gasket of an exhaust flange')
    body = plate(p, X, 0.4)
    hole = p.prism([(-X.half, X.y - X.r - 0.3), (X.half, X.y - X.r - 0.3), ('arc', X.half + X.r + 0.3, X.y, X.half, X.y + X.r + 0.3), (-X.half, X.y + X.r + 0.3), ('arc', -X.half - X.r - 0.3, X.y, -X.half, X.y - X.r - 0.3)], -1, 1)
    p.cut(body, hole, *[p.cyl(3.5, -1, 1, at(z, y, 0)) for y, z in EX_SCREWS])
    return p


def slip_ring() -> Part:
    p = Part('slip_joint_ring', 'inconel 718', 'loads', 'springs outward like a piston ring', title='seal ring of a slip joint')
    ring = p.tube(SLIP + 0.18, SLIP - 1.7, 0, 2.3)
    p.cut(ring, p.box((0, SLIP + 2), (-0.4, 0.4), (-1, 4)))
    return p


def slips(S, X: Hot, m) -> list:
    """Frames of the seal rings of a bank in the engine."""
    c = np.array([*X.kinds[m][1], 0.0])
    out = []
    for z in S.bores(m)[1:]:
        o = (X.at(m, 0) @ np.array([*c, 1.0]))[:3]
        for q in (3.1, 9.1):
            out.append(at(o[0], o[1], z - S.pitch / 2 - 10.0 + q) @ turn('Z', 40 if q > 5 else 220))
    return out


def clamp(r) -> dict:
    """A V-band clamp for two rims over pipes of ``r`` inside; the parting plane is z = 0."""
    key = stock._label(round(r, 1))
    o = r + SHEET
    p = Part(f'v_band_{key}', 'stainless steel', 'standard', 'V-band clamp with one screw', title=f'V-band clamp for a pipe of {2 * r:g} mm')
    R = o + 5.4
    ring = p.revolve([(R + 0.1, -2.55), (o + 0.75, -5.75), (o + 0.75, -7.4), (R + 0.9, -4.1), (R + 2.2, -2.8), (R + 2.2, 2.8), (R + 0.9, 4.1), (o + 0.75, 7.4), (o + 0.75, 5.75), (R + 0.1, 2.55)])
    ears = [p.box((R + 0.6, R + 15.0), (s * 7.5 - 2.0, s * 7.5 + 2.0), (-5.5, 5.5)) for s in (-1, 1)]
    body = p.join(ring, *ears)
    eye = frame((R + 9.0, 0, 0), (0, 1, 0), (1, 0, 0))
    p.cut(body, p.box((0, R + 20), (-5.5, 5.5), (-9, 9)), p.cyl(3.2, -12, 12, eye))
    return {'band': p, 'joint': Joint('clamp screw', 6, 19.0, [eye @ at(0, 0, -9.5)], head='cap'), 'seat': eye @ at(0, 0, -9.5)}


def bellows(r, long, n=5) -> Part:
    """Waves in a pipe that let it move: from z = 0 to ``long``."""
    p = Part(f'bellows_{stock._label(round(r, 1))}', 'inconel 625', 'loads', f'two sheets of 0.3 mm, {n} waves; takes up the growth of the pipes', title='bellows of an exhaust pipe')
    t, high = 0.6, 6.5
    a, b = r + 1.0, r + 1.0 + high
    step = (long - 16.0) / n
    line = [(a, 0), (a, 8.0)]
    for k in range(n):
        z = 8.0 + k * step
        line += [(a, z + 0.18 * step), (b, z + 0.32 * step), (b, z + 0.68 * step), (a, z + 0.82 * step)]
    line += [(a, long)]
    outside = [(u + t, z - (t * 0.3 if 0 < i < len(line) - 1 and line[i - 1][0] < u else 0) + (t * 0.3 if 0 < i < len(line) - 1 and line[i + 1][0] < u else 0)) for i, (u, z) in enumerate(line)]
    p.revolve(line + outside[::-1])
    return p
