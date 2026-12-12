"""Synthetic arithmetic only, not measurements or an acceptance policy."""
import pytest
from tools.wide_beam_fea.bench_comparison import compare, disposition


def test_shared_force_cancels_and_mesh_is_separate():
    result = compare(.5, .498, [1, 0], [1, 1], [[.09, 0], [0, .000001]],
                     coverage_factor=2, mesh_mm=.002628, tolerance_mm=.01)
    assert result['standard_mm'] == pytest.approx(.001)
    assert result['interval_mm'] == pytest.approx([0, .004])
    assert result['mesh_mm'] == .002628
    assert result['disposition'] == 'within'


def test_handbook_examples():
    assert disposition(-.004, .007, .01) == 'within'
    assert disposition(.008, .014, .01) == 'inconclusive'
    assert disposition(-.02, -.011, .01) == 'outside'
    assert disposition(-.01, .01, .01) == 'within'


@pytest.mark.parametrize('cov', [[[1,2],[2,1]], [[1,1],[0,1]], [[float('nan'),0],[0,1]], [[1]], [[-1e-22,0],[0,0]]])
def test_invalid_covariance_refused(cov):
    with pytest.raises(ValueError):
        compare(1, 1, [1,0], [1,0], cov, coverage_factor=2, mesh_mm=0, tolerance_mm=.01)
