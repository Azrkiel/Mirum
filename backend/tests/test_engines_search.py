"""How engines grow, what a finalist has to stand, and what is saved of it: scene, page and solids."""
import functools
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evolution import log
from evolution.ladder import Ladder, Rules

from backend.engines import engine, evolve, prove, scene, search, waves
from backend.engines.layout import Layout
from tests.hypothesis_profiles import examples

BRIEF = engine.Brief(engines=0, fuel='any')
PAGE = Path(engine.__file__).with_name('engine.html')
KINDS = [Layout(2, 4, gap=90), Layout(3, 5, gap=60), Layout(2, 2, 2, gap=180), Layout(1, 4, 2), Layout(7, 1), Layout(5, 1, kind='ring'), Layout(4, 1, kind='ring'), Layout(1, 3, 2, kind='opposed')]


class Here:
    """A pool that does the work at once."""
    map = staticmethod(map)


@functools.lru_cache
def sample(q, u=0.5):
    b = engine.Brief(power=50e3)
    v = engine.decode(np.full((1, len(engine.OPEN[q.kind])), u), q, b, True)
    return v, b, engine.judge(v, q, True, b, fuel=0, cycles=2, detail=True)


# ---- growing

@settings(max_examples=examples(200))
@given(st.integers(0, 10**9), st.sampled_from([(0, 'any', 'any'), (1, 'natural', 'petrol'), (2, 'turbo', 'e85')]))
def test_every_idea_and_every_child_of_it_can_be_built(seed, wanted):
    b = engine.Brief(engines=wanted[0], air=wanted[1], fuel=wanted[2])
    rng = np.random.default_rng(seed)
    idea = search.random_idea(rng, b)
    young = search.child(rng, idea, b)
    for one in (idea, young):
        q = one.layout
        assert search.allowed(one, b) and 1 <= q.cylinders * one.engines <= search.MOST and one.words()
        assert wanted[0] in (0, one.engines) and (wanted[2] == 'any' or one.fuel == ('petrol', 'e85').index(wanted[2]))
        if wanted[1] == 'natural':
            assert not one.turbo and q.kind != 'opposed'
    assert young.layout.kind == idea.layout.kind


@settings(max_examples=examples(100))
@given(st.lists(st.floats(-5, 5), min_size=1, max_size=8))
def test_points_are_mirrored_into_the_cube(x):
    y = evolve.fold(np.array(x))
    assert np.all((y >= 0) & (y <= 1)) and evolve.fold(y) == pytest.approx(y)


def test_the_strategy_finds_a_bent_valley():
    """Rosenbrock's valley, a usual trial: its lowest point lies at the end of a curved floor."""
    walk = evolve.Evolution(np.full(4, 0.2), sigma=0.2, many=16, seed=3)
    for _ in range(260):
        x = walk.ask() * 2
        walk.tell(np.sum(100 * (x[:, 1:] - x[:, :-1] ** 2) ** 2 + (1 - x[:, :-1]) ** 2, axis=1))
    assert walk.best * 2 == pytest.approx(np.ones(4), abs=0.02) and walk.spread < 0.02


TINY = Rules(first=3, rung=2, most=2, eta=3, protect=1, heats=((2, 1.0),), window=2, pack=2, sigma=search.Engines.rules.sigma)


def test_a_search_betters_random_engines_and_ends_with_the_slow_method(monkeypatch, tmp_path):
    monkeypatch.setitem(search.EFFORT, 'tiny', dict(designs=2600, first=3, heats=TINY.heats, finalists=1, turns=1, slow=1, few=4))
    monkeypatch.setattr(waves, 'CELL', 0.09)  # coarse pipes: this is about the search
    told = []
    found = search.evolve(engine.Brief(power=100e3), effort='tiny', seed=4, pool=Here, say=told.append, rules=TINY, keep=tmp_path)
    best = [h['herd'][0]['value'] for h in found['history'][1:]]
    assert best == sorted(best, reverse=True)
    one = found['finalists'][0]
    assert len(one['steps']) == 2 and one['value'] == min(s['value'] for s in one['steps']) and 0 < one['burned'] <= 1
    assert told and json.dumps(found['history'])
    tried = found['history'][-1]['tried']
    assert len(tried) == len(found['ladder'].bag) and all(len(t['numbers']) == engine.width(q.kind.layout, engine.Brief()) and len(t['path']) == q.rounds for t, q in zip(tried, found['ladder'].bag))  # every idea is on record, also those that were parked
    assert found['history'][-1]['finalists'][0]['steps'][0]['value'] == one['steps'][0]['value']
    designs, ladder = log.read(tmp_path), found['ladder']
    assert len(designs['value']) == found['judged'] >= 2000 and set(designs['island']) == {q.number for q in ladder.bag}
    again = Ladder.read(tmp_path, search.Engines(engine.Brief(power=100e3)), budget=500)
    assert [(q.kind, q.value) for q in again.bag] == [(q.kind, q.value) for q in ladder.bag]


