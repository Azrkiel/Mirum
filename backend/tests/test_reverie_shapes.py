"""Reverie 0.10: threads, tilts, tubes, sets and free curves, in the language and (where OCP is there) in the kernel."""
from __future__ import annotations

import hashlib
import json
import math
from fractions import Fraction

import pytest
from hypothesis import assume, example, given, settings, strategies as st
from tests.hypothesis_profiles import examples

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.kinds import describe
from engineering.language.semantic import compile_construction
from engineering.language.units import compile_units
from engineering.program import construct_geometry as G
from engineering.program.adapters.occt import construct_supports
from engineering.program.certificate import certificate
from engineering.program.source_map import source_map
from tests.reverie_shape_cases import BAR, BOX, cases, coil, move, path, pipe, source

CASES = cases()
WHAT = ('move', 'coil', 'pipe', 'group', 'curve', 'loop')


def record(ir_bytes: bytes) -> dict:
    """A record without the places in its text."""
    def bare(v):
        if isinstance(v, dict):
            return {k: bare(x) for k, x in v.items() if k not in ('span', 'provenance')}
        return [bare(x) for x in v] if isinstance(v, list) else v
    return bare(json.loads(ir_bytes))


def test_there_are_ten_right_and_ten_wrong_examples_of_each():
    for what in WHAT:
        for right in (True, False):
            assert sum(c[0] == what and (c[3] == 'ok') is right for c in CASES) >= 10, (what, right)


@pytest.mark.parametrize('case', [c for c in CASES if c[3] == 'ok'], ids=lambda c: c[1])
def test_a_right_example_compiles_and_the_rechecker_gets_the_same(case):
    text = source(case[2])
    made, spots = compile_construction(text), source_map(text)
    said = mirum_recheck.recheck(spots, ir_bytes=made.ir_bytes, source=text, certificate=certificate(made, spots))
    assert said['agree'], said['differences']
    assert made.ir.registry_version == 'mirum_operation_registry_v0_11' and made.compiler_version == 'mirum_mel_compiler_v0_10'
    assert construct_supports(made.ir, 'occt').supported
    assert not construct_supports(made.ir, 'mirum-native').supported  # Morpheus says no rather than something else
    again = format_source(text)
    assert format_source(again.encode()) == again
    assert record(compile_construction(again.encode()).ir_bytes) == record(made.ir_bytes)


@pytest.mark.parametrize('case', [c for c in CASES if c[3] != 'ok'], ids=lambda c: c[1])
def test_a_wrong_example_is_refused_where_it_is_wrong(case):
    text = source(case[2])
    with pytest.raises(ReverieError) as err:
        compile_construction(text)
    d = err.value.diagnostic
    assert d.code == case[3] and text[d.span.start.offset:].decode().startswith(case[4]), (d.code, d.message, text[d.span.start.offset:][:40])
    said = mirum_recheck.recheck(source_map(text), compiler_code=d.code)
    assert said['decision']['rechecker'] == 'refused' and said['decision']['rechecker_code'] == d.code
    s = d.span
    assert {k: said['decision']['rechecker_span'][k] for k in ('line', 'column', 'end_line', 'end_column')} == {
        'line': s.start.line, 'column': s.start.column, 'end_line': s.end.line, 'end_column': s.end.column}


@pytest.mark.parametrize('body', [move(), coil(), pipe(), 'group g { solids = [bar, box]; }', path('["loop", [5 mm, 0 mm], [0 mm, 5 mm], [-5 mm, 0 mm], [0 mm, -5 mm]]')])
def test_the_older_versions_know_none_of_it(body):
    with pytest.raises(ReverieError) as err:
        compile_construction(source(BAR + BOX + body, '0.5'))
    assert err.value.diagnostic.code in ('MEL-C002', 'MEL-C016')


