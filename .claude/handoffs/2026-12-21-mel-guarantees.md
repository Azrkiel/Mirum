# Handoff: MEL guarantees (R1 onward)

Date: 2026-12-21. Follows [2026-12-20-mel-speed.md](2026-12-20-mel-speed.md) (S1 to S3 and R5, all merged).
Source: Kevin's doc "MEL and Rattle: compile-time guarantees". Kevin chose R1 next, opened the MEL language for
it, and left design calls to the lead; merge is allowed when full CI is green, every gate item passes with
evidence, 0.1 and 0.2 output stays byte-identical and no cache certifies a result or changes STEP output.

## Where it stands

- **R1 (operator obligations, MEL 0.3):** PR #206, branch `mel-guarantees/r1-obligations`. MEL 0.3 = 0.2 plus
  `+ - * / ( )` and `sqrt`; MEL-C024 and C026; spec `LANGUAGE-0.3.md`; plan `docs/plans/2026-12-21-mel-r1.md`;
  evidence `evidence/mel-guarantees/R1.md` and `R1.json`. All six gate items pass in CI.
- **R2 (linear solids, MEL 0.3):** PR #207, branch `mel-guarantees/r2-linear`. Every solid moved once or the
  output; `copy` step; MEL-C022 and C023; `mel migrate` (`engineering/language/migrate.py`); plan
  `docs/plans/2026-12-21-mel-r2.md`; evidence `evidence/mel-guarantees/R2.md` and `R2.json`. The doc's two open
  questions were decided: error from 0.3, explicit copy step.
- **Later:** R3 component contracts needs MEL 0.4 and M3; R4 typed faces needs MEL 0.5; U1 (query-based compiler)
  needs S2 (done), and its multi-unit test needs 0.4.

## Rules carried

- Freeze every corpus with its SHA-256 before its first scored run; never tune it afterwards.
- Keep 0.1 and 0.2 output byte-identical (G5, G6, G8 regeneration; the 0.2 replay test; R5's gate).
- No live model calls, no paid services, no deploys, never push to `main`.

## Commands

`PYTHONPATH=.:backend python scripts/mel_r1.py all --out R1.json` (pure Python; `verdicts` alone for the
cross-platform digest) and `PYTHONPATH=.:backend python scripts/mel_r2.py all --out R2.json`. CI: `mel-r1` and `mel-r2` (Linux, quick checks), the R1 step in `mel-frontend-windows`, and `mel-r5`
for `mel-guarantees/` PRs.
