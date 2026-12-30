# Wide-beam check: scope, error classes and conventions

Companion to the [qualification protocol](wide-beam-qualification.md), [CLI protocol](wide-beam-cli-protocol.md), [manufactured solids](../../tools/wide_beam_fea/qualification-61.md) and [affine checks](../../tools/wide_beam_fea/qualified-affine-checks.md). The protocol and affine-check files are part of the solver identity in every receipt, so they are not edited. This page adds statements they leave out. It changes no limit, method or verdict.

## What the check covers

The case is a linear-static digital fixture with one requirement: stiffness under the one declared load. It does not assess yield, fatigue, buckling, fastener strength, manufacturing tolerances, or personal or equipment safety. Each needs its own evidence.

The allowance `U` covers the registered numerical checks under this model. It has no assigned statistical coverage probability. It excludes clamp flexibility, actual material scatter and instrument uncertainty. A physical comparison needs separate evidence.

## What each numerical check measures and which error it can detect

| Check | Measured quantity | Class of error it detects |
| --- | --- | --- |
| Boundary binding | Face area, centroid, normal and node set of the clamp and tip on each mesh | Load or clamp on the wrong, partial or split face |
| Mesh quality | Element count and type, signed determinants, volume, edge aspect ratio | Folded, inverted, degenerate or missing elements |
| Equilibrium | Applied force and tip couple, clamp reaction force and moment, free-DOF residual | Wrong load size, direction or line of action; incomplete solve |
| Convergence | Last two changes of mean tip displacement on each path | Discretization error that is not shrinking |
| Tensile patch | Mean +X tip displacement at ν = 0 against `F L / (E A)` | Wrong modulus, area, units or readout on the reference path |
| Solver agreement | Difference of the finest mean +Z tip displacements | An error present in only one path |
| Manufactured bending and extension | Tip displacement at every DOF, forces and moments against exact fields | Element, constitutive or assembly error, including Poisson coupling |
| `test_malformed_samples` | Count, type and finiteness of determinant samples | Unusable mesh data accepted as valid |
| `test_empty_mesh` | Element count | A mesh without elements accepted as valid |
| `test_degeneracy_threshold` | Signed determinant against `1e-12 × cell volume / scale` | Zero-volume or folded cells near the threshold |
| `test_tip_weight_cleanup` | Fraction of load weight outside the tip DOFs | Load leaking off the loaded face |
| `test_nonuniform_readout` | Area mean of a nonuniform tip field on both paths | Averaging nodes equally instead of by area |
| Settings check, `applied.*` rows | Force, couple, distribution, clamp and readout from one coarse solve per path | Solver code that applies something other than the reviewed case |

An error shared by both paths, such as a wrong case value, is outside solver agreement. The settings check compares both paths with the reviewed case for that reason.

## Registered readout field

The affine-check note registers `u_z = (z/h)²`, whose exact face mean is 1/3. The first version of `test_nonuniform_readout` used `(1 + y/b)(z/h)²`, whose exact mean is 1/2. The test now runs both. Each is compared with its own exact mean within 1e-12.

## Node order and sign of the determinant

**Primary path (scikit-fem 11.0.0, `MeshHex`, `ElementHex2`).** Reference vertices are listed in this order: (1,1,1), (1,1,0), (1,0,1), (0,1,1), (1,0,0), (0,1,0), (0,0,1), (0,0,0). They are followed by 12 edge nodes, 6 face nodes and 1 interior node. For the structured mesh the matching physical corners are (0,0,0), (0,1,0), (1,0,0), (0,0,1), (1,1,0), (0,1,1), (1,0,1), (1,1,1). The reference axes therefore run along −Z, −X and −Y. This left-handed map gives `det DF < 0` for every valid brick. The mesh gate requires that sign before taking the magnitude.

**Reference path (Gmsh 4.8.4 type 17, exported as CalculiX C3D20).** Gmsh orders a valid brick right-handed on a reference cube from −1 to 1, so `det J > 0`. The mesh gate requires that sign.

The two signs are conventions of the libraries. Compare signs only within one library. Compare magnitudes after scaling by the reference volume, 1 for scikit-fem and 8 for Gmsh.
