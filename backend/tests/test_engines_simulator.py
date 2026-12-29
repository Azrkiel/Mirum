"""The engine simulator: chamber, pipes, flame, layouts and parts, against theory, conservation and what real engines are known to do."""
import json
import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.engines import car, cycle, engine, flame, friction, gas, motion, parts, published, waves
from backend.engines.layout import Layout, name, reach, turning
from tests.hypothesis_profiles import examples

S2000 = dict(bore=.087, stroke=.084, rod=.153, ratio=11.0, valve_in=.036, valve_ex=.031, lift_in=.0115, lift_ex=.0105, open_in=270, open_ex=265, mid_in=108, mid_ex=110,
             length_in=.30, pipe_in=.052, port_in=6e-5, length_ex=.6, pipe_ex=.040, port_ex=4e-5, direct=0.0, phi=1.12, p_back=1.2e5)


def chamber(rpm, *, step=1.0, cycles=6, pipes=None, trace=False, **change):
    e = {**S2000, **change}
    n = max(np.size(rpm), *(np.size(v) for v in e.values()))
    e = {k: np.broadcast_to(np.asarray(v, float), n) for k, v in e.items()}
    return cycle.run(motion.four_stroke(e, step), e, rpm, cycles=cycles, pipes=pipes, trace=trace)


# ---- gas

def test_fuels_release_less_when_rich_and_all_of_it_when_lean():
    assert gas.released(0.9, 0) == pytest.approx(gas.LHV[0], rel=0.01)
    assert gas.released(1.2, 0) < 0.88 * gas.LHV[0]
    assert gas.fuel_share(1.0, 0) == pytest.approx(1 / 15.6, rel=0.01)


@settings(max_examples=examples(100))
@given(st.floats(0.7, 1.4), st.floats(500, 3300), st.sampled_from([0, 1]))
def test_burned_gas_holds_more_energy_when_hotter_and_dissociates_less_under_pressure(phi, T, fuel):
    b = gas.Burned(phi, fuel)
    u, cv, r = b.state(np.array([T]), np.array([40e5]))
    hotter, _, _ = b.state(np.array([T + 50]), np.array([40e5]))
    pressed, _, _ = b.state(np.array([T]), np.array([110e5]))
    assert hotter[0] > u[0] and cv[0] > 600 and 270 < r[0] < 360
    assert pressed[0] <= u[0] + 1.0


# ---- the moving walls

@settings(max_examples=examples(100))
@given(st.floats(0.03, 0.13), st.floats(1.3, 3.0), st.floats(0, 720))
def test_a_piston_goes_its_stroke_and_comes_back(stroke, ratio, angle):
    a = np.radians(angle)
    way = motion.crank(np.array([0.0, np.pi, a, a + 2 * np.pi]), stroke, ratio * stroke)
    assert way[0] == pytest.approx(0, abs=1e-9) and way[1] == pytest.approx(stroke)
    assert -1e-9 <= way[2] <= stroke + 1e-9 and way[2] == pytest.approx(way[3])


def test_valves_open_smoothly_and_close_fully():
    x = np.linspace(-1.2, 1.2, 2001)
    lift = motion.lift_shape(x)
    assert lift.max() == pytest.approx(1) and np.all(lift[np.abs(x) >= 1] == 0)
    bend = np.gradient(np.gradient(lift, x), x)[5:-5]
    assert -bend.min() == pytest.approx(motion.CAM_NOSE, rel=0.02) and bend.max() == pytest.approx(motion.CAM_FLANK, rel=0.03)


# ---- the cycle

def test_a_cycle_without_heat_loss_reaches_what_cantera_says_an_ideal_one_does(monkeypatch):
    """Burned at once at the top, with no heat to the walls, a compression ratio of 11 turns 0.471 of petrol's heat into work between the valves (Cantera, equilibrium expansion)."""
    monkeypatch.setattr(cycle, 'HEAT', 0.0)
    monkeypatch.setattr(cycle, 'BURN', 1e-3)
    monkeypatch.setattr(cycle, 'BEST_CA50', 1.0)
    monkeypatch.setattr(cycle, 'KNOCK', 1e9)
    r = chamber(2500.0, step=0.5, phi=1.0, trace=True, open_in=182, open_ex=182, mid_in=90, mid_ex=90, cycles=5)
    t = r['trace']
    shut = (t['angle'][0] > -179) & (t['angle'][0] <= 179)
    work = np.trapezoid(t['p'][0][shut], t['V'][0][shut])
    assert work / r['energy'][0] == pytest.approx(0.471, abs=0.03)


