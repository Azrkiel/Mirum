# M0 — small glider contract, v1

This offline experiment checks an interface, not a flight prediction. No optimizer, model dispatch, training, product routing, physics approval or release. The single supported input is the pinned Uyan glider example. Its full request, tail, fuselage and unmeasured wing fields are preserved in record.json; only projected span, root chord and taper come from STEP. A 1 mm datum extrusion is a planform witness, not a physical wing or aircraft assembly. Never use its volume for mass or aerodynamic analysis.

## Inventory and decisions

- `runtime.json` locks repository bases, Python 3.12.13, installed distribution versions, Reverie bytes and the local Windows debug executable. `m0.py` binds its own bytes in the run. Source gates compare Git subtrees and refuse tracked edits and ordinary untracked files there: Mirum `backend/engineering`, Uyan `src/uyan`, Morpheus `native`. This assumes trusted local checkouts, environment and imports. It is not attestation of packages or protection against hostile filesystem changes.
- Mirum and Uyan root licenses: MIT. Morpheus native Cargo manifest: UNLICENSED. Keep the binary local. Third-party redistribution and commercial clearance not evaluated. Rust/Cargo 1.100.1, locked Cargo dependencies. No dependency source or solver executable bundled.
- Mirum original checkout was behind and had untracked material. Isolated base d623590a only. Detached kernel 4cd5dfc; no installed kernel update. Uyan 5ac2aad includes bench/air 5a4d30c and bench/engines 000142f as ancestors. Since plan 6b6f988 only the tail rejection test changed. Earlier f8bf2ca had 51 passes and one tail-fixture failure; upstream added a root chord change, no solver edits. Final glider suite: 52 passed. Mirum and Uyan engine evolve.py matched; use Mirum as future search owner. No search here.
- No active Docker containers or matching morpheus/pytest/foamRun host processes observed at preflight. This is not a reservation or a survey of remote jobs. No shared study, accepted artifact, or previous ledger was reused. Unique run folders refuse overwrite. No paid resources.
- Prior evidence: Uyan tests/gliders/test_bench.py registers a 115.4 ± 0.05 m regression, **not** flight data. Mirum backend/tests/test_morpheus_construct.py exercises the opt-in construction adapter. Uyan docs/gliders.md applies to small, slow unpowered gliders only.

## Contract and failure rules

`mirum.glider.m0/1` is canonical UTF-8 JSON, sorted keys, compact separators, no nonfinite numbers. Required fields: schema, run (hex UUID), units, frame, scope, runtime, version, geometry (STEP SHA-256), measured, design, report. Use the original external record pin; never obtain trust from a replacement summary. The full nested report is retained and byte-bound; semantic checks cover baseline checks, span and glide results, not independent solver reconstruction.

Reverie 0.10 → Mirum compile_construction → Morpheus construct → STEP → OCCT reimport → Uyan gliders.glider. Right projected half, root leading edge origin, +X aft, +Y starboard, +Z up. CAD mm; lengths m, angles deg, mass kg, time s, taper dimensionless. One transferred valid solid, eight expected vertex coordinates rounded to six decimals in mm. Double measured half-span; convert mm to m. Divide tip chord by root chord. Uyan wing_ref.b is a separate 3D reference span. Do not equate it with projected span. This is not general shape equivalence, manufacturing tolerance, material or structure verification.

PASS requires the pinned baseline plus three exact refusals. Wrong geometry units → units; absent design → missing_field; changed STEP under the original geometry digest → stale_geometry. Disposable mutations use a freshly computed outer pin so the intended check actually runs. Invalid input → refusal, not a low fitness score. A missing artifact, crashed tool or failed control leaves the run on HOLD; a partial folder never counts. No silent retries. A replay checks the original bytes, rebuilds the Uyan reference geometry to verify its span, and repeats the controls. It does not rerun the glide simulation. Editing m0.py changes its digest and invalidates this replay; retain the original source with the evidence. Physical validation NOT RUN.

## Run from Mirum-M0 (Windows Git Bash)

Use sibling M0-uyan and M0-kernel checkouts at the runtime.json revisions. Build in `M0-kernel/native` with `MORPHEUS_COMMIT=$(git rev-parse HEAD) cargo build --locked --bin morpheus`. Provision an isolated uv environment with Python 3.12.13, Uyan[test] and cadquery-ocp==7.8.1.1.post1, constraining dependencies to runtime.json. Different builds can produce different binary hashes. A new runtime needs a separately reviewed lock and fresh run; never change existing evidence to make replay pass.

```bash
export MIRUM_MORPHEUS_BIN="$(cygpath -am ../M0-kernel/native/target/debug/morpheus.exe)"
export PYTHONPATH='backend;../M0-uyan/src;research/evolution_m0'
PY=../M0-env/Scripts/python
$PY -m pytest -q -c research/evolution_m0/pytest.ini research/evolution_m0
$PY -m m0 ../M0-new-run
# Pinned local evidence replay (not a new simulation):
$PY -m m0 ../M0-contract-20270101-A --replay 11ce353a9d518c6fb16d404e4ee7b7b8b7af965a6e423615b9146a2e222d6330
```

## Local result

Run aa866f55bb834c8c8b0d893863d7782d: 1.1 m projected span, 0.15 m root chord, taper 0.6. Uyan predicted 115.3553495064326 m from 10 m. Baseline and all three controls passed, including separate replay. M0 tests: 14 passed; Uyan gliders: 52 passed; Mirum construct: 134 passed, 8 existing platform skips on Windows. Not full CI. Independent review and owner approval remain open before any evolutionary campaign. Preserve the original record, STEP, summary and pin separately from future experiments.
