"""The valve train: valves, air springs, fingers and cams. The cams' outlines come from the lift that the simulator breathed with, through the finger's own geometry."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .head import SPRING_R, SPRING_S
from .mir import Part, at, frame, hull, ring_points, turn

SLEEVE = 1.4  # wall of the air spring's sleeve
DISC = (56.5, 61.5)  # the retainer's disc, along the stem from the roof


# ---------------------------------------------------------------- the finger and its cam in the plane of the valve: t outward, s up the stem
def finger(S, kind, lift):
    """Angle (rad) by which a finger has turned down when its valve is ``lift`` open."""
    tp, sp = S.v[f'pivot_{kind}']
    rest = S.tip_s + S.tip_r  # height of the middle of the finger's tip
    long = math.hypot(tp, rest - sp)  # from the pivot to the tip's middle; the stem's end is flat, so only its height counts
    start = math.asin((rest - sp) / long)
    return start - np.arcsin(np.clip((rest - np.asarray(lift, float) - sp) / long, -1, 1))


def pad(S, kind) -> tuple:
    """The middle of the finger's pad under the cam at rest, (t, s)."""
    return S.cam_t, S.cam_s - S.cam_base - S.pad_r


def pad_way(S, kind, lift) -> np.ndarray:
    """(t, s) of the pad's middle for every ``lift``: it goes round the pivot."""
    tp, sp = S.v[f'pivot_{kind}']
    a = np.atleast_1d(finger(S, kind, lift))
    dt, ds = pad(S, kind)[0] - tp, pad(S, kind)[1] - sp
    # the pivot lies outward (larger t); a finger that turns down turns its inner end down: from +s towards the valve
    return np.stack([tp + dt * np.cos(a) - ds * np.sin(a), sp + dt * np.sin(a) + ds * np.cos(a)], -1)


def lobe(S, kind, points=180, sense=1) -> dict:
    """The outline of a cam about its own middle. Angle 0 is where the finger's pad touches it at rest; ``sense``: +1 when the cam turns from t towards s.
    Returns points for a closed curve, the pitch curve, the smallest radius of curvature and the reach."""
    half = S.g[f'open_{kind}'] / 4  # of the cam, degrees: half of the opening, and the cam turns half as fast as the shaft
    turned = np.linspace(-180, 180, 7201)
    lift = np.where(np.abs(turned) < half, S.lift(kind, (360 + S.mid_in if kind == 'in' else 360 - S.mid_ex) + 2 * np.clip(turned, -half, half)), 0.0)
    q = pad_way(S, kind, lift) - np.array([S.cam_t, S.cam_s])  # the pad's middle seen from the cam's
    a = np.radians(turned)
    a = -sense * a  # in the cam's own frame the pad goes round it the other way
    x, y = q[:, 0] * np.cos(a) - q[:, 1] * np.sin(a), q[:, 0] * np.sin(a) + q[:, 1] * np.cos(a)
    dx, dy = np.gradient(x, a), np.gradient(y, a)
    ddx, ddy = np.gradient(dx, a), np.gradient(dy, a)
    size = np.hypot(dx, dy)
    nx, ny = -dy / size, dx / size  # to the left of the way, which is inside when the angle rises
    ox, oy = x + nx * S.pad_r, y + ny * S.pad_r
    bend = np.where(np.abs(dx * ddy - dy * ddx) > 1e-9, size**3 / (dx * ddy - dy * ddx), 1e9)  # radius of the pitch curve
    inner = bend - S.pad_r
    near = np.abs(turned) < half * 0.98
    steps = np.unique(np.concatenate([np.arange(-half - 2, half + 2.01, 2 * half / (points * 0.72)), np.arange(half + 4, 360 - half - 4, 5.0)]))
    pick = [int(round((t + 180) % 360 * 20)) % 7200 for t in steps]
    pick = sorted(set(pick))
    out = np.stack([ox, oy], -1)[pick]
    return {'points': out, 'reach': float(np.hypot(ox, oy).max()), 'least': float(np.abs(inner[near]).min()), 'hollow': bool((inner[near] < 0).any()), 'half': half}


def train_loads(S) -> dict:
    """What the air springs have to do at the highest speed: N and bar, from the masses drawn and the lift."""
    out = {}
    step = 0.25
    w = math.radians(6 * S.rpm_top) / math.radians(step)
    for kind in ('in', 'ex'):
        x = np.arange(0, 720, step)
        y = S.lift(kind, x) / 1e3
        a = np.gradient(np.gradient(y)) * w * w
        r = S.g[f'valve_{kind}'] / 2
        rho = stock.MATERIALS['titanium'][0] * 1e-9
        valve = rho * (math.pi * r * r * 2.4 + math.pi / 4 * S.stem**2 * (S.tip_s - 5)) * 1.12
        ring = 0.012 + 0.0015
        arm = 0.030 * (1 / 3)
        mass = valve + ring + arm
        need = -a.min() * mass
        area = math.pi * ((SPRING_R - SLEEVE) ** 2 - (S.stem / 2) ** 2)
        out[kind] = {'acceleration': float(-a.min()), 'mass_kg': mass, 'force_N': float(need * 1.2), 'area_mm2': area, 'bar_open': float(need * 1.2 / area * 10), 'force_up_N': float(a.max() * mass)}
    return out


