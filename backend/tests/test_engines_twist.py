"""How a crankshaft twists: every step against a known answer. Where the numbers come from is in docs/engines/vibration.md."""
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.engines import deliver, engine, parts, published, twist
from backend.engines.layout import Layout, turning
from backend.engines.tools import throw
from tests.hypothesis_profiles import examples

SIZES = dict(pin=0.0473, main=0.0591, web=0.0140, pin_width=0.0150, pitch=0.0932, stroke=0.0910)


@pytest.fixture(scope='module')
def six():
    """A road engine with six in a row, whose long shaft is known to need a damper, judged quickly and with its trace."""
    real = next(r for r in published.ENGINES if r.name == 'BMW S54')
    brief = engine.Brief(grade=real.grade, power=1.0, room=(9, 9, 9))
    return real, engine.judge(published._numbers(real, np.full((1, 9), 0.5)), real.layout, False, brief, second=False, detail=True, cycles=4, trace=True)


# ---------------------------------------------------------------- own frequencies
def test_a_published_shaft_has_its_published_frequencies():
    """A truck's straight six of 11 litres with its damper off: Mitianiec and Buczek, tables 1 to 3, per minute."""
    J = [0.063, 0.027, 0.190, 0.109, 0.190, 0.190, 0.109, 0.190, 5.82]
    give = [2.850e-6, 1.154e-6, 3.840e-7, 3.840e-7, 4.080e-7, 3.840e-7, 3.840e-7, 5.590e-8]
    hz, _ = twist.modes(J, 1 / np.array(give))
    assert hz * 60 == pytest.approx([9954, 19726, 31177, 49757, 66907, 70789, 77510, 102649], abs=1)


@settings(max_examples=examples(100))
@given(st.integers(2, 12), st.floats(1e-4, 1.0), st.floats(1e4, 1e7))
def test_equal_discs_on_equal_springs(n, J, k):
    """A free row of n equal discs: w = 2 sqrt(k/J) sin(i pi / 2n). In each of its ways some discs go forward as much as the others go back."""
    hz, x = twist.modes(np.full(n, J), np.full(n - 1, k))
    i = np.arange(1, n)
    assert hz == pytest.approx(np.sqrt(k / J) / np.pi * np.sin(i * np.pi / 2 / n), rel=1e-6)
    assert abs(x.sum(axis=0)) == pytest.approx(0, abs=1e-6) and abs(x).max() == pytest.approx(1)


@settings(max_examples=examples(100))
@given(st.floats(0.5, 2.5), st.floats(0.7, 1.3), st.floats(0.6, 1.6))
def test_a_shaft_of_twice_the_size_rings_half_as_high_and_a_thicker_one_higher(size, pin, stroke):
    s = {**SIZES, 'pin': SIZES['pin'] * pin, 'main': SIZES['main'] * pin, 'stroke': SIZES['stroke'] * stroke}
    k, J = twist.spring(**s), twist.throw_inertia(**s, counter=0.7, swing=0.079)
    big = {n: size * x for n, x in s.items()}
    assert twist.spring(**big) == pytest.approx(k * size**3) and twist.throw_inertia(**big, counter=0.7 * size**3, swing=0.079 * size) == pytest.approx(J * size**5)
    assert twist.spring(**{**s, 'main': 1.05 * s['main']}) > k > twist.spring(**{**s, 'stroke': 1.2 * s['stroke']})


def test_the_inertia_of_a_throw_is_that_of_its_steel():
    """Added up over small squares: journal, pin, and webs as wide and as long as parts.py weighs them."""
    s, g = SIZES, np.linspace(-0.12, 0.12, 1601)
    r, x, y = s['stroke'] / 2, *np.meshgrid(g, g, indexing='ij')
    far, cell = x * x + y * y, (g[1] - g[0]) ** 2
    web = (abs(x) < twist.WEB * s['pin'] / 2) & (y > -s['main'] / 4) & (y < r + s['pin'] / 4)
    total = (far * web).sum() * 2 * s['web'] + (far * (far < s['main'] ** 2 / 4)).sum() * (s['pitch'] - s['pin_width'] - 2 * s['web']) + (far * (x * x + (y - r) ** 2 < s['pin'] ** 2 / 4)).sum() * s['pin_width']
    assert twist.throw_inertia(**s, counter=0, swing=0) == pytest.approx(parts.STEEL * total * cell, rel=0.01)


