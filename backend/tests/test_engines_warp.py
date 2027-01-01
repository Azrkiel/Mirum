"""What the heat bends: the elements against closed answers, growth against measured pistons, and whole engines. Where the numbers come from is in docs/engines/bending.md."""
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.engines import deliver, engine, heat, parts, warp
from backend.engines.layout import Layout
from backend.engines.section import Section, mises
from tests.hypothesis_profiles import examples

E, A, NU = 70e9, 23e-6, 0.3


def block(wide, thick, cell=0.001, inner=0.0):
    return Section(np.ones((wide, thick), bool), cell, young=E, density=2700.0, poisson=NU, inner=inner)


def rest(m, strain):
    """Free of everything but a slide along its axis."""
    moved = m.rest(m.grow(strain), [1])
    return moved, m.stress(moved, strain)


@settings(max_examples=examples(20))
@given(st.integers(4, 15), st.integers(2, 8), st.floats(-50, 400), st.floats(0, 0.05))
def test_even_heat_makes_a_free_body_larger_and_nothing_else(wide, thick, warmer, inner):
    m = block(wide, thick, inner=inner)
    moved, stress = rest(m, A * warmer)
    assert moved[:, 0] == pytest.approx(A * warmer * m.r, abs=1e-12) and abs(stress).max() < 1e-6 * E * A * 100


@settings(max_examples=examples(20))
@given(st.integers(0, 10**6), st.integers(4, 12), st.integers(2, 8))
def test_nothing_pulls_on_a_free_body_so_its_stresses_cancel(seed, wide, thick):
    """Over a body that nothing holds, every direct stress adds up to nothing, whatever the heat and however unevenly stiff the metal."""
    u = np.random.default_rng(seed)
    hot = u.uniform(0, 300, (wide, thick))
    m = Section(np.ones((wide, thick), bool), 0.001, young=E * u.uniform(0.5, 1, (wide, thick)), density=2700.0, poisson=NU)
    _, stress = rest(m, A * hot)
    size = 2 * np.pi * (m.cells[0] + 0.5) * 0.001**3
    along, across = size @ stress[:, 1], size @ (stress[:, 0] + stress[:, 2])
    assert max(abs(along), abs(across)) < 0.02 * size @ abs(stress[:, :3]).sum(1)


@pytest.mark.parametrize('inner', [0.0, 0.02])
def test_a_disc_that_is_hot_inside(inner):
    """Timoshenko's disc and ring with any heat T(r), here one that falls off with the square of the radius."""
    m = block(40, 2, inner=inner)
    r, b = inner + (m.cells[0] + 0.5) * 0.001, inner + 0.040
    T = 100 * (1 - (r / b) ** 2)
    moved, stress = rest(m, A * (100 * (1 - ((inner + (np.arange(40) + 0.5) * 0.001) / b) ** 2))[:, None])

    def inside(x):
        return 100 * ((x**2 - inner**2) / 2 - (x**4 - inner**4) / 4 / b**2)
    whole = inside(b) / (b**2 - inner**2)
    out = A * E * (whole * (1 - inner**2 / r**2) - inside(r) / r**2)
    round_ = A * E * (whole * (1 + inner**2 / r**2) + inside(r) / r**2 - T)
    assert abs(stress[:, 0] - out).max() < 0.02 * abs(round_).max() and abs(stress[:, 2] - round_).max() < 0.02 * abs(round_).max()
    assert moved[m.near(r=b), 0] == pytest.approx(2 * A * inside(b) * b / (b**2 - inner**2), rel=1e-3)