# ---------------------------------------------------------------- parts, in the frame of their valve
def valve(S, kind) -> Part:
    r = S.g[f'valve_{kind}'] / 2
    a = r - 1.78
    face = r + 1.2
    p = Part(f'valve_{kind}', 'titanium' if kind == 'in' else 'titanium 6242', 'loads', f'{2 * r:.2f} mm across, {S.g[f"lift_{kind}"]:.2f} mm lift, as the search chose them; stem {S.stem:g} mm', title=f'{"inlet" if kind == "in" else "exhaust"} valve')
    e, h, g = S.stem / 2, S.tip_s, DISC[1] + 1.5
    tulip = [(face - 3.6, 3.6), ('curve', [(a * 0.60, 5.2), (a * 0.36, 8.0), (e + 0.9, 12.5), (e, 19.0)])]
    p.revolve([(0, 0), (r - 0.3, 0), (r, 0.3), (r, 1.2), *tulip, (e, g - 5.4), (e - 0.55, g - 5.0), (e - 0.55, g - 3.9), (e, g - 3.5), (e, h - 0.4), (e - 0.4, h), (0, h)])
    return p


def collet(S) -> Part:
    """Half of the cone that holds the retainer on the stem."""
    p = Part('collet', 'steel', 'loads', 'two halves hold the retainer on the stem', title='half collet')
    e, h = S.stem / 2 + 0.01, DISC[1] + 1.5
    low, high = DISC[0] + 0.3, DISC[1] - 0.3
    body = p.revolve([(e, low), (e + 1.05, low), (e + 2.0, high), (e, high), (e, h - 3.62), (e - 0.5, h - 4.02), (e - 0.5, h - 4.88), (e, h - 5.28)])
    p.keep(body, p.box((-10, 10), (0.15, 10), (low - 1, high + 1)))
    return p


def retainer(S) -> Part:
    p = Part('spring_piston', 'titanium', 'loads', 'retainer and piston of the air spring in one', title='air spring piston')
    e = S.stem / 2 + 0.01
    low, high = DISC
    r = SPRING_R - SLEEVE - 0.03
    cone = lambda s: e + 1.05 + 0.95 * (s - low - 0.3) / (high - low - 0.6)  # noqa: E731
    p.revolve([(cone(low), low), (r - 0.4, low), (r, low + 0.4), (r, low + 1.2), (r - 1.45, low + 1.2), (r - 1.45, low + 3.4), (r, low + 3.4), (r, high - 0.4), (r - 0.4, high), (e + 5.0, high), (e + 4.2, high - 0.8), (cone(high) + 0.8, high - 0.8), (cone(high), high)])
    return p


def piston_seal(S) -> Part:
    p = Part('spring_piston_seal', 'peek', 'standard', 'square ring in the piston of the air spring', title='seal of the air spring piston')
    r = SPRING_R - SLEEVE
    p.revolve([(r - 1.45, DISC[0] + 1.25), (r - 0.005, DISC[0] + 1.25), (r - 0.005, DISC[0] + 3.35), (r - 1.45, DISC[0] + 3.35)])
    return p


def sleeve(S) -> Part:
    p = Part('spring_sleeve', 'steel', 'loads', 'pressed into the head; the air under the piston is the spring', title='air spring sleeve')
    p.revolve([(SPRING_R - SLEEVE, SPRING_S), (SPRING_R, SPRING_S), (SPRING_R, DISC[1] + 0.3), (SPRING_R - SLEEVE + 0.5, DISC[1] + 0.3), (SPRING_R - SLEEVE, DISC[1] - 0.6)])
    return p


FINGER_W = 4.0  # half its width


def finger_part(S, kind) -> Part:
    """In the plane of the valve: X along t from the pivot's middle, Y along s, Z along the shaft."""
    p = Part(f'finger_{kind}', 'gear steel', 'loads', 'carries the push of the cam to the stem; its pad has a diamond-like coat', title=f'{"inlet" if kind == "in" else "exhaust"} cam finger')
    tp, sp = S.v[f'pivot_{kind}']
    tip = (-tp, S.tip_s + S.tip_r - sp)
    pt, ps = pad(S, kind)
    c = (pt - tp, ps - sp)
    # the pad: an arc of its radius over the finger, as far to both sides as the cam comes, 20 degrees inward and 27 outward, and some more to stay clear of its nose
    def on(q):
        return c[0] + S.pad_r * math.sin(math.radians(q)), c[1] + S.pad_r * math.cos(math.radians(q))
    a, b, m = on(-44), on(42), on(-1)
    w = FINGER_W
    tr = S.tip_r
    top = [a, ('arc', *m, *b)]

    def ring(q):  # on the round end that pushes the stem
        return tip[0] + tr * math.cos(math.radians(q)), tip[1] + tr * math.sin(math.radians(q))
    body = p.prism([ring(-50), ('arc', *ring(-114), *ring(-178)), (tip[0] - tr * 0.72, tip[1] + tr * 0.32), *top, (-5.5, 4.4), (0, 6.2), (0, -6.2), (-6.0, -4.5), (tip[0] + 9.5, tip[1] - 3.4)], -w, w)
    hub = p.cyl(7.1, -w - 0.9, w + 0.9)
    body = p.join(body, hub)
    cuts = [p.cyl(S.finger_shaft + 0.015, -w - 3, w + 3)]
    way = np.array([c[0], c[1] + S.pad_r, 0])
    cuts.append(p.cyl(0.6, 3.0, float(np.linalg.norm(way)) + 2, frame((0, 0, 0), way, (0, 0, 1))))  # oil from the shaft to the pad
    p.cut(body, *cuts)
    return p


