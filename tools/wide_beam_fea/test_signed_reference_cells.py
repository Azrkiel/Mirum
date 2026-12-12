"""§6.1 reference-element mapping checks, not a change to v1.

Canonical brick [0,1]^3. scikit-fem MeshHex.init_tensor uses the signed
orientation of its reference node order; Gmsh C3D20 uses standard positive
orientation on [-1,1]^3. Register all 27 order-five integration samples;
canonical absolute unit-volume factors are 1 and 1/8 respectively, rel=1e-10.
Collapse all z for singularity; reflect the top face in x for a sign-changing
fold (not merely a globally reversed mapping). These tests concern affine
bricks and the named folded control, not arbitrary curved-element validity.
"""
from itertools import product
import numpy as np
import pytest
from skfem import Basis, ElementHex2, MeshHex
import gmsh


def checked(d, expected_sign, magnitude):
    assert np.isfinite(d).all()
    if np.max(np.abs(d))<1e-12: raise ValueError('degenerate')
    if np.min(d)<-1e-12 and np.max(d)>1e-12: raise ValueError('folded')
    assert np.allclose(d*expected_sign,magnitude,rtol=1e-10,atol=0)


def deform(p,kind):
    q=p.copy()
    if kind=='collapsed': q[:,2]=0
    if kind=='folded': q[:,0]=p[:,0]*(1-p[:,2])+(1-p[:,0])*p[:,2]
    if kind=='offset_fold': q[:,0]=p[:,0]*(1-p[:,2]/0.3)
    if kind=='reversed': q[:,0]=1-p[:,0]
    return q


def primary(kind):
    m=MeshHex.init_tensor(*([[0.,1.]]*3));m=MeshHex(deform(m.p.T,kind).T,m.t)
    from skfem.quadrature import get_quadrature
    x,_=get_quadrature(ElementHex2(),5)
    # detDF rejects any zero sample before returning the remaining signs.
    # Take det of the library's signed 3x3 derivatives at the same 27 points.
    return np.linalg.det(np.moveaxis(m.mapping().DF(x),(0,1),(-2,-1))).ravel()


def reference(kind):
    gmsh.initialize();gmsh.option.setNumber('General.Terminal',0)
    try:
        gmsh.model.add('qualification');tag=gmsh.model.addDiscreteEntity(3);mesh=gmsh.model.mesh
        typ=17; name,dim,order,count,ref,_=mesh.getElementProperties(typ);assert (dim,order,count)==(3,2,20)
        points=deform((np.asarray(ref).reshape(-1,3)+1)/2,kind)
        mesh.addNodes(3,tag,list(range(1,21)),points.ravel());mesh.addElementsByType(tag,typ,[1],list(range(1,21)))
        x=list(product(np.polynomial.legendre.leggauss(3)[0],repeat=3));_,d,_=mesh.getJacobians(typ,np.ravel(x),tag);return np.array(d)
    finally:gmsh.finalize()


@pytest.mark.parametrize('adapter,sign,mag',[(primary,-1,1.),(reference,1,.125)])
@pytest.mark.parametrize('kind,reason',[('canonical',None),('collapsed','degenerate'),('folded','folded')])
def test_registered_signed_samples(adapter,sign,mag,kind,reason):
    d=adapter(kind);assert d.shape==(27,)
    if reason:
        with pytest.raises(ValueError,match=reason):checked(d,sign,mag)
    else:checked(d,sign,mag)