def test_a_text_without_anything_new_makes_the_same_steps_as_in_0_5():
    text = BAR + 'fillet f { target = bar; edges = bar.end_edges; radius = 1 mm; }'
    old, new = (json.loads(compile_construction(source(text, v)).ir_bytes)['construction']['steps'] for v in ('0.5', '0.10'))
    assert [{**s, 'operation_version': None} for s in old] == [{**s, 'operation_version': None} for s in new]
    assert [s['operation_version'] for s in new] == ['0.10.0', '0.2.0', '0.2.0']


def test_a_solid_stays_at_0_7():
    with pytest.raises(ReverieError) as err:
        compile_construction(b'language mirum "0.10";\nsolid a { file = sha256:' + b'0' * 64 + b'; }')
    assert err.value.diagnostic.code == 'MEL-C040'


PART = b'''language mirum "0.10";
part peg
  export top = m.end_cap;
  export rim = m.end_edges;
{ sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 4 mm, "horizontal"], ["line", "vertical", "dv", 4 mm], ["close"]]; }
  extrude b { profile = s; distance = 9 mm; } move m { target = b; turn = [["X", 90 deg], ["Z", 90 deg]]; by = [1 mm, 2 mm, 3 mm]; } }
'''


def test_an_import_can_be_moved_and_its_faces_go_with_it():
    h = hashlib.sha256(PART).hexdigest()
    text = f'''language mirum "0.10";
design a {{ use part peg = sha256:{h};
  move m {{ target = peg; turn = [["Y", 90 deg]]; by = [0 mm, 0 mm, 1 mm]; }}
  fillet f {{ target = m; edges = m.rim; radius = 1 mm; }} }}
'''.encode()
    made = compile_units(text, {h: PART}.get)
    unit = made.units[h].compiled
    face = {e['name']: e for e in unit.interface['exports']}['top']['geometry']
    # the top, z = 9 with its normal along z: turned about X it is y = -9, then about Z it is x = 9, and it ends at x = 10
    assert face['plane'] == {'point': ['10', '2', '3'], 'normal': ['1', '0', '0']}
    maps = {h: source_map(PART), made.root: source_map(text)}
    said = mirum_recheck.recheck_units(maps, made.root, ir_bytes={h: unit.ir_bytes, made.root: made.units[made.root].compiled.ir_bytes})
    assert all(s['agree'] for s in said.values()), said
    assert made.units[made.root].compiled.work_units > 0


def test_a_kind_in_words():
    assert describe({'kind': 'spline', 'corner': False}) == 'spline edge between tangent faces' and describe({'kind': 'freeform'}) == 'freeform face'


# ---------------------------------------------------------------- in the kernel

def built(body: str):
    pytest.importorskip('OCP')
    from engineering.program.adapters import _occt_construct_worker as W
    ir = json.loads(compile_construction(source(body)).ir_bytes)
    shapes, _ = W.build(ir)
    return W, shapes[ir['output']]


def failed(body: str) -> tuple[str, str]:
    pytest.importorskip('OCP')
    from engineering.program.adapters import _occt_construct_worker as W
    with pytest.raises(W.StepFailure) as err:
        W.build(json.loads(compile_construction(source(body)).ir_bytes))
    return err.value.code, err.value.message


@pytest.mark.parametrize('case', [c for c in CASES if c[3] == 'ok'], ids=lambda c: c[1])
def test_a_right_example_builds_one_good_solid(case):
    W, shape = built(case[2])
    found = W.measure(shape)
    assert found['valid'] and found['solids'] == 1 and found['volume'] > 0


@settings(max_examples=examples(40))
@given(away=st.integers(20, 300), size=st.integers(2, 19), more=st.integers(1, 40), turns=st.integers(1, 40), hand=st.sampled_from(('right', 'left')),
       plane=st.sampled_from(('XZ', 'YZ', 'XY')), form=st.sampled_from(('circle', 'line')), up=st.integers(-90, 90))
