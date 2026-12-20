# G5: step-kind fixtures

Status: **passed** (2026-12-20). Rows: [G5-fixtures.json](G5-fixtures.json).

Fixtures: `backend/tests/fixtures/mel_v0_2/steps/<kind>/{pos,neg}_NN.mir`, written by
`scripts/mel_v0_2_fixtures.py`. Each negative fixture's expected code is written by hand next to its source,
and its expected line and column come from a marker the author placed where the diagnostic must start, so
the expectations are not snapshots of the compiler.

| Kind | Positive | Negative |
|---|---|---|
| sketch | 10 | 14 |
| extrude | 11 | 11 |
| revolve | 10 | 11 |
| boolean | 10 | 11 |
| fillet | 10 | 11 |
| chamfer | 10 | 11 |
| shell | 10 | 10 |
| pattern | 10 | 12 |
| sweep | 10 | 11 |
| loft | 10 | 10 |

All 213 match: every negative gives its expected code at its expected line and column; every positive
compiles, and all 101 positives also build on OCCT as exactly one valid solid.

One fixture was corrected while writing them, before the gate run: `sketch/neg_03` (under-constrained) had
its marker on the entry with one constraint, but the free coordinate in that system is the v of the next
point (the u of the earlier point is fixed by a later "vertical, u = 0"). The compiler's answer is the right
one and the marker was moved; the solver tests in `test_mel_v0_2_solver.py` check this classification
exhaustively against an independent rank computation.
