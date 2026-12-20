# MEL 0.2 gate evidence (J2 M1)

Plan: [2026-12-20-mel-0.2.md](../../../../2026-12-20-mel-0.2.md). Spec: [LANGUAGE-0.2.md](../../LANGUAGE-0.2.md).

| Gate | Result | Evidence |
|---|---|---|
| G1 corpus frozen (>= 150, hash before any run) | passed: 154 programs | [G1-corpus.md](G1-corpus.md) |
| G2 geometry (1e-6 relative volume, 1e-6 mm positions) | passed: 154/154 | [G2-G3-geometry.md](G2-G3-geometry.md) |
| G3 STEP re-read as one valid solid by OCCT and FreeCAD | passed: 154/154 each | [G2-G3-geometry.md](G2-G3-geometry.md) |
| G4 v0.1 replay byte-identical | passed: 14/14 | [G4-replay.md](G4-replay.md) |
| G5 >= 10 positive and >= 10 negative fixtures per step kind, code and span | passed: 213/213 | [G5-fixtures.md](G5-fixtures.md) |
| G6 formatter idempotent, every comment kept | passed: 734 sources | [G6-formatter.md](G6-formatter.md) |
| G7 10,000 fuzzed sources, no crash, 2 s deadline | passed | [G7-fuzz.md](G7-fuzz.md) |
| G8 unsupported requests typed with span, last accepted revision kept | passed after one fix | [G8-unsupported.md](G8-unsupported.md) |
| G9 mathematical verification | passed: 375/375 | [G9-math-verification.md](G9-math-verification.md) |
