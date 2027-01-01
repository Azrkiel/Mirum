"""What holds a car together: finite elements against sums on paper, wishbones, tubes, wires and the learned air."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import numpy as np
import pytest
from cars import learned, motor, shells, suspension, wires
from cars.car import NAMES, PLACES, Built, decode, encode, read
from cars.judge import judge
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import LAYOUTS, made, plan

MIDDLE = Built(plan('star-of-12'), decode(np.full(len(NAMES), 0.5)))
CUBE = st.lists(st.floats(0, 1), min_size=len(NAMES), max_size=len(NAMES)).map(np.array)


def tube(side, long, t, size):
    """A square tube standing along x: (points, faces)."""
    h = side / 2
    rows = [(1, -h, (0, long), (-h, h), 'a'), (1, h, (0, long), (-h, h), 'b'), (2, -h, (0, long), (-h, h), 'c'), (2, h, (0, long), (-h, h), 'd'), (0, 0.0, (-h, h), (-h, h), 'e'), (0, long, (-h, h), (-h, h), 'f')]
    return shells.lattice(rows, size)[:2]


def test_a_closed_tube_twists_as_bredt_says():
    side, long, t = 0.2, 1.2, 0.002
    points, faces = tube(side, long, t, 0.05)
    end = {k: [n for n in range(len(points)) if abs(points[n, 0] - x) < 1e-6 and abs(abs(points[n, 1]) - side / 2) < 1e-6 and abs(abs(points[n, 2]) - side / 2) < 1e-6] for k, x in (('foot', 0.0), ('top', long))}
    fixed = [6 * n + k for n in end['foot'] for k in range(3)]
    moment = 1000.0
    forces = {}
    for n in end['top']:
        r2 = (side / 2) ** 2 * 2
        forces[6 * n + 1], forces[6 * n + 2] = -points[n, 2] * moment / 4 / r2, points[n, 1] * moment / 4 / r2
    u, _ = shells.solve(points, faces, t / 2, 0.0, fixed, forces)
    turned = np.mean([(points[n, 1] * u[n, 2] - points[n, 2] * u[n, 1]) / (side**2 / 2) for n in end['top']])
    shear = shells.YOUNG / 2 / (1 + shells.NU)
    assert turned == pytest.approx(moment * long * 4 * side / (4 * side**4 * t * shear), rel=0.12)


def test_no_force_no_move():
    points, faces = tube(0.2, 0.6, 0.002, 0.1)
    u, stress = shells.solve(points, faces, 0.001, 0.0, range(6), {6 * (len(points) - 1): 0.0})
    assert abs(u).max() == 0 and stress.max() == 0


@settings(max_examples=examples(25))
@given(pull=st.floats(0, 90e3), push=st.floats(0, 60e3), long=st.floats(0.15, 0.6))
def test_a_tube_neither_yields_nor_buckles(pull, push, long):
    t = suspension.tube(pull, push, long)
    outer, inner = t['outer'], t['outer'] - 2 * t['wall']
    area, second = np.pi / 4 * (outer**2 - inner**2), np.pi / 64 * (outer**4 - inner**4)
    assert max(pull, push) / area <= suspension.STANDS / suspension.SAFE * 1.0001
    assert push <= np.pi**2 * suspension.YOUNG * second / long**2 / suspension.SAFE * 1.0001


@pytest.mark.parametrize('end', ['front', 'rear'])
def test_a_wheel_on_its_wishbones(end):
    p = suspension.points(MIDDLE, end)
    for travel in (-0.05, 0.0, 0.05):
        q = suspension.solve(p, travel)
        for a, b in suspension.RODS:  # rods keep their length
            assert np.linalg.norm(q[a] - q[b]) == pytest.approx(np.linalg.norm(p[a] - p[b]), abs=1e-6)
        assert abs(q['toe']) < 0.1  # degrees; the middle of the ranges has wider tyres now, so shorter wishbones
    held = suspension.forces(p, (0, 0, 5000.0))
    assert held['pushrod'] < 0  # the car stands on it


@settings(max_examples=examples(60))
@given(CUBE)
def test_numbers_go_into_a_car_and_come_back(u):
    v = decode(u)
    assert encode(v) == pytest.approx(u, abs=1e-9)
    car = Built(plan('flat-12', 'middle', 'side'), v)
    again = read(json.loads(json.dumps(car.record())))
    assert again.plan == car.plan and again.card['name'] == car.card['name'] and again.v == pytest.approx(v, abs=1e-4)


@pytest.mark.parametrize('change', [{'engine': 'steam'}, {'engine': {}}, {'plan': {'wings': 9}}, {'plan': {'engine': 'v6', 'wings': 9}}, {'plan': {'engine': 'v6', 'place': 'roof'}}, {'numbers': {}}, {}])
def test_what_is_no_car_is_refused_in_words(change):
    good = MIDDLE.record()
    with pytest.raises(ValueError):
        read({**good, **change} if change else {'numbers': good['numbers']})
    with pytest.raises(ValueError, match='outside'):
        read({**good, 'numbers': {**good['numbers'], 'wide': 9.0}})
    with pytest.raises(ValueError, match='its own numbers are not in the file'):
        read({k: x for k, x in good.items() if k != 'engine'})


def test_engines_of_one_name_are_told_apart():
    twins = motor.named([made('v6'), made('w9'), made('v6'), made('v6')])
    assert [e.key for e in twins] == ['v6', 'w9', 'v6-2', 'v6-3'] and twins[2].card is twins[0].card


def test_the_quick_card_of_an_engine_agrees_with_its_proof():
    quick, whole = made('v6').card, motor.known(made('v6').card['engine'])
    assert whole.key == 'v6' and whole is motor.known(made('v6').card['engine'])  # worked out once
    assert whole.card['mass'] == pytest.approx(quick['mass'], rel=0.1) and whole.card['power'] == pytest.approx(quick['power'], rel=0.25)
    assert [r for r, _ in whole.card['curve']] == sorted(r for r, _ in whole.card['curve']) and whole.card['passed'][1] > 40


def test_an_engine_for_a_search_is_the_best_that_keeps_its_limits(monkeypatch):
    from types import SimpleNamespace

    from engines import engine, search
    asked = []

    def evolve(brief, *, effort, seed, pool):
        asked.append((brief.power, brief.most, effort, seed))
        ideas = [(LAYOUTS[k], bad) for k, bad in (('w15', 0.2), ('v6', 0.01), ('w9', 0.0))]
        return {'finalists': [{'idea': SimpleNamespace(layout=q, turbo=True, fuel=0), 'numbers': np.full(len(engine.OPEN[q.kind]), 0.5), 'bad': bad} for q, bad in ideas]}
    monkeypatch.setattr(search, 'evolve', evolve)
    monkeypatch.setattr(motor, 'known', lambda data: next(made(k) for k in LAYOUTS if data['layout'] == made(k).card['engine']['layout']))
    said, sizes = [], ((600e3, 1100e3), (300e3, 600e3))
    with ThreadPoolExecutor(2) as pool:
        assert [e.key for e in motor.grow(effort='quick', seed=3, pool=pool, say=said.append, sizes=sizes)] == ['v6', 'v6-2']
        assert [e.key for e in motor.grow(effort='normal', seed=3, pool=pool, sizes=sizes[:1])] == ['v6', 'w9', 'v6-2', 'w9-2']
        assert sorted(asked) == [(300e3, 600e3, 'quick', 7), (600e3, 1100e3, 'quick', 6), (600e3, 1100e3, 'quick', 6), (600e3, 1100e3, 'quick', 7)] and len(said) == 4
        monkeypatch.setattr(motor, 'MISSED', -1.0)
        with pytest.raises(ValueError, match='another seed'):
            motor.grow(effort='quick', seed=3, pool=pool, sizes=sizes)


@settings(max_examples=examples(40))
@given(CUBE, st.sampled_from(sorted(LAYOUTS)), st.sampled_from(['side', 'stagger', 'line']))
def test_the_weights_add_up_and_the_middle_of_them_lies_in_the_car(u, engine, seats):
    car = Built(plan(engine, 'middle', seats), decode(u))
    assert all(q.kg >= 0 for q in car.parts)
    assert car.mass == pytest.approx(sum(q.kg for q in car.parts))
    assert 0 < car.centre[0] < car.at['end'] and 0.05 < car.centre[1] < 0.9
    assert 500 < car.kerb < 3500


@pytest.mark.parametrize('end', ['front', 'rear'])
@pytest.mark.parametrize('tyres', ['car', 'record'])
def test_brake_disc_and_upright_share_even_a_narrow_wheel(tyres, end):
    from cars.solids_run import corner
    car = Built(replace(MIDDLE.plan, tyres=tyres), decode(np.full(len(NAMES), 0.5)))
    parts = {n: s for n, s, _ in corner(car, end, suspension.design(car, judge(car, detail=True))[end])}
    shared = parts['upright'].intersect(parts['brake disc'])
    assert (shared.Volume() if shared.Solids() else 0) < 2000  # mm3


@settings(max_examples=examples(40))
@given(CUBE)
def test_fuses_go_before_wires_get_hot(u):
    car = Built(plan('w15'), decode(u))
    w = wires.harness(car)
    for r in w['rows']:
        assert r['size'] in wires.SIZES and r['fuse'] >= r['amps']
        short = r['name'] in ('starter',) or next(q.short for q in wires.loads(car) if q.name == r['name'])
        assert short or wires.carries(r['size']) >= r['fuse'] or r['size'] == wires.SIZES[-1]
        assert r['drop'] <= (0.5 if r['name'] == 'starter' else 0.025 * wires.VOLTS) * 1.001 or r['size'] == wires.SIZES[-1]
    deck = wires.netlist(car)
    assert deck.count('\nRL') == len(w['rows']) and deck.count('\nLC') == len(w['relays'])


def test_the_learned_air_finds_a_rule_again():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(70, 6))
    y = 0.5 + 0.10 * x[:, 0] - 0.06 * x[:, 1] + 0.04 * np.sin(2 * x[:, 2])
    model = learned.fit(x[:60], y[:60], starts=2)
    know = learned.Learned({'x': x[:60], 'models': {'drag': model}})
    said = [know.say(q)['drag'] for q in x[60:]]
    assert np.sqrt(np.mean([(a - b) ** 2 for (a, _), b in zip(said, y[60:])])) < 0.35 * y.std()
    near, far = know.say(x[0])['drag'][1], know.say(x[0] + 40)['drag'][1]
    assert far > 2 * near  # it knows what it does not know


@settings(max_examples=examples(12))
@given(st.integers(0, 2**32 - 1))
def test_far_from_every_case_the_learned_air_is_less_sure(seed):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(40, 6))
    y = 0.5 + 0.10 * x[:, 0] - 0.06 * x[:, 1] + 0.04 * np.sin(2 * x[:, 2])  # no noise at all: here a rounded matrix once said "sure" everywhere
    know = learned.Learned({'x': x, 'models': {'drag': learned.fit(x, y, starts=1)}})
    away = rng.normal(size=6)
    near, some, far = (know.say(x[0] + d * away / np.linalg.norm(away))['drag'][1] for d in (0, 20, 100))
    assert near < some < far


def test_what_was_learned_of_air_is_good_enough():
    know = learned.known()
    models = {k: m for k, (m, *_) in know.gives.items()}
    assert set(models) == set(learned.GIVES) and len(know.x) >= 40
    assert models['drag']['missed'] < 0.05  # m2, for cases it had not seen


def test_a_star_lies_in_the_car_like_an_x():
    card = made('star-of-12').card
    across = 2 * (card['scene']['size']['tip'] + motor.HEAD)  # as a cross
    assert card['turned'] == 45 and card['tall'] < 0.72 * across and card['below'] == pytest.approx(card['tall'] / 2)


@settings(max_examples=examples(60))
@given(CUBE, st.sampled_from(PLACES), st.sampled_from(['star-of-12', 'w15', 'w9']))
def test_the_tub_and_the_engine_stand_on_the_floor_and_the_rack_leaves_room(u, place, engine):
    car = Built(plan(engine, place, 'side', 'all' if place == 'both' else 'rear'), decode(u))
    a, below = car.at, car.card['below']
    assert a['floor'] - 0.014 > float(car.floor_at(np.linspace(a['feet'], a['wall'], 9) - 1e-6).max()) or car.v['throat'] < 1e-9
    engine = a.get('rear_engine', a.get('front_engine'))
    rakes = car.v['ride'] + car.v['rake'] * np.clip((np.linspace(*engine, 9) - a['front']) / a['wheelbase'], 0, 1)
    assert a['shaft'] - below > rakes.max()
    assert 0.09 <= abs(a['rack']) <= 0.17 + 1e-9
    x = a['front'] + a['rack']
    if a['rack_short'] < 1e-9:
        assert x < a['feet'] - 0.11
        assert 'front_engine' not in a or x < a['front_engine'][0] - 0.04 or x > a['front_engine'][1] + 0.06
        if 'front_engine' in a and x > a['front_engine'][1]:
            assert abs(suspension.points(car, 'front')['rod ball'][2] - a['shaft']) > 0.07  # the rack passes over the shaft to the gearbox, or under it


def test_brake_ducts_cool_the_discs_and_cost_drag_on_the_track_only():
    from cars.air import whole
    from cars.judge import brakes_heat
    bare, blown = (Built(MIDDLE.plan, {**MIDDLE.v, 'brake_air': a}) for a in (0.0, 0.04))
    lap = judge(bare, detail=True)['lap_run']
    hot, cool = (brakes_heat(car, None, lap) for car in (bare, blown))
    assert all(cool[end]['track'] < 0.95 * hot[end]['track'] and cool[end]['stop'] == pytest.approx(hot[end]['stop'], rel=0.01) for end in ('front', 'rear'))
    assert whole(blown)['drag'] - whole(bare)['drag'] == pytest.approx(1.2 * 0.04, abs=2e-3)
    assert whole(blown, True)['parts']['brake ducts'] == 0


def test_the_learned_air_takes_one_more_solution_to_heart():
    from cars.air import body
    x = tuple(learned.traits(MIDDLE))
    before = learned.known().say(x)
    after = learned.known(((x, before['drag'][0] + 0.10, before['down'][0], before['turn'][0]),)).say(x)
    assert before['drag'][0] + 0.05 < after['drag'][0] < before['drag'][0] + 0.10 + 1e-6 and after['drag'][1] < before['drag'][1]
    assert after['down'][0] == pytest.approx(before['down'][0], abs=1e-3)
    sure, unsure = body(MIDDLE, doubt=0.0), body(MIDDLE, doubt=1.0)
    assert unsure['drag'] > sure['drag'] and unsure['front'] < sure['front'] and unsure['rear'] < sure['rear']


@settings(max_examples=examples(30))
@given(CUBE, st.sampled_from(PLACES), st.sampled_from(['side', 'stagger', 'line']), st.booleans())
def test_any_numbers_make_a_car_that_can_be_judged(u, place, seats, fan):
    idea = plan('v6' if place in ('both', 'pair') else 'flat-12', place, seats, 'all' if place == 'both' else 'rear', fan)
    car = Built(idea, decode(u))
    q = judge(car)
    assert np.isfinite(q['value']) and q['bad'] >= 0 and q['mass'] > 0
    assert all(np.isfinite(m) for m in q['misses'].values())
    assert q['value'] >= min(q['time'], 400.0) - 1e-6  # a miss never helps


@settings(max_examples=examples(60))
@given(CUBE, CUBE, st.booleans())
def test_a_car_in_which_all_has_room_beats_any_in_which_it_has_not(u, other, fan):
    """A quick judgement once gave crowded cars a better value than whole ones that broke other limits. Short searches then stayed with the crowded ones for good."""
    idea = plan('w15', 'middle', 'stagger', fan=fan)
    a, b = (judge(Built(idea, decode(x)), hasty=True) for x in (u, other))
    crowded, whole = ([q for q in (a, b) if ('lap' in q) == given_lap] for given_lap in (False, True))
    assert all(c['value'] > w['value'] for c in crowded for w in whole)
    if len(crowded) == 2:
        assert (a['bad'] - b['bad']) * (a['value'] - b['value']) >= 0