def test_engines_scored_together_get_the_numbers_that_they_get_alone():
    problem, rng = search.Engines(engine.Brief(power=100e3), many=12), np.random.default_rng(5)
    ideas = [search.random_idea(rng, problem.brief) for _ in range(5)] + [search.Idea(Layout(1, 4, 2, kind='opposed'), True, 0), search.Idea(Layout(3, 1, kind='ring'), False, 1)]
    tasks = [(idea, problem.random_points(idea, rng)[:5 + k], None) for k, idea in enumerate(ideas)]
    for task, one in zip(tasks, problem.score(tasks)):
        alone = problem.score([task])[0]
        assert np.array_equal(one.values, alone.values) and one.misses == alone.misses and one.goals == alone.goals
    with pytest.raises(IndexError):  # one that fails takes nobody else down with it, and nobody waits for it for ever
        problem.score([tasks[0], (ideas[1], np.zeros((3, 2)), None)])


# ---- proving

def test_the_range_of_real_engines_is_a_range():
    b = prove.band()
    assert set(b) >= {'power', 'mass', 'per_kg', 'hours'}
    for name, x in b.items():
        assert 0.4 < x['low'] < x['middle'] < x['high'] < 1.6
        assert x['engines'] >= (7 if name == 'hours' else 8)  # of the ten with published hours, seven have a planned rebuild; for the three road cars there is only a least life
    assert b['power']['middle'] < 1  # the model promises more than most real engines give, and says so


@pytest.mark.parametrize('q', [Layout(2, 4, gap=90), Layout(1, 4, 2, kind='opposed')])
def test_the_chamber_that_burns_is_the_chamber_that_was_asked_for(q):
    v, _, found = sample(q)
    e = found['chamber']
    clear = np.pi / 4 * e['bore'][0] ** 2 * e['stroke'][0] * (2 if q.kind == 'opposed' else 1) / (e['ratio'][0] - 1)
    assert prove.chamber_of(e, 0, q).volume() == pytest.approx(clear, rel=0.03)


# ---- where everything is

