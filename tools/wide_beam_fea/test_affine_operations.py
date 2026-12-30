"""Prospective tests of production Jacobian gates and area-weighted readout."""

import numpy as np
import pytest

from tools.wide_beam_fea import model


@pytest.mark.parametrize("values,count", [
    (np.r_[np.ones(26), np.nan], 1), (np.r_[np.ones(26), np.inf], 1),
    (np.ones(26), 1), (["invalid"] * 27, 1), (np.ones(27, dtype=complex), 1),
    ([[1.], [1., 2.]], 1), (np.ones((27, 2)), 2),
])
def test_malformed_samples(values, count):
    with pytest.raises(model.NumericalError, match="invalid Jacobian samples"):
        model.oriented_measures(values, 1, 1., count, 1.)


def test_empty_mesh():
    with pytest.raises(model.NumericalError, match="element count"):
        model.oriented_measures([], 1, 1., 0, 1.)


@pytest.mark.parametrize("scale,volume", [(1., 1.), (8., 2.), (1., 4.)])
def test_degeneracy_threshold(scale, volume):
    tolerance = 1e-12 * volume / scale
    outside = np.nextafter(tolerance, np.inf)
    values = np.full(27, volume / scale)
    for sample, error in [(0., "degenerate"), (-tolerance / 2, "degenerate"),
                          (-tolerance, "degenerate"), (tolerance, "degenerate"),
                          (-outside, "folded")]:
        values[0] = sample
        with pytest.raises(model.NumericalError, match=error):
            model.oriented_measures(values, 1, scale, 1, volume)
    values[0] = outside
    np.testing.assert_array_equal(model.oriented_measures(values, 1, scale, 1, volume),
                                  values * scale)


def test_tip_weight_cleanup(monkeypatch):
    from tools.wide_beam_fea import primary

    area = 8.
    dofs = [1, 3]
    leakage = area * model.MEASURE_TOL / 4
    raw = np.array([leakage, 3., -leakage, 5.])
    monkeypatch.setattr(primary, "asm", lambda form, face: raw.copy())
    weights, fraction = primary.tip_weights(None, dofs, len(raw), area)
    assert fraction == 2 * leakage / area
    np.testing.assert_array_equal(weights, [0., 3., 0., 5.])

    raw[[0, 2]] *= 4
    with pytest.raises(model.NumericalError, match="load outside tip DOFs"):
        primary.tip_weights(None, dofs, len(raw), area)


@pytest.mark.parametrize("tilt,expected", [(0., 1 / 3), (1., 0.5)])  # the first is the registered field
def test_nonuniform_readout(tmp_path, tilt, expected):
    from cad_evaluations import wide_beam
    from skfem import Basis, ElementVector, ElementHex2, MeshHex
    from tools.wide_beam_fea import primary, reference

    step = wide_beam.PATCH_STEP
    geometry = model.geometry_from_step(step)
    grid = model.REFERENCE_GRIDS[1]
    lower, upper = np.asarray(geometry["bounds_mm"]).reshape(2, 3)
    area = geometry["boundaries"]["load"]["area_mm2"]

    def field(y, z):
        eta = (y - lower[1]) / (upper[1] - lower[1])
        zeta = (z - lower[2]) / (upper[2] - lower[2])
        return (1 + tilt * eta) * zeta**2

    # Both face elements reproduce this polynomial. Its area mean is (1 + tilt/2)*(1/3).
    mesh = MeshHex.init_tensor(*(np.linspace(lo, hi, n + 1) for lo, hi, n in zip(lower, upper, grid)))
    basis = Basis(mesh, ElementVector(ElementHex2()), intorder=5)
    face, dofs, _ = primary.map_face(basis, geometry, "load")
    weights, fraction = primary.tip_weights(face, dofs, basis.N, area)
    assert 0 <= fraction <= model.MEASURE_TOL
    assert np.all(weights[np.setdiff1d(np.arange(basis.N), dofs)] == 0)
    u = np.zeros(basis.N)
    z_dofs = basis.split_indices()[2]
    u[z_dofs] = field(*basis.doflocs[1:, z_dofs])
    assert primary.mean_tip(weights, u, area) == pytest.approx(expected, abs=1e-12)

    xyz, mapped, _ = reference.generate_mesh(step, geometry, grid, tmp_path / "bar.inp")
    weights = mapped["load"][0]
    tip = {node: [0., 0., field(*xyz[node][1:])] for node in weights}
    assert reference.mean_tip(weights, tip, 2, area) == pytest.approx(expected, abs=1e-12)