def test_the_step_does_not_matter():
    coarse, fine = chamber(np.array([5000.0, 8000.0])), chamber(np.array([5000.0, 8000.0]), step=0.5)
    assert coarse['imep'] == pytest.approx(fine['imep'], rel=0.02) and coarse['filling'] == pytest.approx(fine['filling'], rel=0.02)


@settings(max_examples=examples(3))
@given(st.lists(st.tuples(st.floats(8.0, 14.0), st.floats(0.9, 1.25), st.floats(2500, 9000), st.sampled_from([0, 1])), min_size=12, max_size=12))
def test_energy_is_neither_made_nor_lost(rows):
    """What the burning gives is work, heat in the walls, or left in the exhaust: never less than nothing of any, and work and heat never more than the fuel holds."""
    ratio, phi, rpm, fuel = (np.array(x, float) for x in zip(*rows))
    r = chamber(rpm, ratio=ratio, phi=phi, fuel=fuel)
    given_ = r['energy']
    work, heat = r['imep'] * r['swept'], r['heat']
    assert np.all((work > 0.2 * given_) & (work < 0.50 * given_)) and np.all((heat > 0.05 * given_) & (work + heat < 0.85 * given_))
    assert np.all((r['spent'] >= 0) & (r['spent'] < 0.35)) and np.all((r['filling'] > 0.4) & (r['filling'] < 1.5))
    assert np.all((r['ca50'] >= cycle.BEST_CA50 - 1e-9) & (r['ca50'] <= cycle.LAST_CA50))


def test_more_compression_knocks_and_better_fuel_does_not():
    r = chamber(3000.0, ratio=np.array([9.0, 14.0, 14.0]), fuel=np.array([0, 0, 1.0]), cycles=9)
    assert r['ca50'][1] > r['ca50'][0] + 3 and r['ca50'][2] < r['ca50'][1]


def test_a_batch_gives_the_same_as_one_by_one():
    rpm = np.array([3000.0, 6000.0, 9000.0])
    together = chamber(rpm)
    alone = [chamber(np.array([r])) for r in rpm]
    for key in ('imep', 'filling', 'p_max'):
        assert together[key] == pytest.approx([a[key][0] for a in alone], rel=1e-9)


# ---- pressure waves in the pipes

def test_waves_make_the_length_of_a_pipe_matter():
    """A long intake pipe fills best at a lower speed than a short one."""
    rpm = np.tile([3500.0, 5000.0, 6500.0, 8500.0], 2)
    r = chamber(rpm, step=waves.step_for(rpm.min()), pipes=waves.Waves, length_in=np.repeat([0.50, 0.18], 4), cycles=4)
    long, short = r['filling'][:4], r['filling'][4:]
    assert np.all(np.isfinite(r['filling'])) and np.all((r['filling'] > 0.5) & (r['filling'] < 1.4))
    assert long[0] / long[3] > short[0] / short[3] * 1.05


def test_a_closed_pipe_rings_at_the_speed_of_sound():
    """A pipe open at one end and shut at the other swings a quarter wave: from low to low it takes four lengths at the speed of sound."""
    one = np.ones(1)
    pipe = waves.Pipe(0.5 * one, 0.04 * one, 0.04 * one, 1e-9 * one, 1.02e5 * one, 300.0 * one, 1.4, 287.0 * one, 300.0, 0.0, 60)
    long, sound, dt = 0.5 + 0.3 * 0.04, math.sqrt(1.4 * 287 * 300), 1.5e-5
    mass = float((pipe.rho * pipe.vol).sum())
    seen = []
    for _ in range(1600):
        shut = (0 * one, pipe.p[:, -1] * pipe.face[:, -1], 0 * one, 0 * one)
        pipe.step(np.array([dt]), shut, waves._open_end(pipe, 1.0e5 * one, 300.0 * one, 0.0))
        seen.append(pipe.p[0, -1] - 1.0e5)
    seen = np.array(seen)
    down = np.flatnonzero((seen[:-1] > 0) & (seen[1:] <= 0)) * dt
    assert np.diff(down)[:3].mean() == pytest.approx(4 * long / sound, rel=0.03)
    assert abs(seen).max() <= 2200 and float((pipe.rho * pipe.vol).sum()) == pytest.approx(mass / 1.02 ** (1 / 1.4), rel=0.01)