def finger_shaft(S, H, side=1) -> Part:
    """``side``: +1 for the one at +u."""
    z0, z1 = H.front + 4.0 + 0.5, H.rear - 8.0
    p = Part(f'finger_shaft_{H.m + 1}' + ('' if side > 0 else '_left'), 'bearing steel', 'loads', 'hollow: it also brings the oil to the fingers and the cams', title=f'shaft of the cam fingers, bank {H.m + 1}')
    body = p.tube(S.finger_shaft, 2.0, z0, z1)
    holes = []
    for z in H.z:
        holes += [p.cyl(0.9, 0, 6, frame((0, 0, z + q), (-side, 0.4, 0), (0, 0, 1))) for q in (-S.valve_z, S.valve_z)]
    holes += [p.cyl(0.9, 0, 6, frame((0, 0, z), (-0.5 * side, 0.8, 0), (0, 0, 1))) for z in H.bearings]
    p.cut(body, *holes)
    return p


def shaft_plug(S) -> Part:
    p = Part('finger_shaft_plug', 'wrought aluminium', 'loads', 'closes the bore of the finger shaft', title='plug of the finger shaft')
    p.revolve([(0, 0), (5.98, 0), (5.98, 2.0), (4.4, 2.0), (4.4, 4.6), (5.98, 4.6), (5.98, 7.5), (0, 7.5)])
    return p


def cam_turned(S, kind, fires) -> float:
    """Degrees from a cam's nose on its finger to where it stands with the shaft at 0; the cams turn half as fast as the shaft, and against it."""
    middle = 360 + S.mid_in if kind == 'in' else 360 - S.mid_ex
    return ((-fires - middle + 360) % 720 - 360) / 2


def camshaft(S, H, kind) -> Part:
    """About its own axis, at the engine's z, turned as with the shaft at 0. Its X and Y are those of the bank."""
    side = H.side if kind == 'in' else -H.side
    p = Part(f'camshaft_{kind}_{H.m + 1}', 'gear steel', 'loads', f'outline worked out from the lift of the simulator through the finger; hollow; journals of {2 * S.cam_journal:g} mm', title=f'{"inlet" if kind == "in" else "exhaust"} camshaft, bank {H.m + 1}')
    L = lobe(S, kind, 150, side)  # the cams turn against the shaft: from X to Y, which is from t to s on the right side of the bank and the other way on its left
    a = math.radians(9.5)
    points = [(side * (s * math.sin(a) + t * math.cos(a)), s * math.cos(a) - t * math.sin(a)) for t, s in L['points']]
    j, core, face = S.cam_journal, 10.5, H.front - S.cam_nose
    z0 = H.z[0]
    solids = [p.cyl(core, face + 1, H.z[-1] + 24.0), p.cyl(S.cam_flange, face, H.front - 1.0), p.cyl(j, H.front - 1.5, H.bearings[0] + H.front_half + 0.6), p.row(p.cyl(j, z0 - 9.5, z0 + 9.5), S.rows, S.pitch)]
    solids += [p.cyl(15.0, z0 + q, z0 + q + 1.4) for q in (-10.8, 9.4)]
    w = 4.6
    outline = [('loop', points)]
    for k, z in enumerate(H.z):
        m = turn('Z', cam_turned(S, kind, S.fires_at(k, H.m)))
        solids += [p.move(p.extrude(p.outline(outline, 'XY', z + q - w), 2 * w), m) for q in (-S.valve_z, S.valve_z)]
    body = p.join(solids[0], *solids[1:])
    cuts = [p.cyl(5.5, face + 12.0, H.z[-1] + 25.0), p.cyl(9.02, face - 1, face + 4.0)]
    tool, ridge = stock._inner(p, 6, 1.0, face, S.cam_nose - 1.0)
    cuts.append(p.round(p.move(tool, at(S.cam_bolts_r, 0, 0)), 6))
    p.cut(body, *cuts)
    p.meta = {'ridge': ridge - face, 'face': face, 'lobe': {k: v for k, v in L.items() if k != 'points'}}
    return p
