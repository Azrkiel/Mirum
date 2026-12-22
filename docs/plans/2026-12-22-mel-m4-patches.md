# MEL M4: structured patches and repair diagnostics

Date: 2026-12-22. Status: planned (branch `mel-m4/patches`). Source: Kevin's doc "MEL roadmap: KCL's power, still
checkable", phase M4 and the section "How the AI proposes edits". Basis: `main` at `3079af1` (U4's local half
merged and recorded). Kevin asked (2026-12-22) to go on to the next stage once the U stages were done; the scale,
speed and guarantees plans are done except U4's distributed half, which waits on his yes to a shared store, so
this is the roadmap's next phase. It needs M1 (merged) and grows with M2 and M3 (merged).

Written by hand: the `xvant-plan` skill is not available in this session.

## Goal

Give the AI (and any client) a smaller, safer way to edit a design than sending a whole file: a structured patch
that names the step and field it changes. The server applies it to the head's source, formats and compiles it,
and stages the result through today's `propose` path, so review, locks, the requirements guard and the
certificate are unchanged. Diagnostics carry what a repair needs in machine-readable form.

Out of scope: measuring live repair rates (that is J3 and needs Kevin's yes), any live model call, and two-way
sync with the model view (M5).

## Decisions taken here (the lead's, under Kevin's delegation)

- **Beside, not instead.** The roadmap's open question "should structured patches replace whole-file proposals,
  or sit beside them?" is answered with the roadmap's own text: whole-file proposals are still accepted, and the
  server shows each one as the patch it amounts to. Nothing existing is removed, so no client breaks. Kevin can
  reverse this; nothing below depends on it.
- **Text edits on spans, then the canonical formatter.** A patch is applied by replacing the byte span the syntax
  tree gives for the target (a field's value, a step, a name), then formatting with the version's own formatter,
  which keeps comments (0.2 and later). The result must parse and format to itself.
- **Versions.** Patches apply to construction designs, parts and assemblies in MEL 0.2 to 0.5. A 0.1 capability
  design takes only `set` on its top-level fields. A patch never changes the language header.

## The record: `mel_patch_v0_1`

```json
{"schema": "mel_patch_v0_1", "base_source_sha256": "<hex>", "ops": [ ... ]}
```

Operations, applied in order to the source the previous one produced:

| op | fields | effect |
|---|---|---|
| `set` | `path` (`step.field`, `step.field[i]` for a list element, or `let_name`), `value` (MEL value text) | replace the value |
| `insert` | `after` (a step or let name, or `"^"` for the top of the design), `text` (one MEL item) | insert one item |
| `remove` | `name` (a step, let, name or check) | delete one item; anything that still reads it fails to compile, as for a hand edit |
| `rename` | `from`, `to` | rename an item and every reference to it in this unit |

`base_source_sha256` must equal the head's source hash (the same guard as `expected_parent`). Values and inserted
items are MEL text, parsed by the version's own parser; nothing is evaluated by the patch layer.

## Refusals (new codes)

| Code | When |
|---|---|
| MEL-P012 | Malformed patch record (unknown op, missing field, bad path syntax, not JSON) |
| MEL-P013 | The base source hash is not the head's |
| MEL-P014 | The target does not exist (unknown step, field, list index, name) |
| MEL-P015 | The patch touches protected text: the `require` block, any name the requirements read, the language header, `backend`, `exports`, lock fields, an import line (`use part`, `use assembly`: content hashes change only through the content store) |
| MEL-P016 | The patched source does not re-format to itself (a patch layer defect; reported, never staged) |

A patch that applies cleanly but leaves a source that fails to compile is reported with that source's own
diagnostics, mapped back to the op that introduced the failing span, and is not staged.

## Repair diagnostics

Every diagnostic gains, without changing its existing fields (so 0.1 to 0.5 outputs stay byte-identical where
they are frozen; the new fields are added only in a new `repair` object that frozen outputs never serialize):

- `path`: the step and field (`plate.distance`), or the item name;
- `rule`: the code's short rule text (the existing table);
- `allowed`: the allowed range or choices where the compiler knows them (C012 range, C013 choices, C002 kinds);
- `fix`: one suggested kind of fix, as a patch op template (`{"op": "set", "path": "plate.distance"}`), where one
  is safe to suggest; none for codes that need a human (C025 contract changes, C028 store entries).

## Transports

One new operation, `patch`, added once in `interface.py`, so CLI, HTTP, Python and MCP all get it: it takes a
program id and a `mel_patch_v0_1` record, applies it to the head and stages the result exactly as `propose` would
(MCP keeps the requirements guard). A `plan`-like dry run (`patch_preview`) returns the patched source, its
diagnostics and the patch's reach (the steps and fields each op changes, and for a changed `let` every field it
reaches, as the roadmap's "review shows reach" asks) without staging.

Whole-file proposals: `propose` additionally returns `derived_patch`, the `mel_patch_v0_1` that turns the head
into the proposed source when one exists within the four ops (otherwise `null`), so review shows a patch either
way.

## Gate (counts proposed)

Inputs frozen with their SHA-256 before the first scored run (`backend/tests/fixtures/m4/`):

- a patch corpus of at least 200 patches over the M1, M2, M3, R3, U2 and U3 frozen programs (seeded), each with its
  hand-written expected outcome (patched source hash, or refusal code);
- a protected set: every patch that touches `require`, a requirement-read name, the header, backend, exports, a
  lock field or an import line, at least 10 per class;
- a recorded-proposal set: at least 50 whole-file proposals and 50 patches recorded as (head, request, response).

Items:

1. **Round trip.** For every corpus patch that applies: the patched source parses and formats to itself; deriving
   a patch from (head, patched) and applying it gives the same bytes; applying to a source that differs only in
   comments keeps every comment.
2. **Protected text.** Every patch in the protected set is refused with MEL-P015; none is staged. A whole-file
   proposal that changes the same text is still refused by today's requirements guard.
3. **Replay.** Every recorded proposal replays to the same response bytes (revision fields excepted by name).
4. **Repair diagnostics.** Every negative fixture of M1 to U3 carries `path` and `rule`; every C012 and C013 carries
   `allowed`; every suggested `fix` applied to its fixture removes that diagnostic or replaces it with another (no
   fix makes the source fail to parse).
5. **Transports.** `patch` and `patch_preview` give the same result in all four transports; MCP refuses a patch
   without the requirements guard as `propose` does.
6. **Nothing frozen moves.** MEL 0.1 to 0.5 outputs, verdict digests and frozen corpora byte-identical; R5's gate
   still passes.

## Work items

1. `engineering/language/patch.py`: the record, parse and validate (P012), resolve targets on the syntax tree
   (P014), the protected-text rule (P015), apply by span, format, re-format check (P016), derive a patch from two
   sources.
2. Repair fields: a `repair` object built beside each diagnostic, exposed by the new operations and by `check`
   behind a request flag that defaults off.
3. `interface.py` operations `patch` and `patch_preview`; facade, CLI, client, MCP wiring; `propose` returns
   `derived_patch`.
4. Corpus generator and freeze (`scripts/mel_m4_models.py`), gate (`scripts/mel_m4.py`), CI job `mel-m4` (quick,
   Linux) and the R5 gate on `mel-m4/` branches.
5. Evidence `evidence/mel-0.4/M4.md` (or a new `evidence/mel-roadmap/`), STATUS row, PR, merge when every item and
   CI pass.