def test_a_coil_has_the_volume_and_the_place_of_a_screw_motion(away, size, more, turns, hand, plane, form, up):
    """Pappus: area x way of the centroid around the axis. And both caps are the profile, turned and moved."""
    r, w, pitch, n = away / 10, size / 20, size / 10 + more / 10, turns / 10
    axis, first = {'XZ': ('Z', 0), 'YZ': ('Z', 1), 'XY': ('Y', 0)}[plane]
    if form == 'circle':
        profile, area = f'[["circle", {r} mm, {up} mm, {w} mm]]', math.pi * w * w
    else:
        profile, area = (f'[["start", {r - w} mm, {up - w} mm], ["line", "du", {2 * w} mm, "horizontal"], ["line", "vertical", "dv", {2 * w} mm], '
                         f'["line", "du", {-2 * w} mm, "horizontal"], ["close"]]'), 4 * w * w
    W, shape = built(f'sketch s {{ plane = "{plane}"; offset = 0 mm; profile = {profile}; }} coil c {{ profile = s; axis = "{axis}"; pitch = {pitch} mm; '
                     f'turns = {n}; hand = "{hand}"; }}')
    found = W.measure(shape)
    assert found['volume'] == pytest.approx(area * math.tau * r * n, rel=2e-4)
    angle = math.tau * n * (1 if hand == 'right' else -1)
    # the centre of a bent rod with a small section: as that of its centre line, up to the inertia of the section
    along = 'XYZ'.index(axis)
    assert found['centroid'][along] == pytest.approx(up + pitch * n / 2, abs=1e-3 * pitch * n + 1e-3 + pitch * n * (w / r) ** 2)
    inertia = 1 + w * w * (1 / 4 if form == 'circle' else 1 / 3) / r / r
    start = {'XZ': (1.0, 0.0), 'YZ': (0.0, 1.0), 'XY': (0.0, 1.0)}[plane]  # of the profile, in the two other axes in turning order (z x, x y)
    mean = [r * inertia * (start[0] * math.sin(angle) - start[1] * (1 - math.cos(angle))) / angle,
            r * inertia * (start[1] * math.sin(angle) + start[0] * (1 - math.cos(angle))) / angle]
    others = {'Z': (0, 1), 'Y': (2, 0)}[axis]
    assert [found['centroid'][k] for k in others] == pytest.approx(mean, abs=2e-3 * r)
    assert first in others


@settings(max_examples=examples(40))
@given(points=st.lists(st.tuples(*[st.integers(-60, 60)] * 3), min_size=2, max_size=5, unique=True), bend=st.integers(5, 12), radius=st.integers(10, 39),
       hole=st.integers(0, 9))
def test_a_pipe_has_the_volume_of_its_way(points, bend, radius, hole):
    r, h = radius / 10, radius / 10 * hole / 10
    text = pipe(', '.join('[' + ', '.join(f'{x} mm' for x in p) + ']' for p in points), f'{bend} mm', f'{r} mm', f'{h} mm')
    try:
        compile_construction(source(text))
    except ReverieError as e:
        assert e.diagnostic.code in ('MEL-C017', 'MEL-C012')
        return
    # The way by calculation: each corner takes 2 tan(t / 2) of straight and gives back t of bend.
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    for a, b, c in zip(points, points[1:], points[2:]):
        t = math.acos(max(-1.0, min(1.0, sum((y - x) * (z - y) for x, y, z in zip(a, b, c)) / math.dist(a, b) / math.dist(b, c))))
        length += bend * (t - 2 * math.tan(t / 2))
    pytest.importorskip('OCP')
    try:
        W, shape = built(text)
    except Exception as e:  # noqa: BLE001 - a way that crosses itself is no solid, and it has to say so
        assert getattr(e, 'code', None) in ('MEL-X002', 'MEL-X004')
        return
    assert W.measure(shape)['volume'] == pytest.approx(math.pi * (r * r - h * h) * length, rel=1e-5)


