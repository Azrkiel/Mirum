# G9: mathematical verification (owner request, 2026-12-20)

Status: **passed** (2026-12-20), run after all other work was done.

The owner asked for mathematical test cases written with the code, so the code can be verified with discrete
math, and for that verification to be run at the end. The tests are in `backend/tests/test_mel_v0_2_*.py`
(plan section 6.4 lists the property behind each). For this run Hypothesis used fresh random inputs (profile
`nightly`, not the fixed CI seed) with raised example counts.

| File | What it proves | Tests | Examples per property | Result |
|---|---|---|---|---|
| `test_mel_v0_2_solver.py` | Sketch classification equals an independent prefix-rank computation over the rationals, exhaustively for all 64 constraint subsets on one point and all 1,369 ordered constraint choices on two points; solutions satisfy every equation exactly; translation invariance; segment-intersection symmetry; circle centre recovery | 6 | 5,000 | passed |
| `test_mel_v0_2_language.py` | Dimension vectors (density = M - 3L); each literal is the exact decimal product rounded once; bare numbers are dimensionless; IR bytes are a function of the source (also in a fresh interpreter with another hash seed); shortest round-trip numbers; the fixed-requirements hash is invariant under construction edits and changes under requirement and read-let edits; one-way flow; caps and additive work units; all 213 fixtures; formatter idempotence and comment preservation | 243 | 5,000 | passed |
| `test_mel_v0_2_geometry_math.py` | Green's theorem equals a triangle fan for random star polygons; arc closed forms equal the limit of a 20,000-gon; fillet spandrel area and centroid; torus-sector centroid radius R + r²/(4R) by numerical integration; frustum = prismatoid; every extrude and revolve answer of the frozen corpus re-derived from the compiled IR (A·h, Pappus) | 84 | 5,000 | passed |
| `test_mel_v0_2_replay.py` | v0.1 replay (G4) | 15 | n/a | passed |
| `test_mel_v0_2_occt.py` | On OCCT: a corpus sample within 1e-6; box volume and centroid; inclusion-exclusion V(A∪B) + V(A∩B) = V(A) + V(B); fillet loss (1 - π/4) r² h and chamfer loss r² h / 2; open-top shell volume; supports() first with no fallback; a failed proposal keeps the last accepted revision; measured requirements | 27 | 100 | passed |

Totals: 375 tests passed, 0 failed. Commands:

```
HYPOTHESIS_PROFILE=nightly MIRUM_HYPOTHESIS_EXAMPLES=5000 python -m pytest -q backend/tests/test_mel_v0_2_solver.py \
  backend/tests/test_mel_v0_2_language.py backend/tests/test_mel_v0_2_geometry_math.py backend/tests/test_mel_v0_2_replay.py
HYPOTHESIS_PROFILE=nightly MIRUM_HYPOTHESIS_EXAMPLES=100 python -m pytest -q backend/tests/test_mel_v0_2_occt.py
```

In CI the same files run with the shared `ci` profile (fixed seed, 200 examples for pure properties, 25 or 10
for CAD ones); the OCCT file needs the CAD gate image and skips without OCP.

Not measured: Windows byte identity of the IR. The IR is canonical JSON (sorted keys, ASCII, `repr` floats,
no platform calls), and the fresh-interpreter test shows it does not depend on hash seeds, but no Windows run
was available.
