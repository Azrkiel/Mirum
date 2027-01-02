"""The car as solids: every part whole, in its place, and none inside another; pipes and wires that find their way."""
from dataclasses import replace

import numpy as np
import pytest
from cars import fits, forms, judge, listing, route, solids_power
from cars.deliver import GROUPS
from cars.car import NAMES, Built, decode
from cars.judge import gears
from cars.solids_body import shutters
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import LAYOUTS, made, plan

MIDDLE = Built(plan('star-of-12'), decode(np.full(len(NAMES), 0.5)))
POINT = st.tuples(*[st.floats(-300, 300)] * 3).map(np.array)


@settings(max_examples=examples(25))
@given(st.lists(POINT, min_size=2, max_size=5), st.floats(2, 20))
def test_a_bent_bar_is_whole_and_no_heavier_than_its_straight_runs(points, radius):
    far = [points[0]] + [q for p, q in zip(points, points[1:]) if np.linalg.norm(q - p) > 6 * radius]
    if len(far) < 2 or any(np.linalg.norm(b - a) < 6 * radius for a, b in zip(far, far[1:])):
        return
    for a, b, c in zip(far, far[1:], far[2:]):
        u, w = (a - b) / np.linalg.norm(a - b), (c - b) / np.linalg.norm(c - b)
        if u @ w > 0.3:  # doubles back on itself
            return
    shape = forms.bent(far, radius, 2.5 * radius)
    long = sum(np.linalg.norm(b - a) for a, b in zip(far, far[1:]))
    assert shape.isValid() and len(shape.Solids()) == 1
    assert 0.6 * np.pi * radius**2 * long < shape.Volume() < 1.02 * np.pi * radius**2 * long


@settings(max_examples=examples(12))
@given(st.integers(0, 10**6), st.floats(4, 25))
def test_a_pipe_goes_round_what_is_in_its_way(seed, radius):
    rng = np.random.default_rng(seed)
    room = route.Room(MIDDLE)
    a = MIDDLE.at
    start, end = np.array([a['hip'] * 1e3, -200.0, a['floor'] * 1e3 + 120]), np.array([a['hip'] * 1e3 + 500, 200.0, a['floor'] * 1e3 + 120])
    wall = forms.box((a['hip'] * 1e3 + 200, a['hip'] * 1e3 + 230), (-300, rng.uniform(-50, 330)), (0, a['floor'] * 1e3 + rng.uniform(150, 260)))
    room.mark(wall)
    way = room.route(start, end, radius)
    assert way is not None
    assert np.allclose(way[0], start) and np.allclose(way[-1], end)
    shared = forms.bent(way, radius * 0.95, 2 * radius).intersect(wall)
    assert (shared.Volume() if shared.Solids() else 0) < 0.15 * np.pi * radius**2 * 30


def test_a_thing_settles_where_nothing_is():
    room = route.Room(MIDDLE)
    near = np.array([MIDDLE.at['hip'] * 1e3, 0.0, MIDDLE.at['floor'] * 1e3 + 150])
    first = room.settle((200, 200, 100), near)
    block = forms.box(*zip(first - (100, 100, 50), first + (100, 100, 50)))
    room.mark(block)
    second = room.settle((200, 200, 100), near)
    assert (np.abs(second - first) >= np.array([200, 200, 100]) - 1e-6).any()
    assert room.settle((9000, 100, 100), near) is None


def test_a_loom_carries_every_wire_from_the_box_to_its_end():
    room = route.Room(MIDDLE)
    a, z = MIDDLE.at, MIDDLE.at['floor'] * 1e3 + 100
    ends = [np.array([a['hip'] * 1e3 + dx, dy, z + 60]) for dx, dy in ((-300, 100), (300, 100), (300, -200))]
    runs, lost = room.tree((a['hip'] * 1e3, 0, z), ends, [5.0, 7.0, 11.0])
    assert not lost
    assert sum(area for points, area, _ in runs if np.allclose(points[0], (a['hip'] * 1e3, 0, z))) == pytest.approx(23.0)
    for e in ends:
        assert any(np.allclose(points[-1], e) for points, _, _ in runs)


