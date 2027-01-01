"""The compiled inner loops against the Python that they stand in for, and the file against its source."""
import json

import numpy as np
import pytest
from cars import road, search
from cars.car import NAMES, Built, decode
from cars.judge import judge
from hypothesis import given, settings
from hypothesis import strategies as st
from smooth import loops
from smooth.loops.build import HERE, told
from tests.hypothesis_profiles import examples
from tests.made_engines import LAYOUTS, made

ENGINES = [made(k) for k in LAYOUTS]
compiled = pytest.mark.skipif(loops.here() is None, reason='wasmtime is not installed here')


def test_the_file_was_built_from_this_source():
    assert json.loads((HERE / 'loops.json').read_text(encoding='utf-8'))['source'] == told(HERE / 'loops.rs'), 'run python backend/smooth/loops/build.py'


@pytest.fixture
def slowly(monkeypatch):
    def run(call):
        monkeypatch.setenv('MIRUM_LOOPS', 'off')
        try:
            return call()
        finally:
            monkeypatch.delenv('MIRUM_LOOPS')
    return run


def cars(seed, tyres='car'):
    """Random numbers, and the same drawn towards the middle, where more of them make a car that can be driven."""
    rng = np.random.default_rng(seed)
    for k in range(4):
        brief = search.Brief(drive=('petrol', 'hybrid')[k % 2], tyres=tyres)
        yield search.random_plan(rng, brief, ENGINES), 0.5 + (rng.random(len(NAMES)) - 0.5) * (1.0, 0.5)[k // 2]


@compiled
@pytest.mark.parametrize('seed', range(examples(6)))
def test_a_car_gets_the_same_numbers_from_both(seed, slowly):
    """Python halves a bracket 18 times where the compiled loop goes on, so the skin differs in its sixth digit and no more."""
    for plan, u in cars(seed, ('car', 'both')[seed % 2]):
        a, b = slowly(lambda: judge(Built(plan, decode(u)))), judge(Built(plan, decode(u)))  # noqa: B023
        assert b['lap'] == pytest.approx(a['lap'], abs=2e-3) and b['back'] == pytest.approx(a['back'], abs=2e-3) and b['top'] == pytest.approx(a['top'], rel=5e-5) and b['mass'] == pytest.approx(a['mass'], rel=2e-5)
        size = {k: max(1.0, abs(a['misses'][k])) for k in a['misses']}
        assert max(abs(a['misses'][k] - b['misses'][k]) / size[k] for k in size) < 2e-3


@compiled
@pytest.mark.parametrize('seed', range(examples(6)))
def test_what_the_road_asks_is_the_same_to_nine_digits(seed, slowly):
    v = np.linspace(1, 150, 60)
    for plan, u in cars(seed):
        run = judge(Built(plan, decode(u)), detail=True)['runner']
        for ask in (lambda: road.corners(run, v), lambda: road.brakes(run, v), lambda: road.pushes(run, v)[0], lambda: road.pushes(run, v, True)[0], lambda: road.there_and_back(run, record=False)['time'], lambda: road.lap(run, *road.ring()),  # noqa: B023
                    *((lambda k=k, boost=boost: road.shares(run, v, boost=boost)[k]) for k in ('rear', 'front', 'draw', 'motor', 'mate', 'engine') for boost in (True, False) if run.hybrid)):  # noqa: B023
            assert ask() == pytest.approx(slowly(ask), rel=1e-9, abs=1e-6)
        assert road.there_and_back(run)['time'] == pytest.approx(road.there_and_back(run, record=False)['time'], rel=1e-9)


@compiled
@settings(max_examples=examples(100), deadline=None)
@given(st.lists(st.floats(0.01, 1.0), min_size=3, max_size=8), st.integers(0, 10**6))
def test_a_curve_through_points_is_the_same_curve(gaps, seed):
    from cars import fast
    from smooth.law import _curve
    s = np.concatenate([[0.0], np.cumsum(gaps)])
    y = np.random.default_rng(seed).random(len(s))
    found = fast.curve(s, y, (2, 0.0), (1, 0.0))
    if found is not None:
        x = np.linspace(0, s[-1], 50)
        assert found(x) == pytest.approx(_curve(s, y, (2, 0.0), (1, 0.0))(x), abs=1e-9)


def test_without_the_loops_everything_still_runs(monkeypatch):
    monkeypatch.setenv('MIRUM_LOOPS', 'off')
    assert loops.here() is None
    plan, u = next(cars(0))
    assert judge(Built(plan, decode(u)))['value'] > 0
