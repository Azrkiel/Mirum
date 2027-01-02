"""A car for the track alone, round an engine that is drawn with every part, held against the quickest real ones."""
import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from cars import air, crash, drawn, flow, motor, rivals, road, suspension
from cars.car import ALONE, BEHIND, NAMES, SEATS, Built, decode, read
from cars.judge import judge
from cars.search import Brief, allowed, random_plan
from tests.made_engines import plan as with_engine

MIDDLE = decode(np.full(len(NAMES), 0.5))
PLAN = with_engine('w15')
ROOM = {'below': 0.150, 'above': 0.392, 'half': 0.318, 'ahead': 0.166, 'behind': 0.285, 'pocket': 0.152, 'turbos': (0.185, 0.480), 'turbos_low': 0.030, 'turbos_high': 0.255}
DRAWN = replace(PLAN, engine=motor.Engine('w15', {**PLAN.engine.card, 'drawn': ROOM}))


def test_one_seat_and_nothing_for_comfort_weigh_less_and_only_who_asks_gets_them():
    two, race, one = (Built(p, MIDDLE) for p in (PLAN, replace(PLAN, race=True), replace(PLAN, race=True, seats=ALONE)))
    assert two.mass > race.mass + 40 and race.mass > one.mass + 9
    assert not any('passenger' in b.name for b in one.room) and any('passenger' in b.name for b in two.room)
    assert ALONE not in SEATS and 'one seat' in one.plan.words() and 'for the track alone' in one.plan.words()
    assert read(one.record()).plan == one.plan
    rng, seen = np.random.default_rng(0), set()
    for _ in range(60):
        plan = random_plan(rng, Brief(race=True), [PLAN.engine])
        assert plan.race and not allowed(plan, Brief())
        seen.add(plan.seats)
        assert random_plan(rng, Brief(), [PLAN.engine]).seats in SEATS
    assert ALONE in seen


def test_a_drawn_engine_takes_the_room_it_really_has():
    plain, real = Built(PLAN, MIDDLE), Built(DRAWN, MIDDLE)
    a = real.at
    assert a['rear'] >= a['rear_engine'][1] + ROOM['behind'] + BEHIND - 1e-9 and a['rear'] >= plain.at['rear']
    assert a['rear_engine'][0] - a['tank'][1] >= 0.045 - 1e-9  # the pipes' way
    assert a['tank'][1] - a['tank'][0] > plain.at['tank'][1] - plain.at['tank'][0]  # a pocket costs the tank length
    assert any(b.name == 'turbochargers' for b in real.room) and not any(b.name == 'turbochargers' for b in plain.room)
    p = suspension.points(real, 'rear')
    past = a['rear_engine'][1] + ROOM['behind']
    assert min(p[k][0] for k in ('lower front', 'upper front', 'push low', 'push high')) > past + 0.029
    assert p['lower rear'][0] - p['lower front'][0] == pytest.approx(0.40)  # as wide a foot as ever


def test_cubes_and_ends_of_a_drawn_engine_come_back_as_they_went_in():
    rng = np.random.default_rng(1)
    cubes = np.unique(rng.integers(-20, 20, (300, 3)), axis=0)
    ends = {k: ((10.0 if 'left' in k else -10.0 if 'right' in k else 0.0, 0.0, 5.0), (0, 0, 1)) for k in drawn.ENDS}
    data = drawn.packed(cubes, ends)
    assert np.array_equal(drawn.middles(data), (cubes + 0.5) * drawn.CELL)
    for turn in ([[0, 0, 1], [1, 0, 0], [0, 1, 0]], [[0, 0, -1], [-1, 0, 0], [0, 1, 0]]):  # the clutch looks back, or forwards
        q = drawn.Placed(data, turn, (1000.0, 0, 300.0))
        assert q.end('gas left')[1] == pytest.approx(10) and q.end('air right')[1] == pytest.approx(-10)
        assert q.end('fuel', 4)[0] == pytest.approx(1000 + 9 * turn[0][2])
    with pytest.raises(ValueError, match='fuel'):
        drawn.packed(cubes, {k: v for k, v in ends.items() if k != 'fuel'})


def test_a_surface_touches_every_cube_it_runs_through():
    flat = np.array([[[0, 0, 5], [120, 0, 5], [120, 120, 5]], [[0, 0, 5], [120, 120, 5], [0, 120, 5]]], float)
    cubes = drawn.touched(flat, 12.0)
    inside = cubes[(cubes[:, :2] < 10).all(1)]
    assert len(np.unique(inside[:, :2], axis=0)) == 100 and set(cubes[:, 2]) == {0}