# ---------------------------------------------------------------- finite elements
def test_the_elements_twist_round_and_flat_bars_as_saint_venant_says():
    d, long = 0.05, 0.08
    got = throw.twist(lambda x, y, z: x * x + y * y < d * d / 4, d / 2, -d / 2, d / 2, [0, long], d / 14)
    assert got == pytest.approx(throw.G * np.pi / 32 * d**4 / long, rel=0.025)
    b, t = 0.06, 0.012  # a flat bar: G b t3 / 3 (1 - 0.63 t / b)
    assert throw.twist(lambda x, y, z: x < b / 2, b / 2, -t / 2, t / 2, [0, long], t / 4) == pytest.approx(throw.G * b * t**3 / 3 * (1 - 0.63 * t / b) / long, rel=0.01)


def test_the_elements_let_a_block_move_without_force():
    box = throw.brick((0.003, 0.002, 0.005))
    corners = throw.AT * (0.003, 0.002, 0.005)
    for turn in np.eye(3):
        assert abs(box @ np.cross(turn, corners).ravel()).max() < 1e-6 * abs(box).max() * 0.005
    for way in np.eye(3):
        assert abs(box @ np.tile(way, 8)).max() < 1e-9 * abs(box).max()


@pytest.mark.parametrize('name, web_width, heavy', [('BMW S54', 1.75, False), ('Honda RA005E', 1.24, True)])
def test_the_formula_for_a_throw_is_what_the_elements_say(name, web_width, heavy):
    """Coarse here, so the elements are some 3 % too stiff; docs/engines/vibration.md has the fine ones."""
    s = throw.sizes(name)
    k = twist.spring(*(s[x] for x in ('pin', 'main', 'web', 'pin_width', 'pitch', 'stroke')), web_width=web_width) * throw.G / twist.G
    assert k == pytest.approx(throw.throw(s, web_width=web_width, heavy=heavy, across=8), rel=0.07)


# ---------------------------------------------------------------- what pushes it
@settings(max_examples=examples(100))
@given(st.floats(0.03, 0.12), st.floats(1.3, 3.0), st.floats(0, 2 * np.pi))
def test_a_pistons_weight_pushes_as_in_the_textbook(stroke, ratio, a):
    """Den Hartog, for a long rod: m w2 r2 (l/4 sin a - 1/2 sin 2a - 3l/4 sin 3a), good to the square of l = r / L; and it gives no work over a turn."""
    r, lam = stroke / 2, 0.5 / ratio
    book = lam / 4 * np.sin(a) - 0.5 * np.sin(2 * a) - 0.75 * lam * np.sin(3 * a)
    assert twist.inertia_torque(a, stroke, ratio * stroke) / r**2 == pytest.approx(book, abs=0.75 * lam**2)
    assert twist.inertia_torque(np.linspace(0, 2 * np.pi, 256, endpoint=False), stroke, ratio * stroke).mean() == pytest.approx(0, abs=1e-12)


def test_the_gas_does_the_work_that_the_cycle_says(six):
    real, found = six
    e = {k: float(found['chamber'][k][0]) for k in ('bore', 'stroke', 'rod')}
    t = found['cycle']['trace']
    got = twist.torque(t['angle'][0], t['p'][0], e)
    swept = np.pi / 4 * e['bore'] ** 2 * e['stroke']
    assert got['gas'].mean() * 4 * np.pi == pytest.approx(float(found['cycle']['imep'][0]) * swept, rel=0.02)
    assert abs(got['gas_dead'].mean()) < 0.12 * got['gas'].mean()  # without a flame only pumping and a little heat are left