@settings(max_examples=examples(8))
@given(st.integers(0, 10**6))
def test_a_loom_goes_round_a_box_where_only_some_of_its_wires_end(seed):
    rng = np.random.default_rng(seed)
    room = route.Room(MIDDLE)
    x, z = MIDDLE.at['hip'] * 1e3, MIDDLE.at['floor'] * 1e3 + 130
    half = rng.uniform(35, 55, 3)
    box = forms.box(*zip(np.array([x, 0, z]) - half, np.array([x, 0, z]) + half))
    room.mark(box)
    runs, lost = room.tree((x - 300, 0, z), [(x, 0, z), (x + 300, rng.uniform(-20, 20), z)], [5.0, 7.0])
    assert not lost
    for points, _, count in runs:
        way = np.concatenate([np.linspace(p, q, 200) for p, q in zip(points, points[1:])])
        inside = (np.abs(way - (x, 0, z)) < half - 20).all(axis=1)  # deeper than one cube
        assert not inside.any() or np.allclose(points[-1], (x, 0, z))


@settings(max_examples=examples(200))
@given(POINT, POINT, st.floats(1, 8))
def test_a_wire_ends_at_the_wall_of_its_box_and_never_runs_through_it(start, plug, radius):
    from cars.solids_inside import _outside
    lo, hi = np.array([-60.0, -40, -30]), np.array([60.0, 40, 30])
    if np.all(start > lo) and np.all(start < hi):
        return
    plug = np.clip(plug, 0.97 * lo, 0.97 * hi)
    way = _outside([start, plug], [(lo, hi)], radius)
    inside = [q for q in np.linspace(way[0], way[-1], 200) if np.all(q > lo + 1e-6) and np.all(q < hi - 1e-6)]
    assert np.allclose(way[0], start) and len(inside) / 200 * np.linalg.norm(way[-1] - way[0]) < 3 * radius + 8
    assert np.linalg.norm(way[-1] - start) <= np.linalg.norm(plug - start) + 1e-6
    back = _outside([plug, start], [(lo, hi)], radius)
    assert np.allclose(back[0], way[-1]) and np.allclose(back[-1], start)


def test_crash_tubes_are_drawn_with_the_walls_that_the_crash_asks_for():
    from cars.solids_tub import frames
    a, c = MIDDLE.at, MIDDLE.crash
    parts = {n: s for n, s, _ in frames(MIDDLE, route.Room(MIDDLE), {'start': a['gearbox'][0] * 1e3, 'far': a['gearbox'][1] * 1e3, 'low': 150.0, 'high': 450.0})}
    for end in ('front', 'rear'):
        tube = parts[f'{end} crash tube, left']
        assert tube.Volume() / tube.BoundingBox().xlen * 1550 / 1e6 == pytest.approx(c[f'{end}_kg'] / 2 / c[f'{end}_long'], rel=0.06)  # kg per metre


@pytest.mark.parametrize('key', sorted(LAYOUTS))
def test_every_engine_has_a_block_with_heads_and_pipes_in_the_room_it_asks_for(key):
    card = made(key).card
    parts, ports = solids_power.engine(card)
    names = [n for n, _, _ in parts]
    bad = [n for n, s, _ in parts if not s.isValid() or len(s.Solids()) != 1 or s.Volume() <= 0]
    assert not bad
    assert 'engine block' in names and sum(n.startswith('piston-') and 'pin' not in n for n in names) == card['cylinders']
    assert {k for k, _, _ in ports} == {'in', 'ex'}
    block = [s for n, s, _ in parts if n.startswith(('engine block', 'cylinder head', 'cam cover'))]
    size = [max(getattr(s.BoundingBox(), f'{k}max') for s in block) - min(getattr(s.BoundingBox(), f'{k}min') for s in block) for k in 'xy']
    assert size[0] < card['width'] * 1e3 * 1.12 + 25 and size[1] < card['tall'] * 1e3 * 1.25 + 60


def test_pistons_run_in_their_bores_and_not_in_the_block():
    parts, _ = solids_power.engine(made('star-of-12').card, 35.0)
    by = {n: s for n, s, _ in parts}
    moving = [n for n in by if n.startswith(('piston-', 'rod-', 'crankshaft'))]
    for n in moving[:9] + ['crankshaft']:
        shared = by[n].intersect(by['engine block'])
        assert (shared.Volume() if shared.Solids() else 0) < 60, n


def test_the_gears_have_the_ratios_that_were_asked_for():
    wanted = gears(MIDDLE)
    parts, info = solids_power.gearbox(MIDDLE, wanted)
    assert [p * info['final'] for p in info['pairs']] == pytest.approx(list(wanted))
    names = [n for n, _, _ in parts]
    assert sum(n.startswith('gear ') for n in names) == len(wanted) and 'gearbox housing' in names
    assert all(s.isValid() and len(s.Solids()) == 1 for _, s, _ in parts)


