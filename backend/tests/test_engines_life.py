"""How long an engine lasts, what it does with its fuel, and how all of it becomes one score."""
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.engines import dyno, engine, life, parts, prove, published
from backend.engines.gas import LHV
from backend.engines.layout import Layout
from tests.hypothesis_profiles import examples

V8, STAR, FLAT = Layout(2, 4, gap=90), Layout(4, 3), Layout(2, 3)
ALL = engine.Brief(goal='all', power=50e3)


def open_(q=V8, brief=ALL, **changes):
    v = engine.decode(np.full((1, engine.width(q, brief)), 0.5), q, brief, True)
    return {**v, **{k: np.array([float(x)]) for k, x in changes.items()}}


def one(x):
    return float(np.ravel(x)[0])


# ---- the oil film

@settings(max_examples=examples(40), deadline=None)
@given(st.floats(300, 40000), st.floats(1000, 12000), st.floats(0.03, 0.07), st.floats(0.3, 0.5))
def test_a_steady_load_floats_as_high_as_ocvirk_says(load, rpm, d, aspect):
    """Ocvirk's closed answer for a short bearing under a load that stands still."""
    wide, c = aspect * d, life.CLEARANCE * d
    push = np.zeros((1, 360, 2))
    push[..., 0] = load
    thin, T = life.film(push, np.array([rpm]), np.array([d]), np.array([wide]), turns=10)
    e = np.linspace(1e-4, 0.9995, 40000)
    carried = life.viscosity(T)[0] * rpm * np.pi / 30 * d / 2 * wide**3 / (4 * c**2) * e / (1 - e * e) ** 2 * np.sqrt(np.pi**2 * (1 - e * e) + 16 * e * e)
    want = c * (1 - np.interp(load, carried, e))
    assert one(thin) == pytest.approx(want, rel=0.06)


def test_a_load_that_turns_at_half_the_shafts_speed_finds_no_film():
    """The best known trap of a plain bearing: the oil's wedge turns with the load and carries nothing."""
    a = np.radians(np.arange(360) * 2.0)
    d, wide, rpm = np.array([0.05]), np.array([0.02]), np.array([6000.0])

    def thin(speed):
        return one(life.film(3000 * np.stack([np.sin(speed * a), np.cos(speed * a)], axis=-1)[None], rpm, d, wide, turns=12)[0])
    assert thin(0.5) < 0.35 * min(thin(0.0), thin(1.0))


def test_the_big_end_carries_piston_and_rod_when_nothing_burns():
    s = {'one_piston': np.array([0.4]), 'one_rod': np.array([0.5])}
    e = {'stroke': np.array([0.08]), 'rod': np.array([0.14]), 'bore': np.array([0.09])}
    load = life.pin_load(Layout(1, 1), s, e, np.full((1, 360), 1.0e5), np.array([6000.0]))[0]
    w2, lam = (6000 * np.pi / 30) ** 2, 0.04 / 0.14
    up, turns = (0.4 + 0.16) * 0.04 * w2, 0.34 * 0.04 * w2
    assert load[0] == pytest.approx([0, up * (1 + lam) + turns])  # at the top all of it pulls outwards
    assert load[90] == pytest.approx([0, -(up * (1 - lam) + turns)], abs=1)  # and at the bottom, 180 degrees later


def test_gas_pushes_when_the_cylinder_fires_and_a_star_adds_up():
    e = {'stroke': np.array([0.06]), 'rod': np.array([0.12]), 'bore': np.array([0.08])}
    s = {'one_piston': np.array([0.3]), 'one_rod': np.array([0.4])}
    p = np.full((1, 360), 1.0e5)
    p[0, 180] = 100e5  # firing is in the middle of the table
    v8, star = (np.hypot(*np.moveaxis(life.pin_load(q, s, e, p, np.array([10.0]))[0], -1, 0)) for q in (V8, STAR))
    gas = 99e5 * np.pi / 4 * 0.08**2
    assert v8.max() == pytest.approx(gas, rel=0.01) and int(v8.argmax()) == 0 and (v8 > gas / 2).sum() == 1
    assert (star > gas / 2).sum() == 4  # four rods on one master rod


# ---- parts that tire and wear