@pytest.mark.parametrize('q, every', [(Layout(1, 6), 3), (Layout(1, 4), 2), (Layout(1, 3), 1.5), (Layout(2, 4, gap=90), 4), (Layout(2, 6, gap=60), 6)])
def test_only_the_orders_of_the_firing_turn_the_whole_shaft(q, every):
    """In an evenly firing engine with n cylinders all other orders cancel each other, as long as the shaft is stiff: n/2, n, 3n/2 and so on are left."""
    fires = np.array(turning(q).fires)
    for order in np.arange(0.5, 12.5, 0.5):
        left = abs(np.exp(-1j * np.radians(order * fires)).sum()) / q.cylinders
        assert left == pytest.approx(1.0 if order % every == 0 else 0.0, abs=1e-9)


# ---------------------------------------------------------------- how it answers
@settings(max_examples=examples(60))
@given(st.floats(1e-3, 0.1), st.floats(1e-3, 10), st.floats(1e4, 1e7), st.floats(0.01, 0.1))
def test_two_discs_ring_as_high_as_their_loss_lets_them(a, b, k, loss):
    """At resonance the twist is the slow one over the loss, and far below it the spring only passes on the other disc's share."""
    hz = twist.modes([a, b], [k])[0][0]
    for rpm, rise in ((60 * hz, 1 / loss), (0.6 * hz, 1.0)):
        H = twist.answer(np.array([a, b]), np.array([k * (1 + 1j * loss)]), np.array([1.0]), np.array([rpm]))[0, 0]
        assert abs(H[0, 0] - H[1, 0]) == pytest.approx(b / (a + b) / k * rise, rel=0.01)
        assert H == pytest.approx(H.T)


@settings(max_examples=examples(60))
@given(st.floats(0.03, 1.0), st.floats(0.05, 2.0))
def test_a_tuned_damper_passes_den_hartogs_fixed_points(share, loss):
    """Whatever its rubber loses, the shaft moves sqrt(1 + 2/share) times the slow twist at two frequencies, and both are equally high when the ring is tuned to 1 / (1 + share)."""
    J, k = np.array([1.0, 1e7]), np.array([1.0])
    d = twist.damper(J, k, share, rubber=loss)
    assert d['inertia'] == pytest.approx(share, rel=1e-5)
    w = np.sqrt((1 + np.array([-1, 1]) * np.sqrt(share / (2 + share))) / (1 + share))
    H = twist.answer(np.append(d['inertia'], J), np.append(d['stiffness'] * (1 + 1j * loss), k), np.array([1.0]), w * 30 / np.pi)[:, 0]
    assert abs(H[:, 1, 1] - H[:, 2, 1]) == pytest.approx(np.full(2, np.sqrt(1 + 2 / share)), rel=1e-3)


def test_what_is_added_up_over_the_cycle_is_what_goes_in():
    """One push of one order on a stiff pair: half the swing of the torque in the spring is the other disc's share of it."""
    gas = np.zeros((48, 2), complex)
    gas[5, 0] = 100.0
    r = twist.swing(np.array([1.0, 3.0]), np.array([1e9]), 0.5 * np.arange(1, 49), np.array([600.0]), [(gas, 0 * gas)])
    assert r['torque'][0, 0, 0] == pytest.approx(75.0, rel=1e-3)


