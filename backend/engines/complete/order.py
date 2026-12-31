"""The order in which the engine goes together, and two checks of it: every screw has room for its tool, and every other part has a straight way in past all that is there before it.

``STEPS`` names the parts of each step by their names; parts of a ``bench`` step are put together first and go in as one. A part finds its step by the first pattern that fits."""
from __future__ import annotations

import re

import numpy as np

from . import check

# title, pattern of ``group/name`` of the parts (with ^: of all the groups they stand in), whether they are put together on the bench first and go in as one
STEPS = (
    ('Turn the block over: oil jets, upper main shells and thrust washers, the crankshaft with its tungsten plugs, then the main caps with their shells, studs, nuts and side screws', r'block/(block|oil_jet)|shafts/.*', False),
    ('Liners with their O-rings from above', r'block/.*', False),
    ('Rods with pistons, rings and pins from above, each put together on the bench', r'pistons/(rod|rod_bush|piston|wrist_pin|pin_clip|ring_.*)', True),
    ('Rod caps with their shells and screws from below, each with its pin turned down', r'pistons/.*', False),
    ('Sump, rear seal and drive hub', r'lower/.*', False),
    ('Head studs, then the head gaskets', r'heads/(head_stud|head_gasket.*|insert_m12.*)', False),
    ('Heads over the studs: seats, guides, valves and air springs are in them already', r'heads/(head_\d|valve_.*|stem_seal|spring_.*|collet)', True),
    ('Washers and nuts of the heads', r'heads/(washer|nut)_.*', False),
    ('Fingers, their shafts from behind, then the camshafts and their caps', r'heads/.*', False),
    ('Runners of the outer inlet', r'^inlet/side.*/(inlet_runner.*|inlet_gasket|o_ring_41.*|insert_m6x8p5|cap_screw_m6x16)', False),
    ('Exhaust logs with gaskets and slip joints', r'exhaust/(exhaust_(gasket|first|mid|last).*|slip_joint.*|(cap_screw|insert).*)', False),
    ('Water rails over the logs', r'water/(water_rail.*|o_ring_11.*|insert_m5x7.*)', False),
    ('Crank gear, timing plate and the gears between shaft and cams', r'front/(crank_gear|dowel.*|cap_screw_m6x22|timing_plate|gear_.*|bearing_61804.*|cam_drive.*|cap_screw_m8.*|insert_m8.*)', False),
    ('Cam gears, turned to their marks and screwed', r'front/(cam_gear|cap_screw_m6x18)', False),
    ('Oil pump and fuel pump behind the plate, each put together on the bench', r'front/(fuel_pump_(?!gear$).*|fuel_inlet.*|oil_pump_(?!gear$).*|key_.*|bearing_61802.*|nut_m6|insert_m6x9.*|cap_screw_m6x30)', True),
    ('Screws of the pumps from the front, then their gears', r'front/(insert_m6.*|flange_screw_m6.*|(fuel|oil)_pump_gear|pump_gear_washer|cap_screw_m6x14)', False),
    ('Timing cover', r'front/.*', False),
    ('Water pump, put together on the bench', r'water/water_pump_.*', True),
    ('Oil filter and the pipes of the oil pump', r'^oil/(?!turbos/).*', False),
    ('Water pipes, sensors in the valley', r'water/.*|wires/(water|oil)_sensor', False),
    ('Injectors with their seals, then the rails, the fuel pipes and the wires', r'^(fuel|wires/injectors)/.*', False),
    ('Inlet runners in the valley, floors of the air boxes, air boxes and throttles', r'inlet/.*', False),
    ('Turbochargers, each put together on the bench', r'turbos/.*', True),
    ('Exhaust pipes, waste gate and clamps', r'exhaust/.*', False),
    ('Oil lines of the turbochargers', r'oil/.*', False),
    ('Cam covers, spark plugs, coils', r'covers/.*', False),
    ('Sensors and wiring', r'wires/.*', False),
)
SCREWS = re.compile(r'(cap_screw|flange_screw|nut)_.*|rod_screw')
SOFT = re.compile(r'(throttle_plate_screw|o_ring|ring_|pin_clip|lip_seal|collet|coil_l|injector_l|injector_tip|v_band|turbo_seal_ring|slip_joint|bearing_|fuel_pump_spring|stem_seal|spring_piston_seal|.*_gasket|line_union|insert_|connector|.*_wire).*')  # these bend, open or come in halves


def step_of(path, name) -> int:
    short, whole = f'{path[0]}/{name}', '/'.join((*path[:-1], name))
    for k, (_, pattern, _) in enumerate(STEPS):
        if re.fullmatch(pattern, whole if pattern[0] == '^' else short):
            return k
    raise KeyError(short)


def unit_of(path, name) -> str | None:
    """What a part is put together with on the bench: the same words for all parts of one unit, or None."""
    if not STEPS[step_of(path, name)][2]:
        return None
    if path[0] == 'pistons':
        return 'piston ' + path[1].rsplit('_', 1)[1]
    if path[0] == 'front':
        return 'fuel pump' if name.startswith(('fuel', 'bearing')) else 'oil pump'
    return 'water pump' if path[0] == 'water' else f'{path[0]} {path[1]}'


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
        q = points[((points > boxes[j, :3]) & (points < boxes[j, 3:])).all(1)]
        d = kinds[n].depth(check._apply(np.linalg.inv(m), q)).max() if len(q) else 0.0
        if d > 0:
            out[int(j)] = float(d)
    return out
