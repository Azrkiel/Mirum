"""Independent admissible displacement certificate, not an upper bound or a physical test.

Use Legendre products on [-1,1]^3, with x factor P_i(x)-(-1)^i so all
components vanish on the clamped end. Symmetry reduces the trial space.
For any trial u, 2 L(u)-a(u,u) <= L(u_exact) by positivity of strain
energy. L is uniform end traction, so division by 50 N yields mean tip mm.
Only the choice of trial coefficients uses floating point. The certificate
integrates their rounded values exactly using rational polynomial moments.
"""
from fractions import Fraction as Q
from math import lcm
import json


def certify():
    import numpy as np
    from scipy.linalg import solve

    lengths = (Q(100), Q(20), Q('6.56162'))
    force = 50
    nu = Q(3, 10)
    mu = Q(70000) / (2 * (1 + nu))
    lam = 2 * mu * nu / (1 - 2 * nu)
    degrees = (30, 12, 12)
    # Ordered basis index: component, axial, width, depth.
    basis = np.array([(c, i, j, k) for c in range(3) for i in range(1, degrees[0]+1)
                      for j in range(int(c == 1), degrees[1]+1, 2)
                      for k in range(int(c != 2), degrees[2]+1, 2)])
    size = len(basis)
    load = [2*force if c == 2 and i % 2 and j == k == 0 else 0 for c,i,j,k in basis.tolist()]
    # Derivative of P_i has coefficient 2n+1 for each lower n of opposite parity.
    # Moment tables are averages, scaled by a common denominator per axis.
    moments = []
    volume = lengths[0]*lengths[1]*lengths[2]
    for axis, degree in enumerate(degrees):
        den = lcm(*range(1, 2*degree+2, 2))

        value = np.eye(degree+1, dtype=np.int64)
        if axis == 0:
            value[:, 0] -= (-1)**np.arange(degree+1)
        derivative = np.zeros_like(value)
        for i in range(1, degree+1):
            for n in range(i-1, -1, -2):
                derivative[i, n] = 2*n+1
        weights = np.array([den // (2*n+1) for n in range(degree+1)], dtype=object)
        volume /= den
        moments.append({(i,j): (a*weights) @ b.T for i,a in enumerate((value,derivative))
                        for j,b in enumerate((value,derivative))})

    def blocks():
        for c in range(3):
            for d in range(3):
                rows = np.flatnonzero(basis[:,0] == c)
                cols = np.flatnonzero(basis[:,0] == d)
                # lambda div u div v + mu (grad u : grad v + grad u : grad v^T)
                terms = [(lam,c,d), (mu,d,c)]
                if c == d:
                    terms.extend((mu,k,k) for k in range(3))
                for mod,i,j in terms:
                    scale = 4*volume*mod/(lengths[i]*lengths[j])
                    factors = []
                    for k in range(3):
                        matrix = moments[k][k == i,k == j]
                        factors.append(matrix[np.ix_(basis[rows,k+1],basis[cols,k+1])])
                    yield rows, cols, scale, factors

    stiffness = np.zeros((size,size))
    for rows,cols,scale,(x,y,z) in blocks():
        stiffness[np.ix_(rows,cols)] += float(scale)*x.astype(float)*y.astype(float)*z.astype(float)
    unit = 10**15
    coeff = [int(round(v*unit)) for v in solve(stiffness,load,assume_a='pos')]
    energy = Q(0)
    for rows,cols,scale,(x,y,z) in blocks():
        a,b = np.nonzero((x != 0) & (y != 0) & (z != 0))
        energy += scale*sum(coeff[r]*coeff[s]*u*v*w for r,s,u,v,w in zip(
            rows[a].tolist(),cols[b].tolist(),x[a,b].tolist(),y[a,b].tolist(),z[a,b].tolist()))
    work = sum(f*c for f,c in zip(load,coeff))
    lower = (2*work*unit-energy)/(force*unit**2)
    return dict(scope='continuum_regression_only', depth_mm='6.56162',
                lower_nm=lower*10**6//1, rounding='floor',
                exact_mm=str(lower), trial_dimension=size, degrees=degrees)


if __name__ == '__main__':
    print(json.dumps(certify(), sort_keys=True))