def test_the_alloy_is_the_one_in_the_table_and_hot_pistons_go_first():
    top, slope = life.alloy(life.ALLOY[:, 0] + 273)
    assert top == pytest.approx(life.ALLOY[:, 1]) and slope == pytest.approx(life.ALLOY[:, 2])
    amplitude = 55e6
    lives = [0.5 * (amplitude / a) ** (1 / b) for a, b in zip(*life.alloy(np.array([200, 260, 315, 350]) + 273.0))]
    assert all(a > 3 * b for a, b in zip(lives, lives[1:]))
    for T, limit in ((20, 123e6), (200, 82e6), (315, 49e6)):  # the same table gives the stress that is stood 1e8 times
        a, b = life.alloy(T + 273.0)
        assert a * 2e8**b == pytest.approx(limit, rel=0.03)


def test_stronger_parts_last_longer_and_weigh_more():
    light, heavy = (engine.judge(open_(stout=x), V8, True, ALL, cycles=3, detail=True) for x in (1.0, 1.6))
    assert one(heavy['use']['hours']) > 1.3 * one(light['use']['hours']) and one(heavy['mass']) > 1.02 * one(light['mass'])
    assert one(heavy['use']['parts']['pistons']) > 3 * one(light['use']['parts']['pistons'])


def test_a_harder_day_costs_more_hours():
    hours = {d: one(engine.judge(open_(), V8, True, replace(ALL, duty=d), cycles=3)['use']['hours']) for d in ('race', 'sports', 'road')}
    assert hours['race'] < hours['sports'] < hours['road']
    for d in life.DUTIES.values():
        assert sum(w for w, _, _ in d.points) == pytest.approx(1) and all(0 < s <= 1 and 0 < load <= 1 for _, s, load in d.points)


def test_the_weakest_part_ends_the_engine():
    lost = {'a': np.array([0.01, 0.01]), 'b': np.array([1e-6, 0.01])}
    assert life.together(lost) == pytest.approx([100, 100 / np.sqrt(2)], rel=1e-3)


@pytest.mark.parametrize('q', [V8, STAR, FLAT, Layout(5, 1, kind='ring'), Layout(1, 3, 2, kind='opposed')])
def test_every_kind_of_engine_has_a_life_a_curve_and_a_score(q):
    r = engine.judge(open_(q), q, True, ALL, cycles=3)
    use = r['use']
    assert set(use['parts']) == set(life.PARTS) and 0 < one(use['hours']) < 1e5 and 0 < one(r['score']) < 300
    assert 0.05 < one(use['efficiency']) < 0.5 and 0 < one(use['film']) < 2e-5


# ---- fuel

def test_efficiency_counts_all_the_fuel():
    """A rich engine leaves fuel without air. It was paid for all the same."""
    r = engine.judge(open_(phi=1.27), V8, True, ALL, cycles=4)
    assert one(r['efficiency']) == pytest.approx(one(r['power']) / (one(r['fuel_kg_s']) * LHV[0]))
    assert one(r['efficiency']) < 0.75 * one(r['efficiency_burned'])
    lean = engine.judge(open_(phi=1.0), V8, True, ALL, cycles=4)
    assert one(lean['efficiency']) > 1.1 * one(r['efficiency'])


def test_part_load_is_near_a_published_map():
    """Toyota's 2.5 litres as the EPA has its map. The real one also closes its valves late and takes back exhaust, which saves fuel that is not simulated: 7 to 14 % less in the middle of the map."""
    real = next(r for r in published.ENGINES if 'A25A' in r.name)
    b = engine.Brief(grade=real.grade, power=1.0, room=(9, 9, 9))
    v = published._numbers(real, np.full((1, 9), 0.4))
    s = engine.judge(v, real.layout, False, b, cycles=5, second=False, detail=True)['sized']
    load = np.linspace(0.2, 0.9, 6)
    for rpm, nm, want in ((2000, 80, 0.349), (2500, 140, 0.394), (4000, 200, 0.364)):
        late = 20 * min(1.15 - rpm / real.rpm, 0.7)
        r = dyno._run(v, 0, real.layout, False, 0, b, s, np.full(6, float(rpm)), 1e5 * (0.2 + 0.79 * load), {'phi': np.ones(6), 'intake_cam': late, 'exhaust_cam': late})
        assert 0.80 * want < np.interp(nm, r['torque'], r['efficiency']) < 1.08 * want


# ---- the score

