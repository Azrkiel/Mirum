"""The engine on a test bench that does not exist: every speed and load, with the control unit's maps or without."""
from __future__ import annotations

import numpy as np

from . import cycle, engine, friction
from .control import Tune
from .gas import LHV
from .layout import Layout


def _run(v: dict, k: int, q: Layout, turbo: bool, fuel: int, brief, sized: dict, rpm, plenum, extra: dict, *, pipes=None, cycles=9):
    """The chamber of engine ``k`` at many speeds; ``plenum``: Pa before the engine; ``extra``: what the maps say."""
    rpm = np.asarray(rpm, float)
    one = {name: np.broadcast_to(np.asarray(x)[k], len(rpm)) for name, x in v.items() if name != 'given'}
    if 'given' in v:
        one['given'] = v['given']
    one['pressure'] = np.maximum(plenum / 1e5, 1.0) if turbo else np.ones(len(rpm))
    e = engine.chamber(one, q, turbo, fuel, brief)
    e['p_plenum'] = np.asarray(plenum, float)
    flow = rpm * plenum
    e['p_back'] = 1.0e5 + (e['p_back'] - 1.0e5) * (flow / flow.max()) ** 1.8  # silencers cost with the square of what flows
    cam_in, cam_ex = extra.pop('intake_cam', 0.0), extra.pop('exhaust_cam', 0.0)
    if q.kind != 'opposed':
        e['mid_in'], e['mid_ex'] = e['mid_in'] + cam_in, e['mid_ex'] + cam_ex
    e.update(extra)
    if pipes == 'waves':
        from . import waves
        pipes, step = waves.Waves, waves.step_for(rpm.min())
    else:
        step = 1.0
    r = cycle.run(engine.tables(e, q, step), e, rpm, cycles=cycles, pipes=pipes)
    ends = 2 if q.kind == 'opposed' else 1
    volume = np.pi / 4 * e['bore'] ** 2 * e['stroke'] * ends * q.cylinders
    turns = 60.0 if q.two_stroke else 120.0
    rub = {'bore': e['bore'], 'stroke': e['stroke'], 'cylinders': q.cylinders * ends, 'pins': q.cylinders * ends, 'seals': q.shafts, 'ratio': e['ratio'], 'inlet': plenum / 1.013e5, 'lift': np.maximum(e['lift_in'], 1e-4),
           'valves': 0 if q.kind == 'opposed' else 4 * q.cylinders, 'cam_bearings': 2 * q.cylinders + 2 * q.spokes * q.shafts, 'follower': 'dlc',
           **{name: sized[name][k] for name in ('main', 'main_width', 'mains', 'pin')}, 'pin_width': sized['rod_width'][k]}
    f = friction.fmep(rub, rpm)['all']
    power = r['imep'] * volume * rpm / turns - f * volume * rpm / 120
    fuel_flow = r['fuel'] * q.cylinders * rpm / turns
    return {'rpm': rpm, 'power': power, 'torque': power / (rpm * np.pi / 30), 'fuel': fuel_flow, 'efficiency': power / np.maximum(fuel_flow * LHV[fuel], 1), 'cycle': r, 'chamber': e, 'friction': f, 'volume': volume}


def first_tune(v: dict, k: int, q: Layout, turbo: bool, fuel: int, brief, sized: dict, rpm_full: float, *, speeds: int = 9) -> Tune:
    """Maps that the simulation finds by itself: the spark at the knock limit or where it gives most, the mixture rich only where the engine needs it, the cams apart at low speed."""
    rpm = np.round(np.linspace(0.14, 1.05, speeds) * rpm_full, -1)
    load = [0.25, 0.5, 0.75, 1.0]
    phi_full = float(np.asarray(v['phi'])[k])
    full = float(np.asarray(v['pressure'])[k]) if turbo else 0.99
    boost = [round(0.99 + (full - 0.99) * float(np.clip((r / rpm_full - 0.10) / 0.32, 0, 1)), 3) if turbo else 0.99 for r in rpm]
    late = [[round(14.0 * float(np.clip(1.15 - r / rpm_full, 0, 0.7)) / 0.7, 1) for r in rpm] for _ in load]
    mixture = [[round(1.0 if q_ < 0.8 else 1.0 + (phi_full - 1.0) * float(np.clip((r / rpm_full - 0.25) / 0.4, 0, 1)), 3) for r in rpm] for q_ in load]
    grid_r, grid_l = np.tile(rpm, len(load)), np.repeat(load, len(rpm))
    plenum = 1e5 * (0.20 + (np.tile(boost, len(load)) - 0.20) * grid_l)
    found = _run(v, k, q, turbo, fuel, brief, sized, grid_r, plenum, {'phi': np.ravel(mixture), 'intake_cam': np.ravel(late), 'exhaust_cam': np.ravel(late)})
    spark = np.round(np.clip(-found['cycle']['spark'] - 0.5, -15, 70), 1).reshape(len(load), len(rpm))
    return Tune(rpm=rpm.tolist(), load=load, spark=spark.tolist(), mixture=mixture, intake_cam=late, exhaust_cam=late, boost=boost, limit=float(round(rpm_full * 1.05, -1)), note='First maps, from the simulation')


def pull(tune: Tune, v: dict, k: int, q: Layout, turbo: bool, fuel: int, brief, sized: dict, *, load: float = 1.0, rpm=None, pipes=None) -> dict:
    """A run at one load over speed, with exactly these maps and the knock sensor at work."""
    rpm = np.asarray(tune.rpm if rpm is None else rpm, float)
    rpm = rpm[rpm <= tune.limit * 1.001] if tune.limit else rpm
    at = {name: np.array([tune.at(name, r, load) for r in rpm]) for name in ('spark', 'mixture', 'intake_cam', 'exhaust_cam')}
    boost = np.interp(rpm, tune.rpm, tune.boost)
    plenum = 1e5 * (0.20 + (boost - 0.20) * load)
    return _run(v, k, q, turbo, fuel, brief, sized, rpm, plenum, {'phi': at['mixture'], 'spark': at['spark'], 'intake_cam': at['intake_cam'], 'exhaust_cam': at['exhaust_cam'], 'knock_step': tune.knock_step}, pipes=pipes, cycles=12)

