"""The search's native integration must match the scalar Python reference."""
from dataclasses import replace

import numpy as np
from cars import road, search
from cars.car import NAMES
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import plan
from tests.test_vehicle_scoring import modes


def test_population_matches_scalar_including_early_rejection():
    idea = plan('w15')
    rows = np.array([np.full(len(NAMES), x) for x in (0.5, 0.25, 0.51, 0.5)])
    expected = [search.score(idea, row) for row in rows]
    assert expected[0] < 1e5 < expected[1]
    actual = search.score_many(idea, rows)
    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12)
    np.testing.assert_array_equal(np.argsort(actual), np.argsort(expected))
    assert search.score_many(idea, []).size == 0


@given(st.floats(700, 2100), st.floats(0.3, 1.3))
@settings(max_examples=examples(12))
def test_road_batch_matches_reference(mass, drag):
    from cars import accelerator

    car = replace(modes(), mass=mass, drag=drag)
    runs = [car, replace(car, motors=90e3, motors_torque=240, battery=5e4, lag=0.3),
            replace(car, power=150e3, gears=(), curve=None, lag=0)]
    s, bend = road.ring()
    results = accelerator.integrate(runs, s, bend)
    assert len(results) == len(runs)
    for runner, (lap, cost) in zip(runs, results):
        expected = road.lap(runner, s, bend, detail=True)
        np.testing.assert_allclose(lap['v'], expected['v'], rtol=1e-11, atol=1e-10)
        np.testing.assert_allclose(lap['brake_w'], expected['brake_w'], rtol=1e-9, atol=1e-5)
        np.testing.assert_allclose(cost, road.there_and_back(runner)['cost'], rtol=1e-12)


def test_search_submits_survivors_together(monkeypatch):
    from cars import accelerator

    calls = []
    integrate = accelerator.integrate

    def counted(runs, s, bend):
        calls.append(len(runs))
        return integrate(runs, s, bend)

    monkeypatch.setattr(accelerator, 'integrate', counted)
    rows = [np.full(len(NAMES), x) for x in (0.5, 0.25, 0.5)]
    result = search.score_many(plan('w15'), rows)
    assert calls == [2]
    assert result[0] == result[2] < result[1]


@settings(max_examples=examples(12))
@given(st.integers(0, 2**32 - 1), st.booleans())
def test_compiled_size_outline_matches_all_reference_points(seed, fast):
    from cars.car import Built, decode
    from cars import accelerator

    shell = Built(plan('w15'), decode(np.random.default_rng(seed).random(len(NAMES)))).shell(fast)
    x = shell.x_of(np.linspace(0, 1, 56)) / 1e3
    expected = shell._outline(x, 67)
    actual = accelerator.outline(shell, x, 67)
    np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-12)


def test_population_reuses_only_identical_shell_sizes(monkeypatch):
    from cars import accelerator

    seen = []
    outline = accelerator.outline

    def counted(shell, x, count):
        seen.append(shell)
        return outline(shell, x, count)

    monkeypatch.setattr(accelerator, 'outline', counted)
    rows = np.full((3, len(NAMES)), 0.5)
    rows[1, NAMES.index('brake_air')] = 0.75
    rows[2, NAMES.index('wide')] = 0.51
    idea = plan('w15')
    scores = search.score_many(idea, rows)
    assert len(seen) == 4  # track and fast, two distinct skins
    np.testing.assert_allclose(scores, [search.score(idea, u) for u in rows], rtol=1e-12)


def test_failed_road_candidate_does_not_discard_neighbours(monkeypatch):
    from cars import accelerator

    idea = plan('w15')
    row = np.full(len(NAMES), 0.5)
    expected = search.score(idea, row)
    integrate = accelerator.integrate
    broken = []

    def fault(runs, s, bend):
        if not broken:
            broken.append(runs[1])
        if any(run is broken[0] for run in runs):
            raise FloatingPointError('bad candidate')
        return integrate(runs, s, bend)

    monkeypatch.setattr(accelerator, 'integrate', fault)
    np.testing.assert_allclose(search.score_many(idea, [row] * 3), [expected, 1e6, expected], rtol=1e-12)