@settings(max_examples=examples(60))
@given(turns=st.lists(st.tuples(st.sampled_from('XYZ'), st.integers(-720, 720)), max_size=3), by=st.tuples(*[st.integers(-300, 300)] * 3))
def test_a_move_is_the_turns_in_order_and_then_the_way(turns, by):
    assume(any(by) or any(a % 360 for _, a in turns))
    text = ', '.join(f'["{a}", {x} deg]' for a, x in turns)
    W, shape = built(BOX + move(text, ', '.join(f'{x / 10} mm' for x in by), 'box'))
    want = [24.0, 3.0, 2.0]
    for axis, angle in turns:
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        i, j = {'X': (1, 2), 'Y': (2, 0), 'Z': (0, 1)}[axis]
        want[i], want[j] = c * want[i] - s * want[j], s * want[i] + c * want[j]
    found = W.measure(shape)
    assert found['centroid'] == pytest.approx([a + b / 10 for a, b in zip(want, by)], abs=1e-9) and found['volume'] == pytest.approx(192, rel=1e-9)


@settings(max_examples=examples(25))
@given(holes=st.lists(st.tuples(st.integers(-90, 90), st.integers(-90, 90), st.integers(5, 40)), min_size=2, max_size=8), through=st.booleans())
def test_a_set_cuts_what_its_solids_cut_one_by_one(holes, through):
    plate = 'sketch o { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 20 mm]]; } extrude plate { profile = o; distance = 5 mm; } '
    drills = ''.join(f'sketch s{k} {{ plane = "XY"; offset = {-1 if through else 2} mm; profile = [["circle", {x / 10} mm, {y / 10} mm, {r / 10} mm]]; }} '
                     f'extrude d{k} {{ profile = s{k}; distance = 9 mm; }} ' for k, (x, y, r) in enumerate(holes))
    one = [f'boolean c{k} {{ operation = "subtract"; target = {f"c{k - 1}" if k else "plate"}; tool = d{k}; }}' for k in range(len(holes))]
    # in 0.5, where a hole inside another may take nothing away
    pytest.importorskip('OCP')
    from engineering.program.adapters import _occt_construct_worker as W
    ir = json.loads(compile_construction(source(plate + drills + ' '.join(one), '0.5')).ir_bytes)
    singly = W._volume(W.build(ir)[0][ir['output']])
    _, shape = built(plate + drills + f'group g {{ solids = [{", ".join(f"d{k}" for k in range(len(holes)))}]; }} boolean all {{ operation = "subtract"; target = plate; tool = g; }}')
    assert W._volume(shape) == pytest.approx(singly, rel=1e-9)


@settings(max_examples=examples(30))
@given(a=st.integers(20, 200), b=st.integers(20, 200), n=st.integers(12, 60), phase=st.floats(0, 6))
def test_a_loop_through_an_ellipse_has_its_area(a, b, n, phase):
    assume(max(a, b) < 4 * min(a, b))
    at = [phase + math.tau * k / n for k in range(n)]
    points = ', '.join(f'[{a / 10 * math.cos(t):.9f} mm, {b / 10 * math.sin(t):.9f} mm]' for t in at)
    W, shape = built(path(f'["loop", {points}]', ' extrude e { profile = k; distance = 1 mm; }'))
    # a cubic spline is off by the fourth power of the distance of its points; chord lengths of an ellipse cost a little more
    assert W._volume(shape) == pytest.approx(math.pi * a * b / 100, rel=3 * (math.tau / n) ** 4)


@settings(max_examples=examples(25), deadline=None)
@example([(7.5445, 0.0), (0.0, 4.2717), (-4.028, 0.0), (0.0, -5.6166)])
@given(st.lists(st.floats(4, 8).map(lambda r: round(r, 4)), min_size=4, max_size=9).map(
    lambda rs: [(round(r * math.cos(math.tau * k / len(rs)), 4), round(r * math.sin(math.tau * k / len(rs)), 4)) for k, r in enumerate(rs)]))
