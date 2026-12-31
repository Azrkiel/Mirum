"""The order in which the engine goes together, and two checks of it: every screw has room for its tool, and every other part has a straight way in past all that is there before it.

``STEPS`` names the parts of each step by their names; parts of a ``bench`` step are put together first and go in as one. A part finds its step by the first pattern that fits."""
from __future__ import annotations

import re

import numpy as np

from . import check

# title, pattern of the parts, what they are put together with on the bench ('' = straight into the engine)
STEPS = (
    ('Turn the block over; oil jets, upper main shells, then the crankshaft with its tungsten plugs and thrust washers', r'block|oil_jet.*|crankshaft|counterweight_plug|thrust_washer', ''),
    ('Main caps with their shells, studs, nuts and side screws', r'main_.*|shafts/(washer|nut|flange_screw|insert).*', ''),
    ('Liners with their O-rings from above', r'liner|block/o_ring.*', ''),
    ('Rods with pistons, rings and pins from above', r'rod|rod_bush|piston|wrist_pin|pin_clip|ring_.*', 'piston'),
    ('Rod caps with their shells and screws from below', r'rod_cap|rod_shell|rod_screw', ''),
    ('Sump, rear seal and drive hub', r'lower/.*', ''),
    ('Head studs, then the head gaskets', r'head_stud|head_gasket.*|heads/insert_m12.*', ''),
    ('Heads with seats, guides, valves and air springs over the studs; washers and nuts', r'head_\d|valve_.*|stem_seal|spring_(sleeve|piston).*|collet|heads/(washer|nut)_m12.*', 'head'),
    ('Fingers, their shafts from behind, then the camshafts and their caps', r'finger.*|camshaft.*|cam_cap.*|heads/(o_ring|cap_screw|insert).*', ''),
    ('Crank gear, timing plate, stub gears', r'crank_gear|dowel_5.*|front/cap_screw_m6x22|timing_plate|gear_.*|front/bearing_61804.*|cam_drive.*|front/cap_screw_m8.*', ''),
    ('Cam gears, turned to their marks and screwed', r'cam_gear|front/cap_screw_m6x18', ''),
    ('Fuel pump and oil pump behind the plate, their gears before it', r'fuel_pump.*|fuel_inlet.*|oil_pump.*|pump_gear_washer|key_.*|front/(bearing|insert|cap_screw|flange_screw_m6|nut).*', ''),
    ('Exhaust logs with gaskets and slip joints, from the end of each bank', r'exhaust_(gasket|first|mid|last).*|slip_joint.*|exhaust/(cap_screw|insert).*', ''),
    ('Injectors with their seals, then the rails and the fuel pipes', r'fuel/.*', ''),
    ('Inlet runners, floors of the air boxes, air boxes and throttles', r'inlet/.*', ''),
    ('Cam covers, spark plugs, coils', r'covers/.*', ''),
    ('Timing cover', r'timing_cover|front/flange_screw_m5.*', ''),
    ('Turbochargers, each put together on the bench', r'turbos/.*', 'turbo'),
    ('Exhaust pipes, waste gate, clamps', r'exhaust/.*', ''),
    ('Water pump, rails and pipes', r'water/.*', ''),
    ('Oil filter and pipes', r'oil/.*', ''),
    ('Sensors and wiring', r'wires/.*', ''),
)
SCREWS = re.compile(r'(cap_screw|flange_screw|nut)_.*|rod_screw|throttle_plate_screw')
SOFT = re.compile(r'(o_ring|ring_|pin_clip|lip_seal|collet|coil_l|injector_tip|v_band|turbo_seal_ring|slip_joint|bearing_|fuel_pump_spring|stem_seal|spring_piston_seal|.*_gasket|line_union|insert_|connector|.*_wire).*')  # these bend, open or come in halves


def step_of(path, name) -> int:
    for k, (_, pattern, _) in enumerate(STEPS):
        if re.fullmatch(pattern, name) or re.fullmatch(pattern, f'{path[0]}/{name}'):
            return k
    raise KeyError(f'{path[0]}/{name}')


def rods(radius, low, high, step=2.0) -> np.ndarray:
    """Points on a cylinder about Z and on its end."""
    a = np.arange(0, 2 * np.pi, min(0.5, step / max(radius, 1)))
    z = np.arange(low, high, step)
    wall = np.array([(r * np.cos(q), r * np.sin(q), h) for h in z for q in a for r in (radius, radius / 2)])
    return wall


def blocked(kinds, points, leaves, boxes, skip=()) -> dict:
    """Which of ``leaves`` the points lie in, and how deep."""
    lo, hi = points.min(0), points.max(0)
    out = {}
    for j in np.flatnonzero((boxes[:, :3] < hi).all(1) & (boxes[:, 3:] > lo).all(1)):
        if j in skip:
            continue
        n, m = leaves[j]
        d = kinds[n].depth(check._apply(np.linalg.inv(m), points)).max()
        if d > 0:
            out[int(j)] = float(d)
    return out
