# Rectangular cantilever stiffness case

The public case `cantilever-50n` in `mirum-cad-stiffness-v1` asks for a solid beam that deflects at most **0.50 mm** under a transverse **50 N** tip load. Submit one STEP up to 8 MiB. The [machine-readable contract](../../backend/cad_evaluations/stiffness-v1.json) fixes the grading inputs and tolerances. This case has its own version and report schema.

## Geometry and operating conditions

| Item | Published condition |
| --- | --- |
| Datum | Right-handed XYZ. Put the lower corner at the origin within 0.01 mm on each axis. |
| Geometry | One complete, uniform, axis-aligned rectangular solid with six unsplit planar faces and straight edges. No holes, ribs, tapers, or fillets. |
| Dimensions | 100.00 mm along X and 8.75 mm along Y, both within 0.01 mm. Choose a thickness from 5.50 to 9.50 mm along Z. Both section dimensions must be at most one-tenth of the measured span. |
| Clamp | One planar face with outward normal −X at X = 0 within 0.01 mm. The beam model fixes transverse displacement and bending rotation at its measured end section. |
| Tip load | One planar face with outward normal +X at X = 100 mm within 0.01 mm. Apply a 50 N resultant in +Z at its measured centroid with zero applied moment. Read the centroid node's +Z displacement. |
| Material | Synthetic homogeneous linear elastic material. Young's modulus is 160 GPa, equivalent to 160,000 MPa. The Euler–Bernoulli model uses no Poisson ratio. |
| CAD numeric tolerances | Imported topology tolerance is at most 0.000001 mm. Face normals must match the corresponding axis within 1e−9 per component. Native volume and area must match the measured prism to 1e−8 relative error. |

The grader reads all STEP roots and resolves each end by its plane location and outward normal. A missing or multiply matched end invalidates the submission. It uses the measured span, width and depth in the structural solve, including variation within the dimensional tolerances. The synthetic material and boundary loads come from the case.

The [existing structural replay](../plans/checked-engineering-v1/phase-3-framework-language/handoffs/structural-cantilever.md) supplies the named-region Euler–Bernoulli solver. Its implementation requires both section dimensions to be at most one-tenth of the span. The guide's 20 mm wide, 100 mm beam exceeds that bound. The 8.75 mm width and 160 GPa modulus preserve the product of width and modulus in the guide, so the same two thicknesses give the same analytical deflection.

## Acceptance and evidence

Run 4, 8 and 16 two-node beam elements using the kernel revision and implementation digest pinned in the contract. At each resolution compare +Z displacement against `50 L³ / (3 E I)`, with `I = b t³ / 12`, using the measured geometry in mm and the modulus in MPa. Require relative analytical error, relative clamp force imbalance `|Rz + 50 N| / 50 N`, and relative force and moment equilibrium residual each to be at most 1e−7 at every resolution. Require relative displacement change between each successive mesh to be at most 1e−7, using the finer displacement as denominator. Require the finest displacement to be at most 2% of span and its estimated root bending strain to be at most 0.005.

Use the 16-element displacement as the reported value. The signed margin in mm is `0.50 − displacement`. Numerical uncertainty is the maximum of **0.001 mm**, the absolute displacement difference from the analytical value at any resolution, and the absolute change between any two successive resolutions. A margin greater than uncertainty passes. A margin less than negative uncertainty fails. Equality or overlap with the limit is inconclusive.

| Outcome | Meaning |
| --- | --- |
| `pass` | All admission and numerical checks passed, and the uncertainty interval lies below the limit. |
| `fail` | All admission and numerical checks passed, and the uncertainty interval lies above the limit. |
| `missing` | The STEP is absent or empty. |
| `invalid` | The STEP exceeds the input cap or fails format, solid, boundary, datum, or supported-geometry admission. |
| `inconclusive` | Qualified measurements straddle or touch the deflection limit. |
| `grader_failure` | The grader could not produce qualified and current evidence. |

Every score rereads a private copy of the submitted bytes. The report binds the case and grader digests, solver method and implementation digest, mesh evidence, signed margins, and verdict to the submitted STEP SHA-256. An analysis for different STEP bytes cannot establish acceptance even when the geometry measures identically. Candidate-supplied analysis plays no part in grading.

The calibration controls are an 8 mm passing reference at approximately 0.279 mm, a valid 6 mm failing control at approximately 0.661 mm, and a 6.586 mm borderline control. Boundary and stale-evidence controls must withhold acceptance. The 16 cases in `mirum-mechanical-v1` retain their original results.

The result concerns stiffness of the idealized digital beam. The model assumes small deflection and strain and omits shear deformation, clamp compliance, and three-dimensional stress concentrations. The uncertainty band covers numerical grading under these assumptions. Material variability, manufacturing variation, and strength certification are outside the case.

## Run locally

From `backend/` in Mirum's pinned Linux runtime:

```sh
python -m cad_evaluations stiffness brief
python -m cad_evaluations stiffness fixture reference reference.step
python -m cad_evaluations stiffness fixture weak weak.step
python -m cad_evaluations stiffness fixture borderline borderline.step
python -m cad_evaluations stiffness score candidate.step
```

The CLI prints the report as JSON. Read `status` or `passed` for the outcome.