def test_a_loop_has_no_first_point(points):
    """Slope and curvature do not jump anywhere on it, so it is the same curve whichever of its points is named first."""
    pytest.importorskip('OCP')
    from engineering.program.adapters import _occt_construct_worker as W
    W.O = W.O or W._occ()
    scale, areas = max(map(math.hypot, *zip(*points))), []
    for k in range(len(points)):
        curve = W._spline([(*p, 0.0) for p in points[k:] + points[:k]], True)
        first, last = curve.FirstParameter(), curve.LastParameter()
        for i, p in enumerate(points[k:] + points[:k]):
            at = curve.Value(curve.Knot(i + 1))
            assert math.dist((at.X(), at.Y()), p) < 1e-9 * scale
        for order in (1, 2):
            before, after = curve.DN(last - 1e-9 * last, order), curve.DN(first + 1e-9 * last, order)
            assert math.dist((before.X(), before.Y()), (after.X(), after.Y())) < 1e-6
        at = [curve.Value(first + (last - first) * i / 2000) for i in range(2001)]  # the kernel's own volume is up to 1e-5 off on such sides
        areas.append(math.fsum(p.X() * q.Y() - q.X() * p.Y() for p, q in zip(at, at[1:])) / 2)
    assert areas == pytest.approx([areas[0]] * len(points), rel=2e-6)


@settings(max_examples=examples(6), deadline=None)
@given(st.integers(20, 60), st.integers(20, 80), st.integers(10, 45))
def test_a_hole_whose_rim_is_a_spline_is_measured_as_closely_as_any_body(radius, deep, share):
    """The rim where two round faces meet is a spline of many pieces, but the faces are smooth: the usual integral is right there,
    and the quick piecewise one alone was off by 3e-6, so that a part did not read back with its own volume (a disc capacitor of 4 mm)."""
    from scipy.integrate import quad
    R, r, x, top = radius / 10, radius * share / 1000, radius / 20, deep / 100 * radius / 10
    assume(x + r < 0.95 * R)
    W, shape = built(f"""sketch s {{ plane = "XZ"; offset = -1 mm; profile = [["circle", 0 mm, 0 mm, {R} mm]]; }} extrude disc {{ profile = s; distance = 2 mm; }}
      sketch t {{ plane = "XY"; offset = {-2 * R} mm; profile = [["circle", {x} mm, 0 mm, {r} mm]]; }} extrude drill {{ profile = t; distance = {2 * R + top} mm; }}
      boolean b {{ operation = "subtract"; target = disc; tool = drill; }}""") if r < 0.9 and top < 0.6 * R else (None, None)
    assume(W is not None)
    hole = quad(lambda u: 2 * math.sqrt(max(r * r - (u - x) ** 2, 0)) * (top + math.sqrt(R * R - u * u)), x - r, x + r, epsabs=1e-12, epsrel=1e-12, limit=200)[0]
    assert W._volume(shape) == pytest.approx(2 * math.pi * R * R - hole, rel=2e-8)


def test_what_changes_nothing_is_said():
    far = 'boolean b { operation = "%s"; target = bar; tool = box; }'
    assert failed(BAR + BOX + far % 'subtract') == ('MEL-X002', 'the cut takes nothing away')
    inside = BAR + 'sketch i { plane = "XY"; offset = 2 mm; profile = [["circle", 0 mm, 0 mm, 1 mm]]; } extrude box { profile = i; distance = 2 mm; } '
    assert failed(inside + far % 'union') == ('MEL-X002', 'the union adds nothing')


def test_a_bolt_with_a_real_thread():
    """M8 x 1.25 as ISO 68-1 draws it: the volume is that of the core and of the ridge that goes round it."""
    d, p = 8.0, 1.25
    h = math.sqrt(3) / 2 * p
    core = d / 2 - 5 / 8 * h
    ridge = (f'sketch t {{ plane = "XZ"; offset = 0 mm; profile = [["start", {core - 0.1:.6f} mm, 2 mm], ["line", "u", {core:.6f} mm, "horizontal"], '
             f'["line", "u", {d / 2} mm, "dv", {5 / 16 * p} mm], ["line", "vertical", "dv", {p / 8} mm], ["line", "u", {core:.6f} mm, "dv", {5 / 16 * p} mm], '
             f'["line", "du", -0.1 mm, "horizontal"], ["close"]]; }} coil thread {{ profile = t; axis = "Z"; pitch = {p} mm; turns = 12; hand = "right"; }} ')
    body = (f'sketch s {{ plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, {core:.6f} mm]]; }} extrude shank {{ profile = s; distance = 20 mm; }} '
            + ridge + 'boolean bolt { operation = "union"; target = shank; tool = thread; }')
    W, shape = built(body)
    area = (p / 8 + 3 / 4 * p) / 2 * (d / 2 - core)
    wide, narrow = 3 / 4 * p, p / 8
    middle = core + (d / 2 - core) * (wide + 2 * narrow) / (3 * (wide + narrow))
    assert W._volume(shape) == pytest.approx(math.pi * core ** 2 * 20 + area * math.tau * middle * 12, rel=1e-4)


