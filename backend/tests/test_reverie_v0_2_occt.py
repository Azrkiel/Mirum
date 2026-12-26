"""Reverie 0.2 on OCCT (gates G2, G3, G8; properties for G9). Needs OCP: runs in the CAD gate image.

The full frozen corpus runs through scripts/mel_v0_2_gates.py; this file runs a fixed sample of it, the
unsupported-request cases, and Hypothesis properties whose answers are closed forms.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

pytest.importorskip('OCP')

from engineering.language.semantic import compile_construction  # noqa: E402
from engineering.program.adapters.occt import OcctConstructAdapter, construct_supports  # noqa: E402
from engineering.program.construct_session import ConstructSession  # noqa: E402
from tests.hypothesis_profiles import examples  # noqa: E402

CORPUS = Path(__file__).resolve().parent / 'fixtures' / 'mel_v0_2' / 'corpus'
MANIFEST = json.loads((CORPUS / 'manifest.json').read_text(encoding='utf-8'))


def build(source, tmp_path):
    ir = compile_construction(source).ir
    return OcctConstructAdapter(timeout_s=120).build_sync(ir, tmp_path)


@pytest.mark.parametrize('entry', MANIFEST['programs'][::9], ids=lambda e: e['file'])
def test_corpus_sample(entry, tmp_path):
    r = build((CORPUS / entry['file']).read_bytes(), tmp_path)
    assert r.ok, r.diagnostics
    for m in (r.measured, r.reread):
        assert abs(m['volume'] - entry['volume_mm3']) <= 1e-6 * abs(entry['volume_mm3'])
        assert max(abs(a - b) for a, b in zip(m['centroid'], entry['centroid_mm'])) <= 1e-6
        assert m['solids'] == 1 and m['valid']


def _box(a, b, h, extra=''):
    return (f'language mirum "0.2";\ndesign p {{\n  sketch s {{\n    plane = "XY";\n    offset = 0 mm;\n'
            f'    profile = [["start", 0 mm, 0 mm], ["line", "du", {a} mm, "horizontal"], ["line", "vertical", "dv", '
            f'{b} mm], ["line", "horizontal", "u", 0 mm], ["close"]];\n  }}\n  extrude block {{\n    profile = s;\n'
            f'    distance = {h} mm;\n  }}\n{extra}}}\n')


dims = st.integers(min_value=2, max_value=200)


@settings(max_examples=examples(25))
@given(a=dims, b=dims, h=dims)
def test_extruded_box_volume_and_centroid(a, b, h, tmp_path_factory):
    r = build(_box(a, b, h), tmp_path_factory.mktemp('box'))
    assert r.ok
    assert r.measured['volume'] == pytest.approx(a * b * h, rel=1e-12)
    assert r.measured['centroid'] == pytest.approx([a / 2, b / 2, h / 2], abs=1e-9)


@settings(max_examples=examples(10))
@given(a=st.integers(10, 60), b=st.integers(10, 60), ox=st.integers(1, 9), oy=st.integers(1, 9))
def test_boolean_inclusion_exclusion(a, b, ox, oy, tmp_path_factory):
    """V(A u B) + V(A n B) = V(A) + V(B) for two overlapping boxes."""
    other = (f'  sketch t {{\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", {ox} mm, {oy} mm], '
             f'["line", "du", {b} mm, "horizontal"], ["line", "vertical", "dv", {a} mm], ["line", "horizontal", '
             f'"u", {ox} mm], ["close"]];\n  }}\n  extrude two {{\n    profile = t;\n    distance = 5 mm;\n  }}\n')
    vols = {}
    for op in ('union', 'intersect'):
        src = _box(a, b, 5, other + f'  boolean body {{\n    operation = "{op}";\n    target = block;\n'
                   '    tool = two;\n  }\n')
        r = build(src, tmp_path_factory.mktemp(op))
        assert r.ok, r.diagnostics
        vols[op] = r.measured['volume']
    assert vols['union'] + vols['intersect'] == pytest.approx(a * b * 5 + b * a * 5, rel=1e-12)


@settings(max_examples=examples(10))
@given(r=st.integers(1, 9), which=st.sampled_from(['side_edges', 'side_edge_2']))
def test_fillet_and_chamfer_loss(r, which, tmp_path_factory):
    """A right-angle lateral edge of length h loses (1 - pi/4) r^2 h (fillet) or r^2 h / 2 (chamfer)."""
    n = 4 if which == 'side_edges' else 1
    for kind, size, loss in (('fillet', 'radius', (1 - math.pi / 4) * r * r),
                             ('chamfer', 'distance', r * r / 2)):
        src = _box(40, 20, 10, f'  {kind} body {{\n    target = block;\n    edges = block.{which};\n'
                   f'    {size} = {r} mm;\n  }}\n')
        res = build(src, tmp_path_factory.mktemp(kind))
        assert res.ok, res.diagnostics
        assert res.measured['volume'] == pytest.approx(40 * 20 * 10 - n * loss * 10, rel=1e-9)


@settings(max_examples=examples(8))
@given(r=st.integers(min_value=2, max_value=15), c=st.sampled_from(['0.5', '1']))
def test_the_rim_of_a_round_hole_can_be_chamfered(r, c, tmp_path_factory):
    """A full circle is one edge that starts and ends at the point its selector names. The ring that goes has the
    triangle c^2 / 2 as its section, with its centroid c / 3 outside the hole (Pappus)."""
    hole = (f'  sketch o {{\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["circle", 20 mm, 20 mm, {r} mm]];\n  }}\n'
            '  extrude hole {\n    profile = o;\n    distance = 10 mm;\n  }\n'
            '  boolean drilled {\n    operation = "subtract";\n    target = block;\n    tool = hole;\n  }\n')
    rim = f'  chamfer rim {{\n    target = drilled;\n    edges = hole.end_edge_1;\n    distance = {c} mm;\n  }}\n'
    built = build(_box(40, 40, 10, hole + rim), tmp_path_factory.mktemp('rim'))
    assert built.ok, built.diagnostics
    w = float(c)
    ring = math.pi * w * w * (r + w / 3)
    assert built.measured['volume'] == pytest.approx(16000 - math.pi * r * r * 10 - ring, rel=1e-9)


@settings(max_examples=examples(10))
@given(t=st.sampled_from([0.5, 1, 1.5, 2, 3, 4]))
def test_shell_volume(t, tmp_path_factory):
    res = build(_box(40, 30, 20, f'  shell body {{\n    target = block;\n    remove = block.end_cap;\n'
                     f'    thickness = {t} mm;\n  }}\n'), tmp_path_factory.mktemp('shell'))
    assert res.ok, res.diagnostics
    assert res.measured['volume'] == pytest.approx(40 * 30 * 20 - (40 - 2 * t) * (30 - 2 * t) * (20 - t), rel=1e-9)


def test_supports_first_and_no_fallback():
    ir = compile_construction(_box(10, 10, 10)).ir
    assert construct_supports(ir, 'occt').supported
    for backend in ('mirum-native', 'picogk', 'unknown'):
        decision = construct_supports(ir, backend)
        assert not decision.supported
        d = decision.diagnostics[0]
        assert d.code == 'MEL-X001' and d.step == 's' and backend in d.message and d.span.line == 3


@pytest.mark.parametrize('extra,code', [
    ('  fillet r {\n    target = block;\n    edges = block.side_edges;\n    radius = 30 mm;\n  }\n', 'MEL-X002'),
    ('  shell h {\n    target = block;\n    remove = block.end_cap;\n    thickness = 12 mm;\n  }\n', 'MEL-X002'),
    ('  thread t {\n    target = block;\n  }\n', 'MEL-C002'),
])
def test_failed_proposal_keeps_the_last_accepted_revision(extra, code, tmp_path):
    session = ConstructSession(workdir=tmp_path)
    first = session.propose(_box(40, 20, 10))
    assert first.accepted and first.revision.number == 1
    result = session.propose(_box(40, 20, 10, extra))
    assert not result.accepted and result.diagnostic['code'] == code
    assert result.diagnostic['span']['line'] >= 1
    assert session.current is first.revision and len(session.revisions) == 1
    assert session.propose(_box(40, 20, 12)).accepted and session.current.number == 2


def test_measured_requirements(tmp_path):
    src = _box(40, 20, 10).replace('design p {\n', 'design p {\n  require {\n    mass_max = 0.01 kg;\n'
                                   '    density = 2700 kg_per_m3;\n    envelope = [50 mm, 50 mm, 5 mm];\n  }\n')
    res = build(src, tmp_path)
    states = {p['id']: p['state'] for p in res.predicates}
    # 8000 mm^3 x 2.7e-6 kg/mm^3 = 0.0216 kg > 0.01 kg; the box is 10 mm tall > 5 mm.
    assert states == {'require.mass_max': 'failed', 'require.envelope': 'failed'}
    mass = next(p for p in res.predicates if p['id'] == 'require.mass_max')['value']
    assert mass == pytest.approx(8000 * 2.7e-6, rel=1e-12)
