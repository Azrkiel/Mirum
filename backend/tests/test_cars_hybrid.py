"""Hybrids: what a battery, motors and a generator on the exhaust can give, and that none of them gives something for nothing."""
from dataclasses import replace

import numpy as np
import pytest
from cars import electric, motor, road, search
from cars.car import NAMES, Built, decode, read
from cars.judge import judge
from cars.tyres import Tyre
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import made, plan as with_engine

ROWS = tuple({'made': m, 'power': p, 'water': 1.0, 'oil': 1.0} for m, p in ((0.0, 1.0), (50e3, 0.99), (100e3, 0.96)))
CUBE = st.lists(st.floats(0, 1), min_size=len(NAMES), max_size=len(NAMES)).map(np.array)


def engine(key='flat-12'):
    e = made(key)
    return motor.Engine(e.key, {**e.card, 'harvest': ROWS})


def runner(**more):
    about = dict(mass=1300.0, front=0.44, height=0.40, wheelbase=2.7, track=1.65, drag=0.70, down_front=0.4, down_rear=0.6, tyre_front=Tyre(0.265, 0.69, 0.508), tyre_rear=Tyre(0.325, 0.73, 0.533), power=1200e3)
    return road.Runner(**{**about, **more})


def electrified(front=250e3, mate=0.0, made=80e3, kwh=3.0, **more):
    p = electric.pack(max((front + mate) / electric.GOOD - made, 20e3) / 1e3, kwh)
    return runner(motors=front, motors_torque=front / (400 / 3.6 / electric.WIDE / 0.336), motors_end=400 / 3.6, mate=mate, made=made, battery=p['joules'], battery_out=p['out'], battery_in=p['in'], battery_kg=p['kg'], **more)


@settings(max_examples=examples(200))
@given(st.floats(10, 900), st.floats(0.3, 12))
def test_a_pack_gives_what_is_asked_and_no_single_kind_of_cell_is_lighter(kw, kwh):
    q = electric.pack(kw, kwh)
    assert q['out'] >= kw * 1e3 * (1 - 1e-6) and q['kwh'] >= kwh * (1 - 1e-6)
    for power, energy, _ in (electric.POWER_PACK, electric.ENERGY_PACK):
        assert q['kg'] <= max(kw / power, kwh / energy) * (1 + 1e-9)


def test_the_pack_of_the_koenigsegg_comes_out_as_heavy_as_it_is():
    assert electric.pack(500, 4.5)['kg'] == pytest.approx(75, rel=1e-6)


def test_motors_that_give_next_to_nothing_leave_the_lap_as_it_is():
    s, bend = road.ring()
    none, tiny = runner(), electrified(front=1.0, made=0.0)
    assert road.lap(tiny, s, bend) == pytest.approx(road.lap(none, s, bend), abs=0.02)
    assert road.sprint(tiny)['speed'][300] == pytest.approx(road.sprint(none)['speed'][300], abs=0.02)
    assert road.top_speed(tiny) == pytest.approx(road.top_speed(none), rel=1e-4)


@settings(max_examples=examples(25))
@given(front=st.floats(20e3, 400e3), mate=st.sampled_from([0.0, 60e3, 250e3]), made=st.floats(0, 150e3), kwh=st.floats(0.5, 8))
def test_a_lap_gives_back_what_it_takes_and_help_never_costs_time(front, mate, made, kwh):
    s, bend = road.ring()
    car = electrified(front, mate, made, kwh)
    lap = road.lap(car, s, bend, detail=True)
    assert lap['left'] > -0.06 * max(lap['used_j'], 1e3)  # as full at the end as at the start, but for the last step of the search for the speed
    assert np.all(lap['flow'] <= car.battery_out * 1.001) and np.all(lap['flow'] >= -car.battery_in * 1.001)
    moving = 0.5 * car.mass * (lap['v'].max() ** 2) * len(s)
    assert 0 <= lap['regen_j'] < moving
    assert lap['time'] < road.lap(runner(), s, bend) + 0.02
    assert road.lap(car, s, bend, last=True) <= lap['time'] + 0.03  # emptying the battery is no slower