def test_the_way_of_a_pipe_hangs_together():
    way, length = G.pipe_way([(0, 0, 0), (0, 0, 40), (40, 0, 40)], 12.0)
    assert [w[0] for w in way] == ['line', 'arc', 'line'] and length == pytest.approx(56 + 6 * math.pi)
    assert all(math.dist(a[-1], b[1]) < 1e-12 for a, b in zip(way, way[1:])) and math.dist(way[1][2], (12, 0, 28)) == pytest.approx(12)


def test_faces_keep_the_step_that_made_them_through_a_set_and_a_move():
    pytest.importorskip('OCP')
    from engineering.program.adapters import _occt_construct_worker as W
    text = BAR + BOX + 'group g { solids = [box, bar]; } move m { target = g; turn = [["Z", 40 deg]]; by = [0 mm, 0 mm, 1 mm]; } ' \
        'sketch o { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 60 mm]]; } extrude plate { profile = o; distance = 3 mm; } ' \
        'boolean b { operation = "union"; target = plate; tool = m; }'
    ir = json.loads(compile_construction(source(text)).ir_bytes)
    origins: dict = {}
    W.build(ir, origins=origins)
    assert {o for _, steps in origins['b'] for o in steps} == {'box', 'bar', 'plate'}


def test_quarter_turns_are_exact():
    text = source(BOX + move('["X", 90 deg], ["Y", -90 deg]', '1 mm, 2 mm, 3 mm', 'box'))
    made = compile_construction(text.replace(b'design a {', b'part a\n export top = m.end_cap; {'))
    plane = made.interface['exports'][0]['geometry']['plane']
    # z = 4 with normal z: about X it is y = -4 with normal -y, and a turn about Y leaves that
    assert plane == {'point': ['1', '-2', '3'], 'normal': ['0', '-1', '0']} and Fraction(plane['point'][1]) == -2


# ---------------------------------------------------------------- caps of 0.10 (section 9)

def _many(version, n):
    steps = ''.join(f'  sketch s{k} {{ plane = "XY"; offset = 0 mm; profile = [["circle", {k} mm, 0 mm, 1 mm]]; }}\n  extrude e{k} {{ profile = s{k}; distance = 5 mm; }}\n' for k in range(n))
    joins = ''.join(f'  group g{j} {{ solids = [{", ".join(f"e{k}" for k in range(j, min(j + 200, n)))}]; }}\n' for j in range(1, n, 200))
    joins += f'  group all {{ solids = [{", ".join(f"g{j}" for j in range(1, n, 200))}]; }}\n  boolean out {{ operation = "union"; target = e0; tool = all; }}\n'
    return f'language mirum "{version}";\ndesign d {{\n{steps}{joins}}}\n'.encode()


def test_a_long_file_is_taken_in_0_10_and_refused_as_before_in_0_5():
    source = _many('0.10', 600)
    assert len(source) > 64 * 1024
    compiled = compile_construction(source)
    assert len(compiled.ir.construction.steps) == 1205
    with pytest.raises(ReverieError) as old:
        compile_construction(_many('0.5', 600))
    assert old.value.diagnostic.code == 'MEL-L022'
    with pytest.raises(ReverieError) as tokens:
        compile_construction(_many('0.5', 330))
    assert tokens.value.diagnostic.code == 'MEL-L023'


