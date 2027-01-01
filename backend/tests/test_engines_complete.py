"""An engine drawn with every part: the parts meet where they should at any angle of the shaft, their texts are good Reverie, and what they carry is worked out. The engines are made on the spot
and are no good engines."""
import math
from collections import Counter
from functools import lru_cache

import numpy as np
import pytest
from engines import engine
from engines.complete import cams, check, crank, drive, listing, loads, order, sizes, stock, whole
from engines.complete.mir import EYE, Group, at, frame, turn, turns
from engines.engine import OPEN, Brief
from engines.layout import Layout
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples

LAYOUTS = {'w6': (Layout(3, 2, gap=80), 0.45), 'w9': (Layout(3, 3, gap=80), 0.45), 'w12-75': (Layout(3, 4, gap=75), 0.3), 'w18-70': (Layout(3, 6, gap=70), 0.2)}
KG = {'piston_group': 0.35, 'rod_small': 0.10, 'rod_big': 0.20}


@lru_cache(None)
def drawn(key) -> whole.Engine:
    q, part = LAYOUTS[key]
    brief = Brief(power=6e5)
    found = engine.judge(engine.decode(np.full((1, len(OPEN[q.kind])), part), q, brief, True), q, True, brief, detail=True)
    return whole.Engine(sizes.Sizes(sizes.given(q, found, rpm_top=float(found['rpm'][0]) * 1.05)))


@lru_cache(None)
def standing(key) -> Group:
    return drawn(key).put(0.0)


# ---------------------------------------------------------------- the whole
@pytest.mark.parametrize('key', LAYOUTS)
def test_every_part_is_there_and_has_its_step(key):
    E, G = drawn(key), standing(key)
    count, n = Counter(p.name for _, p, _ in G.leaves()), E.S.n
    assert count['piston'] == count['rod'] == count['liner'] == count['injector'] == count['spark_plug_shell'] == n and count['valve_in'] == count['valve_ex'] == count['finger_in'] == 2 * n
    assert count['main_cap'] == E.S.rows + 1 and count['rod_screw'] == 2 * n and count['head_stud'] == count['nut_m12x1p25'] - count['main_stud'] == 6 * (E.S.rows + 1)
    steps = {order.step_of(path, p.name) for path, p, _ in G.leaves()}
    assert steps == set(range(len(order.STEPS)))


def test_a_screw_has_a_thread_to_go_into():
    G = standing('w6')
    by = Counter()
    for _, p, _ in G.leaves():
        if p.name.startswith('insert_m'):
            by[p.name.split('x')[0].removeprefix('insert_')] += 1
    assert by['m5'] and by['m6'] and by['m12'] == 6 * 3 + 2 * 3


def test_other_layouts_are_refused_in_words():
    g = dict(drawn('w6').S.g, layout={'kind': 'crank', 'shafts': 1, 'rows': 6, 'spokes': 2, 'gap': 180.0})
    with pytest.raises(ValueError, match='three banks'):
        sizes.Sizes(g)


def test_every_text_is_good_reverie():
    from engineering.language.semantic import compile_construction
    G = standing('w6')
    texts = {n: p.text() for n, p in G.parts().items()}
    assert len(texts) > 270
    for name in sorted(texts):
        out = compile_construction(texts[name].encode())
        assert out.ir.construction.steps, name


# ---------------------------------------------------------------- what moves
@settings(max_examples=examples(20), deadline=None)
@given(st.floats(0, 720), st.sampled_from(['w6', 'w12-75']))
def test_rods_hang_between_the_shaft_and_the_pistons(turned, key):
    E = drawn(key)
    S = E.S
    for j in range(S.rows):
        a = math.radians(90 - S.throws[j] - turned)
        pin = np.array([S.r * math.cos(a), S.r * math.sin(a)])
        for m in range(S.spokes):
            rod, piston = E.rod_frame(turned, j, m), E.piston_frame(turned, j, m)
            assert np.allclose(rod[:2, 3], pin, atol=1e-9)
            assert np.allclose((rod @ [0, S.rod, 0, 1])[:3], piston[:3, 3], atol=1e-6)


