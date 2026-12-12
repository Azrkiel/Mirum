"""Prospective tests of the production affine and averaging operations."""
import numpy as np
import pytest
from tools.wide_beam_fea import model, primary, reference
from tools.wide_beam_fea.test_signed_reference_cells import primary as pdet, reference as rdet

@pytest.mark.parametrize('samples,orientation,factor', [(pdet,-1,1.), (rdet,1,8.)])
@pytest.mark.parametrize('kind', ['canonical','collapsed','folded','reversed'])
def test_mapping(samples, orientation, factor, kind):
    d = -samples('canonical') if kind=='reversed' else samples(kind)
    if kind=='canonical':
        assert np.allclose(model.oriented_measures(d,orientation,factor,1), 1., rtol=1e-10)
    else:
        with pytest.raises(model.NumericalError, match={'reversed':'orientation','collapsed':'degenerate','folded':'folded'}[kind]):
            model.oriented_measures(d,orientation,factor,1)


def test_nonuniform_readout(tmp_path):
    from cad_evaluations import wide_beam
    from skfem import Basis, ElementVector, ElementHex2, MeshHex, asm
    step=wide_beam.PATCH_STEP
    geometry=wide_beam.inspect_beam(step,wide_beam.CASE)
    grid=(5,1,1); h=8.;area=160.
    mesh=MeshHex.init_tensor(np.linspace(0,100,6),[0.,20.],[0.,8.]);basis=Basis(mesh,ElementVector(ElementHex2()),intorder=5)
    face,_,_=primary.map_face(basis,geometry,'load'); w=asm(primary.unit_traction,face)
    u=np.zeros(basis.N); idx=basis.split_indices()[2];u[idx]=(basis.doflocs[2,idx]/h)**2
    xyz,mapped,_=reference.generate_mesh(step,geometry,grid,tmp_path/'bar.inp');weights=mapped['load'][0]
    tip={n:[0.,0.,(xyz[n][2]/h)**2] for n in weights}
    assert abs(primary.mean_tip(w,u,area)-1/3)<=1e-12
    assert abs(reference.mean_tip(weights,tip,2,area)-1/3)<=1e-12