def test_given_points_cost_the_solver_nothing_and_both_sides_count_alike():
    from mirum_recheck.derive_v0_10 import DerivationV0_10
    ring = [(20 * math.cos(math.tau * k / 80), 20 * math.sin(math.tau * k / 80)) for k in range(80)]
    lines = ', '.join(f'["line", "u", {u:.6f} mm, "v", {v:.6f} mm]' for u, v in ring[1:])
    source = f'language mirum "0.10";\ndesign d {{ sketch s {{ plane = "XY"; offset = 0 mm; profile = [["start", {ring[0][0]:.6f} mm, 0 mm], {lines}, ["close"]]; }} extrude e {{ profile = s; distance = 1 mm; }} }}'
    assert compile_construction(source.encode()).work_units < 2500
    rows = [({0: 1}, 0, 0), ({1: 1}, 0, 0), ({2: 1}, 0, 1), ({3: 1, 1: -1}, 0, 1), ({4: 1, 2: -1}, 0, 2), ({6: 1}, 0, 3), ({7: 1}, 0, 3)]
    assert DerivationV0_10.solver_work(rows, 4) == 10 + 40 + 8


def test_a_list_holds_2000_elements():
    def ring(n, version='0.10'):
        lines = ', '.join(f'["line", "u", {20 * math.cos(math.tau * k / n):.6f} mm, "v", {20 * math.sin(math.tau * k / n):.6f} mm]' for k in range(1, n))
        return f'language mirum "{version}";\ndesign d {{ sketch s {{ plane = "XY"; offset = 0 mm; profile = [["start", 20 mm, 0 mm], {lines}, ["close"]]; }} extrude e {{ profile = s; distance = 1 mm; }} }}'.encode()
    assert compile_construction(ring(300)).work_units < 10_000
    for source_ in (ring(2100), ring(300, '0.5')):
        with pytest.raises(ReverieError) as e:
            compile_construction(source_)
        assert e.value.diagnostic.code == 'MEL-P010'


WRONG_AT_ONCE = """
  sketch sk1 { plane = "XY"; offset = -35 mm; profile = [["start", -46 mm, 9 mm], ["line", "u", 0 mm, "v", 14.5 mm], ["line", "u", 46 mm, "v", 9 mm], ["line", "u", 46 mm, "v", 25 mm], ["line", "u", -46 mm, "v", 25 mm], ["close"]]; }
  extrude slab { profile = sk1; distance = 70.3176012 mm; }
  sketch sk2 { plane = "XY"; offset = 0.1588005 mm; profile = [["circle", 0 mm, 16.5 mm, 2.2 mm]]; }
  extrude drill { profile = sk2; distance = 52.1588006 mm; }
  pipe pi { points = [[-16.276451 mm, 3.0513414 mm, 35.3167256 mm], [-19.4123555 mm, 21.7907679 mm, 35.3167256 mm], [-56 mm, 31.5943976 mm, 28.8176011 mm]]; bend = 20 mm; radius = 17.3501764 mm; hole = 0 mm; }
  boolean port { operation = "subtract"; target = pi; tool = drill; }
  sketch sk3 { plane = "XY"; offset = 0.1588005 mm; profile = [["circle", 0 mm, 16.5 mm, 2.2 mm]]; }
  extrude again { profile = sk3; distance = 52.1588006 mm; }
  sketch sk4 { plane = "XY"; offset = -2 mm; profile = [["circle", 0 mm, 0 mm, 19.1770301 mm]]; }
  extrude ring { profile = sk4; distance = 12 mm; }
  move there { target = ring; turn = [["X", -90 deg], ["Z", -9.5 deg]]; by = [16.6065463 mm, 5.0239126 mm, 35.3167256 mm]; }
  boolean seat { operation = "subtract"; target = there; tool = again; }
  group walls { solids = [port, seat]; }
  boolean room { operation = "subtract"; target = slab; tool = walls; }
"""


