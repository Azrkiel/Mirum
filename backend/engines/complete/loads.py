"""What the parts have to carry, against what their material stands: hand formulas on the sizes as drawn and the masses as built.

Every row says which rule it uses. Nothing here is a finite element run, and nothing was tried on a real part. ``kg``: masses of the drawn parts by name.

The gas pressure over a turn is taken from the greatest pressure of the search: up to it and down from it with ``p V^n`` constant, and the greatest pressure is held after the top for as long as it takes to
give the torque of the search with 12 % of friction. That is an assumption for the bearings and the shaft; bolts, rods and pistons use the greatest values themselves."""
from __future__ import annotations

import math

import numpy as np

from . import cams, crank, drive, stock

YOUNG = {'steel': 206e3, 'titanium': 114e3}  # MPa


def row(part, what, value, limit, unit, how, over=False) -> dict:
    """``over``: the value has to be above the limit, not below it."""
    reserve = value / limit if over else limit / value
    return {'part': part, 'what': what, 'value': float(value), 'limit': float(limit), 'unit': unit, 'reserve': float(reserve), 'ok': bool(reserve >= 1), 'how': how}


def cycle(S, kg: dict, rpm: float, step=1.0, hold=None) -> dict:
    """Forces of one cylinder over its two turns, from its firing top: N, on the pin of the crank, along (+: down the bore) and across."""
    if hold is None:
        want = S.torque * 1.12 / (S.rows * S.spokes)
        low, high = 2.0, 90.0
        for _ in range(12):
            hold = (low + high) / 2
            low, high = (hold, high) if cycle(S, kg, S.rpm, step, hold)['twist'].mean() < want else (low, hold)
    x = np.arange(0, 720, step)
    a = np.radians(x)
    r, L = S.r / 1e3, S.rod / 1e3
    w = rpm * math.pi / 30
    area = math.pi * (S.R / 1e3) ** 2
    y = r * np.cos(a) + np.sqrt(L * L - (r * np.sin(a)) ** 2)
    down = r + L - y
    volume = area * (2 * r / (S.ratio - 1) + down)
    p = np.full_like(x, S.p_plenum)
    from_ = volume[np.argmin(np.abs(x - hold))]
    fires = x <= 360 - S.mid_ex - S.open_ex / 2 + 15  # the exhaust valves are open a little further
    p[x < hold] = S.p_max * 1e5
    m = (x >= hold) & fires
    p[m] = S.p_max * 1e5 * (from_ / volume[m]) ** 1.28
    m = (x > x[fires][-1]) & (x < 360)
    p[m] = S.p_exhaust * 1e5
    m = x >= 540
    p[m] = S.p_plenum * ((area * 2 * r * S.ratio / (S.ratio - 1)) / volume[m]) ** 1.33
    goes = kg['piston_group'] + kg['rod_small']
    pull = -goes * np.gradient(np.gradient(y, a, edge_order=2), a, edge_order=2) * w * w  # N, that the piston needs downward is taken off the gas
    along = (p - 1e5) * area - pull * 1.0
    swing = np.arcsin(r * np.sin(a) / L)
    rod = along / np.cos(swing)
    turning = kg['rod_big'] * w * w * r
    # on the pin: along and across the bore; the big end pulls outward along the throw
    down_ = rod * np.cos(swing) - turning * np.cos(a)
    side = -rod * np.sin(swing) - turning * np.sin(a)
    twist = rod * np.sin(a + swing) * r
    return {'x': x, 'hold': hold, 'pressure': p, 'rod': rod, 'down': down_, 'side': side, 'twist': twist, 'wall': np.abs(along * np.tan(swing))}