def test_the_engine_has_rings_springs_and_injectors_and_the_list_counts_them():
    solids, _ = solids_power.engine(made('v6').card)
    parts = [(f'engine, {n}', s, c) for n, s, c in solids]
    listed = listing.rows(parts)
    assert sum(r['count'] for r in listed) == len(parts) and all(r['group'] in GROUPS and r['material'] for r in listed)
    count = {r['part']: r['count'] for r in listed}
    assert (count['engine, piston'], count['engine, valve spring'], count['engine, valve'], count['engine, injector'], count['engine, spark plug with coil']) == (6, 24, 24, 6, 6)
    assert [count[f'engine, piston ring {k}'] for k in (1, 2, 3)] == [6, 6, 6]
    assert not fits.clashes(parts, {}, least=20.0)
    text = listing.text(listed)
    assert 'What a real car has beside that' in text and f'{len(parts)} parts of' in text


@settings(max_examples=examples(200))
@given(st.sampled_from(['front', 'rear']), st.sampled_from(['left', 'right']), st.integers(1, 99), st.integers(1, 99))
def test_equal_parts_are_one_line_and_different_ones_are_not(end, side, a, b):
    kind = listing.kind
    assert kind(f'{end} {side} tyre') == f'{end} tyre' and kind(f'engine, valve {a}, bank {b}') == 'engine, valve' != kind(f'engine, valve spring {a}, bank {b}')
    assert kind(f'engine, piston-{a}') != kind(f'engine, piston-pin-{a}') and kind(f'engine, piston ring 2 of piston {a}') == 'engine, piston ring 2'
    assert kind(f'fuse {a}, {b} A, headlamps') == f'fuse, {b} A, headlamps'
    assert listing.material('floor and diffuser', 'carbon')[0] == 'carbon fibre' and listing.how('floor and diffuser') == 'designed'  # 'diffuser' has a fuse in it
    assert all(kind(kind(n)) == kind(n) for n in (f'{end} {side} tyre', f'engine, rod-{a}', f'wiring loom {a}, {b} circuits', f'grille, side {side}, bar {a}'))


def test_two_things_in_one_place_are_found():
    a, b, c = forms.box((0, 50), (0, 50), (0, 50)), forms.box((25, 90), (0, 50), (0, 50)), forms.box((200, 250), (0, 50), (0, 50))
    met = fits.clashes([('oil tank', a, 'metal'), ('silencer', b, 'hot'), ('starter', c, 'metal')], {})
    assert [q['parts'] for q in met] == [('oil tank', 'silencer')] and met[0]['mm3'] == 25 * 50 * 50


def test_a_small_thing_hidden_in_a_large_one_is_found_and_neighbours_are_not():
    big, small, beside = forms.box((0, 200), (0, 200), (0, 200)), forms.box((80, 120), (80, 120), (80, 120)), forms.box((200.2, 300), (0, 200), (0, 200))
    met = fits.clashes([('silencer', big, 'hot'), ('starter', small, 'metal'), ('oil tank', beside, 'metal')], {})
    assert [set(q['parts']) for q in met] == [{'silencer', 'starter'}] and met[0]['mm3'] == 40**3


@settings(max_examples=examples(20))
@given(st.integers(30, 400), st.integers(30, 300), st.integers(30, 300))
def test_the_inside_of_a_thing_is_taken_too(long, wide, high):
    room = route.Room(MIDDLE)
    at = np.array([MIDDLE.at['hip'] * 1e3, 0.0, MIDDLE.at['floor'] * 1e3 + 250])
    room.mark(forms.box(*zip(at - np.array([long, wide, high]) / 2, at + np.array([long, wide, high]) / 2)))
    inside = at + (np.random.default_rng(0).random((60, 3)) - 0.5) * (long - 1, wide - 1, high - 1)
    k = room.index(inside)
    assert room.full[k[:, 0], k[:, 1], k[:, 2]].all()


def test_a_shell_holds_what_is_in_the_car():
    car = Built(plan('flat-12', 'front', 'side'), decode(np.full(len(NAMES), 0.5)))
    room = route.Room(car)
    assert 0.05 < 1 - room.out.mean() < 0.95
    for b in car.room:
        p = b.corners().mean(axis=0) * 1e3
        assert room.deep(p[None])[0] < 1, b.name


def test_a_small_cooler_finds_its_place_as_large_ones_do():
    from types import SimpleNamespace

    from cars.solids_tub import cooler, pack
    room = SimpleNamespace(car=SimpleNamespace(v={'ride': 0.05}), fits=lambda points: True, deep=lambda points: np.abs(points[:, 1]) / 800)
    for area in (0.012, 0.03, 0.05, 0.3):
        spot = pack(room, area, 40, 31, (1500, 2500))
        assert spot['long'] * spot['high'] == pytest.approx(area * 1e6) and np.abs(spot['corners'][:, 1]).max() < 800  # and stays off the skin
        solid = cooler(spot)
        assert solid.isValid() and len(solid.Solids()) == 1