@settings(max_examples=examples(60))
@given(v=st.floats(5, 145), front=st.floats(0, 400e3), mate=st.floats(0, 300e3), made=st.floats(0, 150e3), boost=st.booleans())
def test_no_power_comes_from_nowhere(v, front, mate, made, boost):
    car = electrified(max(front, 1.0), mate, made)
    q = {k: float(np.ravel(x)[0]) for k, x in road.shares(car, np.array([v]), boost=boost).items()}
    wheels = (q['front'] + q['rear']) * v
    given_ = q['engine'] + q['made'] + max(q['draw'], 0.0) + (0 if boost else 1.0)
    assert wheels <= given_ * (1 + 1e-6)
    assert boost or q['draw'] <= 1.0  # without the battery's help nothing is taken from it
    front_most, rear_most = road.holds(car, np.array([v]), 2.5 * 9.81)
    assert q['front'] <= road.holds(car, np.array([v]), -9.81)[0][0] and q['rear'] <= rear_most[0] * 1.2 + front_most[0]


def test_a_sprint_empties_the_battery_and_warms_the_cells():
    car = electrified(made=0.0)
    run = road.sprint(car, to=300)
    assert 0 <= run['left'] < 1 and run['warmer'] > 0
    small = road.sprint(replace(car, battery=car.battery / 50), to=300)
    assert small['speed'][300] > run['speed'][300]


def test_electricity_from_the_exhaust_costs_the_engine_power():
    card = engine().card
    none, half, all_ = (motor.harvested(card, x) for x in (0.0, 0.5, 1.0))
    assert none['made'] == 0 and none['power'] == card['power']
    assert 0 < half['made'] < all_['made'] and card['power'] > half['power'] > all_['power']
    assert max(p for _, p in all_['curve']) / max(p for _, p in card['curve']) == pytest.approx(0.96)
    assert motor.turbined(engine()).card is not None  # known already: nothing to work out


def test_more_pressure_before_the_turbine_makes_electricity_and_takes_power_in_the_engine():
    from engines import cycle
    e = {k: np.array([x] * 2) for k, x in {'p_back': 1.2e5, 'p_plenum': 3e5, 'boost': 1.0, 'through_turbine': 1.0, 'harvest': 0.0}.items()}
    e['harvest'] = np.array([0.0, 60e3])
    p = np.full(2, 2e5)
    for _ in range(30):
        p = cycle._turbine(e, p, np.full(2, 1250.0))
    assert p[1] > p[0] * 1.2


PLANS = [with_engine('w15', 'middle', 'side', hybrid=True, motors='front'), with_engine('w15', 'middle', 'line', hybrid=True, motors='both', pack='knees'), with_engine('flat-12', 'front', 'side', hybrid=True, motors='gearbox'),
         with_engine('flat-12', 'middle', 'side', drive='all', hybrid=True, motors='gearbox', fan=True)]


@pytest.mark.parametrize('plan', PLANS, ids=lambda p: f'{p.place}-{p.motors}-{p.pack}')
def test_a_hybrid_is_judged_with_every_part_it_carries(plan):
    plan = replace(plan, engine=engine(plan.engine.key))
    car = Built(plan, decode(np.full(len(NAMES), 0.5)))
    names = [q.name for q in car.parts if q.group == 'hybrid']
    assert 'traction battery' in names and 'generators on the turbochargers with their inverters' in names
    assert ('front motors, gears and inverters' in names) == (plan.motors != 'gearbox') and ('motor at the gearbox with its inverter' in names) == (plan.motors != 'front')
    q = judge(car, detail=True)
    assert np.isfinite(q['value']) and {'every lap can be repeated', 'cells stay cool in a sprint', 'battery holds what a lap needs'} <= set(q['misses'])
    petrol = Built(replace(plan, hybrid=False, motors='front', pack='back'), car.v)
    assert car.mass > petrol.mass and judge(petrol)['misses'].keys().isdisjoint({'every lap can be repeated'})