def shaft(S, kg: dict, rpm: float) -> dict:
    """Bearings and twist of the whole shaft over a cycle. Each bay stands alone on the two bearings beside it, as is usual for a first look."""
    C = cycle(S, kg, rpm)
    x = C['x']
    n = len(x)
    pins, twist = np.zeros((S.rows, n, 2)), np.zeros((S.rows, n))
    for j in range(S.rows):
        for m in range(S.spokes):
            i = np.round((x - S.fires_at(j, m)) % 720).astype(int) % n
            a = math.radians(S.dirs[m])
            out, right = np.array([math.sin(a), math.cos(a)]), np.array([math.cos(a), -math.sin(a)])
            pins[j] += -np.outer(C['down'][i], out) + np.outer(C['side'][i], right)
            twist[j] += C['twist'][i]
    mains = np.zeros((S.rows + 1, n, 2))
    for j in range(S.rows):
        mains[j] += pins[j] / 2
        mains[j + 1] += pins[j] / 2
    through = np.cumsum(twist, 0)
    return {'pin': np.linalg.norm(pins, axis=2), 'main': np.linalg.norm(mains, axis=2), 'mains': mains, 'through': through, 'single': C}


def touch(S, kind, rpm, n=3601) -> tuple:
    """(rpm, greatest pressure between a cam and its pad, the force and the radius of the cam there), from every angle of the lift."""
    half = S.g[f'open_{kind}'] / 4
    t = np.linspace(-half - 2, half + 2, n)
    lift = np.where(np.abs(t) < half, S.lift(kind, (360 + S.mid_in if kind == 'in' else 360 - S.mid_ex) + 2 * np.clip(t, -half, half)), 0.0)
    q = cams.pad_way(S, kind, lift) - np.array([S.cam_t, S.cam_s])
    a = -np.radians(t)
    x, y = q[:, 0] * np.cos(a) - q[:, 1] * np.sin(a), q[:, 0] * np.sin(a) + q[:, 1] * np.cos(a)
    dx, dy = np.gradient(x, a), np.gradient(y, a)
    ddx, ddy = np.gradient(dx, a), np.gradient(dy, a)
    size = np.hypot(dx, dy)
    radius = size**3 / (dx * ddy - dy * ddx) - S.pad_r
    nx, ny = -dy / size * np.cos(-a) - dx / size * np.sin(-a), -dy / size * np.sin(-a) + dx / size * np.cos(-a)
    way = np.gradient(q, t, axis=0)
    push, opens = np.abs(way[:, 0] * nx + way[:, 1] * ny), np.abs(np.gradient(lift, t))
    goes = push > 1e-4
    lever = np.interp(t, t[goes], opens[goes] / push[goes])  # the work at the valve is the work at the cam
    load = cams.train_loads(S)[kind]
    w = math.radians(3 * rpm) / math.radians(t[1] - t[0])
    force = load['force_N'] * (0.55 + 0.45 * lift / lift.max()) + load['mass_kg'] * np.gradient(np.gradient(lift / 1e3)) * w * w
    force = np.where(lift > 0.02, np.maximum(force, 0), 0) * lever
    press = np.sqrt(force / (2 * cams.FINGER_W) * np.abs(1 / radius + 1 / S.pad_r) * YOUNG['steel'] / (2 * 0.91) / math.pi)[5:-5]
    k = int(np.nanargmax(press))
    return float(rpm), float(press[k]), float(force[5:-5][k]), float(radius[5:-5][k])


