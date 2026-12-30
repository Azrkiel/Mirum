# Manufactured solid qualification

Preregistered before execution at baseline `f3a7a5f20cfaf12e9b420a694d59e62bbd033e61` under governing handbook §6.1. Apply these predictions to scikit-fem Q2 and Gmsh/CalculiX C3D20 on both `(8, 2, 1)` and `(16, 4, 2)` element grids of the 100 × 20 × 8 mm prism.

Use right-handed XYZ coordinates, with X along the span. For both the tip loads and clamp reactions, sum `r × F` about the root centroid `(0, 10, 4)` mm. The tip traction is axial, so its X offset contributes no moment. Body force and the tractions on the four side faces are zero in all cases.

For bending at `ν = 0`, the prescribed field gives axial traction `−E κ (z − 4)` at the tip. Its force integrates to zero by symmetry, and its Y moment is `−E κ I_y`, where `E = 70000 MPa` and `I_y = 20 × 8³ / 12 mm⁴`. Symmetry in Y makes the Z moment zero. The exact tip displacement is `u_x = −κ × 100 × (z − 4)`, `u_y = 0`, and `u_z = κ × 100² / 2` in mm.

For extension at `ν = 0.30`, the uniform axial strain `a = 0.0001` and lateral strains `−ν a` give uniaxial stress `E a`. The tip force is `E a × 20 × 8 = 1120 N` through the centroidal axis. The exact tip displacement is `(0.01, −ν a (y − 10), −ν a (z − 4))` in mm. In all cases the prescribed root displacement is the exact field trace. Static equilibrium gives the analytical clamp force and moment by reversing the analytical tip values.

| Case | Applied force (N) | Clamp reaction (N) | Applied moment (N·mm) | Clamp moment (N·mm) |
| --- | --- | --- | --- | --- |
| Bending, `κ = −0.0001 mm⁻¹` | `(0, 0, 0)` | `(0, 0, 0)` | `(0, +17920/3, 0)` | `(0, −17920/3, 0)` |
| Bending, `κ = +0.0001 mm⁻¹` | `(0, 0, 0)` | `(0, 0, 0)` | `(0, −17920/3, 0)` | `(0, +17920/3, 0)` |
| Extension | `(+1120, 0, 0)` | `(−1120, 0, 0)` | `(0, 0, 0)` | `(0, 0, 0)` |

Absolute limits apply to each component on every grid and path. Compare both moments directly with their respective analytical targets.

| Quantity | Maximum absolute error |
| --- | --- |
| Tip displacement at every tip DOF | `2e-6 mm` |
| Applied force | `1e-7 N` |
| Clamp reaction force | `1e-3 N` |
| Net force (applied plus clamp reaction) | `1e-3 N` |
| Applied moment | `1e-6 N·mm` |
| Clamp reaction moment | `1e-2 N·mm` |

The applied moment allowance covers quadrature roundoff and CalculiX load serialization. The clamp allowance covers CalculiX text reaction precision across the 10 mm maximum lever arm for a single Cartesian moment term, using the existing `1e-3 N` force allowance as a precision scale.