@settings(max_examples=examples(60))
@given(CUBE, st.sampled_from(PLANS))
def test_the_battery_never_stands_where_people_or_the_tank_are(u, plan):
    car = Built(replace(plan, engine=engine(plan.engine.key)), decode(u))
    a = car.at
    assert a['pack'][1] <= a['tank'][0] + 1e-9 and a['pack'][0] >= a['wall']
    if plan.motors != 'gearbox':
        assert abs(a['rack']) >= electric.radius(car.v['motors'])
    after = a['rear_engine'][0] if 'rear_engine' in a and plan.place != 'rear' else a['gearbox'][0]
    assert after >= a['tank'][1]


def test_a_car_that_was_saved_before_there_were_such_hybrids_is_still_read(monkeypatch):
    car = Built(with_engine('w15'), decode(np.full(len(NAMES), 0.5)))
    data = car.record()
    for n in ('motor_rear', 'motors_to', 'harvest', 'chill'):
        del data['numbers'][n]
    for n in ('motors', 'pack'):
        del data['plan'][n]
    monkeypatch.setattr(motor, 'known', lambda _: car.plan.engine)
    assert judge(read(data))['value'] == pytest.approx(judge(car)['value'], rel=1e-4)
    data['numbers'].pop('lean')
    with pytest.raises(ValueError, match='Not a car'):
        read(data)


def test_a_saved_hybrid_with_two_things_in_one_place_is_refused(monkeypatch):
    car = Built(with_engine('w15', 'middle', hybrid=True), decode(np.full(len(NAMES), 0.5)))
    data = car.record()
    monkeypatch.setattr(motor, 'known', lambda _: engine('w15'))
    assert read(data).plan.motors == 'front'
    data['plan']['place'] = 'front'
    with pytest.raises(ValueError, match='need the place'):
        read(data)
    data['plan'].update(place='middle', motors='roof')
    with pytest.raises(ValueError, match='does not know'):
        read(data)


def test_a_small_search_for_a_hybrid_ends_with_one(monkeypatch):
    class Here:
        map = staticmethod(map)
    monkeypatch.setitem(search.EFFORT, 'tiny', dict(plans=2, rounds=1, children=1, keep=2, first=2, later=2, last=2, many=6, finalists=1))
    found = search.evolve(search.Brief(drive='hybrid'), engines=[engine('w15'), engine('flat-12')], effort='tiny', seed=1, pool=Here)
    assert found['finalists'][0].plan.hybrid


def test_crash_tubes_grow_with_what_a_hybrid_carries():
    plan, mid = replace(with_engine('flat-12'), engine=engine()), decode(np.full(len(NAMES), 0.5))
    gas, hybrid = Built(plan, mid), Built(replace(plan, hybrid=True, motors='both'), mid)
    assert hybrid.crash['front_kg'] > gas.crash['front_kg'] * 1.05


@settings(max_examples=examples(50))
@given(st.floats(40, 600), st.floats(0.05, 0.2))
def test_a_motor_with_less_room_gets_longer_not_stronger(kw, room):
    wide, long = electric.around(kw, room)
    free, short = electric.around(kw, 1.0)
    assert wide <= max(room, 0.085) and wide**2 * long == pytest.approx(free**2 * short)


def test_what_changes_under_a_solved_skin_leaves_the_skin_alone():
    rng = np.random.default_rng(4)
    for plan in PLANS:
        u = np.full(len(NAMES), 0.5)
        other = u.copy()
        k = [NAMES.index(n) for n in search.inside(plan)]
        other[k] = rng.random(len(k))
        a, b = (Built(replace(plan, engine=engine(plan.engine.key)), decode(x)).shell().sized for x in (u, other))
        assert a == b
