"""Regression tests for vehicle scoring and saved airflow."""
import numpy as np
import pytest
from cars import road
from cars.car import Built, NAMES, decode
from cars.judge import runner
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import plan


def vehicle():
    return Built(plan(), decode(np.full(len(NAMES), 0.5)))


def modes():
    slow = dict(drag=0.6, front=0.3, rear=0.5, wing={'area': 0.2})
    return runner(vehicle(), slow, dict(drag=0.5, front=0.05, rear=0.35))


@given(st.floats(1, 150))
@settings(max_examples=examples(25))
def test_fast_axles_use_their_own_pressure_areas(speed):
    run = modes()
    static = run.mass * road.G * np.array([run.front, 1 - run.front])
    for fast, areas in [(True, [0.05, 0.35]), (False, [0.3, 0.5])]:
        expected = static + 0.5 * road.AIR * speed**2 * np.array(areas)
        assert road.loads(run, speed, fast=fast) == pytest.approx(expected)


def test_only_matching_saved_air_is_scored(monkeypatch):
    from copy import deepcopy
    from cars import deliver, prove

    car = vehicle()
    stored = deliver.record(car, [dict(drag=0.4, front=0.1, rear=0.2)] * 2)
    monkeypatch.setattr(prove, 'read', lambda record: car)
    seen = []

    class StopAfterAir(Exception):
        pass

    def capture(car, *, solved, detail):
        seen.append(solved)
        raise StopAfterAir

    monkeypatch.setattr(prove, 'judge', capture)
    for case in ['valid', 'width', 'legacy', 'changed', 'unbound_nan', 'bound_nan']:
        data = deepcopy(stored)
        if case == 'width':
            data['numbers']['wide'] += 0.01
        elif case == 'legacy':
            data.pop('air_binding', None)
        elif case == 'changed':
            data['solved'][0]['front'] += 0.1
        elif case.endswith('_nan'):
            data['solved'][0]['front'] = float('nan')
            if case == 'unbound_nan':
                data.pop('air_binding', None)
        with pytest.raises(StopAfterAir):
            prove.prove(data)
    assert seen == [tuple(stored['solved']), None, None, None, None, None]


def test_sprint_does_not_dispatch_numpy_per_scalar(monkeypatch):
    run = modes()
    reference = road.sprint(run)
    interp = np.interp
    calls = []

    def counted(x, *args, **kwargs):
        if np.ndim(x) == 0:
            calls.append(x)
        return interp(x, *args, **kwargs)

    monkeypatch.setattr(np, 'interp', counted)
    assert road.sprint(run) == reference
    assert len(calls) < 10  # constant setup work, not thousands of calls per candidate


def test_search_stops_sampling_once_population_is_full(monkeypatch):
    from cars import search
    from tests.made_engines import made

    calls = []
    draw = search.random_plan

    def counted(*args):
        calls.append(1)
        return draw(*args)

    class StopAtScoring:
        @staticmethod
        def map(fn, tasks):
            assert len(tasks) == 1
            raise StopIteration

    monkeypatch.setattr(search, 'random_plan', counted)
    monkeypatch.setitem(search.EFFORT, 'one', dict(plans=1, first=1, many=8))
    with pytest.raises(StopIteration):
        search.evolve(engines=[made('w15')], effort='one', pool=StopAtScoring)
    assert len(calls) == 1


def test_unreachable_sprint_has_only_a_search_cost():
    from dataclasses import replace

    slow = replace(modes(), power=200e3, curve=None, gears=())
    result = road.there_and_back(slow)
    assert 400 not in result['run']['speed']
    assert result['time'] is None
    assert np.isfinite(result['cost'])


def test_lap_looks_up_road_resistance_once(monkeypatch):
    run = modes()
    interp = np.interp
    calls = []

    def counted(x, *args, **kwargs):
        if np.size(x) == len(track):
            calls.append(x)
        return interp(x, *args, **kwargs)

    track, bends = road.ring()
    monkeypatch.setattr(np, 'interp', counted)
    result = road.lap(run, track, bends, detail=True)
    assert result['time'] > 0
    assert len(calls) == 2  # corner speed limit and resistance, shared by braking and thrust
