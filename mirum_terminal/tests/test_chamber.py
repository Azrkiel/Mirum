"""The chamber mesher against closed forms, a brute-force search and the repo's own checker."""
import math

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from engineering.regen_presets import EXAMPLES
from engineering.regen_spec import RegenChamberSpec, inner_radius
from mirum_terminal import chamber

SPECS = {name: RegenChamberSpec(**values) for name, values in EXAMPLES.items()}


@given(st.sampled_from(sorted(SPECS)), st.floats(0, 1))
@settings(max_examples=examples(200))
def test_contour_is_the_specified_one(name, part):
    spec = SPECS[name]
    z = part * spec.total_length_mm
    assert float(chamber.contour(spec, z)) == pytest.approx(inner_radius(spec, z), abs=1e-9)


@given(st.integers(0, 2**32 - 1), st.sampled_from(sorted(SPECS)))
@settings(max_examples=examples(8))
def test_channel_distance_is_the_nearest_of_every_channel(seed, name):
    spec, rng = SPECS[name], np.random.default_rng(seed)
    z = rng.uniform(0, spec.total_length_mm, 40)
    angle = rng.uniform(-math.pi, math.pi, 40)
    r = chamber.contour(spec, z) + spec.wall_thickness_mm / 2 + rng.uniform(-2, 2, 40)
    x, y = r * np.cos(angle), r * np.sin(angle)
    t = np.linspace(*spec.manifold_z_mm, 8001)
    ring = chamber.contour(spec, t) + spec.wall_thickness_mm / 2
    nearest = np.full(40, np.inf)
    for k in range(spec.channel_count):
        a = k * 2 * math.pi / spec.channel_count + t * spec.channel_twist_rad_per_mm
        d = np.sqrt((x[:, None] - ring * np.cos(a)) ** 2 + (y[:, None] - ring * np.sin(a)) ** 2 + (z[:, None] - t) ** 2)
        nearest = np.minimum(nearest, d.min(axis=1))
    found = chamber.channel_distance(spec, x, y, z)
    close = nearest < 1.5 * spec.channel_radius_mm  # where the surface is; farther out only "far" matters
    assert np.allclose(found[close], nearest[close], atol=2e-3)
    assert (found[~close] > spec.channel_radius_mm).all()


def test_field_sign_at_known_places():
    spec = SPECS['reference']
    z = np.array([60.0])
    r, wall = float(chamber.contour(spec, z)[0]), spec.wall_thickness_mm

    def at(rho, angle, height=z):
        return float(chamber.field(spec, np.array([rho * math.cos(angle)]), np.array([rho * math.sin(angle)]),
                                   np.asarray(height, dtype=float))[0])
    channel = 60.0 * spec.channel_twist_rad_per_mm
    between = channel + math.pi / spec.channel_count
    assert at(0, 0) > 0 and at(r - 1, between) > 0 and at(r + wall + 1, between) > 0  # gas, gas, outside
    assert at(r + wall / 2, between) < 0 < at(r + wall / 2, channel)  # rib, channel
    assert at(r + wall / 2, between, [-1.0]) > 0


@pytest.fixture(scope='module')
def small():
    pytest.importorskip('vtkmodules')
    return chamber.build_mesh(SPECS['small'])


def test_mesh_passes_the_repo_checker(small):
    from engineering import regen_mesh
    report, cleaned = regen_mesh.verify(SPECS['small'], small)
    assert report['passed'], report['failures']
    assert report['measurements']['signed_volume_mm3'] == pytest.approx(
        regen_mesh.analytic_volume(SPECS['small']), rel=0.01)


def test_mesh_has_the_topology_of_the_cooling_circuit(small):
    """Discrete check: a closed surface has V - E + F = 2 - 2g, and the genus g follows from the circuit alone.

    The wall is a tube (1 handle). The circuit is a graph of two rings joined by N channels: N + 1 independent
    loops. It opens to the outside at 2 ports, and tunnelling a graph with k openings adds loops + k - 1 handles.
    So g = 1 + (N + 1) + 1 = N + 3. One blocked or merged channel changes the number."""
    from engineering import regen_mesh
    result = regen_mesh.clean_and_check(small)
    faces = result.faces
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    vertices, unique_edges = len(np.unique(faces)), len(np.unique(edges, axis=0))
    genus = SPECS['small'].channel_count + 3
    assert 2 * unique_edges == 3 * len(faces)
    assert vertices - unique_edges + len(faces) == 2 - 2 * genus


def test_the_same_spec_gives_the_same_bytes(small):
    assert np.array_equal(chamber.build_mesh(SPECS['small']), small)


def test_the_checker_still_refuses_a_wrong_part(small):
    from engineering import regen_mesh
    longer = RegenChamberSpec(**{**EXAMPLES['small'], 'channel_count': 20})
    report, _ = regen_mesh.verify(longer, small)
    assert not report['passed']