def strength(S, kg: dict, T=None, turbo=None, fuel=None, oil=None) -> list:
    out = []
    sig = lambda name: stock.MATERIALS[name][1]  # noqa: E731
    top = S.rpm_top
    area = math.pi * S.R**2
    gas = S.p_max / 10 * area
    # ---- head and block
    pre = 0.75 * 0.9 * sig('screw 12.9') * 92.1
    out.append(row('head_stud', 'clamping of four studs against the gas on one bore, kN', 4 * pre / 1e3, 1.5 * S.p_max / 10 * math.pi * (S.R + 1.5) ** 2 / 1e3, 'kN', 'preload to 0.675 of the yield stress of class 12.9; 1.5 times the gas force on the ring of the gasket', True))
    out.append(row('liner', 'hoop stress at the greatest pressure', S.p_max / 10 * S.R / S.liner_wall, sig('wrought aluminium') * 0.75, 'MPa', 'thin ring without help from the block; 0.75 for a wall at 120 C'))
    bays = shaft(S, kg, S.rpm)
    fast = shaft(S, kg, top)
    main, pin = max(bays['main'].max(), fast['main'].max()), max(bays['pin'].max(), fast['pin'].max())
    down = max(-bays['mains'][:, :, 1].min(), -fast['mains'][:, :, 1].min(), 0.0)
    out.append(row('main_stud', 'clamping of two studs against the pull on a cap, kN', 2 * pre / 1e3, 1.3 * down / 1e3, 'kN', 'each bay on two bearings; 1.3 times the greatest force that pushes the cap away', True))
    wide = S.main_width - 2 * S.fillet - 1.0
    out.append(row('main_shell', 'greatest film load over the shadow of the shell', main / (2 * S.main_r * (S.bulk - 1)), 130.0, 'MPa', 'force over diameter times width; 100 to 130 MPa is what makers give for sputtered shells'))
    z = crank.rod_sizes(S)
    out.append(row('rod_shell', 'greatest film load over the shadow of the shell', max(np.abs(bays['single']['rod']).max(), np.abs(fast['single']['rod']).max()) / (2 * S.pin_r * (S.rod_width - 1.0)), 130.0, 'MPa', 'as for the main shells'))
    del wide, pin
    # ---- crank
    J = math.pi / 16 * (2 * S.pin_r) ** 3
    swing = max((q['through'].max(1) - q['through'].min(1)).max() / 2 for q in (bays, fast)) * 1e3
    bend = max(q['pin'].max() for q in (bays, fast)) / 2 * (S.pitch / 2 - S.main_width / 2) / 2  # N mm in the web beside a pin
    web = 2 * S.web_pin * S.web**2 / 6
    a_b, a_t = 2.0, 1.4
    eq = math.sqrt((a_b * bend / web / 2) ** 2 + 3 * (a_t * swing / J) ** 2)
    out.append(row('crankshaft', 'swing of the stress in the corner of a pin, bending and twist together', eq, 0.45 * 1250, 'MPa', 'nominal stress times 2.0 (bending) and 1.4 (twist), assumed for a corner of 5.5 % of the pin; 0.45 of the tensile strength for nitrided steel. The search used IACS UR M53. Twisting vibration is not in it'))
    # ---- rod and piston
    up = kg['piston_group'] + kg['rod_small']
    w = top * math.pi / 30
    pull = (up + kg['rod_big'] * 0.35) * S.r / 1e3 * w * w * (1 + S.r / S.rod)
    screw = {8: 39.2, 10: 64.5}[z['bolt']]
    out.append(row('rod_screw', 'clamping of two screws against the pull at top speed, kN', 2 * 0.75 * sig('screw 12.9') * screw / 1e3, 1.4 * pull / 1e3, 'kN', f'M{z["bolt"]}x1, stretched to 0.75 of the yield stress and measured by its length, as rod screws are; 1.4 times the pull of {up:.3f} kg and the cap', True))
    push = np.abs(bays['single']['rod']).max()
    out.append(row('rod', 'pressure in the shank', push / S.shank, sig('titanium') / 1.6, 'MPa', 'greatest push over the area; 1.6 for fatigue'))
    hi, we = z['high'], z['web']
    I = hi * S.rod_width**3 / 12 - (hi - 2 * z['flange']) * (S.rod_width**3 - we**3) / 12  # noqa: E741
    out.append(row('rod', 'buckling load about its weak axis, kN', math.pi**2 * YOUNG['titanium'] * min(I, 1e9) * 4 / S.rod**2 / 1e3, 3 * push / 1e3, 'kN', 'Euler with both ends held by the pins; three times the greatest push', True))
    d, bore = S.wrist, S.wrist * 0.55
    long = crank.pin_long(S)
    moment = push / 4 * (long / 2 - S.rod_width / 4) / 2
    sec = math.pi / 32 * (d**4 - bore**4) / d
    out.append(row('wrist_pin', 'bending', moment / sec, sig('bearing steel') / 1.8, 'MPa', 'the push spread over the rod and over the two bosses'))
    out.append(row('rod_bush', 'load over the shadow of the bush', push / (d * S.rod_width), 250.0, 'MPa', 'copper beryllium; tin bronze would end at 150 to 200 MPa'))
    crown = 0.75 * S.p_max / 10 * (S.wrist * 1.05) ** 2 / S.crown**2 / 4
    out.append(row('piston', 'bending of the crown between its ribs', crown, 0.6 * sig('piston aluminium'), 'MPa', 'plate held at its rim over the room between bosses and skirt; 0.6 of the cold yield stress at 250 C'))
    out.append(row('piston', 'mean speed at the highest speed', 4 * S.r / 1e3 * top / 60, 27.0, 'm/s', 'racing engines run up to 26 to 27 m/s'))
    # ---- valve train
    train = cams.train_loads(S)
    for kind in ('in', 'ex'):
        t = train[kind]
        rpm, press, force, radius = max((touch(S, kind, n) for n in np.linspace(0.12, 1.0, 12) * top), key=lambda q: q[1])
        out.append(row(f'camshaft_{kind}', f'pressure between cam and pad, worst at {rpm:.0f} rpm: {force:.0f} N on a radius of {radius:.1f} mm', press, 1500.0, 'MPa', 'two rollers along a line (Hertz), spring and acceleration at every angle; 1,500 MPa for nitrided or coated steel that slides in oil'))
        out.append(row(f'valve_{kind}', 'gas on the disc: bending', 0.75 * S.p_max / 10 * (S.g[f'valve_{kind}'] / 2 - 2) ** 2 / 4.2**2 * 0.42, sig('titanium') * (0.6 if kind == 'in' else 0.45), 'MPa', 'plate that rests on its rim, 4.2 mm thick on average; the yield stress at 400 C and 650 C'))
        out.append(row(f'spring_piston_{kind}', 'pressure of the air spring at full lift', t['bar_open'], 60.0, 'bar', 'force to follow the cam at top speed times 1.2; racing engines go to about 60 bar at full lift'))
    # ---- gears
    turn_ = drive.torques(S)
    most = max(q['greatest'] for q in turn_.values())
    tooth_f = most * 1e3 / (T.zc * drive.M / 2) if T else 0
    if T:
        out.append(row('cam_gear', 'bending of a tooth', tooth_f / (T.wide * drive.M * 0.36) if hasattr(T, 'wide') else tooth_f / (9.0 * drive.M * 0.36), 450.0, 'MPa', 'Lewis with a shape factor of 0.36; 450 MPa for case hardened steel for a long life'))
    if turbo:
        f = turbo.facts
        rho = stock.MATERIALS['titanium'][0]
        out.append(row('compressor_wheel', 'stress from its own turning', 0.33 * rho * f['tip_speed_m_s'] ** 2 / 1e6, sig('titanium') / 1.3, 'MPa', 'a third of density times the square of the tip speed, for a disc that grows thin outward'))
        out.append(row('turbine_shaft', 'stress from the turning of its wheel', 0.33 * stock.MATERIALS['inconel 713'][0] * f['tip_speed_m_s'] ** 2 / 1e6, sig('inconel 713') / 1.15, 'MPa', 'as for the compressor; Inconel 713 at 750 C'))
        out.append(row('compressor_wheel', 'speed of the air against the blades at the eye', f['eye_mach_relative'], 1.3, 'Mach', 'above 1.3 the wheel loses much of its efficiency'))
    if fuel:
        out.append(row('fuel_pump', 'fuel for each turn, cm3', fuel.facts['gives_cc_rev'], fuel.facts['needs_cc_rev'] * 0.88, 'cm3', 'what full power burns; the rest is for what leaks and squeezes', True))
    if oil:
        out.append(row('oil_pump', 'oil for each turn, cm3', oil.facts['cc_rev'], oil.facts['flow_l_s'] * 1e3 / (oil.facts['pump_rpm'] / 60), 'cm3', 'takes 11.8 % of the power as heat with 45 K', True))
    return out
