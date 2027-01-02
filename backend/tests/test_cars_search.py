"""How whole cars grow, what a car is judged by, and how it is proved."""
import json
from dataclasses import replace

import numpy as np
import pytest
from evolution import log as evolution
from evolution.ladder import Rules
from cars import deliver, prove, search
from cars.car import NAMES, Built, decode, read
from cars.judge import HARDER, Trial, counts, judge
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


TINY = Rules(first=3, rung=2, most=2, heats=((2, 1.0),), window=3)


def small(seed=3, **how):
    return search.evolve(search.Brief(fan='no'), engines=ENGINES, seed=seed, pool=Here, **{'designs': 500, 'rules': TINY, **how})


def test_a_small_search_makes_cars_better(tmp_path):
    found = small(keep=tmp_path)
    first, last = found['history'][1]['herd'][0]['value'], found['finalists'][0].value
    assert last <= first and found['tried'] > 400
    assert small()['finalists'][0].value == last  # the same seed grows the same car
    designs, ladder = evolution.read(tmp_path), found['ladder']
    assert len(designs['value']) == found['tried'] == ladder.log.full + ladder.log.impossible + ladder.log.left
    # a car that was left early is finished from the log: its floor was a floor, and it was no better than the best of its generation
    kinds = {q.number: q.kind for q in ladder.bag}
    left = evolution.unfinished(designs, checks=5)
    assert len(left)
    for k in left[:6]:
        trial = ladder.problem.trial(kinds[designs['island'][k]], designs['numbers'][k])
        assert trial.finish() >= designs['value'][k] - 0.2 and trial.value > ladder.bag[designs['island'][k]].value  # 0.2: numbers are kept in 65,535 steps


def test_a_search_is_taken_up_again_with_every_kind_it_parked(tmp_path):
    before = small(keep=tmp_path)
    after = small(keep=tmp_path, go_on=True, designs=300)
    assert after['finalists'][0].value <= before['finalists'][0].value and after['tried'] > before['tried'] + 200
    assert {q.kind for q in before['ladder'].bag} <= {q.kind for q in after['ladder'].bag}
    with pytest.raises(ValueError, match='missing'):
        search.evolve(search.Brief(fan='no'), engines=ENGINES[:1], pool=Here, keep=tmp_path, go_on=True, designs=50)


def test_a_search_can_begin_near_earlier_cars_and_with_plans_somebody_asks_for(saved):
    from cars.car import encode
    near = encode(read(saved).v)
    u = search.Cars().random_points(with_engine(), np.random.default_rng(0), [near, near * 0.5])
    assert sum(np.array_equal(x, near) for x in u) == 1 and len(u) == 32
    plan = with_engine('w15', 'middle', 'stagger')
    assert small(designs=150, plans=[plan])['ladder'].bag[0].kind == plan


def test_every_car_of_a_search_stands_on_the_tyres_it_was_asked_for():
    brief, rng = search.Brief(drive='hybrid', tyres='both', carbon=True), np.random.default_rng(1)
    plan = search.random_plan(rng, brief, ENGINES)
    for _ in range(30):
        assert (plan.tyres, plan.carbon, plan.straight) == ('both', True, False)
        plan = search.child(rng, plan, brief, ENGINES)


@settings(max_examples=examples(40), deadline=None)
@given(CUBE, st.sampled_from(['rear', 'all']), st.booleans())
def test_the_floor_under_a_car_only_rises_to_its_value(u, drive, hasty):
    trial, last = Trial(Built(with_engine('flat-12', 'middle', 'side', drive), decode(u)), hasty=hasty), 0.0
    try:
        while trial.value is None:
            trial.step()
            assert trial.floor >= last - 1e-9
            last = trial.floor
    except ValueError:
        return
    assert trial.floor == trial.value and (trial.stage == 5 or (hasty and trial.why == 'parts do not fit'))
    if hasty and trial.stage == 5:
        assert trial.value == judge(trial.car)['value']


def test_a_miss_counts_as_it_is_and_then_by_its_logarithm_and_never_less_for_more():
    x = np.linspace(-1, 50, 2000)
    y = np.array([counts(m) for m in x])
    assert np.all(np.diff(y) >= 0) and counts(-1) == 0 and counts(2.5) == 2.5 and counts(6) > counts(4) > 3
    assert abs(counts(3.001) - counts(2.999)) < 0.003 and counts(float('nan')) > counts(1e3)


def test_a_harder_day_is_never_quicker(saved):
    car = read(saved)
    a, b = (judge(car, solved=tuple(saved['solved']), harder=h) for h in (None, HARDER))
    assert b['lap'] > a['lap'] and b['back'] > a['back'] and b['top'] < a['top'] and b['value'] > a['value']
    assert judge(car, solved=tuple(saved['solved']), harder=dict.fromkeys(HARDER, 1.0))['value'] == pytest.approx(a['value'])