@settings(max_examples=examples(40))
@given(st.sampled_from(KINDS), st.floats(0, 720))
def test_a_piston_is_at_its_top_when_its_cylinder_fires_and_no_rod_changes_its_length(q, turned):
    """In a star only the master's piston is at its top exactly then. The others, hung on its flanges, come as high a few degrees off."""
    _, _, found = sample(q)
    there = scene.scene(q, found)
    each = 2 if q.kind == 'opposed' else 1
    assert len(there['cylinders']) == q.cylinders
    for n, c in enumerate(there['cylinders']):
        hangs = c.get('master', c['dir']) != c['dir']
        assert scene.pose(there, c['fires'])[n * each]['way'] < (0.02 if each == 2 or hangs else 1e-9) * there['size']['stroke']
        assert not hangs or min(scene.pose(there, c['fires'] + x)[n]['way'] for x in np.arange(-25, 25, 0.5)) == pytest.approx(0, abs=1e-6)
    for n, p in enumerate(scene.pose(there, turned)):
        c = there['cylinders'][n // each]
        assert np.linalg.norm(np.subtract(p['big'], p['small'])) == pytest.approx(c.get('link', there['size']['rod'])) and -1e-6 <= p['way'] <= there['size']['stroke'] * (1.08 if 'link' in c else 1 + 1e-9)


@pytest.mark.skipif(not shutil.which('node'), reason='needs node')
def test_the_page_works_out_the_same_places_and_the_same_curves(tmp_path):
    """The logic of the page, run by itself, against the same sums here."""
    text = PAGE.read_text(encoding='utf-8')
    logic = text.split('<script id="logic">')[1].split('</script>')[0]
    (tmp_path / 'logic.js').write_text(logic, encoding='utf-8')
    cases = []
    for q in KINDS:
        there = scene.scene(q, sample(q)[2])
        cases += [{'there': there, 'turned': t, 'want': scene.pose(there, t)} for t in (0.0, 101.0, 500.0)]
    tune = {'rpm': [1, 2], 'spark': [-4, 0, 4], 'mixture': [0, 10], 'power': [[[s + m, 2 * s] for m in (0, 10)] for s in (1, 2, 5)]}
    (tmp_path / 'cases.json').write_text(json.dumps({'cases': cases, 'tune': tune}), encoding='utf-8')
    (tmp_path / 'run.js').write_text('''const { pose, between, tuned } = require("./logic.js"), { cases, tune } = require("./cases.json");
const worst = Math.max(...cases.flatMap((c) => pose(c.there, c.turned).flatMap((p, k) => { const w = c.want[k]; return [p.way - w.way, ...p.big.map((v, i) => v - w.big[i]), ...p.small.map((v, i) => v - w.small[i])].map(Math.abs); })));
console.log(JSON.stringify([worst, between([1, 3, 9], 1.5), between([1, 3], 7), tuned(tune, 0, 0), tuned(tune, 2, 5)]));''', encoding='utf-8')
    said = json.loads(subprocess.run([shutil.which('node'), 'run.js'], cwd=tmp_path, capture_output=True, text=True, check=True, timeout=60).stdout)
    assert said[0] < 1e-12 and said[1:3] == [6, 3] and said[3] == [2, 4] and said[4] == pytest.approx([8.5, 7.0])


@pytest.mark.parametrize('q', [Layout(2, 2, gap=90), Layout(4, 1, gap=85), Layout(3, 1, kind='ring'), Layout(1, 2, 2, kind='opposed')])
def test_the_moving_parts_are_whole_and_pass_each_other(q, tmp_path):
    pytest.importorskip('cadquery')
    from backend.engines import solids
    _, _, found = sample(q)
    there = scene.scene(q, found)
    made, checks = solids.write(there, tmp_path / 'engine.step')
    assert all(c['passed'] for c in checks), checks
    assert (tmp_path / 'engine.step').stat().st_size > 10_000 and len({name for name, _ in made}) == len(made)
    s = there['size']
    bore = next(x for name, x in made if name == 'bore-1')
    long = s['clear'] + (s['stroke'] + s['skirt'] * 0.8 if q.kind != 'opposed' else 2 * s['stroke'] + s['skirt'])
    assert bore.Volume() / 1e9 == pytest.approx(np.pi / 4 * (s['barrel'] ** 2 - s['bore'] ** 2) * long, rel=1e-6)


@pytest.mark.parametrize('q', [Layout(2, 1, gap=100), Layout(5, 1, gap=70)])
def test_the_rule_for_room_is_what_the_solids_show(q):
    """The shortest rod that the search allows turns freely; one that it refuses by a centimetre does not."""
    pytest.importorskip('cadquery')
    from backend.engines import solids
    b = engine.Brief(power=100e3)
    u = np.full(len(engine.OPEN[q.kind]), 0.5)
    v = {k: np.repeat(x, 41) for k, x in engine.decode(u[None], q, b, True).items()}
    v['rod_ratio'] = np.linspace(1.2, 3.2, 41)
    found = engine.judge(v, q, True, b, fuel=0, cycles=2, detail=True)
    room = -found['misses']['shaft and rods pass bores and pistons']
    least = int(np.argmax(room >= 0))
    assert 0 < least and np.all(np.diff(room) > -1e-9)
    free = [solids.checks(scene.scene(q, found, k), [])[-1]['passed'] for k in (least, int(np.argmax(room >= -1)))]
    assert free == [True, False]
