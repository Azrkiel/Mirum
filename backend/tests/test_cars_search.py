"""How whole cars grow, what a car is judged by, and how it is proved."""
import json
from dataclasses import replace

import numpy as np
import pytest
from cars import deliver, prove, search
from cars.car import NAMES, Built, decode, read
from cars.judge import judge
from cars.tyres import RATED
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import LAYOUTS, made, plan as with_engine

ENGINES = [made(k) for k in LAYOUTS]
CUBE = st.lists(st.floats(0, 1), min_size=len(NAMES), max_size=len(NAMES)).map(np.array)


@pytest.fixture(scope='module')
def saved():
    """A car with every number halfway between its limits, as it is saved, with an air that somebody solved. It breaks many limits, and is meant to."""
    from cars.air import body
    car = Built(with_engine('w15', 'middle', 'stagger', fan=True), decode(np.full(len(NAMES), 0.5)))
    return deliver.record(car, [body(car, fast) for fast in (False, True)])


class Here:
    """A pool that does the work at once."""
    map = staticmethod(map)


@settings(max_examples=examples(200))
@given(st.integers(0, 10**9), st.sampled_from(['petrol', 'hybrid', 'any']), st.sampled_from(['yes', 'no', 'any']))
def test_every_random_plan_and_every_child_of_it_keeps_to_the_brief(seed, drive, fan):
    rng, brief = np.random.default_rng(seed), search.Brief(drive=drive, fan=fan)
    plan = search.random_plan(rng, brief, ENGINES)
    for _ in range(5):
        assert search.allowed(plan, brief) and plan.words()
        assert drive == 'any' or plan.hybrid == (drive == 'hybrid')
        assert fan == 'any' or plan.fan == (fan == 'yes')
        plan = search.child(rng, plan, brief, ENGINES)


def test_a_search_with_engines_that_are_all_too_weak_says_so():
    weak = [e for e in ENGINES if e.key == 'v6']
    with pytest.raises(ValueError, match='No engine here gives a car its power'):
        search.random_plan(np.random.default_rng(0), search.Brief(), weak)


@pytest.mark.parametrize(('what', 'change', 'miss'), [('tank', 55.0, 'tank'), ('radiator', 0.25, 'cooling at top speed'), ('front_disc', 0.34, 'front brakes'), ('ply', 0.8, 'stiffness of the tub')])
def test_too_little_of_a_thing_is_seen(saved, what, change, miss):
    car = read(saved)
    before = judge(car, solved=tuple(saved['solved']))['misses'][miss]
    after = judge(replace_number(car, what, change), solved=tuple(saved['solved']))['misses'][miss]
    assert after >= before and (after > 0 or after > before)


def replace_number(car, what, value):
    return Built(car.plan, {**car.v, what: value})


def test_a_car_with_less_drag_and_the_same_downforce_is_never_judged_slower(saved):
    car, solved = read(saved), saved['solved']
    better = tuple({**s, 'drag': s['drag'] * 0.9} for s in solved)
    a, b = judge(car, solved=tuple(solved)), judge(car, solved=better)
    assert b['top'] >= a['top'] and b['back'] <= a['back'] + 1e-6 and b['lap'] <= a['lap'] + 1e-6


def test_a_small_search_makes_cars_better(monkeypatch):
    monkeypatch.setitem(search.EFFORT, 'tiny', dict(plans=3, rounds=1, children=2, keep=2, first=4, later=3, last=3, many=8, finalists=1))
    found = search.evolve(search.Brief(fan='no'), engines=ENGINES, effort='tiny', seed=3, pool=Here)
    first, last = found['history'][0]['herd'][0]['value'], found['finalists'][0].value
    assert last <= first and found['tried'] > 100
    again = search.evolve(search.Brief(fan='no'), engines=ENGINES, effort='tiny', seed=3, pool=Here)
    assert again['finalists'][0].value == last  # the same seed grows the same car


def test_a_finalist_is_corrected_by_what_the_3d_air_says(saved):
    """A solver that finds more drag than the learned air: the search has to end on what the solver says, not on what it hoped."""
    from cars.car import encode
    from cars.air import body
    asked = []

    def solver(car, fast):
        asked.append(fast)
        q = body(car, fast)
        return {'drag': q['drag'] * 1.10 + 0.01, 'front': q['front'], 'rear': q['rear']}
    car = read(saved)
    grown = search.Grown(car.plan, encode(car.v), 0.0)
    best = search.refine(grown, solver, pool=Here, rounds=1, last=2, many=6, copies=1)
    assert len(asked) == 4 and best['value'] <= min(s['value'] for s in best['steps']) + 2  # carbon that finite elements ask for
    step = {'plan': car.plan, 'numbers': encode(car.v), 'solved': tuple(solver(car, fast) for fast in (False, True))}
    for fast in (False, True):  # and the learned air leans toward the solution, with the rest of the way known as what it is still off by
        extra, true = (search.lesson(car, fast, step['solved'][fast]),), step['solved'][fast]['drag']
        before, after = body(car, fast)['likely']['drag'], body(car, fast, extra=extra)['likely']['drag']
        assert abs(after - true) < abs(before - true)
        assert after + search._off(step, fast, extra)['drag'] == pytest.approx(true, abs=1e-6)