def test_the_air_goes_round_the_skirts_only_where_the_fan_runs(tmp_path):
    fan = Built(replace(PLAN, fan=True), MIDDLE)
    assert flow.skirted(fan) and not flow.skirted(fan, True) and not flow.skirted(Built(PLAN, MIDDLE))
    import trimesh
    block = trimesh.Trimesh(*flow.skirts(fan))
    assert block.is_watertight and block.volume > 0
    (x0, _, z0), (x1, _, z1) = block.bounds
    assert x1 - x0 == pytest.approx(fan.fan['long'] * 1e3) and z0 < 0 and z1 > MIDDLE['ride'] * 1e3
    assert [q.name for q in flow.pieces(fan, tmp_path)][-1] == 'skirts'
    says = {'drag': 0.4, 'front': 0.1, 'rear': 0.2}
    without, with_ = air.whole(fan, False, says), air.whole(fan, False, {**says, 'skirts': True})
    assert with_['front'] - without['front'] == pytest.approx(0.06) and with_['rear'] - without['rear'] == pytest.approx(0.12)


def test_marks_are_met_on_their_own_test_and_a_win_has_to_outlast_the_simulators_error():
    car = Built(PLAN, MIDDLE)
    q = judge(car, detail=True)
    run = q['runner']
    (t0, v0), (t1, v1) = (rivals.timed(run, rivals.FAR[k]) for k in ('1/4 mile', '1 mile'))
    assert t0 < t1 and v0 < v1
    assert rivals.timed(run, 402.3, ahead=rivals.FOOT)[0] < t0
    s, bend = road.ring()
    rows = rivals.against(run, tracks={'Spa': (s, bend)}, fast=q['quick'], rated=car.make.rated)
    assert len(rows) == len(rivals.MARKS)
    for row in rows:
        driven = row['test'] in (*rivals.FAR, 'Spa', '0-97 km/h', '0-400-0', 'top')
        assert (row['wins'] != 'not driven') == driven
        if driven:
            better = (lambda a, b: a < b) if row['unit'] == 's' else (lambda a, b: a > b)
            assert (row['wins'] == 'yes') == better(row['worst'], row['theirs']) and (row['wins'] != 'no') == better(row['ours'], row['theirs'])
    f1 = rivals.found(rivals.RACERS['Formula 1'], rivals.Mark('Spa', '', '', 0, 's'), tracks={'Spa': (s, bend)})
    assert f1 < q['lap']  # a race car is quicker round a track than a petrol car of random numbers


def test_the_load_at_top_speed_is_that_of_the_air_at_top_speed():
    fan = Built(replace(PLAN, fan=True, dam=True), MIDDLE)
    says = ({'drag': 0.5, 'front': -0.2, 'rear': 0.1, 'skirts': True}, {'drag': 0.4, 'front': 0.1, 'rear': 0.3})
    q = judge(fan, solved=says, detail=True)
    for v in (60.0, 140.0):
        front, rear = road.loads(q['quick'], v, 0.0, True)
        still = fan.mass * 9.81
        assert front == pytest.approx(still * fan.on_front + 0.6 * v**2 * q['fast']['front'], rel=1e-3) and rear == pytest.approx(still * (1 - fan.on_front) + 0.6 * v**2 * q['fast']['rear'], rel=1e-3)


def test_a_wall_under_the_nose_weighs_something_and_keeps_the_wind_out():
    import trimesh
    plain, walled = (Built(replace(PLAN, fan=True, dam=k), MIDDLE) for k in (False, True))
    assert walled.mass > plain.mass + 3 and 'wall under the nose' in walled.plan.words()
    a, b = (trimesh.Trimesh(*flow.skirts(c)) for c in (plain, walled))
    assert b.is_watertight and b.bounds[0][0] < 100 < a.bounds[0][0] and b.bounds[1][0] == pytest.approx(a.bounds[1][0], rel=0.02)
    x = np.linspace(0.06, walled.at['front'] + 0.5, 60)
    y, t = flow.dam(walled, x), walled.tyres[0]
    beside = np.abs(x - walled.at['front']) < t.outer / 2
    from cars.solids_inside import nose_wall
    drawn_ = {n: s for n, s, _ in nose_wall(walled)}
    assert len(drawn_) == 3 and all(q.isValid() and len(q.Solids()) == 1 for q in drawn_.values())
    for solid in drawn_.values():  # from just over the road as far as the skin, which rises to the sides of a nose, and nowhere through it
        at = np.array([v.toTuple() for v in solid.Vertices()]) / 1e3
        room = walled.under(at[:, 0], at[:, 1]) - at[:, 2]
        assert solid.BoundingBox().zmin > 3 and room.min() > -0.004 and (room < 0.006).sum() >= len(at) / 3
    assert (y[beside] < walled.tracks[0] / 2 - t.width / 2).all() and (y <= walled.shell().hull(x)['half']).all()


