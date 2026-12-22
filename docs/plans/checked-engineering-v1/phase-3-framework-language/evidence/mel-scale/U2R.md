# MEL 0.4, U2.R: the independent rechecker covers parts and imports

Every item passes locally and in CI; merged in PR #215 (`5e36cbd`). Kevin asked for this after U2 merged
(2026-12-22). Plan section 4 of
[2026-12-22-mel-u2-imports.md](../../../../2026-12-22-mel-u2-imports.md). Machine-readable: [U2R.json](U2R.json)
(local, Python 3.11.18, 4 CPUs); CI: [U2R-ci.json](U2R-ci.json) (items 1 to 4, job `mel-u2`) and
[U2R-measured-ci.json](U2R-measured-ci.json) (item 5, job `mel-u2-measured`).

## Inputs

U2's frozen fixtures and 10,000-part tree (unchanged, SHA-256 in [U2.md](U2.md)) and a new frozen set of 72 seeded
tampers: 12 kinds on 6 import fixtures, `backend/tests/fixtures/mel_scale/u2r/tampers.json`, SHA-256
`7870730c1edfae923819f9759c4f546a70c786f8dbe8fc94bc7ed4219194c338`, written in commit `6eba928` before the first
scored run.

The first scored run failed item 2 on a fault in the gate script, not in the rechecker: it counted six fixtures
that the parser refuses (MEL-P004), which have no source map. The rechecker starts from the source map by design
(the lexer and parser are in the certificate's trusted base, as in R5), so the script now lists them as not
applicable. It also looked up the cycle fixture at a unit the rechecker never reaches. Neither the fixtures nor the
tampers were changed. After the dev build of item 5, `verified` was changed to accept a part with no `ensures`
(L1, "no requirements"): it leaves nothing unproven, and without that change no importer of such a part could
ever rely on it.

## Results

| # | Item | Result |
|---|---|---|
| 1 | The rechecker agrees on every unit of every positive fixture (IR, obligations, interface hash, cited imports, certificate) | pass: 41/41 models, 119 units |
| 2 | Every negative refused by the rechecker at the compiler's code, at the same unit | pass: 41/41 with a source map; 6 more are refused by the trusted parser (not applicable). The cycle fixture's stand-in hashes do not hash to their names, so the rechecker refuses that import as MEL-C028 (the compiler, with its hash check off for the fixture, reports MEL-C030) |
| 3 | Every unit of the 10,000-part tree | pass: 10,001/10,001 agree |
| 4 | Seeded tampers of the compiler's records caught | pass: 72/72 (every one of the 12 kinds applied: the importer IR's content hash, interface hash, part name or registry; a part certificate's interface hash or kind; an importer's citations dropped or changed; a raised level; a missing linear obligation; a missing ensures predicate) |
| 5 | Built parts (gate image): the rechecker agrees with each measured certificate; imports then count as verified | pass in CI: 30/30 fixtures, 44/44 units agree, 15/15 cited imports verified, no importer above its lowest import |

## What changed

- `mirum_recheck/derive.py`: imports, part headers, exports, point exports, `b.step.selector` (MEL-C031), parts'
  measured ensures, registry v0_9, the unit summary; `__init__.py`: `recheck_units`, unit and import comparisons,
  the level cap.
- `engineering/program/part_units.py`: `verified` needs the rechecker's verdict and accepts L1 with no
  requirements.
- MEL 0.1 to 0.4 without imports are unchanged: the rechecker's path for them is the same code (R5's tests pass).

## CI run

GitHub Actions run 50963133947 on the PR's merge commit `5f97ad2` (head `4449e13`), every job green.

- `mel-u2` (Linux, Python 3.11.18, 4 CPUs): items 1 to 4 as above: 41/41 positive models and 119 units agree,
  41 negatives at the compiler's code plus 6 parser refusals, 10,001/10,001 tree units, 72/72 tampers caught.
- `mel-u2-measured` (gate image `sha256:d5370469015d3175daec427e31a978ee50f6b5e0d525ab17de84bd744cfe4986`, Python
  3.10.22, 4 CPUs, no network): item 5, 30/30 fixtures, 44/44 units agree, 15/15 imports verified.

### CI on this record's own PR (#218)

The first run of "MEL U2 part imports (Linux)" on PR #218 (run 50968134186) reported an M3 verdict digest of
`84565417…` in its unchanged() check, against `522aaad3…` everywhere else (main's own run, PR #217, local). The
change in that PR was docs only. The M3 corpus holds rows whose verdict is the 2 s compile deadline, and unchanged()
ran last, in the same process as the tree gate's frozen million-object model, on a slower runner. Call: the
harness now computes the 0.1 to 0.3 digests first, before the tree gate is built; nothing scored changed, and
the expected digests are unchanged.