def test_the_proof_and_what_is_saved_of_it(saved, tmp_path):
    proof = prove.prove(saved)
    missed = {n for n, m in proof['detail']['misses'].items() if m > 0.005}
    assert missed and missed == {c['name'][0].lower() + c['name'][1:] for c in proof['checks'][:len(proof['detail']['misses'])] if not c['passed']}  # every limit it breaks is told
    low, middle, high = proof['spread']['top_kmh']
    assert low <= middle <= high and low > 250
    assert min(proof['limits'].values()) > 0 and proof['limits']['tyres'] == pytest.approx(530)
    files = deliver.write(proof, tmp_path)
    assert {n for n, _ in files} <= {'scorecard.md', *(p.name for p in tmp_path.iterdir())}
    assert read(json.loads((tmp_path / 'car.json').read_text(encoding='utf-8'))).plan == proof['car'].plan  # the file alone is enough: its engine is in it
    card = deliver.scorecard(proof)
    assert 'A prediction, not a measurement' in card and all(q.name in card for q in proof['car'].parts)
    assert '## The body in the wind' in card and len((tmp_path / 'panels.csv').read_text(encoding='utf-8').splitlines()) == len(proof['bent']['rows']) + 1
    assert '## Crash' in card and len((tmp_path / 'crash.csv').read_text(encoding='utf-8').splitlines()) > 30


def test_more_doubt_about_power_makes_a_wider_range(saved):
    car = read(saved)
    detail = judge(car, solved=tuple(saved['solved']), detail=True)
    here = prove.spread(car, detail, tries=60)
    calm = Built(car.plan, car.v)
    calm.__dict__['card'] = {**car.card, 'low': car.card['power'] * 0.999, 'high': car.card['power'] * 1.001}
    sure = prove.spread(calm, detail, tries=60)
    assert here['top_kmh'][2] - here['top_kmh'][0] >= sure['top_kmh'][2] - sure['top_kmh'][0]


def test_a_plan_is_named_in_words():
    assert 'behind the seats' in with_engine().words() and 'fan' in replace(with_engine(), fan=True).words() and 'hybrid' in replace(with_engine(), hybrid=True).words()


@settings(max_examples=examples(40))
@given(CUBE, CUBE)
def test_what_is_set_under_a_finished_skin_leaves_the_skin_alone(u, other):
    k = [NAMES.index(n) for n in search.INSIDE]
    w = np.array(u, float)
    w[k] = np.asarray(other)[k]
    a, b = (Built(with_engine(), decode(x)) for x in (u, w))
    assert np.allclose(a.shell().grid(12, 9), b.shell().grid(12, 9)) and np.allclose(a.shell(True).grid(12, 9), b.shell(True).grid(12, 9))
    assert a.at['wheelbase'] == b.at['wheelbase'] and a.tyres == b.tyres


def test_tuning_never_makes_a_solved_car_worse(saved):
    from cars.car import encode
    car = read(saved)
    step = {'plan': car.plan, 'numbers': encode({**car.v, 'brake_air': 0.0}), 'solved': tuple(saved['solved'])}
    before = judge(Built(car.plan, decode(step['numbers'])), solved=step['solved'])['value']
    after = search.tune(step, rounds=3, many=6)
    assert after['value'] <= before + 1e-9 and after['solved'] == step['solved']


def test_a_long_run_of_the_air_is_averaged_over_its_last_six_tenths(tmp_path):
    from cars.flow import _average
    (tmp_path / 'system').mkdir()
    file = tmp_path / 'system/controlDict'
    file.write_text('endTime 600; deltaT 1; writeControl timeStep; writeInterval 60;\npurgeWrite 3; writeFormat ascii;\n')
    _average(tmp_path, 600)
    assert file.read_text() == 'endTime 600; deltaT 1; writeControl timeStep; writeInterval 30;\npurgeWrite 12; writeFormat ascii;\n'


def test_a_part_that_does_not_help_is_taken_away(saved):
    from cars.car import encode
    car, solved = read(saved), tuple(saved['solved'])
    more = encode(car.v)
    for name in ('fin', 'battery', 'suck'):
        more[NAMES.index(name)] = 1.0
    less = search.earned(car.plan, more, solved)
    assert (less <= more).all() and less[NAMES.index('battery')] == 0  # a petrol car has no use for one
    assert search.score(car.plan, less, solved) <= search.score(car.plan, more, solved) + 0.2


def test_finite_elements_decide_on_the_carbon_of_the_tub(saved):
    from cars.car import encode
    from cars.judge import LIMITS
    from cars.shells import twist
    car, k = read(saved), NAMES.index('ply')
    thin = encode({**car.v, 'ply': 0.8 * car.v['ply']})
    done = search.stiffened({'plan': car.plan, 'numbers': thin, 'solved': tuple(saved['solved'])})
    assert done['numbers'][k] > thin[k]
    assert twist(Built(car.plan, decode(done['numbers'])))['stiff'] >= 0.99 * LIMITS['stiff']