# ---------------------------------------------------------------- whole engines
def test_a_long_six_needs_a_damper_and_gets_one(six):
    real, found = six
    r = twist.study(real.layout, found, 0, parts.GRADES[real.grade])
    worst = r['bare']['worst']
    assert worst['order'] == 3.0 and worst['rpm'] == pytest.approx(20 * r['hz'][0], rel=0.02) and r['bare']['margin'] < 0.5  # the third order rings a straight six, and no shaft lives with that
    assert 250 < r['hz'][0] < 450  # where such shafts are
    assert r['margin'] >= 1 and 0.2 < r['damper']['kg'] < 3 and r['fitted']['worst']['degrees'] < 0.4 * worst['degrees']
    assert r['criticals'][0]['order'] == 3.0 and r['criticals'][0]['rpm'] == pytest.approx(20 * r['hz'][0])
    dead = twist.dead_cylinder(r)
    assert 0.5 < dead['reserve'] < 2.0
    text = '\n'.join(deliver.twisting(r))
    assert f'{r["damper"]["kg"]:.2f} kg on rubber' in text and '| 3 |' in text and 'Not worked out' in '\n'.join(deliver.twisting(None))


def test_more_loss_shakes_less_and_a_reserve_falls_with_torque(six):
    real, found = six
    shaft, strength = twist.Shaft(real.layout, found, 0, real.grade), parts.GRADES[real.grade].crank_strength
    low, high = (twist.run(shaft, strength, loss=x)['worst'] for x in (0.02, 0.055))
    assert low['torque'] > 2 * high['torque'] and low['reserve'] < high['reserve']
    torques = np.linspace(0, 1e4, 20)
    assert np.all(np.diff(twist.fillet_reserve(shaft.s, shaft.e['stroke'], strength, torques)) < 0)


def test_hondas_racing_engine_rings_where_honda_says():
    """Honda R&D Technical Review, F1 special: with the clutch on a shaft of its own, the third order rang the ten-cylinder shaft at high speed when the engine was dragged round; less so with 90 degrees between the banks than
    with 94; and a clutch right on the shaft took that speed under the 15,000 to 19,000 rpm in which the engine ran."""
    real = published.ENGINES[0]
    found = engine.judge(published._numbers(real, np.full((1, 9), 0.5)), real.layout, False, engine.Brief(grade='race', power=1.0, room=(9, 9, 9)), second=False, detail=True, cycles=4, trace=True)
    sized, e = found['sized'], found['chamber']
    J, k = (x[0] for x in twist.chain(real.layout, sized, e, 'race'))
    throws = J[1:-1].sum()
    light, heavy = (20 * twist.modes(np.append(J[:-1], x * throws), k)[0][0] for x in (0.3, 1.2))
    assert 15000 < light < 19500 and heavy < 15000
    shake = []
    for gap in (90, 94):
        shaft = twist.Shaft(Layout(2, 5, gap=gap), found, 0, 'race')
        shaft.gas = shaft.dead
        r = twist.swing(shaft.J, shaft.k * (1 + 1j * twist.LOSS), shaft.orders, np.array([60 * twist.modes(shaft.J, shaft.k)[0][0] / 3]), [shaft.push()])
        shake.append(r['by_order'][0, 0, 5].max())
    assert shake[1] > shake[0] > 0


@settings(max_examples=examples(6))
@given(st.integers(0, 10**6), st.sampled_from([Layout(1, 3), Layout(3, 5, gap=60), Layout(5, 2), Layout(2, 2, 2, gap=180), Layout(1, 4, 2, kind='opposed'), Layout(7, 1, kind='ring')]))
def test_any_engine_can_be_studied(seed, q):
    brief = engine.Brief()
    u = np.random.default_rng(seed).random((1, len(engine.OPEN[q.kind])))
    found = engine.judge(engine.decode(u, q, brief, True), q, True, brief, second=False, detail=True, cycles=3, trace=True)
    r = twist.study(q, found, 0, parts.GRADES[brief.grade])
    if q.kind == 'ring':
        assert r is None
        return
    assert r['hz'][0] == pytest.approx(float(found['sized']['twist_hz'][0])) and r['margin'] >= min(r['bare']['margin'], 1) and np.isfinite(r['fitted']['reserve']).all()
    assert (r['damper'] is None) == (r['bare']['margin'] >= 1 or r['margin'] == r['bare']['margin'])