def test_leaders_are_sorted_in_short_3d_air_by_two_days(saved):
    from cars.car import encode
    from cars.air import body
    car, asked = read(saved), []

    def solver(car, fast, short=False):
        asked.append(short)
        return {k: body(car, fast)[k] for k in ('drag', 'front', 'rear')}
    leaders = [search.Grown(car.plan, encode({**car.v, 'ply': ply}), float(k)) for k, ply in enumerate((1.0, 2.0, 2.8))]
    few, rows = search.qualify(leaders, solver, 2, pool=Here, rounds=1, many=6)
    assert len(few) == 2 and len(rows) == 3 and asked == [True] * 6
    best = [min(rows, key=lambda r: r[by]) for by in ('value', 'harder')]
    assert all(r['goes on'] for r in best) and sum(r['goes on'] for r in rows) == 2
    assert few[0].value == best[0]['value']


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
    best = search.refine(grown, solver, pool=Here, rounds=1, last=2, many=6, copies=1, slopes=1)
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


def test_a_car_slides_down_its_slopes_and_keeps_its_plan():
    u = np.full(len(NAMES), 0.5)
    start = with_engine('flat-12', 'middle', 'side')
    found = search.slid((start, u, None, 1, 'test'))
    assert found.plan == start and found.value < search.score(start, u, None, whole=True) and found.tried > len(NAMES)
    assert ((found.numbers >= 0) & (found.numbers <= 1)).all()


def test_the_best_of_every_kind_goes_down_its_slopes_and_the_parked_ones_too():
    u, kinds = np.full(len(NAMES), 0.5), [with_engine('flat-12', 'middle', seats) for seats in ('side', 'stagger')]
    herd = [search.Grown(kinds[0], u, 900.0, 'a', 5), search.Grown(kinds[0], u, 800.0, 'b', 5), search.Grown(kinds[1], u, 5000.0, 'parked', 5)]
    out = search.slide(herd, pool=Here, rounds=1)
    assert sorted(g.born for g in out) == ['b', 'parked'] and {g.plan for g in out} == set(kinds)
    assert [g.value for g in out] == sorted(g.value for g in out) and all(g.tried > 5 for g in out)
    assert len(search.slide(herd, pool=Here, rounds=1, count=1)) == 1


def test_a_finalist_has_to_spare_what_solutions_at_top_speed_differ_by():
    q = {'drag': 0.3, 'front': 0.05, 'rear': 0.1, 'swing': 0.01}
    assert search.spared(q, False) == q
    hard = search.spared(q, True)
    other = search.unsure((q, q))
    assert other[0] == (q, q) and other[1] == (q, hard) and other[2][1]['front'] > q['front'] and other[2][1]['rear'] < q['rear']
    assert hard['drag'] > q['drag'] and hard['front'] < q['front'] and hard['rear'] < q['rear'] and hard['swing'] == q['swing']


def test_what_a_search_solved_can_teach_the_learned_air_later(tmp_path, monkeypatch):
    import json
    from cars.learned import SHUT, TRAITS
    from cars.tools import fit_air
    rows = [{'x': [0.1] * (len(TRAITS) + more), 'fast': False, 'drag': 0.5 + k, 'down': 1.0, 'turn': 0.0, 'swing': 0.0, 'from': 'here'} for k, more in enumerate((0, len(SHUT), len(SHUT)))]
    (tmp_path / 'air.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
    (tmp_path / 'cases.jsonl').write_text(json.dumps(rows[1]) + '\n', encoding='utf-8')
    monkeypatch.setattr(fit_air, 'WALLED', tmp_path / 'cases.jsonl')
    assert fit_air.kept(tmp_path, True) == [rows[2]] and fit_air.kept(tmp_path, False) == [rows[0]]


def test_a_finalist_is_set_for_every_answer_of_the_air_with_its_shape_left_alone(saved):
    from cars.air import body
    from cars.car import encode
    car = read(saved)
    found = tuple({k: body(car, fast)[k] for k in ('drag', 'front', 'rear')} for fast in (False, True))
    step = {'plan': car.plan, 'numbers': np.clip(encode(car.v), 0, 1), 'found': found}
    now = search.steady(step, rounds=2)
    worst = [max(search.score(car.plan, u, solved, whole=True) for solved in search.unsure(found)) for u in (step['numbers'], now['numbers'])]
    assert worst[1] <= worst[0] and now['value'] == pytest.approx(worst[1])
    outside = [k for k, n in enumerate(NAMES) if n not in search.inside(car.plan)]
    assert np.array_equal(now['numbers'][outside], step['numbers'][outside])
