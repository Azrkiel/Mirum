"""Property tests for the deterministic regen-chamber reference geometry (engineering/regen_geometry.py).

The module promises that the vectorised contour equals the scalar one in regen_spec, that coolant distances are
exact (clamped at max_distance) for the modelled capsules, and that results do not depend on batching. The
existing tests check those on one tiny spec and four points; these draw valid specs around the 'small' preset
and random point clouds through the whole chamber.
"""
from __future__ import annotations

import math
import os

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings, strategies as st
from pydantic import ValidationError

pytest.importorskip('scipy')

from engineering import regen_geometry as rg  # noqa: E402
from engineering.regen_presets import EXAMPLES  # noqa: E402
from engineering.regen_spec import RegenChamberSpec, inner_radius  # noqa: E402

EXAMPLES_N = int(os.environ.get('MIRUM_HYPOTHESIS_EXAMPLES', '25'))
PROPERTY = settings(max_examples=EXAMPLES_N, deadline=None, database=None, derandomize=True,
                    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])
BASE = dict(EXAMPLES['small'])
# Scale ranges around the preset that keep most draws inside the supported envelope (about 9 in 10 are valid).
SCALES = {'chamber_radius_mm': (.9, 1.15), 'chamber_length_mm': (1, 1.5), 'convergent_length_mm': (1, 1.6),
          'throat_radius_mm': (.85, 1.1), 'divergent_length_mm': (1, 1.6), 'exit_radius_mm': (.9, 1.15),
          'wall_thickness_mm': (1, 1.3), 'channel_radius_mm': (1, 1.2), 'manifold_radius_mm': (.9, 1.1),
          'end_margin_mm': (1, 1.2)}


@st.composite
def specs(draw):
    raw = dict(BASE)
    for key, (low, high) in SCALES.items():
        raw[key] = BASE[key] * draw(st.floats(low, high))
    raw['channel_count'] = draw(st.integers(4, 32))
    raw['channel_twist_rad_per_mm'] = draw(st.floats(-0.03, 0.03))
    raw['voxel_size_mm'] = draw(st.floats(0.3, 0.5))
    try:
        return RegenChamberSpec(**raw)
    except ValidationError:
        assume(False)


def points_in(spec, seed, n):
    """`n` points in a cylinder a little larger than the chamber, deterministic in `seed`."""
    rng = np.random.default_rng(seed)
    outer = max(spec.chamber_radius_mm, spec.exit_radius_mm) + spec.wall_thickness_mm + 3
    rho = outer * np.sqrt(rng.random(n))
    theta = 2 * math.pi * rng.random(n)
    z = rng.uniform(-2, spec.total_length_mm + 2, n)
    return np.column_stack([rho * np.cos(theta), rho * np.sin(theta), z])


@PROPERTY
@given(spec=specs(), fractions=st.lists(st.floats(-0.05, 1.05), min_size=1, max_size=40))
def test_vectorised_contour_equals_the_scalar_contour(spec, fractions):
    z = [f * spec.total_length_mm for f in fractions]
    vector = rg._ri(spec, np.array(z))
    for zi, ri in zip(z, vector):
        assert ri == pytest.approx(inner_radius(spec, zi), rel=1e-12, abs=1e-12)


@PROPERTY
@given(spec=specs())
def test_contour_is_bounded_monotone_on_each_side_of_the_throat_and_slope_limited(spec):
    z = np.linspace(0, spec.total_length_mm, 4001)
    ri = rg._ri(spec, z)
    assert ri.min() >= spec.throat_radius_mm - 1e-12
    assert ri.max() <= max(spec.chamber_radius_mm, spec.exit_radius_mm) + 1e-12
    throat = z <= spec.throat_z_mm
    assert np.all(np.diff(ri[throat]) <= 1e-12)
    assert np.all(np.diff(ri[~throat]) >= -1e-12)
    assert rg._ri(spec, np.array([spec.throat_z_mm]))[0] == pytest.approx(spec.throat_radius_mm, abs=1e-9)
    slope = np.abs(np.diff(ri)) / np.diff(z)
    assert slope.max() <= spec.max_slope * (1 + 1e-9) + 1e-12


def brute_force_parts(geometry, points, md):
    names = {'channel': 'channels', 'ring': 'rings', 'port': 'ports'}
    expected = {family: np.full(len(points), md) for family in names.values()}
    for family, a, b, radius in geometry.iter_coolant_segments(batch=4096):
        dist = rg._seg_dist(points[:, None, :], a[None, :, :], b[None, :, :]).min(axis=1) - radius
        expected[names[family]] = np.minimum(expected[names[family]], dist)
    return expected


@settings(PROPERTY, max_examples=max(5, EXAMPLES_N // 2))
@given(spec=specs(), seed=st.integers(0, 2 ** 32 - 1), n=st.integers(1, 40), md=st.floats(0.05, 6.0),
       scale=st.floats(1.0, 60.0))
def test_coolant_distance_is_exact_for_every_batch_size(spec, seed, n, md, scale):
    points = points_in(spec, seed, n)
    reference = rg.RegenGeometry(spec)
    expected = brute_force_parts(reference, points, md)
    # One channel's nodes must fit in a batch; any batch at least that large must give the same distances.
    block = int((reference.steps + 1) * scale)
    saved = rg._ELEMENT_BUDGET
    rg._ELEMENT_BUDGET = block
    try:
        actual = rg.RegenGeometry(spec).coolant_sdf_parts(points, md)
    finally:
        rg._ELEMENT_BUDGET = saved
    for family in expected:
        np.testing.assert_allclose(actual[family], expected[family], rtol=0, atol=1e-12)


@settings(PROPERTY, max_examples=max(5, EXAMPLES_N // 3))
@given(spec=specs())
def test_a_batch_smaller_than_one_channel_fails_closed(spec):
    steps = rg.RegenGeometry(spec).steps
    saved = rg._ELEMENT_BUDGET
    rg._ELEMENT_BUDGET = steps
    try:
        with pytest.raises(rg.BudgetExceeded, match='reference_batch_budget'):
            rg.RegenGeometry(spec)
    finally:
        rg._ELEMENT_BUDGET = saved


@settings(PROPERTY, max_examples=max(5, EXAMPLES_N // 2))
@given(spec=specs(), seed=st.integers(0, 2 ** 32 - 1), n=st.integers(2, 200), cut=st.floats(0, 1))
def test_point_queries_do_not_depend_on_order_or_splitting(spec, seed, n, cut):
    geometry = rg.RegenGeometry(spec)
    points = points_in(spec, seed, n)
    whole = {name: fn(points) for name, fn in (('coolant', geometry.coolant_sdf), ('shell', geometry.shell_sdf_lower),
                                                ('classify', geometry.classify))}
    order = np.random.default_rng(seed).permutation(n)
    k = int(cut * n)
    for name, fn in (('coolant', geometry.coolant_sdf), ('shell', geometry.shell_sdf_lower),
                     ('classify', geometry.classify)):
        same = np.array_equal if name == 'classify' else lambda x, y: np.allclose(x, y, rtol=0, atol=1e-12)
        assert same(fn(points[order]), whole[name][order]), name
        assert same(np.concatenate([fn(points[:k]), fn(points[k:])]) if 0 < k < n else fn(points), whole[name]), name
