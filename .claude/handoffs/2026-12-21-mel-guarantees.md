# Handoff: MEL guarantees (R1 onward)

Date: 2026-12-21. Follows [2026-12-20-mel-speed.md](2026-12-20-mel-speed.md) (S1 to S3 and R5, all merged).
Source: Kevin's doc "MEL and Rattle: compile-time guarantees". Kevin chose R1 next, opened the MEL language for
it, and left design calls to the lead; merge is allowed when full CI is green, every gate item passes with
evidence, 0.1 and 0.2 output stays byte-identical and no cache certifies a result or changes STEP output.

## Where it stands

- **R1 (operator obligations, MEL 0.3):** merged (PR #206, `677fd76`), branch `mel-guarantees/r1-obligations`. MEL 0.3 = 0.2 plus
  `+ - * / ( )` and `sqrt`; MEL-C024 and C026; spec `LANGUAGE-0.3.md`; plan `docs/plans/2026-12-21-mel-r1.md`;
  evidence `evidence/mel-guarantees/R1.md` and `R1.json`. All six gate items pass in CI.
- **R2 (linear solids, MEL 0.3):** merged (PR #207, `7d750a8`), branch `mel-guarantees/r2-linear`. Every solid moved once or the
  output; `copy` step; MEL-C022 and C023; `mel migrate` (`engineering/language/migrate.py`); plan
  `docs/plans/2026-12-21-mel-r2.md`; evidence `evidence/mel-guarantees/R2.md` and `R2.json`. The doc's two open
  questions were decided: error from 0.3, explicit copy step.
- **MEL 0.4 (Kevin: "yes, start mel 0.4"):** plan `docs/plans/2026-12-21-mel-0.4-components.md`, spec
  `LANGUAGE-0.4.md`. M3 components: branch `mel-0.4/m3-components`, corpus `backend/tests/fixtures/m3/corpus.json`
  (frozen, `24fe6769…`), gate `scripts/mel_m3.py all`, CI job `mel-m3`, evidence `evidence/mel-0.4/M3.md`.
  R3 contracts: branch `mel-0.4/r3-contracts`, plan `docs/plans/2026-12-21-mel-r3-contracts.md`, spec
  LANGUAGE-0.4.md section 12, corpus `backend/tests/fixtures/r3/corpus.json` (frozen, `e7f5bc7a…`), gate
  `scripts/mel_r3.py all` (CI `mel-r3`) and `measured` in the gate image (CI `mel-r3-measured`), evidence
  `evidence/mel-0.4/R3.md`. U1 query compiler: branch `mel-scale/u1-query`, plan
  `docs/plans/2026-12-22-mel-u1-query.md`, modules `engineering/language/query/` and `program/content_store.py`,
  frozen stand-ins `backend/tests/fixtures/mel_scale/u1/` (manifest `e7048963…`, edits `27dbc420…`), gate
  `scripts/mel_scale_bench.py u1` (CI `mel-u1`, mel-scale/ branches), evidence `evidence/mel-scale/U1.md`. Next: U2
  part imports (Kevin approves the imports spec section before its code merges). R4 typed faces needs MEL 0.5.

## Rules carried

- Freeze every corpus with its SHA-256 before its first scored run; never tune it afterwards.
- Keep 0.1, 0.2 and 0.3 output byte-identical (G5, G6, G8 regeneration; the 0.2 replay test; R1 and R2 verdict
  digests; R5's gate). R5's seeded faults are text edits of the compiler: keep their anchors (a test checks).
- No live model calls, no paid services, no deploys, never push to `main`.

## Commands

`PYTHONPATH=.:backend python scripts/mel_r1.py all --out R1.json` (pure Python; `verdicts` alone for the
cross-platform digest) and `PYTHONPATH=.:backend python scripts/mel_r2.py all --out R2.json`, `scripts/mel_m3.py all` and
`scripts/mel_r3.py all`. CI: `mel-r1`, `mel-r2`, `mel-m3` and `mel-r3` (Linux, quick checks), the R1 step in
`mel-frontend-windows`, `mel-r5` for `mel-guarantees/` and `mel-0.4/` PRs, and `mel-r3-measured` for `mel-0.4/`.

## State on 2026-12-22

U1 (query compiler) merged as PR #211 (`256b79c`). The U2 spec (LANGUAGE-0.4.md section 13) was approved by Kevin and
merged as PR #212; U2 merged as PR #213 (`5db4556`), gate `scripts/mel_u2.py all` and `measured`, CI jobs
`mel-u2` and `mel-u2-measured`. Kevin then asked for rechecker support for parts and imports (U2.R, `scripts/mel_u2r.py`, branch
`mel-0.4/u2-recheck`) and then U3 placements (MEL 0.5), whose spec section goes to Kevin before its code merges.