def test_a_cut_that_the_kernel_gets_wrong_at_once_is_made_again():
    """Two tools that run through each other: taken in one go the kernel leaves a crumb of 0.2 mm3 that lies inside a tool, closed and valid."""
    W, made = built(WRONG_AT_ONCE)
    assert len(W.solids(made)) == 1
    assert W._volume(made) == pytest.approx(75052.9355, abs=0.001)


def test_a_wrong_face_is_found_and_a_body_that_stays_wrong_is_refused(monkeypatch):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    from engineering.program.adapters import _occt_construct_worker as worker
    monkeypatch.setattr(worker, 'O', worker._occ())

    def box(x, y):
        return BRepPrimAPI_MakeBox(gp_Pnt(*x), gp_Pnt(*y)).Shape()
    body, tools = box((0, 0, 0), (10, 10, 10)), [box((2, 2, 2), (4, 4, 11)), box((3, 3, 1), (6, 6, 11))]
    right = worker._boolean_once('subtract', [body], tools)[0]
    assert worker._wrong_face('subtract', right, [body], tools) is None
    assert worker._wrong_face('subtract', body, [body], tools) is None  # a tool that is missed as a whole leaves no wrong face ...
    assert worker._missed('subtract', body, [body], tools) is not None  # ... but its own faces give it away
    half = worker._boolean_once('subtract', [body], tools[:1])[0]
    assert worker._missed('subtract', half, [body], tools) is not None
    assert worker._wrong_face('subtract', half, [body], [box((2, 2, 2), (5, 5, 11))]) is not None
    monkeypatch.setattr(worker, '_boolean_once', lambda kind, targets, tools_, margin=0.0: targets)
    with pytest.raises(worker.StepFailure) as e:
        worker._sure_boolean('subtract', [body], tools, 'x')
    assert e.value.code == 'MEL-X002' and 'wrong body near' in e.value.message


def test_a_clean_up_that_spoils_a_sound_body_is_left_out(monkeypatch):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.TopoDS import TopoDS_Shell

    from engineering.program.adapters import _occt_construct_worker as worker
    monkeypatch.setattr(worker, 'O', worker._occ())
    body, tool = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(10, 10, 10)).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(5, 5, 5), gp_Pnt(11, 11, 11)).Shape()
    real = worker.O['BRepCheck_Analyzer']

    class Check:
        """Says that whatever came out of the clean-up is not sound."""

        def __init__(self, shape):
            self.ok = not isinstance(shape, TopoDS_Shell) and real(shape).IsValid()

        def IsValid(self):
            return self.ok
    monkeypatch.setitem(worker.O, 'BRepCheck_Analyzer', Check)
    monkeypatch.setattr(worker, '_clean', lambda shape: TopoDS_Shell())
    made = worker._sure_boolean('subtract', [body], [tool], 'x')
    assert worker._volume(made) == pytest.approx(1000 - 125)


def test_a_thread_whose_foot_runs_along_its_shank_joins_it():
    """At this height the kernel finds nothing in common between the two and leaves them as two solids that run through each other."""
    foot, low = 4.3846075, 8.8028954
    W, made = built(f'''sketch s {{ plane = "XZ"; offset = 0 mm; profile = [["start", 4.2346075 mm, {low} mm], ["line", "u", {foot} mm, "v", {low} mm],
        ["line", "u", 4.98 mm, "v", 9.1466454 mm], ["line", "u", 4.98 mm, "v", 9.2716454 mm], ["line", "u", {foot} mm, "v", 9.6153954 mm], ["line", "u", 4.2346075 mm, "v", 9.6153954 mm], ["close"]]; }}
        coil c {{ profile = s; axis = "Z"; pitch = 1 mm; turns = 11.1971046; hand = "right"; }}
        sketch r {{ plane = "XY"; offset = 8.2028954 mm; profile = [["circle", 0 mm, 0 mm, {foot} mm]]; }} extrude e {{ profile = r; distance = 13.8971046 mm; }}
        boolean b {{ operation = "union"; target = e; tool = c; }}''')
    assert len(W.solids(made)) == 1
    assert W._volume(made) == pytest.approx(929.844, abs=0.01)