@settings(max_examples=examples(6), deadline=None)
@given(st.floats(0, 720), st.sampled_from(['in', 'ex']))
def test_the_cams_touch_the_pads_of_all_fingers_at_every_angle(turned, kind):
    E = drawn('w6')
    S = E.S
    leaves = list(E.put(turned).leaves())
    at_rest = cams.pad(S, kind)
    pivot = S.v[f'pivot_{kind}']
    for m in range(S.spokes):
        shaft = next(f for _, p, f in leaves if p.name == f'camshaft_{kind}_{m + 1}')
        side = S.inlet[m] if kind == 'in' else -S.inlet[m]
        points = cams.lobe(S, kind, 150, side)['points']
        a = math.radians(sizes.LEAN)
        points = np.array([(side * (s * math.sin(a) + t * math.cos(a)), s * math.cos(a) - t * math.sin(a)) for t, s in points])
        fingers = [f for path, p, f in leaves if p.name == f'finger_{kind}' and path[1] == f'bank_{m + 1}']
        assert len(fingers) == 2 * S.rows
        for k, f in enumerate(fingers):
            middle = (np.linalg.inv(shaft) @ f @ [at_rest[0] - pivot[0], at_rest[1] - pivot[1], 0, 1])[:2]
            lobe = points @ turn('Z', cams.cam_turned(S, kind, S.fires_at(k // 2, m)))[:2, :2].T
            assert abs(np.linalg.norm(lobe - middle, axis=1).min() - S.pad_r) < 0.02


def test_the_gears_turn_the_cams_at_half_speed():
    T = drawn('w6').T
    assert T.z1 / T.za * T.zb / T.zi * T.zi / T.zc == pytest.approx(0.5)
    for m, _, c, _ in T.cams:
        assert np.linalg.norm(T.idlers[m][0] - c) == pytest.approx(drive.M / 2 * (T.zi + T.zc))
        assert np.linalg.norm(T.idlers[m][0] - T.pairs[m][0]) == pytest.approx(drive.M / 2 * (T.zi + T.zb))


# ---------------------------------------------------------------- the collision check
def brick(size=10.0):
    c = np.array([(x, y, z) for x in (0, size) for y in (0, size) for z in (0, size)], float)
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return check.Kind('brick', c, np.array(f), 1.0)


@settings(max_examples=examples(20), deadline=None)
@given(st.floats(-3, 3), st.floats(0, 360))
def test_the_check_finds_how_deep_two_bricks_lie_in_each_other(deep, turned):
    X = check.Check({'brick': brick()})
    a = turn('Z', turned)
    hit = X.pair('brick', a, 'brick', a @ at(10.0 - deep, 1.3, 1.7), room=5.0)
    assert hit.depth == pytest.approx(deep, abs=0.03)


def test_the_check_says_which_things_come_near():
    boxes = np.array([[0, 0, 0, 1, 1, 1], [0.9, 0, 0, 2, 1, 1], [5, 5, 5, 6, 6, 6]], float)
    assert [tuple(p) for p in check.near(boxes)] == [(0, 1)]


# ---------------------------------------------------------------- loads and lists
def test_what_the_parts_carry():
    E = drawn('w6')
    table = loads.strength(E.S, KG, E.T, E.turbo, E.fuel_pump, E.oil_pump)
    assert len(table) > 20 and all(r['reserve'] > 0 and r['how'] for r in table)
    worse = sizes.Sizes(dict(E.S.g, p_max=E.S.p_max * 6))
    first, second = (next(r for r in t if r['part'] == 'head_stud')['reserve'] for t in (table, loads.strength(worse, KG)))
    assert second == pytest.approx(first / 6)


def test_the_gas_gives_the_torque_that_the_search_found():
    S = drawn('w6').S
    assert loads.shaft(S, KG, S.rpm)['through'][-1].mean() == pytest.approx(S.torque * 1.12, rel=0.03)


def test_the_list_counts_every_piece(tmp_path):
    G = standing('w6')
    total = listing.write(listing.rows(G, lambda p: 1000.0), tmp_path)
    assert total['pieces'] == sum(1 for _ in G.leaves()) == sum(total['pieces_made'].values()) and total['kinds'] == len(G.parts())
    assert (tmp_path / 'parts-list.csv').read_text().count('\n') > 270


# ---------------------------------------------------------------- the writer
@settings(max_examples=examples(60))
@given(st.tuples(*[st.floats(-1, 1)] * 3).filter(lambda v: np.linalg.norm(v) > 0.1), st.tuples(*[st.floats(-1, 1)] * 3))
def test_three_turns_make_any_frame(way, side):
    if np.linalg.norm(np.cross(way, side)) < 0.05:
        side = None
    f = frame((1, 2, 3), way, side)
    made = EYE
    for axis, angle in turns(f):
        made = turn(axis, angle) @ made
    assert np.allclose(made[:3, :3], f[:3, :3], atol=1e-9) and np.linalg.det(f) == pytest.approx(1)


def test_parts_that_the_kernel_builds():
    pytest.importorskip('OCP')
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters import _occt_construct_worker as worker
    from engineering.program.ir_v0_2 import canonical_ir_bytes
    import json
    S = drawn('w6').S
    screw = stock.cap_screw(6, 16)
    for part, least, most in ((screw, 500, 900), (crank.wrist_pin(S), 5e3, 4e4), (cams.valve(S, 'in'), 1.5e3, 9e3), (cams.finger_part(S, 'ex'), 1e3, 5e3), (crank.rod_cap(S), 3e3, 4e4)):
        ir = json.loads(canonical_ir_bytes(compile_construction(part.text().encode()).ir))
        shapes, _ = worker.build(ir)
        found = worker.measure(shapes[ir['output']])
        assert found['solids'] == 1 and least < worker._volume(shapes[ir['output']]) < most, part.name