# ---- the flame

ROOF = flame.pent_roof(0.086, np.pi / 4 * .086**2 * .086 / 9.5, 40.0)


@settings(max_examples=examples(25))
@given(st.floats(0.070, 0.105), st.floats(0.006, 0.012), st.floats(0, 45))
def test_a_chamber_holds_the_volume_it_was_asked_for(bore, height, angle):
    clear = np.pi / 4 * bore**2 * height
    made = flame.pent_roof(bore, clear, angle)
    assert made.volume() == pytest.approx(clear, rel=0.03) and made.gap > 0


def test_the_ball_of_flame_grows_until_it_is_the_whole_chamber():
    sizes = ROOF.burned(np.linspace(0.001, ROOF.farthest() * 1.2, 40), 0.0)
    assert np.all(np.diff(sizes) >= -1e-15) and sizes[-1] == pytest.approx(ROOF.volume(), rel=0.02)
    small = ROOF.burned(np.array([0.0015]), 0.05)[0]
    assert small < 4 / 3 * np.pi * 0.0015**3 * 1.6


def test_a_flame_burns_everything_in_a_usual_engine_and_not_with_calm_gas():
    area = np.pi / 4 * .086**2
    state = {'p': 1.1e5, 'T': 345.0, 'm': 6.0e-4, 'spent': 0.06, 'phi': 1.0, 'fuel': 0, 'angle': -140.0, 'opens': 130.0, 'way': lambda a: motion.crank(np.radians(a), .086, .143), 'area': area, 'piston_speed': 8.6, 'ca50': 8.0}
    usual = flame.burn(ROOF, state, rpm=3000)
    assert usual['burned'] > 0.98 and 15 < usual['length'] < 40 and usual['ca50'] == pytest.approx(8, abs=2)
    assert usual['ca10'] < usual['ca50'] < usual['ca90']
    calm = flame.burn(ROOF, {**state, 'spent': 0.30}, rpm=3000, tumble=0.10)
    assert calm['burned'] < 0.9


def test_a_calm_flame_is_as_fast_as_measured():
    assert flame.laminar(298.0, 1.013e5, 1.0, 0.0) == pytest.approx(0.26, abs=0.02)  # Metghalchi and Keck's indolene
    assert flame.laminar(600.0, 10e5, 1.0, 0.0) > 2 * flame.laminar(298.0, 1.013e5, 1.0, 0.0) and flame.laminar(600.0, 10e5, 1.0, 0.2) < flame.laminar(600.0, 10e5, 1.0, 0.0)


# ---- layouts

@pytest.mark.parametrize('layout, called, uneven, first, second', [
    (Layout(1, 4), 'straight 4', 0, 0, 4), (Layout(1, 6), 'straight 6', 0, 0, 0), (Layout(2, 4, gap=90), 'V8, 90 degrees', 0, 0, 0), (Layout(2, 6, gap=60), 'V12, 60 degrees', 0, 0, 0),
    (Layout(2, 3, gap=120), 'V6, 120 degrees', 0, 0, 0)])
def test_layouts_shake_as_the_textbooks_say(layout, called, uneven, first, second):
    t = turning(layout)
    assert name(layout) == called and t.uneven == pytest.approx(uneven, abs=1e-6)
    assert t.primary == pytest.approx(first, abs=1e-6) and t.secondary == pytest.approx(second, abs=1e-6)


