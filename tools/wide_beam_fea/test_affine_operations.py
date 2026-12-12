"""Prospective tests of the production affine and averaging operations."""
import numpy as np
import pytest
from tools.wide_beam_fea import model, primary, reference
from tools.wide_beam_fea.test_signed_reference_cells import primary as pdet, reference as rdet

@pytest.mark.parametrize('samples,orientation,factor', [(pdet,-1,1.), (rdet,1,8.)])
@pytest.mark.parametrize('kind', ['canonical','collapsed','folded','reversed'])
def test_mapping(samples, orientation, factor, kind):
    d = samples('offset_fold' if kind == 'folded' else kind)
    if kind=='canonical':
        assert np.allclose(model.oriented_measures(d,orientation,factor,1,1.), 1., rtol=1e-10)
    else:
        with pytest.raises(model.NumericalError, match={'reversed':'orientation','collapsed':'degenerate','folded':'folded'}[kind]):
            model.oriented_measures(d,orientation,factor,1,1.)


@pytest.mark.parametrize('values,reason', [(np.r_[np.ones(26),np.nan], 'samples'), (np.ones(26),'samples'), (np.r_[np.ones(26),0.], 'degenerate'), (np.r_[np.ones(26),-1e-15], 'degenerate')])
def test_bad_input(values,reason):
    with pytest.raises(model.NumericalError,match=reason):
        model.oriented_measures(values,1,1.,1,1.)


def test_nonuniform_readout(tmp_path):
    from cad_evaluations import wide_beam
    from skfem import Basis, ElementVector, ElementHex2, MeshHex, asm
    step=wide_beam.PATCH_STEP
    geometry=model.geometry_from_step(step)
    grid=model.REFERENCE_GRIDS[1]; lower,upper=np.asarray(geometry["bounds_mm"]).reshape(2,3)
    assert lower[2] == 0
    h=upper[2]-lower[2]; area=geometry["boundaries"]["load"]["area_mm2"]
    mesh=MeshHex.init_tensor(*(np.linspace(lo, hi, n+1) for lo,hi,n in zip(lower,upper,grid)));basis=Basis(mesh,ElementVector(ElementHex2()),intorder=5)
    face,dofs,_=primary.map_face(basis,geometry,'load'); w,_=primary.tip_weights(face,dofs,basis.N,area)
    u=np.zeros(basis.N); idx=basis.split_indices()[2];u[idx]=(basis.doflocs[2,idx]/h)**2
    xyz,mapped,_=reference.generate_mesh(step,geometry,grid,tmp_path/'bar.inp');weights=mapped['load'][0]
    tip={n:[0.,0.,(xyz[n][2]/h)**2] for n in weights}
    assert abs(primary.mean_tip(w,u,area)-1/3)<=1e-12
    assert abs(reference.mean_tip(weights,tip,2,area)-1/3)<=1e-12