def test_a_plate_that_is_hot_on_one_side_bows_or_is_stressed():
    wide, thick, hot = 40, 8, 100.0
    m = block(wide, thick)
    strain = A * np.broadcast_to(hot * (1 - (np.arange(thick) + 0.5) / thick), (wide, thick))
    moved, stress = rest(m, strain)
    top = m.near(z=0.0)
    bow = moved[top[m.r[top].argmax()], 1] - moved[top[0], 1]
    assert bow == pytest.approx(A * hot * 0.040**2 / 2 / 0.008, rel=0.03) and mises(stress).max() < 0.1 * E * A * hot  # free: a ball's cap without stress
    edge = m.near(r=0.040)
    held = m.stress(m.rest(m.grow(strain - strain.mean()), np.r_[2 * edge, 2 * edge + 1]), strain - strain.mean())
    middle = m.cells[0] < 15
    asked = E * A * hot / 2 / (1 - NU) * (1 - 1 / thick)  # in the middle of the first cell
    assert held[middle & (m.cells[1] == 0), 0] == pytest.approx(-asked, rel=0.03) and held[middle & (m.cells[1] == thick - 1), 2] == pytest.approx(asked, rel=0.03)


def test_the_formulas_for_the_heads_face_are_those_of_the_plate():
    d = warp.deck(0.1, 500.0, 420.0)
    more = warp.growth(500.0) - warp.growth(420.0)
    assert d['bow'] == pytest.approx(more * 0.05**2 / 2 / d['thick']) and d['stress'] == pytest.approx(warp.stiffness(460.0) * more / 2 / (1 - warp.POISSON))


def test_aluminium_grows_as_the_handbook_and_an_oven_say():
    assert [float(warp.growth(273.15 + C) / (C - 20)) * 1e6 for C in (100, 200, 300)] == pytest.approx([22.3, 23.2, 24.1])
    # forged pistons for a 77 mm bore, put in an oven by their maker: 0.007 in from 75 to 250 F, 0.008 in to 290 F, read to 0.0005 in
    start, *ends = (float(warp.growth((F - 32) / 1.8 + 273.15)) for F in (75, 250, 290))
    assert [(x - start) * 77 / 25.4 for x in ends] == pytest.approx([0.007, 0.008], abs=0.0005)


@settings(max_examples=examples(6))
@given(st.integers(0, 10**6), st.sampled_from([Layout(1, 3), Layout(3, 5, gap=60), Layout(1, 4, 2, kind='opposed'), Layout(7, 1, kind='ring')]))
def test_any_engine_can_be_asked_what_the_heat_bends(seed, q):
    brief = engine.Brief()
    u = np.random.default_rng(seed).random((1, len(engine.OPEN[q.kind])))
    found = engine.judge(engine.decode(u, q, brief, True), q, True, brief, second=False, detail=True, cycles=3, trace=True)
    bore, thick = (float(np.ravel(found[a][b])[0]) for a, b in (('chamber', 'bore'), ('metal', 'crown_thick')))
    T = heat.Piston(bore, thick, cell=0.001).solve(heat.Film(float(found['cycle']['film'][0]), float(found['cycle']['film_T'][0])))['T']
    r = warp.study(q, found, 0, parts.GRADES[brief.grade], T, 0.001)
    shape, a, i = r['shape'], r['plays']['aluminium'], r['plays']['iron']
    assert warp.growth(np.nanmin(T)) * bore / 2 < shape['out'].max() < 1.02 * warp.growth(np.nanmax(T)) * bore / 2  # about as far as its hottest metal; bending adds a little
    assert shape['out'].argmax() < 5 and shape['rise'][0] > shape['rise'][1] > 0 and shape['droop'] > 0
    assert i['land'] > a['land'] > a['skirt'] >= warp.FILM and ('head' in r) == (q.kind != 'opposed')
    hot = warp.play(shape, bore, 1e9, 400.0, iron=True)
    assert bore - hot + 2 * shape['out'] + warp.FILM == pytest.approx(np.minimum(bore * (1 + warp.bore_growth(400.0, True)), bore + 2 * shape['out'])), 'cold piston, grown, with its film fills the hot bore'
    assert len(deliver.bending(r)) == (13 if q.kind == 'opposed' else 15)