@settings(max_examples=examples(60))
@given(st.integers(1, 5), st.integers(1, 7), st.integers(1, 2), st.one_of(st.none(), st.integers(2, 12).map(lambda k: 15.0 * k)))
def test_every_layout_fires_each_cylinder_once_and_a_turned_one_is_the_same(spokes, rows, shafts, gap):
    if gap is not None and gap * (spokes - 1) > 345:
        gap = None
    q = Layout(spokes, rows, shafts, gap)
    t = turning(q)
    assert len(t.fires) == spokes * rows and len(t.throws) == rows and all(0 <= f <= 720 for f in t.fires)
    assert t.uneven >= -1e-9 and min(t.primary, t.primary_moment, t.secondary, t.secondary_moment, t.counter) >= 0
    assert name(q) and Layout(**json.loads(json.dumps(q.record()))) == q
    assert turning(q) == t


def test_a_layout_without_cylinders_is_refused():
    with pytest.raises(ValueError):
        Layout(0, 4)
    with pytest.raises(ValueError):
        Layout(2, 4, kind='square')


# ---- strength and friction

def test_a_thicker_shaft_and_a_larger_fillet_last_longer():
    a = parts.fatigue_strength(1000e6, 0.05, 0.003)
    assert parts.fatigue_strength(1200e6, 0.05, 0.003) > a and 250e6 < a < 900e6


def test_friction_grows_with_speed_and_adds_up():
    row = {'bore': .086, 'stroke': .086, 'cylinders': 4, 'main': .055, 'main_width': .021, 'mains': 5, 'pin': .048, 'pin_width': .020, 'pins': 4, 'seals': 1, 'ratio': 10.0, 'inlet': 1.0, 'lift': .010, 'valves': 16, 'cam_bearings': 10, 'follower': 'finger'}
    f = friction.fmep(row, np.array([2000.0, 4000.0, 6000.0]))
    assert np.all(np.diff(f['all']) > 0) and 0.4e5 < f['all'][0] < 1.6e5
    assert f['all'] == pytest.approx(sum(v for k, v in f.items() if k != 'all'))


# ---- whole engines

BRIEF = engine.Brief(power=300e3)
MIDDLE = {'crank': (.092, .080, 1.8, 10.0, 21.0, .74, .55, .31, .33, 250, 250, 108, 112, .15, .95, .35, 1.0, 1.15, 1.12, 2.2)}


def a_v8(**change):
    v = {row[0]: np.array([x], float) for row, x in zip(engine.OPEN['crank'], MIDDLE['crank'])}
    return {**v, **{k: np.atleast_1d(np.asarray(x, float)) for k, x in change.items()}}


def test_a_turbocharged_v8_gives_and_weighs_what_such_engines_do():
    r = engine.judge(a_v8(), Layout(2, 4, gap=90), True, BRIEF, detail=True)
    assert 400e3 < r['power'][0] < 1000e3 and 140 < r['mass'][0] < 280 and 0.20 < r['efficiency'][0] < 0.42
    assert r['weight']['all'][0] == pytest.approx(sum(float(np.ravel(x)[0]) for k, x in r['weight'].items() if k != 'all'), rel=1e-6)
    assert r['torque'][0] * r['rpm'][0] * math.pi / 30 == pytest.approx(r['power'][0])


def test_more_cylinders_of_the_same_kind_give_more_and_weigh_more():
    four, eight = (engine.judge(a_v8(), Layout(2, n, gap=90), True, BRIEF) for n in (2, 4))
    assert eight['power'][0] == pytest.approx(2 * four['power'][0], rel=0.08) and 1.4 < eight['mass'][0] / four['mass'][0] < 2.1


