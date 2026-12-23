# J3 repair rates for MEL: the harness (offline)

Plan: [2026-12-22-mel-j3-repair-and-u4-shared.md](../../../../2026-12-22-mel-j3-repair-and-u4-shared.md). Code:
`scripts/mel_j3_repair.py` (freeze, rehearse, live), gate `scripts/mel_j3r_gate.py`, tests
`backend/tests/test_mel_j3_repair.py`, slice `backend/tests/fixtures/j3r/slice.json`.

The live run was made by the owner on his own machine (his ChatGPT plan through the Codex CLI; refused in CI because
this repository is public). Its summary is below; the per-case rows stay on that machine.

## Live result (2026-12-23)

From the summary line Kevin pasted from his own machine ([J3R-live.json](J3R-live.json)): status complete, 90 of 90
cases scored, slice SHA-256 equal to the frozen one, 122 of the 180 approved calls, 0 provider errors. Model:
`codex-default` (Codex chose; the exact model is not recorded).

| Level | First attempt | Within two attempts |
| --- | --- | --- |
| Patch applies | 71 of 90 (79%) | 77 of 90 (86%) |
| Compiles | 59 of 90 (66%) | 71 of 90 (79%) |
| Compiles and keeps every step | 55 of 90 (61%) | 65 of 90 (72%) |

By code, within two attempts: 13 of the 18 codes compile in every case (C003, C004, C007 to C010, C012, C022 to
C024, C026, R001, R007). The weak ones are MEL-C027 (0 of 6), MEL-R002 (0 of 2), MEL-C006 (1 of 6), MEL-R008 (1 of
4) and MEL-C005 (3 of 6). The second attempt, which sees its own diagnostic, lifts compiling from 59 to 71; it
carries MEL-C004 from 0 to 4 and MEL-R001 from 0 to 2.

This is a Codex model's rate with M4's repair facts and patch format, not the app's configured provider. It says
which diagnostics carry enough for a repair and which do not; it does not certify any repaired design (the patched
sources were never built).

## Comparison run (built 2026-12-23, waiting on the owner's run)

The live result has nothing to compare against: Codex might repair many of these programs from the bare source. At
Kevin's request (2026-12-23) the harness has a control mode (`live --control`) over the same frozen slice. It keeps
the instructions, the source, the patch format, two attempts and the scoring, and leaves out everything the
compiler says: no code, place, message or repair facts, and a retry learns only that its patch still does not give a
program that compiles. The instructions themselves name no case. `compare --full-run DIR --control-run DIR` pairs
the two runs by case and prints each level for both, the cases only one run repaired, an exact sign test on those,
and the codes.

What the comparison cannot settle: one run of each; `codex-default` can change model between CLI versions and over
time (each run records its `codex --version`, and the comparison prints both); a repair that compiles is not shown to
be the right design.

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