def test_air_that_runs_away_is_solved_once_more_on_other_cells(monkeypatch, tmp_path):
    from smooth import rans
    cells, car = [], Built(replace(PLAN, fan=True, dam=True), MIDDLE)

    def write(case, bits, *, cell, **more):
        case.mkdir(parents=True)
        cells.append(cell)

    def solve(case, cores):
        if len(cells) < runs:
            raise RuntimeError('solve stopped')
    monkeypatch.setattr(rans, 'write_case', write)
    monkeypatch.setattr(rans, 'solve', solve)
    monkeypatch.setattr(rans, 'read_forces', lambda case, names, speed: {n: {'drag_area': drag if len(cells) == 1 else 1.0, 'lift_area': -1.0, 'pitch_volume': 1.0, 'swing': 0.0, 'pressure_drag': 1.0, 'friction_drag': 0.0, 'along': []} for n in names})
    runs, drag = 2, 1.0
    assert flow.solve(car, tmp_path / 'a', cell=28.0, steps=10)['skirts'] and cells == [28.0, 27.0]
    for drag in (-30000.0, 30000.0):  # it came to an end, but at no car's drag
        runs = 0
        cells.clear()
        assert flow.solve(car, tmp_path / 'c', cell=28.0, steps=10)['drag'] > 0 and cells == [28.0, 27.0]
    runs = 9
    with pytest.raises(RuntimeError):
        flow.solve(car, tmp_path / 'b', cell=28.0, steps=10)


def test_a_saved_car_keeps_the_room_of_its_drawn_engine():
    car = Built(DRAWN, MIDDLE)
    again = read(json.loads(json.dumps(car.record())))
    assert again.at['rear'] == pytest.approx(car.at['rear'], abs=0.01) and [b.name for b in again.room] == [b.name for b in car.room]


def test_bad_days_and_rivals_come_with_the_scorecard():
    from cars import harsh
    car = Built(replace(PLAN, fan=True, race=True), MIDDLE)
    q = judge(car, detail=True)
    rows = {r['day']: r for r in harsh.days(car, q)}
    first = rows['as designed']
    assert first['lap'] == pytest.approx(q['lap'], rel=1e-6) and first['to_400_and_back'] == pytest.approx(q['back'], rel=1e-6)
    for day in ('a bad day', 'grip 20 % less', 'one of two fans stops', 'both fans stop', '100 kg heavier'):
        assert rows[day]['lap'] > first['lap'], day
    assert rows['both fans stop']['lap'] > rows['one of two fans stops']['lap']
    assert ('battery empty' in rows) == bool(q['runner'].battery)
    for r in harsh.in_a_bend(q['runner']):
        assert r['left_g'] < r['asked_g']
    assert all(any(line.startswith(f'| {day}') for line in harsh.table(list(rows.values()))) for day in rows)
    lines = rivals.table(rivals.against(q['runner'], fast=q['quick'], rated=car.make.rated))
    assert any('Top Fuel' in line for line in lines) and not any('Nordschleife' in line for line in lines)


def test_a_battery_under_the_knees_of_one_person_has_its_litres_and_stays_under_the_seat():
    from cars.electric import KNEES
    from cars.forms import plate
    from cars.solids_inside import _knees
    for litres in (8.0, KNEES):
        real = Built(replace(PLAN, race=True, seats=ALONE), MIDDLE)
        car = SimpleNamespace(at=real.at, plan=real.plan, tub=real.tub, v=real.v, pack={'litres': litres})
        halves = _knees(car)
        assert sum(plate(outline, abs(q - p), at=min(p, q)).Volume() for pieces in halves for outline, (p, q) in pieces) / 1e6 == pytest.approx(litres, rel=0.01)
        hip, floor, seat = car.at['hip'] * 1e3, car.at['floor'] * 1e3, ([-330, -150, 40], [125, 62, 40])
        for outline, across in (piece for pieces in halves for piece in pieces):
            x, z = np.array(outline).T - np.array([[hip], [floor]])
            assert x.min() + hip > car.at['feet'] * 1e3 + 75 and z.min() > 0
            assert (z[x >= -330] < np.interp(x[x >= -330], *seat) - 5).all()
            assert max(map(abs, across)) < car.tub['legs' if x.min() < -520 else 'half'] * 1e3 - 10  # inside the walls of the tub
        assert all(a > 0 > b for (_, (a, _)), (_, (b, _)) in zip(*halves))


