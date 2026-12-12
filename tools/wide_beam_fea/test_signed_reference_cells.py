"""Two adjacent unit bricks, with an optional deformation of the second brick."""

import gmsh
import numpy as np
import pytest
from skfem import MeshHex

from tools.wide_beam_fea import model, primary, reference


def deform(points, kind):
    result = points.copy()
    # Keep the shared face at x=1 fixed, including Gmsh midside nodes.
    right = points[:, 0] > 1
    distance = points[right, 0] - 1
    if kind == "reversed":
        result[right, 0] = 1 - distance
    elif kind == "collapsed":
        result[right, 0] = 1
    elif kind == "folded":
        # The sign changes at z=0.3, strictly between Gauss planes.
        result[right, 0] = 1 + distance * (1 - points[right, 2] / 0.3)
    return result


def primary_samples(kind):
    mesh = MeshHex.init_tensor([0., 1., 2.], [0., 1.], [0., 1.])
    mesh = MeshHex(deform(mesh.p.T, kind).T, mesh.t)
    return primary.signed_determinants(mesh)


def reference_samples(kind):
    gmsh.initialize(readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("two-bricks")
        volume = gmsh.model.addDiscreteEntity(3)
        mesh = gmsh.model.mesh
        _, _, _, _, local, _ = mesh.getElementProperties(reference.HEX20)
        unit = (np.asarray(local).reshape(20, 3) + 1) / 2
        # Deduplicate before deformation so collapsed nodes retain their tags.
        points, inverse = np.unique(np.vstack([unit, unit + [1, 0, 0]]),
                                    axis=0, return_inverse=True)
        mesh.addNodes(3, volume, np.arange(1, len(points) + 1), deform(points, kind).ravel())
        mesh.addElementsByType(volume, reference.HEX20, [1, 2], inverse.ravel() + 1)
        return reference.signed_determinants(volume)
    finally:
        gmsh.finalize()


@pytest.mark.parametrize("samples,sign,scale", [(primary_samples, -1, 1.), (reference_samples, 1, 8.)])
@pytest.mark.parametrize("kind,error", [("canonical", None), ("reversed", "orientation"),
                                       ("folded", "folded"), ("collapsed", "degenerate")])
def test_native_cell_orientation(samples, sign, scale, kind, error):
    signed = samples(kind)
    first, second = signed.reshape(2, 27) * (sign * scale)
    np.testing.assert_allclose(first, 1., rtol=1e-10, atol=0.)
    if error is None:
        measures = model.oriented_measures(signed, sign, scale, 2, 1.)
        np.testing.assert_allclose(measures, 1., rtol=1e-10, atol=0.)
        return

    if kind == "reversed":
        np.testing.assert_allclose(second, -1., rtol=1e-10, atol=0.)
    elif kind == "collapsed":
        np.testing.assert_allclose(second, 0., atol=1e-12)
    else:
        # Three Gauss planes on [0,1], each sampled at nine (x,y) pairs.
        z = (1 + np.array([-np.sqrt(3 / 5), 0., np.sqrt(3 / 5)])) / 2
        expected = np.repeat(1 - z / 0.3, 9)
        np.testing.assert_allclose(np.sort(second), np.sort(expected), rtol=1e-10, atol=0.)

    with pytest.raises(model.NumericalError, match=error):
        model.oriented_measures(signed, sign, scale, 2, 1.)