def test_a_weight_is_what_a_share_is_worth():
    found = {'per_kg': np.array([5000.0, 5050.0]), 'efficiency': np.array([0.30, 0.30]), 'use': {'pull': np.array([0.70, 0.70]), 'efficiency': np.array([0.30, 0.30]), 'hours': np.array([engine.HOURS, engine.HOURS])}}
    got = engine.score(found, engine.GOALS['all'])
    assert got[0] == pytest.approx(100) and got[1] == pytest.approx(100 * 1.01**0.40)
    for mix in engine.GOALS.values():
        assert sum(mix.values()) == pytest.approx(1)
    assert max(engine.GOALS['all'], key=engine.GOALS['all'].get) == 'weight'


def test_the_crankshafts_damper_weighs_in_the_score(monkeypatch):
    """``strict`` finds the damper after ``judge`` has given its score, so the score is worked out again with what the damper weighs."""
    judge = engine.judge
    monkeypatch.setattr(engine, 'judge', lambda *a, pipes, cycles, **how: judge(*a, cycles=3, **how))  # the quick method is enough here

    def with_damper(kg):
        monkeypatch.setattr(prove.twist, 'study', lambda *a: {'margin': 1.0, 'damper': {'kg': kg} if kg else None})
        return prove.strict(open_(), V8, True, ALL, 0, rounds=1)[0]
    light, heavy = with_damper(0.0), with_damper(5.0)
    assert one(heavy['mass']) == pytest.approx(one(light['mass']) + 5.0)
    assert one(heavy['score']) / one(light['score']) == pytest.approx((one(heavy['per_kg']) / one(light['per_kg'])) ** ALL.mix['weight']) and one(heavy['score']) < one(light['score'])


def test_power_for_weight_alone_stays_as_it_was():
    plain = engine.Brief(power=50e3)
    v = {k: x for k, x in open_().items() if k != 'stout'}
    r = engine.judge(v, V8, True, plain, cycles=3)
    seen = engine.judge(v, V8, True, plain, cycles=3, use=True)
    assert plain.mix is None and 'use' not in r and 'oil film' not in r['misses'] and engine.width(V8, plain) == len(engine.OPEN['crank'])
    for k in ('power', 'mass', 'bad'):  # looking at a day of its duty changes nothing about the engine
        assert one(seen[k]) == pytest.approx(one(r[k]), rel=1e-9, abs=1e-12)
    assert engine.value({**r, 'bad': np.zeros(1)}, plain) == pytest.approx(-one(r['per_kg']) / 1e3)


def test_a_mix_is_read_and_a_wrong_one_refused():
    assert replace(ALL, weights=(('weight', 3), ('life', 1))).mix == {'weight': 0.75, 'curve': 0, 'fuel': 0, 'use': 0, 'life': 0.25}
    for bad in ((('beauty', 1),), (('weight', -1),), (('weight', 0),)):
        with pytest.raises(ValueError):
            replace(ALL, weights=bad).mix  # noqa: B018
    with pytest.raises(ValueError):
        engine.Brief(goal='beauty').mix  # noqa: B018


def test_an_engine_keeps_its_stoutness_when_it_is_saved():
    v = open_(stout=1.3)
    data = json.loads(engine.dumps(engine.record(v, 0, V8, True, ALL)))
    again, q, turbo, _ = engine.read(data)
    assert one(again['stout']) == 1.3 and q == V8 and turbo
    assert engine.encode(again, q).shape[1] == engine.width(V8, ALL)
    data['numbers']['stout'] = 9
    with pytest.raises(ValueError):
        engine.read(data)
    grade = parts.GRADES['supercar']
    assert parts.stronger(grade, 1.0) == grade


# ---- against real engines

def test_real_engines_last_about_as_long_as_they_do():
    rows = json.loads(Path(published.__file__).with_name('checked_life.json').read_text(encoding='utf-8'))
    assert [r['name'] for r in rows] == [r.name for r in published.LASTING]
    for r, real in zip(rows, published.LASTING):
        assert r['published_hours'] == pytest.approx(real.hours, abs=1e-3) and r['film_um'] * 1e-6 >= life.FILM
        ratio = r['published_hours'] / r['hours']
        assert (0.1 < ratio < 1.5) if r['duty'] != 'road' else ratio < 1.0  # nobody plans to rebuild a family car's engine
    b = prove.band()['hours']
    assert 0 < b['low'] < b['middle'] < b['high'] < 2


def test_a_racing_engine_is_worn_out_long_before_an_aircrafts():
    f1, plane = (published.compare(next(r for r in published.LASTING if key in r.name), rounds=2, many=6, pipes=None) for key in ('V10', '912'))
    assert f1['hours'] < 60 and plane['hours'] > 800