def test_the_skin_is_whole_over_wheels_that_turn_and_rise_and_a_gap_beside_them_is_found():
    from cars.solids_body import arch, skins
    wide = Built(MIDDLE.plan, {**MIDDLE.v, 'front_in': 0.14, 'rear_in': 0.12, 'fender_front': 0.10, 'fender_rear': 0.10, 'brake_air': 0.06})
    outer, inner = skins(wide, 81, 61)
    skin = outer.cut(inner)
    drums = [q for end in ('front', 'rear') for a in (arch(wide, end),) for q in (a, forms.mirrored(a))]
    whole = skin.cut(*drums)
    assert fits.holes(wide, [('body', whole, 'paint')]) == [] and fits.rubs(wide, [('body', whole, 'paint')]) == []
    x, r, y = wide.at['front'] * 1e3, (wide.tyres[0].outer / 2 + 0.25) * 1e3, (wide.tracks[0] - wide.tyres[0].width) / 2 * 1e3
    gap = forms.box((x - 100, x + 100), (y - 100, y + 20), (r, 3 * r))  # a skin cut open beside the tyre, as it once was
    found = fits.holes(wide, [('body', whole.cut(gap), 'paint')])
    assert found and all(abs(q[0] - x) < 115 and y - 115 < q[1] < y + 35 for q in found)
    slats = shutters(wide, outer)
    assert len(slats) >= 6 and all(s.isValid() and len(s.Solids()) == 1 for _, s, _ in slats)


def test_a_wheel_that_has_no_room_to_turn_is_seen_before_anything_is_drawn():
    large = {**MIDDLE.v, 'front_tyre': 0.40, 'front_wheel': 0.74, 'rear_tyre': 0.40, 'rear_wheel': 0.78}
    tight, wide = (judge._inside(Built(MIDDLE.plan, {**large, **{k: share * v for k, v in (('front_in', 0.10), ('rear_in', 0.10), ('fender_front', 0.06), ('fender_rear', 0.06))}})) for share in (0, 1))
    assert all(tight[end] > max(wide[end], 0.0) + 0.02 for end in ('front tyres', 'rear tyres')) and wide['rear tyres'] < 0
    t = MIDDLE.tyres[0]
    still, turned = (judge.swept(1.0, t, 0.8, lock) for lock in (0.0, 28.0))
    assert turned[:, 1].min() < still[:, 1].min() - 0.05 and turned[:, 2].max() == pytest.approx(still[:, 2].max())
    assert still[:, 2].max() == pytest.approx(t.outer + 0.050 + 0.011, abs=1e-3)


def test_the_wall_under_the_nose_reaches_the_skin_and_one_that_ends_short_is_found():
    from cars import flow
    from cars.air import walled, whole
    from cars.solids_inside import nose_wall
    car = Built(replace(MIDDLE.plan, fan=True, dam=True, race=True), {**MIDDLE.v, 'lip': 0.05, 'flap': 0.3})
    wall = nose_wall(car)
    assert all(s.isValid() and len(s.Solids()) == 1 for _, s, _ in wall)
    at, half = np.array([0.1, 0.3, 0.6]), flow.dam(car, np.array([0.1, 0.3, 0.6]))
    assert (car.under(at, half) > car.floor_at(at) + 0.01).all() and np.allclose(car.shell().depth(at, half, car.under(at, half)), 1, atol=0.03)
    found = [q for q in fits.leaks(car, wall) if q[0] != 'nothing there']
    assert found == [] and [q[0] for q in fits.leaks(car, wall)] == ['nothing there']  # the skirts are not among these parts
    high = forms.box((-10, 500), (-3000, 3000), (float(car.floor_at(0.3)) * 1e3 - 2, 900))
    short = [(n, s.cut(high), c) for n, s, c in wall]
    assert any(n == 'wall under the nose, left' and g > 30 for n, _, g in fits.leaks(car, short))
    block = flow.skirts(car)[0].reshape(-1, 4, 3)[:, 2] / 1e3  # what the air is solved round ends inside the body as well
    under = car.under(block[:, 0], block[:, 1])
    assert (block[:, 2] >= under + 0.01).all()
    assert walled(car) and whole(car)['parts']['flaps'] == 0 and whole(replace(car, plan=replace(car.plan, dam=False)))['parts']['flaps'] > 0
