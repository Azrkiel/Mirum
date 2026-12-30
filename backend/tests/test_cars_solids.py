"""The car as solids: every part whole, in its place, and none inside another; pipes and wires that find their way."""
import json
from pathlib import Path

import numpy as np
import pytest
from cars import fits, forms, motor, route, solids_power
from cars.car import NAMES, Built, Plan, decode, read
from cars.judge import gears
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples

SAVED = Path(__file__).with_name('data') / 'car.json'
MIDDLE = Built(Plan('star-of-12'), decode(np.full(len(NAMES), 0.5)))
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


@pytest.mark.parametrize('key', sorted(motor.cards()))
def test_every_engine_has_a_block_with_heads_and_pipes_in_the_room_it_asks_for(key):
    card = motor.cards()[key]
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
    parts, _ = solids_power.engine(motor.cards()['star-of-12'], 35.0)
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


def test_the_saved_car_has_a_shell_that_holds_it():
    car = read(json.loads(SAVED.read_text(encoding='utf-8')))
    room = route.Room(car)
    assert 0.05 < 1 - room.out.mean() < 0.95
    for b in car.room:
        p = b.corners().mean(axis=0) * 1e3
        assert room.deep(p[None])[0] < 1, b.name
