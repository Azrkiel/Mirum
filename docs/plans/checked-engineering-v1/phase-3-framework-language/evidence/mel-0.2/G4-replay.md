# G4: v0.1 sources replay byte-identical

Status: **passed** (2026-12-20).

All 14 v0.1 `.mir` sources in the repository (beam/cantilever, editable plate, equipment bay, thermal bar,
PicoGK reference, and the P03/F06/F08 beam fixtures) were compiled and formatted twice: once with the code at
`main` = `b2526e1` (a git worktree) and once with the M1 branch. For every file the SHA-256 of the canonical IR
JSON, the semantic hash, the source hash, the brief hash, the language version and the formatter output are
identical (`cmp` of the two digest files: no difference).

- Golden digest (made on `b2526e1`): `backend/tests/fixtures/mel_v0_2/replay_v0_1_golden.json`
- Script: `scripts/mel_v0_1_replay_digest.py`
- Test that repeats the comparison on every run: `backend/tests/test_mel_v0_2_replay.py`
