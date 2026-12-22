# MEL 0.4, U2: part units and imports (plan)

Builds LANGUAGE-0.4.md section 13, approved by Kevin on 2026-12-22, on top of U1's query engine and content store.
Scale plan item U2. Evidence: `docs/plans/checked-engineering-v1/phase-3-framework-language/evidence/mel-scale/U2.md`.

## 1. What is built

- **Front end** (`lexer.py`, `parser.py`, `syntax.py`, `formatter.py`): `part` and `export` become 0.4 keywords.
  `sha256:` followed at once by letters or digits is one `hash` token. A part's header holds `export` lines and
  `ensures measured` clauses between its name and `{`; `use part n = <target>;` comes first in a design or part
  body (MEL-P004 after another item or inside a component). The parser keeps a quoted path or a bare name as the
  target so the compiler can name the error (MEL-C029). The formatter writes the header indented two spaces and
  each import on one line; every source formats to a fixed point with the same syntax tree.
- **Compiler** (`lower_construct.py`): an import resolves through a function the caller passes (`imports=`), so
  the language package still reads nothing. It declares a solid of kind `part.import` whose selectors are the
  part's selector exports (count included, for the fillet cost), emits one IR step `part.import` (name, content
  hash, interface hash) and joins R2's linear rule (moved exactly once; an unused import is MEL-C023). Reading a
  non-export, a point where a selector is wanted, or `b.step.selector` is MEL-C031. A point export reads as a list
  of three lengths in a `let`. A part with `require`, or whose last step is not one solid, is MEL-C032; its
  exports and clauses are checked after the body; its measured clauses become CheckPlan predicates
  `ensures.<part>.<n>` with constant limits (R3's measures and comparisons). The interface is
  `{part, exports: [name, kind, step kind, selector, type, count] or [name, point], clauses: [formatter text]}`;
  its hash is SHA-256 of canonical JSON. Step names and bodies are not in it.
- **IR and registry**: `part.import` joins the operation literal. Registry `mirum_operation_registry_v0_9` is v0_8
  plus `part.import`, and a unit uses it exactly when it imports a part (an IR validator rule), so every record
  without imports, 0.2 to 0.4, keeps v0_8 and its bytes.
- **Units** (`language/units.py`): `compile_units(source, fetch)` compiles a unit and each part it imports once
  per content hash, imports before importers, each with its own caps and its own 2 s deadline (an import's compile
  time is outside its importer's). Checks: no store entry or bytes that do not hash to the name (MEL-C028),
  import cycle (MEL-C030), height over 64 (MEL-R009, at the import), more than 10,000,000 units (MEL-R010, a code
  the approved table did not list; added for the approved cap), a design imported as a part (MEL-C032). A refusal
  is a `UnitError` naming the unit its span is in; nothing partial is returned. The unit record
  `mirum_unit_ir_v0_1` holds kind, name, content and IR hashes, interface and its hash, the export map, the imports
  by hash and the height.
- **On disk** (`program/part_units.py`, `content_store.py`): `mirum.lock` (`mirum_lock_v0_1`, names to
  `sha256:` hashes, validated) and `compile_model(store, lock, name)`, which reads only those two;
  `ContentStore.raw` gives the compiler unchecked bytes so a mismatch is reported as one. `unit_certificates`
  writes R5's certificate per unit; an importer's cites each import's certificate by SHA-256, its level and
  whether it is verified, and its level is capped at the lowest import's.
- **Builds** (`_occt_construct_worker.py`, `occt.py`): a request may carry `units` (content hash to IR and export
  map). Each imported part is built once per request from its own IR; an import gets a copy of its output and its
  exports' selector signatures (no placement in 0.4, so they hold). The result lists `parts_built`.
- **Incremental** (`language/query/units.py`, `engine.py`): units by lock-file name. The front end (`frontend`,
  `interface`) compiles a source whose import hashes are zeroed, against the imports' interfaces; the hash path
  (`split`, `body`, `content`, `link`, `model`) puts the content hashes back and checks them. U1's engine gains
  an opt-in push mode (reverse dependencies, dirty marks), so a change costs work only above it; U1's own model
  keeps the pull mode.

## 2. Calls made

1. **Content-addressed imports rewrite every ancestor.** Sources name parts by content hash (approved), so an edit
   to a part changes its hash and the import line of each unit above it. Section 13.6's "reruns no query in any
   other unit" is read as the front end: those ancestors rerun only hash-path queries (split, body, content,
   link, model). The gate counts both and checks the front-end set exactly.
2. **Cycles.** SHA-256 makes an import cycle impossible to write. The check stays as defence in depth and the
   fixture builds one with the store's hash check off (`verify=False`), which stands in for a collision.
3. **Depth** is a unit's height (its longest import chain), checked at the import that would exceed 64, so it is a
   property of the unit and memoizes.
4. **The rechecker** did not cover parts or imports when U2 merged; U2.R (below) added it.
5. **Garbage collection.** In a dev run of the 10,000-part tree, one unit's 2 s compile deadline was hit during a
   full collection over the large heap; the gate harness freezes the built objects (`gc.freeze`) after the cold
   compile. The compiler is unchanged.
6. **Selector signatures of circle edges** did not match in a dev build (`end_edges` of a circular extrude, the
   same in a design without imports); the fixtures use square heads for exported edges. Not changed here.

## 3. Gate

Frozen inputs in `backend/tests/fixtures/mel_scale/u2/` (seed 20261226), their SHA-256 in `scripts/mel_u2.py`:
the 10,000-part tree's manifest, 100 edits and 88 construct fixtures (at least 10 positive and 10 negative per
construct: part, export, import, a part's ensures measured). `scripts/mel_u2.py all` (CI job `mel-u2`) and
`measured` (CI job `mel-u2-measured`, gate image) score items 1 to 8 listed in the script's docstring.

## 4. U2.R: the rechecker covers parts and imports

Kevin asked for this next (2026-12-22). `mirum_recheck` (stdlib only, sharing no module with the compiler) now
derives a part's header, exports, interface and hash, and an import's `part.import` step, selectors, linear rule
and registry v0_9 from the source map, with MEL-C028 to C032 and R009. `recheck_units` rechecks a model imports
first: an importer sees only the rechecker's own summary of each import (interface, height, and the level it
agreed on), refuses a source map whose bytes do not hash to its name (MEL-C028), and caps an importer's level at
its lowest import's. It compares the unit (kind, interface hash) and the cited imports with the certificate.
`part_units.verified` needs its verdict. Gate: `scripts/mel_u2r.py` on U2's frozen fixtures and tree plus 72
seeded tampers frozen before scoring; evidence `evidence/mel-scale/U2R.md`.