def test_numbers_of_an_earlier_search_mean_the_same_car_after_its_ranges_moved():
    from cars.car import BEFORE, OPEN, encode, moved
    u = np.random.default_rng(3).random(len(NAMES))
    old = {r[0]: (lambda low, high, x: low + (high - low) * x)(*BEFORE.get(r[0], r[1:3]), x) for r, x in zip(OPEN, u)}
    now = decode(moved(u))
    assert now == pytest.approx(old) and moved(u, {}) == pytest.approx(u) and encode(now) == pytest.approx(moved(u))


def test_a_mesh_face_with_many_corners_is_read_as_one_row(tmp_path):
    from smooth import rans
    many = ' '.join(str(k) for k in range(11))
    file = tmp_path / 'faces'
    rows = ['4(1 2 3 4)', '\n11\n(\n' + many.replace(' ', '\n') + '\n)\n', '3(5 6 7)']  # as OpenFOAM writes them
    for order in ((0, 1, 2), (1, 0, 2), (0, 2, 1)):
        file.write_text('FoamFile\n{\n    object faces;\n}\n\n\n3\n(\n' + '\n'.join(rows[k] for k in order) + '\n)\n\n\n// ***\n', encoding='utf-8')
        right = [[[1, 2, 3, 4], list(range(11)), [5, 6, 7]][k] for k in order]
        assert rans._faces(file, 0, 3) == right and rans._faces(file, 1, 2) == right[1:]


def test_a_car_for_two_keeps_its_limits_with_both_aboard():
    alone = Built(replace(PLAN, race=True), MIDDLE)
    both = Built(replace(alone.plan, passenger=True), MIDDLE)
    two = both.laden
    assert two.mass == pytest.approx(both.mass + 75) and two.kerb == pytest.approx(both.kerb) and two.on_front > 0
    assert alone.mass < both.mass < alone.mass + 2 and both.crash['front_wall'] > alone.crash['front_wall'] and alone.centre[0] != two.centre[0]  # crash tubes that stop both
    assert all(crash.crash(two)[end]['cases'][1]['used'] <= 1 for end in ('front', 'rear'))
    for end, share in (('front', lambda c: c.on_front), ('rear', lambda c: 1 - c.on_front)):  # the same springs
        assert two.v[f'stiff_{end}'] ** 2 * two.mass * share(two) == pytest.approx(both.v[f'stiff_{end}'] ** 2 * both.mass * share(both))
    a, b = judge(alone, detail=True), judge(both, detail=True)
    assert b['lap'] == pytest.approx(a['lap'], rel=1e-3) and b['back'] == pytest.approx(a['back'], rel=2e-3) and 'laden' not in a
    assert b['laden']['lap'] > b['lap'] and b['laden']['back'] > b['back'] and b['bad'] >= a['bad'] and b['value'] >= a['value']
    assert b['misses']['front brakes, with a passenger'] > b['misses']['front brakes']
    assert not any('inside the skin, with' in name for name in b['misses'])  # what weight has no say in
    assert set(b['pieces']) > set(a['pieces'])
    assert read(both.record()).plan == both.plan
    made = [suspension.design(c, d) for c, d in ((alone, a), (both, b))]
    assert made[1]['front']['rods']['pushrod']['push'] > made[0]['front']['rods']['pushrod']['push']


def test_who_asks_for_a_passenger_never_gets_one_seat():
    rng, brief = np.random.default_rng(0), Brief(race=True, passenger=True)
    plans = [random_plan(rng, brief, [PLAN.engine]) for _ in range(40)]
    assert all(p.passenger and p.seats != ALONE and allowed(p, brief) and not allowed(p, Brief(race=True)) for p in plans)
    assert Built(replace(PLAN, race=True, seats=ALONE), MIDDLE).laden is None


def test_a_mesh_whose_last_cell_owns_no_face_is_read(tmp_path):
    """Three boxes in a row, numbered 0, 2, 1: box 2 lies between the others, and an outer face of its own would be the only one that it could own."""
    from smooth import rans
    points = np.array([[x, y, z] for x in range(4) for y in (0, 1) for z in (0, 1)], float)
    faces, owner, neighbour = [[4, 5, 7, 6], [8, 9, 11, 10], [0, 1, 3, 2], [12, 13, 15, 14]], np.array([0, 1, 0, 1]), [2, 2]
    (tmp_path / 'neighbour').write_text('2\n(\n' + '\n'.join(map(str, neighbour)) + '\n)\n')
    (tmp_path / 'faces').write_text(f'{len(faces)}\n(\n' + '\n'.join(f'{len(f)}({" ".join(map(str, f))})' for f in faces) + '\n)\n')
    middles, seen = rans._cell_middles(tmp_path, points, owner, {2})
    assert seen.tolist() == [2, 2, 2] and np.allclose(middles[2], (1.5, 0.5, 0.5))
