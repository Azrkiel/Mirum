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

The codes are `MEL-E001` to `MEL-E005` (E for edit), not `MEL-P012` to `P016` as first written: the parser's own
syntax table is pinned exactly by `test_language_parser`, and patch refusals are not syntax errors of a source.
They sit in `patch.py`'s own table and in the interface error table (kinds: E001 and E003 `invalid_request`, E002
`conflict`, E004 `refused`, E005 `integrity`), so the frozen `mirum_interface_error_v0_1` schema does not move.

| Code | When |
|---|---|
| MEL-E001 | Malformed patch record (unknown op, missing field, bad path syntax, not JSON) |
| MEL-E002 | The base source hash is not the head's |
| MEL-E003 | The target does not exist (unknown step, field, list index, name) |
| MEL-E004 | The patch touches protected text: the `require` block, any name the requirements read, the language header, `backend`, `exports`, lock fields, an import line (`use part`, `use assembly`: content hashes change only through the content store); in a 0.1 capability design, any change to its fixed requirements hash (its requirements are plain fields) |
| MEL-E005 | The patched source does not re-format to itself (a patch layer defect; reported, never staged) |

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

As built (this replaces the first draft, which had one `patch` operation and `propose` returning `derived_patch`):

- `patch` (Python, CLI, HTTP; mutating): a program id and a `mel_patch_v0_1` record in a small JSON body; the server
  applies it to the head and stages the result exactly as `stage` would, with the same optional requirements guard.
- `propose_patch` (MCP only, same route): the MCP server reads the head and adds the requirements guard, exactly as
  for `propose`; no head, no guard or a changed guard is `requirements_changed`. Splitting it out mirrors
  `stage`/`propose`, so MCP can never stage a patch without the guard.
- `patch_preview` (all four; read-only): the patched source, each op's reach, and the result of `check` on it, or
  its first failure with the repair facts and the op that introduced the failing item.
- `patch_derive` (all four; read-only): a whole MEL source in, the `mel_patch_v0_1` that turns the head into it out
  (or `null`), so review can show a whole-file proposal as a patch. A separate operation instead of a new field on
  `propose`'s response keeps `StageResponse` and its schema as they are.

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
2. **Protected text.** Every patch in the protected set is refused with MEL-E004; none is staged. A whole-file
   proposal that changes the same text is still refused by today's requirements guard.
3. **Replay.** Every recorded proposal replays to the same response bytes (revision fields excepted by name).
4. **Repair diagnostics.** Every negative fixture of M1 to U3 carries `rule`, and `path` wherever its span is inside a
   design item (a diagnostic on the header or the whole file has none); every C012 and C013 carries `allowed`; every
   complete suggested `fix` (one with every field set) applied to its fixture removes that diagnostic or replaces it
   with another, and no fix makes the source fail to parse. (Revised before the first scored run: the sweep showed
   spans outside any item, and set templates need a value only the caller has.)
5. **Transports.** `patch` (MCP: `propose_patch`), `patch_preview` and `patch_derive` give the same result in all
   four transports; MCP refuses a patch without the requirements guard as `propose` does.
6. **Nothing frozen moves.** MEL 0.1 to 0.5 outputs, verdict digests and frozen corpora byte-identical; R5's gate
   still passes.

## Work items

1. `engineering/language/patch.py`: the record, parse and validate (E001), resolve targets on the syntax tree
   (E003), the protected-text rule (E004), apply by span, format, re-format check (E005), derive a patch from two
   sources.
2. Repair fields (`engineering/language/repair.py`): a `repair` object built beside a diagnostic, returned by
   `patch_preview` for a patched source that fails. `check` is unchanged (a flag on it would move its request schema).
3. `interface.py` operations `patch`, `propose_patch`, `patch_preview` and `patch_derive`; facade, CLI, client,
   MCP wiring (`engineering/program/patching.py` holds the offline part).
4. Corpus generator and freeze (`scripts/mel_m4_models.py`), gate (`scripts/mel_m4.py`), CI job `mel-m4` (quick,
   Linux) and the R5 gate on `mel-m4/` branches.
5. Evidence `evidence/mel-0.4/M4.md` (or a new `evidence/mel-roadmap/`), STATUS row, PR, merge when every item and
   CI pass.
