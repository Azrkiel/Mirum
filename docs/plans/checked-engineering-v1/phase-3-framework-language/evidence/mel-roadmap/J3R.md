# J3 repair rates for MEL: the harness (offline)

Plan: [2026-12-22-mel-j3-repair-and-u4-shared.md](../../../../2026-12-22-mel-j3-repair-and-u4-shared.md). Code:
`scripts/mel_j3_repair.py` (freeze, rehearse, live), gate `scripts/mel_j3r_gate.py`, tests
`backend/tests/test_mel_j3_repair.py`, slice `backend/tests/fixtures/j3r/slice.json`.

No live call was made. The live run waits on the owner: it uses his ChatGPT plan through the Codex CLI on his own
machine, and is refused in CI because this repository is public.

## The slice

Frozen before any scored run: SHA-256 `0be971f1eca0f3244a183575856a703146e44ae3b907fbf85e0622052d4eff47`, seed
20261222. 90 failing programs from the M1, R1, R2, M3 and R3 corpora in 18 diagnostic codes, at most 6 a code
(MEL-C003 to C010, C012, C022 to C024, C026, C027, R001, R002, R007, R008). Left out: 36 MEL-C025 cases, whose
repair needs a person.

## Local gate run (`J3R-gate-local.json`)

| Item | Result |
| --- | --- |
| 1. Slice frozen | passed: the pinned SHA-256, 90 cases, 18 codes, at most 6 a code, no person-only code |
| 2. Loop end to end | passed. The suggested-fix rehearsal scores 90 of 90 cases: 6 apply, 4 compile, 0 keep every step (the complete suggested fixes remove dead bodies; this is a baseline for what the facts alone do, not a model's rate). Recorded answers: `r1/r1-291` fails then compiles on its second attempt, `m3/m3-147` compiles at once |
| 3 to 5. Harness tests | passed, 11 of 11: Codex read-only in an empty directory, no user config, rules or API key; the ledger never passes its cap; usage limit pauses and resume carries on; errors not retried; live refused in CI and without a cap and confirmation |
| 6. Frozen outputs | passed: 617 of 617 files unchanged |

## CI

Merged as PR #229 (`b1cc8a7`, head `60cfb62`) with every CI job green. Job `mel-j3r` (run 51189397171, Python 3.11)
passes all items with the same counts as locally ([J3R-gate-ci.json](J3R-gate-ci.json)): the pinned slice, the
suggested-fix rehearsal at 6 applied and 4 compiling of 90, the recorded verdicts, 11 of 11 harness tests, 617 of
617 frozen files.
