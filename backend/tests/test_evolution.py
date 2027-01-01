"""The search that every Mirum search uses, on small problems with known answers: what it promises about designs that it leaves, kinds that it parks, and searches that are taken up again."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import numpy as np
import pytest
from evolution import early, guess
from evolution.islands import Island, work
from evolution.ladder import Ladder, Rules, leading, strange
from evolution.log import Batch, Front, Log, Scored, read, unfinished
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples


class Bowls:
    """Kinds are (family, place): a bowl at the place, higher for some. The first check finds whether a point is in the allowed half, the second one its value."""
    name, many, starts, guess, checks, impossible = 'bowl', 8, 16, False, 2, 1e5
    rules = Rules(first=6, rung=3, most=3, heats=((3, 0.5), (1, 0.5)), window=4)

    def __init__(self, guess=False):
        self.guess = guess

    def random(self, rng):
        return int(rng.integers(4)), int(rng.integers(12))

    def child(self, rng, kind):
        return kind[0], int(rng.integers(12))

    def key(self, kind):
        return f'{kind[0]}-{kind[1]}'

    def family(self, kind):
        return kind[0]

    def traits(self, kind):
        return {'family': kind[0], 'place': kind[1]}

    def carry(self, parent, numbers, kind):
        return numbers

    def random_points(self, kind, rng, library=None):
        return rng.random((self.starts, 4))

    def true(self, kind, u):
        return 1 + kind[0] + float(((np.asarray(u) - kind[1] / 12) ** 2).sum()) * (1 + kind[1])

    def score(self, tasks):
        out = []
        for kind, points, need in tasks:
            rows = [Steps([0.5, self.true(kind, u)], none=u[0] > 0.97) for u in points]
            out.append(Scored(early.sift(rows, need), np.array([q.stage for q in rows]), [{'high': q.floor} for q in rows], [(q.value, float(u[1])) if q.stage == 2 and q.value < 50 else None for q, u in zip(rows, points)]))
        return out

    def tell(self, value):
        return f'{value:.3f}'

    def record(self, kind):
        return list(kind)

    def read(self, data):
        return tuple(data)


class Steps:
    def __init__(self, floors, none=False):
        self.floors, self.none, self.stage, self.floor, self.value = floors, none, 0, 0.0, None

    def step(self):
        if self.none:
            raise ValueError
        self.floor = self.floors[self.stage]
        self.stage += 1
        if self.stage == len(self.floors):
            self.value = self.floor


class Here:
    map = staticmethod(map)


def climbed(folder=None, pool=Here, **how):
    ladder = Ladder(Bowls(how.pop('guess', False)), budget=how.pop('budget', 4000), seed=how.pop('seed', 3), log=Log(folder), **how)
    return ladder, ladder.climb(pool)


def test_it_finds_the_best_kind_and_its_best_numbers():
    ladder, few = climbed()
    assert few[0].kind[0] == 0 and few[0].value < 1.01
    assert few[0].value == min(q.value for q in ladder.bag)
    assert abs(ladder.log.count - 4000) < 400


def test_the_same_seed_gives_the_same_designs_on_one_core_and_on_many(tmp_path):
    alone, _ = climbed(tmp_path / 'a')
    with ThreadPoolExecutor(5) as pool:
        together, _ = climbed(tmp_path / 'b', pool=Copies(pool))
    a, b = read(tmp_path / 'a'), read(tmp_path / 'b')
    assert all(np.array_equal(a[k], b[k]) for k in a)
    assert [(q.kind, q.value, q.rounds) for q in alone.bag] == [(q.kind, q.value, q.rounds) for q in together.bag]


class Copies:
    """Threads that get a copy of their job, as a process would."""
    def __init__(self, pool):
        self.pool = pool

    def submit(self, call, job):
        import pickle
        return self.pool.submit(call, pickle.loads(pickle.dumps(job)))


def test_no_kind_is_ever_dropped_and_every_family_is_tried_twice():
    ladder, _ = climbed()
    tried = {q.kind for q in ladder.bag}
    assert len(ladder.bag) == max(q.number for q in ladder.bag) + 1 and all(q.walk is not None and q.rounds for q in ladder.bag)  # parked with its strategy
    for family in {k[0] for k in tried}:
        assert max(q.rounds for q in ladder.bag if q.kind[0] == family) >= 2 * Bowls.rules.rung


def test_a_share_goes_to_new_kinds_and_a_share_to_parked_ones():
    ladder, _ = climbed(budget=8000)
    assert ladder.on_new >= 0.25 * 0.7 * ladder.budget and ladder.on_second >= 0.1 * 0.7 * ladder.budget


def test_a_saved_search_goes_on_where_it_stood(tmp_path):
    ladder, _ = climbed(tmp_path)
    ladder.save(tmp_path)
    again = Ladder.read(tmp_path, Bowls(), budget=2000, log=Log(tmp_path))
    assert [(q.kind, q.value, q.rounds, q.story) for q in again.bag] == [(q.kind, q.value, q.rounds, q.story) for q in ladder.bag]
    few = again.climb(Here)
    assert few[0].value <= min(q.value for q in ladder.bag) + 1e-12 and again.log.count > ladder.log.count + 1500
    assert len(read(tmp_path)['value']) == again.log.count
    with pytest.raises(ValueError, match='not for'):
        other = Bowls()
        other.name = 'boat'
        Ladder.read(tmp_path, other, budget=10)


def test_every_design_is_kept_and_the_unfinished_ones_are_found(tmp_path):
    ladder, _ = climbed(tmp_path)
    designs = read(tmp_path)
    assert len(designs['value']) == ladder.log.count == ladder.log.full + ladder.log.impossible + ladder.log.left
    assert ladder.log.impossible > 0
    problem = Bowls()
    kinds = {q.number: q.kind for q in ladder.bag}
    done = np.flatnonzero(designs['stage'] == 2)[::97]
    for k in done:  # numbers on disk give the same value again
        assert problem.true(kinds[designs['island'][k]], designs['numbers'][k, :4]) == pytest.approx(designs['value'][k], abs=1e-3)


def test_what_was_left_early_is_found_again_and_is_never_the_better_half():
    floors = np.random.default_rng(1).random((40, 3)).cumsum(axis=1)
    rows = [Steps(list(f)) for f in floors]
    values = early.sift(rows, 10)
    left = [q.value is None for q in rows]
    assert any(left) and np.array_equal(np.argsort(values)[:10], np.argsort(floors[:, 2])[:10])
    designs = {'stage': np.array([q.stage for q in rows]), 'value': values}
    assert set(unfinished(designs, checks=3)) == set(np.flatnonzero(left))
    assert set(unfinished(designs, checks=3, below=np.median(values))) < set(np.flatnonzero(left))


@settings(max_examples=examples(200))
@given(st.integers(0, 10**9), st.integers(2, 30), st.integers(1, 4))
def test_leaving_designs_early_changes_no_rank_in_the_better_half(seed, many, steps):
    floors = np.random.default_rng(seed).random((many, steps)).cumsum(axis=1)
    need = max(many // 2, 1)
    values = early.sift([Steps(list(f)) for f in floors], need)
    best = np.argsort(floors[:, -1])[:need]
    assert np.array_equal(np.argsort(values)[:need], best) and np.array_equal(values[best], floors[best, -1])
    assert np.all(values <= floors[:, -1])


def test_the_guess_finds_the_better_half_more_often_than_chance_and_tells_the_strategy_about_all():
    plain, guessed = (np.mean([climbed(guess=g, seed=s, budget=2500)[1][0].value for s in range(4)]) for g in (False, True))
    assert guessed <= plain + 1e-3
    problem, hits = Bowls(True), []
    for seed in range(12):
        q = Island(0, (0, 6), 'new', seed, 0.3, start=np.full(4, 0.2))
        [q], batches, _ = work((problem, [(q, 8, 0.0)], None, None))
        assert q.rounds == 8 and q.tried == 64 == sum(len(b.values) for b in batches) and q.walk.round > 8  # the same number of designs as without a guess, and more generations
        points = q.walk.ask()
        true = np.array([problem.true((0, 6), u) for u in points])
        take = guess.half(q.walk, q.seen, points)
        hits.append(len(set(take) & set(np.argsort(true)[:4])))
        told = guess.ranks(q.walk, q.seen, points, take, true[take])
        assert len(told) == len(points) and np.array_equal(np.argsort(told[take]), np.argsort(true[take]))
    assert np.mean(hits) > 2.4  # of 4, where chance finds 2


class Walls(Bowls):
    """A way down between thirty walls close to the start, as the rules are for a dragster with its rear wheels inside: what is behind one of them is scored by how far."""
    many = 20
    down = np.random.default_rng(5).standard_normal(62) / 62**0.5
    walls = np.random.default_rng(6).standard_normal((30, 62)) / 62**0.5

    def true(self, kind, u):
        x = np.asarray(u) - 0.5
        over = np.maximum(self.walls @ x - 0.01, 0).sum() * 40
        return 10 + over if over > 0 else 1 + float(self.down @ x)

    def score(self, tasks):
        """To the end for every design, as with dragsters."""
        return super().score([(kind, points, None) for kind, points, _ in tasks])


def test_the_guess_does_not_keep_the_steps_too_long_where_few_designs_keep_the_limits():
    """Found in a race of dragsters. Handing over only the most promising of four times as many candidates left whole wheel layouts standing for hundreds of generations; here it ends near -0.9."""
    def end(problem, seed):
        [q], _, _ = work((problem, [(Island(0, (0, 6), 'new', seed, 0.04, start=np.full(62, 0.5)), 150, 0.0)], None, None))
        return q.value
    guessed, plain = ([end(Walls(g), seed) for seed in range(3)] for g in (True, False))
    assert np.median(guessed) < -1.1 and np.median(guessed) < np.median(plain)


@settings(max_examples=examples(200))
@given(st.lists(st.tuples(st.integers(0, 3), st.integers(0, 5), st.integers(0, 5)), min_size=1, max_size=40))
def test_nothing_on_the_list_of_trade_offs_is_beaten_and_everything_else_is(rows):
    front = Front()
    for k, a, b in rows:
        front.add(f'kind {k}', (k,), (a, b), [a, b])
    here = [tuple(g) for _, _, g, _ in front.rows()]
    points = {(a, b) for _, a, b in rows}
    best = {p for p in points if not any(q[0] <= p[0] and q[1] <= p[1] and q != p for q in points)}
    assert set(here) == best


def test_the_strangest_kind_is_unlike_all_that_is_known_and_leaders_are_of_different_families():
    rng, problem = np.random.default_rng(0), Bowls()
    assert strange(problem, rng, [(0, 1), (1, 1), (2, 1)], 200)[0] == 3
    bag = []
    for k, (kind, value) in enumerate([((0, 1), 1.0), ((0, 2), 1.1), ((1, 1), 3.0), ((0, 1), 0.9), ((2, 4), np.inf)]):
        bag.append(Island(k, kind, 'new', 0, 0.2, value=value))
    assert [q.kind for q in leading(problem, bag, 9)] == [(0, 1), (1, 1), (0, 2)] and leading(problem, bag, 1)[0].value == 0.9


def test_a_design_is_logged_with_its_worst_misses(tmp_path):
    log = Log(tmp_path, checks=2)
    log.add(Batch.of(4, [[0.25, 1.2]], Scored(np.array([7.0]), np.array([1]), [{'a': 0.0, 'b': 2.0, 'c': np.nan, 'd': 0.5, 'e': 3.0}], [None])))
    log.save()
    found = read(tmp_path)
    assert found['missed'][0].tolist() == ['c', 'e', 'b'] and found['island'][0] == 4 and found['numbers'][0] == pytest.approx([0.25, 1.0], abs=1e-5)
    with pytest.raises(ValueError, match='no designs'):
        read(tmp_path / 'nothing')


def test_kinds_that_somebody_asks_for_are_tried():
    ladder, _ = climbed(kinds=[(3, 7)], rules=replace(Bowls.rules, first=5))
    assert ladder.bag[0].kind == (3, 7)


def test_a_kind_can_begin_from_numbers_that_are_known():
    best = np.full(4, 7 / 12)
    ladder, _ = climbed(kinds=[(0, 7), (1, 7)], begins=[best], rules=replace(Bowls.rules, first=5))
    given, other = ladder.bag[:2]
    assert given.kind == (0, 7) and np.array_equal(given.start, best) and given.value == pytest.approx(1.0, abs=0.2)
    assert other.kind == (1, 7) and not np.array_equal(other.start, best)


def _corner(u):
    """A bowl whose bottom lies behind two limits, one of them the worst of three planes, and a small jump on the way."""
    u = np.asarray(u, float)
    if u[0] > 0.98:
        return None
    sides = np.array([u[0] + u[1] - 0.9, 1.5 * u[0] + 0.2 * u[2] - 0.8, u[1] + 0.5 * u[3] - 0.8])
    return float(((u - 0.8) ** 2).sum() + 1e-5 * (u[4] * 40 % 1)), np.append(sides, 0.3 - u[5])


def test_the_last_step_follows_the_limits_to_the_bottom():
    from evolution import slopes
    from scipy.optimize import minimize
    start = np.full(8, 0.35)
    best = minimize(lambda u: ((u - 0.8) ** 2).sum(), start, constraints={'type': 'ineq', 'fun': lambda u: -_corner(u)[1]}, bounds=[(0, 0.97)] * 8).fun
    found = slopes.down(_corner, start, rounds=25)
    assert found['worth'] == pytest.approx(best, abs=3e-3) and found['misses'].max() < 1e-5
    assert found['story'] == sorted(found['story'], reverse=True) and found['tried'] < 1500
    assert np.abs(slopes.down(_corner, start, rounds=5, within=0.1)['numbers'] - start).max() == pytest.approx(0.1)
    held = slopes.down(_corner, start, rounds=5, free=np.arange(8) < 4)['numbers']
    assert np.array_equal(held[4:], start[4:]) and not np.array_equal(held[:4], start[:4])


def test_the_last_step_first_gets_a_design_inside_its_limits():
    from evolution import slopes
    found = slopes.down(_corner, np.full(8, 0.7), rounds=15)
    assert found['story'][0] > 100 and found['misses'].max() < 1e-5
    with pytest.raises(ValueError):
        slopes.down(_corner, np.ones(8))


def test_a_search_by_the_clock_ends_on_time_and_gives_its_last_part_to_the_leaders():
    import time
    began = time.monotonic()
    ladder = Ladder(Bowls(True), budget=1, seconds=2.0, seed=3)
    ladder.climb(Here)
    assert 1.9 < time.monotonic() - began < 4
    assert ladder.log.count > 500 and min(q.value for q in ladder.bag) < 1.01  # 1 is the least there is


def test_no_core_stands_idle_while_the_leaders_go_on():
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(5) as threads:
        pool = Copies(threads)
        pool._max_workers = 5
        ladder = Ladder(Bowls(True), budget=1, seconds=1.5, seed=3, rules=Rules(first=4, rung=4, most=2, heats=((2, 1.0),), mixed=False))
        few = ladder.climb(pool)
    assert len(ladder.history[-2]['herd']) >= 1 and sum(q.sigma == ladder.rules.sigma[2] for q in ladder.bag) == 3  # the two best and three twins of theirs
    assert len({q.kind for q in few}) <= 2 and min(q.value for q in few) == min(q.value for q in ladder.bag)
