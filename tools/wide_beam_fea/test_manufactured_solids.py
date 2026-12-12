"""Qualification only, not a production grade. Predeclared tests for two non-production BVPs.

Rectangular 100x20x8 mm, E=70000 MPa, small strain. Bending: nu=0,
ux=-k*x*(z-4), uz=k*x*x/2, tip tx=-E*k*(z-4), zero body force; k=+/-1e-4/mm.
Extension: nu=.30, strain a=.0001, u=(a*x,-nu*a*(y-10),-nu*a*(z-4));
root prescribed exact trace, tip tx=E*a; other faces traction-free, body force zero.
Both are polynomial-exact in the chosen elements. See qualification-61.md for
the preregistered force, moment, and displacement criteria on both grids.
"""
from itertools import product
import subprocess
import numpy as np
import pytest
from skfem import Basis, ElementVector, ElementHex2, MeshHex, FacetBasis, LinearForm, asm, condense, solve
from skfem.models.elasticity import lame_parameters,linear_elasticity
from tools.wide_beam_fea import reference, model, replay

E=70000.; A=.0001; L=100.; W=20.; H=8.

def field(x,y,z,k):
    if k:return (-k*x*(z-H/2),0.,k*x*x/2)
    return (A*x,-.3*A*(y-W/2),-.3*A*(z-H/2))

def traction(z,k):return -E*k*(z-H/2) if k else E*A

def resultants(points, forces):
    lever_arms = np.asarray(points) - [0, W / 2, H / 2]
    return np.sum(forces, axis=0), np.sum(np.cross(lever_arms, forces), axis=0)


def sksolve(grid,k):
    m=MeshHex.init_tensor(*[np.linspace(0,s,n+1) for n,s in zip(grid,[L,W,H])]);el=ElementVector(ElementHex2());b=Basis(m,el,intorder=5)
    left=m.facets_satisfying(lambda x:np.isclose(x[0],0));right=m.facets_satisfying(lambda x:np.isclose(x[0],L));fb=FacetBasis(m,el,facets=right,intorder=5)
    @LinearForm
    def load(v,w):return traction(w.x[2],k)*v[0]
    f=asm(load,fb);K=asm(linear_elasticity(*lame_parameters(E,0 if k else .3)),b);D=b.get_dofs(facets=left).all();u=np.zeros(b.N);ids=b.split_indices()
    for c,ix in enumerate(ids):
        for i in np.intersect1d(ix,D):u[i]=field(*b.doflocs[:,i],k)[c]
    u=solve(*condense(K,f,x=u,D=D));rf=K@u-f
    tip=b.get_dofs(facets=right).all();err=[max(abs(u[i]-field(*b.doflocs[:,i],k)[c]) for i in np.intersect1d(tip,ix)) for c,ix in enumerate(ids)]

    # Each vector DOF contributes one Cartesian component at its own location.
    components = np.zeros((b.N, 3))
    for c, ix in enumerate(ids):
        components[ix, c] = 1
    applied = resultants(b.doflocs.T, f[:, None] * components)
    reaction = resultants(b.doflocs[:, D].T, rf[D, None] * components[D])
    return err, applied, reaction

def ccxsolve(grid,k,tmp):
    step=tmp/'candidate.step';replay.make_fixture(step,H);geo=model.geometry_from_step(step);mesh=tmp/'mesh.inp';xyz,mapped,_=reference.generate_mesh(step,geo,grid,mesh);fixed=mapped['support'][0];tip=mapped['load'][0];loads=dict.fromkeys(tip,0.);ny,nz=grid[1:];dy,dz=W/ny,H/nz
    # Integrate each 8-node serendipity rectangle, including shared midsides.
    ids={(round(xyz[i][1]/dy*2),round(xyz[i][2]/dz*2)):i for i in tip};g,gw=np.polynomial.legendre.leggauss(3)
    for j,l in product(range(ny),range(nz)):
        for (r,wr),(s,ws) in product(zip(g,gw),repeat=2):
            z=(l+(s+1)/2)*dz;factor=traction(z,k)*wr*ws*dy*dz/4
            for a,b in [(-1,-1),(1,-1),(1,1),(-1,1),(0,-1),(1,0),(0,1),(-1,0)]:
                N=((1+a*r)*(1+b*s)*(a*r+b*s-1)/4 if a*b else (1-r*r)*(1+b*s)/2 if not a else (1-s*s)*(1+a*r)/2);loads[ids[2*j+1+a,2*l+1+b]]+=N*factor
    deck = tmp / 'q.inp'
    reference.write_deck(deck, mesh, fixed, tip, 1, 0, 0 if k else .3)
    text = deck.read_text()
    pre = text.split('*CLOAD')[0]
    end = '*NODE PRINT' + text.split('*NODE PRINT', 1)[1]
    bc = '\n'.join(f'{i},{c},{c},{val:.12e}'
                   for i in fixed for c, val in enumerate(field(*xyz[i], k), 1))
    deck_loads = {i: f'{v:.12e}' for i, v in loads.items()}
    cload = '\n'.join(f'{i},1,{v}' for i, v in deck_loads.items())
    deck.write_text(pre.replace('CLAMP,1,3,0', bc) + '*CLOAD\n' + cload + '\n' + end)
    p = subprocess.run(['/usr/bin/ccx', '-i', 'q'], cwd=tmp, capture_output=True, timeout=90)
    assert p.returncode == 0 and b'Job finished' in p.stdout

    dat = reference.read_dat(tmp / 'q.dat')
    u = dat['displacements', 'TIP']
    assert set(u) == set(tip)
    err = np.max([np.abs(np.array(u[i]) - field(*xyz[i], k)) for i in u], axis=0)
    reactions = dat['forces', 'CLAMP']
    assert set(reactions) == set(fixed)
    applied = resultants([xyz[i] for i in deck_loads],
                         [(float(v), 0, 0) for v in deck_loads.values()])
    reaction = resultants([xyz[i] for i in reactions], list(reactions.values()))
    return err, applied, reaction

@pytest.mark.parametrize('grid',[(8,2,1),(16,4,2)])
@pytest.mark.parametrize('k',[-.0001,.0001,0])
@pytest.mark.parametrize('adapter',['primary','reference'])
def test_signed_manufactured(adapter,grid,k,tmp_path):
    err, (force, moment), (reaction_force, reaction_moment) = (
        sksolve(grid, k) if adapter == 'primary' else ccxsolve(grid, k, tmp_path)
    )
    expected_force = np.array([0 if k else E * A * W * H, 0, 0])
    expected_moment = np.array([0, -E * k * (W * H**3 / 12), 0])
    print(adapter, grid, k, 'max_tip_errors_mm', err, 'force_N', force,
          'reaction_N', reaction_force, 'moment_Nmm', moment, 'reaction_moment_Nmm', reaction_moment)
    assert np.max(err) <= 2e-6
    np.testing.assert_allclose(force, expected_force, rtol=0, atol=1e-7)
    np.testing.assert_allclose(reaction_force, -expected_force, rtol=0, atol=1e-3)
    np.testing.assert_allclose(force + reaction_force, np.zeros(3), rtol=0, atol=1e-3)
    np.testing.assert_allclose(moment, expected_moment, rtol=0, atol=1e-6,
                               err_msg='Applied moment about the root centroid')
    np.testing.assert_allclose(reaction_moment, -expected_moment, rtol=0, atol=1e-2,
                               err_msg='Clamp reaction moment about the root centroid')