@settings(max_examples=examples(8))
@given(st.integers(0, 10**6), st.sampled_from([Layout(1, 3), Layout(3, 5, gap=60), Layout(5, 1), Layout(2, 2, 2, gap=180), Layout(7, 1, kind='ring'), Layout(1, 4, 2, kind='opposed')]), st.booleans())
def test_any_engine_that_can_be_drawn_can_be_judged_saved_and_judged_again(seed, layout, turbo):
    turbo = turbo or layout.kind == 'opposed'
    u = np.random.default_rng(seed).random((2, len(engine.OPEN[layout.kind])))
    v = engine.decode(u, layout, BRIEF, turbo)
    if turbo:
        assert engine.encode(v, layout) == pytest.approx(u, abs=1e-9)
    r = engine.judge(v, layout, turbo, BRIEF, fuel=0, cycles=3)
    assert np.all(np.isfinite(r['mass'])) and np.all(r['mass'] > 5) and np.all(r['bad'] >= 0) and np.all(np.isfinite(engine.value(r, BRIEF)))
    saved = engine.dumps(engine.record(v, 1, layout, turbo, BRIEF))
    again, q, t, fuel = engine.read(json.loads(saved))
    assert (q, t, fuel) == (layout, turbo, 0) and all(again[k][0] == pytest.approx(v[k][1], abs=1e-6) for k in again)


@pytest.mark.parametrize('spoil', [{'numbers': {}}, {'layout': {'spokes': 0}}, {'fuel': 'coal'}, {'layout': 3}, {'numbers': {'bore': 'wide'}}])
def test_a_spoiled_file_is_refused_in_words(spoil):
    good = engine.record(a_v8(), 0, Layout(2, 4, gap=90), True, BRIEF)
    with pytest.raises(ValueError, match='Not an engine that Mirum saved'):
        engine.read({**good, **spoil})
    with pytest.raises(ValueError, match='bore'):
        engine.read({**good, 'numbers': {**good['numbers'], 'bore': 0.5}})


def test_limits_bite():
    """An engine that turns too fast, is too wide or is pressed too hard is told so."""
    r = engine.judge(a_v8(speed=27.0, ratio=15.0, pressure=3.6), Layout(2, 4, gap=90), True, engine.Brief(power=5e6, most=9e5, room=(0.3, 0.3, 0.3), car=car.Car(radiator=0.05, cooler=0.02)))
    missed = {k for k, x in r['misses'].items() if x[0] > 0}
    assert {'power', 'too much power', 'piston speed', 'knock', 'length', 'width', 'height', 'radiators', 'charge coolers'} <= missed and engine.value(r, BRIEF)[0] > 1


# ---- real engines

def test_real_engines_are_only_compared_with_and_their_figures_are_whole():
    assert len(published.ENGINES) >= 12 and len({r.name for r in published.ENGINES}) == len(published.ENGINES)
    for r in published.ENGINES:
        litres = np.pi / 4 * r.bore**2 * r.stroke * r.layout.cylinders / 1e6
        pressure = r.kw * 1e3 / (litres / 1e3 * r.rpm / 120) / 1e5  # bar, mean over the stroke at full power
        assert r.source and (6 < pressure < 17 if r.bar is None else 15 < pressure < 40), r.name
    import backend.engines as package
    from pathlib import Path
    for file in Path(package.__file__).parent.glob('*.py'):
        if file.name not in ('published.py', 'prove.py'):
            assert 'published import' not in file.read_text(encoding='utf-8') and 'import published' not in file.read_text(encoding='utf-8')


def test_a_racing_engine_comes_out_near_its_published_power():
    """Formula 1's best measured one: the model with a few tries at its pipes lies within 20 %."""
    r = published.compare(published.ENGINES[0], rounds=8, many=48, pipes=None)
    assert r['power_kw'] == pytest.approx(r['published_kw'], rel=0.20) and r['mass_kg'] == pytest.approx(r['published_kg'], rel=0.20)


def test_the_kept_comparison_is_of_these_engines():
    from pathlib import Path
    rows = json.loads(Path(published.__file__).with_name('checked.json').read_text(encoding='utf-8'))
    assert [r['name'] for r in rows] == [e.name for e in published.ENGINES] and [r['published_kw'] for r in rows] == [e.kw for e in published.ENGINES]
    assert published.table(rows).count('\n| ') == len(rows)


def test_a_boxer_lies_flat():
    """However it is written: two rows opposite each other lie across the car, wide and low."""
    for q in (Layout(2, 6), Layout(2, 6, gap=180)):
        assert sorted(q.directions()) == [-90, 90]
        tall, wide, _ = reach(q, np.array(0.1), np.array(0.2), np.array(0.3), np.array(0.06))
        assert wide == pytest.approx(0.6) and tall == pytest.approx(0.12)
