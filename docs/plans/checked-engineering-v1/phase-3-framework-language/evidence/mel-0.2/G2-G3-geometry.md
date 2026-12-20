# G2 geometry and G3 STEP re-read

Status: **passed** (2026-12-20). It passed on the first run on the frozen corpus (manifest SHA-256
`c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4`), and again with the same numbers on the
final code after the step post-condition fix of G8. Machine-readable rows:
[G2-G3-geometry.json](G2-G3-geometry.json).

Command: `PYTHONPATH=.:backend python scripts/mel_v0_2_gates.py geometry --jobs 4 --freecad-python <fc python>`
Environment: Ubuntu 24.04, Python 3.13, cadquery-ocp 7.8.1.1.post1 (repo pin), FreeCAD from conda-forge
(micromamba env), OCCT worker `_occt_construct_worker.py`.

| Check | Rule | Result |
|---|---|---|
| Programs built | 154 of 154 | 154 |
| Volume (kernel) | <= 1e-6 relative | max 1.06e-15 |
| Volume (OCCT re-read of the STEP) | <= 1e-6 relative | max 8.97e-13 |
| Centroid (kernel) | <= 1e-6 mm | max 5.88e-11 mm |
| Centroid (re-read) | <= 1e-6 mm | max 5.91e-11 mm |
| Bounding box (planar-faced programs) | <= 1e-6 mm | max 1.0e-7 mm (OCCT's bounding-box enlargement) |
| OCCT re-read: exactly one valid solid | 154 | 154 |
| FreeCAD re-read: exactly one valid solid | 154 | 154 |

The FreeCAD half ran locally: FreeCAD is not in `Dockerfile.verify`, so CI cannot repeat it. The OCCT half
is repeatable in the CAD gate image.
