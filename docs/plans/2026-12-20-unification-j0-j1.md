# Unification J0 and J1: one assurance ladder, then measure the free-form path

Using xvant-plan to write the implementation plan.

Base: `main` = `b2526e1`. Branches: `unification/j0-assurance-ladder` (PR 1), `unification/j1-intent-check` (PR 2, stacked on PR 1).
Owner request: 2026-12-20 (phases J0 and J1 of "one engineering pipeline"). J2 (MEL v0.2) runs in parallel in another session.

**Goal.** Every Mirum result carries a graded assurance level (L0 to L4) earned only from checks that ran and passed, and the free-form CadQuery path is re-measured against a typed requirements record so it can earn L1.

**Architecture.** A pure, stdlib-only module `backend/engineering/assurance.py` defines the ladder, a per-family table that maps every check id to the rung it evidences, and one function `assess()` that turns check states into a level. The router maps each family's existing `claim` to a ceiling level; the level itself is always computed from evidence at the edge where a result leaves the server (free-form SSE `complete` events, the dragster SSE `complete` event, the v1 job view), so no stored record, descriptor or golden byte changes. J1 adds a typed `RequirementsRecord` built deterministically from REA's `DesignRequirements`, two independent STEP readers (OCCT XDE in a worker process and FreeCAD 1.0 `FreeCADCmd`), and `backend/verification/intent_check.py`, which compares both readers' measurements with the record and produces the free-form path's L1 check.

**Tech stack.** Python 3.10 (gate image) and 3.11 to 3.13 for pure logic, Pydantic 2, FastAPI SSE, Streamlit, CadQuery 2.6.1 with cadquery-ocp 7.8.1.1.post1 (OCCT 7.8.1, XDE through `STEPCAFControl_Reader`), FreeCAD 1.0 (`FreeCADCmd`), pytest and Hypothesis with the shared profiles in `backend/tests/hypothesis_profiles.py`.

## 1. Scope and fixed rules

- In scope: J0 and J1 only. Out of bounds for edits: `backend/engineering/language/`, `backend/engineering/program/` (MEL v0.2, J2). Hash-pinned files stay untouched: `backend/engineering/proposer.py`, `backend/engineering/dragster_proposer.py`, `backend/config.py`, `backend/subagents/model_registry.py`.
- Not touched, so existing golden bytes cannot move: `backend/engineering/contracts.py`, `backend/engineering/capabilities.py`, every family adapter and verifier, every fixture under `backend/tests/fixtures/`.
- No live model call in either phase (live runs are J3 and need the owner's yes). No merge, deploy or push to `main`. One PR per phase, then stop.
- J1 starts only after the J0 gate is recorded in this file (section 8) and in `docs/evidence/j0-gate.json`.
- Never weakened: the independent re-read, typed refusals, "a level never exceeds its evidence", byte-identical replay of existing families. A frozen corpus is never tuned: its manifest and SHA-256 are committed before the first run, and a later change to it is a new corpus with a new name, reported to the owner.
- If a gate fails and the fix would change this plan, work stops and the owner gets a report.

## 2. Decisions made in this plan (owner can override)

| # | Decision | Reason |
|---|---|---|
| D1 | The routing gate runs on all prompts in `backend/eval_harness/prompts.json`. It held 82 prompts when U7 named "the 82-prompt set"; it holds 88 today, and `test_eval_set_routes_as_today` already asserts 88. | Gating on the full current set is stricter than gating on a subset. |
| D2 | A result that earns no rung carries `assurance_level: "none"`. `none` is the absence of a level, not a sixth level. | "Every complete event carries a level" must hold for error events, which deliver no geometry. |
| D3 | Claim ceilings: `checked_design` → L4, `thermal_benchmark` → L2, `geometry_checks_only` → L1, `screening_only` → L1. An unknown claim has no ceiling and earns `none` (fail closed). The free-form path has ceiling L1. | Only beam and plate have three-mesh convergence and reference benchmarks (L3, L4). The thermal bar checks its reviewed clearance and transfer limits but is one-dimensional, not B-rep physics. The glider descriptor says its model is reduced-order with `verified_gain` false, so its performance checks are screening, not a met requirement. |
| D4 | Each check id maps to one or more rungs (`RUNG_TABLE`). A check above the ceiling is clamped to the ceiling, so every failed or skipped required check lowers the level. | Required by the J0 fault-injection gate; also stops a failing high-rung check from being ignored. |
| D5 | A rung is earned only if it has at least one required check and every check mapped to it, and to every lower rung, is present with state `passed`. Missing, duplicated, `failed`, `not_evaluated` and `unavailable` all count as not passed. | "Highest level whose checks all ran and passed". |
| D6 | A family run earns a level only from the attempt whose bundle was delivered (`outcome == accepted`). Any other run carries `none` plus the final attempt's check states. | No delivered geometry, no level. |
| D7 | In J0 the free-form path has checks `sandbox_execution` (L0), `geometry_certificate` (L1) and `intent_check` (L1, `not_evaluated` until J1). A delivered free-form result is therefore L0 in J0; an error is `none`. | L1 needs the stated dimensions measured, which is J1. |
| D8 | The existing `assurance` field (`checked_design`, `unverified_geometry`, claim names) stays exactly as today. New keys are added beside it: `assurance_level`, `assurance_checks` (the checks that earned the level) and `assurance_detail` (ladder version, ceiling, every evaluated check with its rung and state). | J0 is "no behaviour change"; clients that read `assurance` see the same value. |
| D9 | J1: the record is built without a model from `DesignRequirements` plus a stdlib parser of the prompt for hole counts and mass limits. L1 needs a record that was shown for review (the `/plan` preview path, `reviewed: true`). A `/generate` call without a plan measures against an unreviewed record and cannot pass `intent_check`. | "Stated" dimensions are the reviewed ones; an unreviewed REA guess is not the user's statement. |
| D10 | J1: a stated item that cannot be measured (for example `fillet_radius_mm`, `wall_thickness_mm`, an M-size without a stated diameter) gives `intent_check` state `not_evaluated` with a typed reason. The result stays L0. | Fail closed. Coverage is reported, not hidden. |
| D11 | J1: a failed or unmeasurable intent check does not stop delivery. The model is still returned with `status: done` at L0 and the failed measurements listed, as the dimension warning does today. | Adds evidence without adding a new refusal path to the free-form pipeline. |
| D12 | J1 corpus adds 20 correct control scripts beside the 60 seeded errors. Gate row: every control reaches L1. | Without controls, refusing every case would "catch 60 of 60". This row is stricter than the request and is stated before the freeze. |

## 3. Flow

J0, every result leaving the server:

```
 [prompt] --> [router.route] --match--> [route event: assurance (claim), assurance_ceiling] --> [v1 review form]
                   |                                                                              |
                no match / ambiguous                                                         [job runs family]
                   v                                                                              v
       [free-form pipeline: REA, Planner, Machinist, sandbox]                    [EngineeringRun record, unchanged]
                   |                                                                              |
     error at any stage -----> [complete: status error,                                [GET /jobs/{id} job_view]
                   |            checks = stage failed]                                            |
                 success                    |                               outcome != accepted --+--> level none + check states
                   v                        v                                                     |
     [geometry certificate] --fail--> [assess] --> level none                                 accepted
                   |                                                                              v
                 passed                                                            [assess(family, final checks, ceiling)]
                   v                                                                              |
     [assess(freeform, {sandbox: passed, certificate: passed, intent: not_evaluated})]           v
                   |                                                               [job view: level, earned checks, detail]
                   v
     [complete: status done, assurance unverified_geometry, assurance_level L0, checks]
                   v
     [UI: level badge + checks table]
```

J1 adds the free-form measurement:

```
 [/plan] --> [REA DesignRequirements] --> [build_record (no model)] --> [plan preview shows record] --> [user reviews]
                                                 |                                                         |
                                         unparseable items -> listed as                       [/generate plan_id] -> record.reviewed = true
                                         unmeasurable (typed)                                              |
                                                                                                           v
 [accepted STEP bytes] --> [OCCT XDE worker] --read fail / not one valid closed solid--> [failed: reader_occt_xde]
          |                       |
          |                    measures --> envelope, volume, holes
          +--> [FreeCADCmd 1.0] --missing binary--> [unavailable: reader_freecad] -> no L1
                          |         --read fail--> [failed: reader_freecad]
                       measures
                          v
          [readers agree? volume 1e-6 rel, bbox 1e-3 mm, hole lists] --no--> [failed: reader_agreement]
                          | yes
                          v
          [intent_check vs record: envelope, stated dims, hole count and diameters, volume, mass]
                          |
         any failed ------+------ any unmeasurable --> not_evaluated (typed) -> L0
             v            |
     failed (typed, with  all passed
     unit-slip hint)      v
             |       [intent_check passed] --> assess --> L1
             v
            L0
```

## 4. Files and responsibilities

| File | Phase | Responsibility |
|---|---|---|
| `backend/engineering/assurance.py` | J0 (new) | Levels, `CLAIM_CEILING`, `RUNG_TABLE` for every family and for `freeform_cadquery`, `assess()`, `assess_run()` for v1 records, `assess_report_checks()` for the dragster SSE report, `complete_fields()` for SSE payloads. Stdlib only. |
| `backend/engineering/router.py` | J0 | `RouteDecision.assurance_ceiling` from `assurance.ceiling_for_claim(claim)`; routing rules unchanged. |
| `backend/main.py` | J0, J1 | J0: every `complete` payload is built by `_complete_event()`, which attaches the ladder fields; the route event carries `assurance_ceiling`. J1: `/plan` returns the record, `/generate` runs `intent_check` on the accepted STEP. |
| `backend/dragsters/api.py` | J0 | Dragster SSE `complete` carries the ladder fields from `report['checks']`. |
| `backend/engineering/api_v1.py` | J0 | `job_view` adds an `assurance` block computed from the record; the record itself is not changed. |
| `frontend/route_labels.py`, `frontend/app.py`, `frontend/engineering_v1_ui.py` | J0, J1 | Show the level and its checks; J1 shows the record in the plan preview. |
| `backend/tests/fixtures/assurance/route-baseline-b2526e1.json` | J0 (new) | Frozen route decisions for the eval set, captured on `b2526e1` before any J0 code. |
| `backend/tests/test_assurance_ladder.py` | J0 (new) | Unit and property tests of `assess()`; table completeness; fault injection per family. |
| `backend/tests/test_assurance_events.py` | J0 (new) | Every `complete` payload in `main.py` goes through `_complete_event()` (AST check) and carries a level; route baseline; v1 job view; dragster SSE. |
| `scripts/j0_gate.py` | J0 (new) | Runs the J0 gate rows and writes `docs/evidence/j0-gate.json`. |
| `backend/verification/requirements_record.py` | J1 (new) | `RequirementsRecord` model and `build_record(requirements, prompt, reviewed)`; stdlib prompt parser for hole counts and mass limits; name classifier for stated dimensions. |
| `backend/verification/step_readers.py` | J1 (new) | `read_occt_xde(path)` (worker subprocess) and `read_freecad(path)` (`FreeCADCmd` subprocess); both return the same `ReaderMeasurement` shape or a typed failure. |
| `backend/verification/step_reader_occt_worker.py` | J1 (new) | OCCT XDE measurement worker (JSON out). |
| `backend/verification/step_reader_freecad.py` | J1 (new) | Script executed by `FreeCADCmd` (JSON out). Runs only inside FreeCAD. |
| `backend/verification/intent_check.py` | J1 (new) | Compare both readers and the record; produce the `intent_check` result with typed failures and unit-slip hints. |
| `scripts/build_intent_corpus.py` | J1 (new) | Deterministic generator of the seeded corpus (seed `20261220`). |
| `backend/tests/fixtures/intent_corpus/` | J1 (new) | Frozen corpus: 60 seeded-error cases + 20 controls, `MANIFEST.sha256`, `CORPUS.sha256`. |
| `scripts/j1_gate.py` | J1 (new) | Runs every corpus case through the sandbox, both readers, `intent_check` and `assess()`; writes `docs/evidence/j1-gate.json`. |
| `backend/tests/test_requirements_record.py`, `backend/tests/test_intent_check.py`, `backend/tests/test_intent_corpus_frozen.py` | J1 (new) | Unit, property and CAD tests; corpus hash pin. |
| `docs/evidence/j0-gate.json`, `docs/evidence/j1-gate.json` | J0, J1 (new) | Gate evidence, like the kernel's `docs/evidence/n*-gate.json`. |

## 5. The ladder

| Level | Meaning | Evidence classes |
|---|---|---|
| L0 | Geometry exists: the script or generator ran in its sandbox and produced bound geometry | sandbox run, artifact binding, native geometry |
| L1 | A valid solid that matches the stated dimensions | valid solid, independent re-read, envelope and feature dimensions |
| L2 | Meets every requirement in the reviewed requirement block | reviewed limits (stress, deflection, clearance, displacement) |
| L3 | L2 plus physics on the delivered B-rep, converged on three meshes | mesh convergence, equilibrium, small-deflection and small-strain validity, symmetry of the model |
| L4 | L3 plus a family qualified on reference cases | analytic or published benchmark checks |

`RUNG_TABLE` (J0). Rungs are listed per check; a check listed under two rungs counts for both. Clamping by D4 is applied after this table.

| Family (claim, ceiling) | L0 | L1 | L2 | L3 | L4 |
|---|---|---|---|---|---|
| `rectangular_cantilever` (checked_design, L4) | native_geometry | dimensional_evidence_budget, independent_step_read, independent_step_transfer, single_rectangular_solid, planar_faces, finite_measurements, datum_frame, axis_aligned_faces, rectangular_face_pairs, complete_prism_metrics, measured_root_section | size_requirements, stress_allowable, displacement_requirement | mesh_convergence, equilibrium, small_deflection, small_strain | analytic_benchmark |
| `rectangular_plate` (checked_design, L4) | geometry | geometry | deflection_limit, stress_limit | thin_ratio, aspect_ratio, material, small_deflection, equilibrium, mesh_convergence_deflection, mesh_convergence_stress, symmetry | benchmark_deflection, benchmark_stress |
| `co2_dragster` (geometry_checks_only, L1) | single_valid_solid | single_valid_solid, absolute_bounds, symmetry, reference_volume, pocket_void, front_axle_void, rear_axle_void, pocket_wall, front_bore_wall, rear_bore_wall, spec_revalidation, wheel_clearance_front, wheel_clearance_rear, body_above_ground | | | |
| `regen_chamber` (geometry_checks_only, L1) | evidence_binding | components, edge_manifold, winding, bbox, volume, channel_count, hot_wall, cold_wall, rib, circuit_fidelity, circuit_coverage, wall_thickness | | | |
| `glider_cem` (screening_only, L1) | artifact_binding, design_binding | discovery_archive, candidate_selection, closure, part_accounting, spar_enclosure, foam_core, segmented_structure | mass_closure, measured_mass_aero, validity_envelope, spar_structure, uncertainty_bands, minimum_performance (clamped to L1) | | |
| `equipment_bay` (geometry_checks_only, L1) | occurrence_binding | bay_envelope, mounting_alignment | | | |
| `editable_plate` (geometry_checks_only, L1) | plate_binding | plate_envelope, plate_bores | | | |
| `thermal_bar` (thermal_benchmark, L2) | bar_geometry | bar_geometry | conduction, expansion, clearance | | |
| `freeform_cadquery` (free-form, L1) | sandbox_execution | geometry_certificate, intent_check | | | |

Conditional checks (`foam_core`, `segmented_structure`) count only when the reviewed specification requires them, which is the descriptor's own `required_checks()` rule; `assess()` takes the required list from the caller and never adds or drops ids.

## 6. Tasks

Every task: write the failing test, run it and see it fail, write the smallest code, run the tests green, commit. Commands run from the repository root with `PYTHONPATH=backend`. CAD rows run in the gate image or an environment with the pinned CadQuery and FreeCAD 1.0.

### J0. One assurance ladder, no behaviour change

- [ ] **J0-1 Freeze the routing baseline** (deps: none; owns `backend/tests/fixtures/assurance/route-baseline-b2526e1.json`, `scripts/j0_gate.py --capture-baseline`; acceptance: file committed before any J0 code, its SHA-256 recorded in section 8)
  - Capture on the untouched base: `git stash -u; PYTHONPATH=backend python scripts/j0_gate.py --capture-baseline backend/tests/fixtures/assurance/route-baseline-b2526e1.json`.
  - Content per prompt: `id`, `capability_id`, `reason`, `assurance`, plus `router_version` and `prompt_set_sha256` at the top. Sorted keys, two-space indent, trailing newline.
  - `sha256sum backend/tests/fixtures/assurance/route-baseline-b2526e1.json` → recorded in section 8 before J0-2 starts.
  - Commit: `test(j0): freeze eval-set route baseline at b2526e1`.
- [ ] **J0-2 Ladder core** (deps: J0-1; owns `backend/engineering/assurance.py`, `backend/tests/test_assurance_ladder.py`; acceptance: `python -m pytest -q backend/tests/test_assurance_ladder.py` green)
  - Failing tests first: levels ordered; `assess()` on all-passed checks returns the ceiling; a missing, duplicated, `failed`, `not_evaluated` or `unavailable` check at rung r returns at most r−1 (or `none` at r=0); unknown family or claim returns `none`; every id in every descriptor's `base_checks` and `conditional_checks`, and the beam's `REQUIRED_CHECKS`, is in `RUNG_TABLE`; every rung from L0 to the ceiling has at least one check; no id in `RUNG_TABLE` is unknown to its descriptor.
  - Property tests (Hypothesis, `examples(200)`, pure logic): for random state assignments the level is monotone (turning any check from passed to not-passed never raises the level), never above the ceiling, and equal to the brute-force definition in section 5.
  - Code shape:
    ```python
    LEVELS = ('L0', 'L1', 'L2', 'L3', 'L4'); NONE = 'none'; LADDER_VERSION = 'mirum_assurance_v1'
    CLAIM_CEILING = {'checked_design': 'L4', 'thermal_benchmark': 'L2',
                     'geometry_checks_only': 'L1', 'screening_only': 'L1', 'freeform': 'L1'}

    def assess(family: str, required: Sequence[str], states: Mapping[str, str] | Sequence[tuple[str, str]],
               ceiling: str) -> Assessment: ...
    ```
    `Assessment` is a frozen dataclass: `level`, `ceiling`, `earned` (tuple of check ids), `checks` (tuple of `(id, rungs, state)`), `blocked_by` (the first rung that failed and the ids that failed it).
  - Commit: `feat(j0): assurance ladder and per-family rung table`.
- [ ] **J0-3 Router ceiling** (deps: J0-2; owns `backend/engineering/router.py`, `backend/tests/test_engineering_router.py` additions; acceptance: router tests plus the baseline row green)
  - Test: every routed decision's `assurance_ceiling == CLAIM_CEILING[decision.assurance]`; unrouted decisions have `assurance_ceiling is None`; `ROUTER_VERSION` and every `(capability_id, reason, assurance)` equal the frozen baseline.
  - Code: add `assurance_ceiling: str | None = None` as the last `RouteDecision` field, set from `assurance.ceiling_for_claim()`.
  - Commit: `feat(j0): router maps each family claim to a ceiling level`.
- [ ] **J0-4 Free-form complete events** (deps: J0-2; owns `backend/main.py`, `backend/tests/test_assurance_events.py`; acceptance: AST row and pipeline rows green, existing `backend/tests/test_generate_*.py` and streaming tests unchanged and green)
  - Tests: (a) AST walk of `backend/main.py`: every dict literal or `json.dumps` call whose `step` key is `"complete"` occurs only inside `_complete_event`, and every call site passes `checks=`; (b) the existing offline pipeline fixtures drive the success path and each error path, and every `complete` event carries `assurance_level`, `assurance_checks` and `assurance_detail`; success is `L0`, every error is `none`; (c) `assurance` keeps its old value on every path.
  - Code: `_complete_event(payload: dict, checks: dict[str, str]) -> str` adds `assurance.complete_fields('freeform_cadquery', checks, ceiling='L1')` and returns the SSE line. Each existing `complete` site passes the stage states it already knows (for example `{'sandbox_execution': 'failed'}` for a Machinist error, or `{'sandbox_execution': 'passed', 'geometry_certificate': 'failed'}` for the certificate gate).
  - Commit: `feat(j0): every free-form complete event carries its assurance level`.
- [ ] **J0-5 Family results** (deps: J0-2; owns `backend/engineering/api_v1.py`, `backend/dragsters/api.py`, test additions; acceptance: v1 API and dragster stream tests green; beam golden pins unchanged)
  - Tests: `job_view` for an accepted synthetic run of each family returns `assurance.level` equal to the ceiling; a rejected or unavailable run returns `none`; the stored record bytes before and after `job_view` are equal; the dragster SSE complete carries the ladder fields computed from `report['checks']` against `DRAGSTER.base_checks`.
  - Commit: `feat(j0): family job views and the dragster stream carry assurance levels`.
- [ ] **J0-6 UI** (deps: J0-4, J0-5; owns `frontend/route_labels.py`, `frontend/app.py`, `frontend/engineering_v1_ui.py`, frontend tests; acceptance: `python -m pytest -q frontend/test_*.py` green)
  - `route_labels.level_label(level)` and `level_rows(detail)` are pure and tested. The free-form result card and the v1 job card show "Assurance L0: geometry exists" (wording from `assurance.LEVEL_TEXT`) and a table of checks with rung and state. The existing claim label stays.
  - Commit: `feat(j0): show the assurance level and its checks`.
- [ ] **J0-7 Gate run and record** (deps: J0-1 to J0-6; owns `scripts/j0_gate.py`, `docs/evidence/j0-gate.json`, section 8; acceptance: all J0 gate rows pass and are recorded)
  - `PYTHONPATH=backend python scripts/j0_gate.py --out docs/evidence/j0-gate.json` runs: routing equality on the eval set against the frozen baseline; complete-event coverage (AST plus driven paths); fault injection (for every family and every required check: drop it, set it `failed`, set it `not_evaluated`, set it `unavailable`, duplicate it; each must give a level below the all-passed level); golden bytes (`backend/tests/test_engineering_beam_golden.py` pins and the SHA-256 of every file under `backend/tests/fixtures/` equal to `b2526e1`).
  - Then the full offline suite: `python -m pytest -q backend/tests frontend -p no:cacheprovider` (CAD rows in the gate image through CI).
  - Commit: `docs(j0): record the J0 gate`.
- [ ] **J0-8 PR** (deps: J0-7) Push `unification/j0-assurance-ladder`, open the PR against `main` with the template's Tests and Behaviour changes sections, subscribe to its activity, and stop for review. J1 starts on a branch stacked on it.

### J1. Measure the free-form path (L1)

Fixed before the corpus is written (none of these is changed after the freeze):

| Item | Value |
|---|---|
| Dimension match | `abs(measured − stated) <= max(0.01 mm, 1e-3 × stated)` |
| Reader agreement | volume relative difference ≤ 1e-6; each bounding-box extent ≤ 1e-3 mm; same hole list (count, and each diameter ≤ 1e-3 mm) |
| Valid solid | each reader holds exactly one solid, valid by its own checker (`BRepCheck_Analyzer` in OCCT, `Shape.isValid()` in FreeCAD), closed shell, volume > 0 |
| Envelope | stated overall dimensions are matched one to one with the three bounding-box extents (a stated outer diameter uses two equal extents); unmatched stated envelope dimension fails |
| Hole | a full cylindrical hole: inward-facing cylindrical faces grouped by axis and radius whose angular coverage is 2π within 1e-6 rad |
| Hole requirements | for each stated `(count, diameter)`: exactly `count` holes of that diameter; a count without a diameter: total holes not claimed by a diameter requirement equals the count |
| Volume | both readers agree and `0 < volume <= bbox volume` |
| Mass | when the record states a mass limit: `volume × density(material) <= limit`; a limit without a resolvable material is unmeasurable |
| Unit-slip hint | when every mismatched envelope ratio is within 1e-3 of 25.4, 1/25.4, 1000 or 1/1000, the failure carries `unit_slip_25_4` or `unit_slip_1000` |
| Caught | a case is caught when it does not reach L1 and at least one check is `failed` (a refusal or not-evaluated alone does not count as a catch) |
| Nothing stated | a record with no stated overall dimension gives `envelope` `not_evaluated` (`no_stated_dimensions`): a vacuous match never earns L1 |
| Inner diameters | a stated inner diameter (`inner_diameter`, `inside_diameter`, `id`, `bore_diameter`) is a hole requirement, not an envelope dimension |
| Reader independence row | for every open-shell case the raw STEP (before acceptance) is also read by both readers; each must refuse it as `open_shell` or `not_one_solid` |
| Scratch corpus | the generator was debugged on a scratch corpus (seed 1, outside the repository, discarded); its results are not evidence, and nothing in the frozen corpus or this table was changed after the frozen corpus was generated |

- [ ] **J1-1 Requirements record** (deps: J0 gate recorded; owns `backend/verification/requirements_record.py`, `backend/tests/test_requirements_record.py`; acceptance: tests green)
  - Model (`extra='forbid'`, frozen): `schema_version: 'freeform_requirements_v1'`, `reviewed: bool`, `source_sha256` (of the canonical REA JSON plus prompt), `dimensions: tuple[StatedDimension, ...]` (`name`, `value_mm`, `role: envelope | hole_diameter | unmeasurable`, `reason`), `holes: tuple[HoleRequirement, ...]` (`count`, `diameter_mm | None`, `origin`), `mass_limit_kg: float | None`, `material_class: str | None`, `unmeasurable: tuple[TypedItem, ...]`.
  - Classifier: a name's tokens (split on `_`, drop `mm`) minus the qualifier set {overall, total, outer, outside, max, plate, base, block, part, body} must be exactly one of {length, width, height, depth, thickness, diameter} for `envelope`; tokens containing `hole` or `bore` with `diameter` or `dia` give `hole_diameter`; everything else is `unmeasurable` with reason `unclassified_dimension`.
  - Prompt parser (stdlib `re`, no model): hole counts ("4 holes", "four 6 mm holes", "4x Ø6", "4 x M6"), mass limits ("under 200 g", "max mass 1.5 kg", "weighs less than 2 kg"). M sizes give a count with `diameter_mm = None`.
  - Property tests: the builder is total (never raises on any `DesignRequirements`), deterministic, and order independent in `key_dimensions`.
  - Commit: `feat(j1): typed requirements record from REA requirements`.
- [ ] **J1-2 Two STEP readers** (deps: J1-1; owns `backend/verification/step_readers.py`, `step_reader_occt_worker.py`, `step_reader_freecad.py`, tests; acceptance: CAD tests green in an environment with CadQuery and FreeCAD 1.0, unit tests green everywhere)
  - Both return `ReaderMeasurement(reader, version, solids, valid, closed, volume_mm3, bbox_mm, holes)` or `ReaderFailure(reader, code)` with codes `binary_missing`, `read_failed`, `not_one_solid`, `invalid_solid`, `open_shell`, `timeout`.
  - OCCT XDE: `STEPCAFControl_Reader` into an `XCAFDoc` document, free shapes from the shape tool, in a subprocess with the acceptance worker's limits (30 s, 1.5 GB, no provider keys in env).
  - FreeCAD 1.0: `FreeCADCmd` from `MIRUM_FREECAD_BIN` (default `FreeCADCmd` on `PATH`), version must start with `1.0`; script reads with `Part.Shape().read()`; JSON on stdout. Missing binary or wrong version → `binary_missing` → `unavailable`.
  - Tests: a box, a plate with four holes, a tube, an open shell; both readers agree on each; the open shell fails in both.
  - Commit: `feat(j1): independent OCCT XDE and FreeCAD 1.0 STEP readers`.
- [ ] **J1-3 Intent check** (deps: J1-1, J1-2; owns `backend/verification/intent_check.py`, `backend/tests/test_intent_check.py`; acceptance: tests green)
  - `check_intent(record, occt, freecad) -> IntentResult(state, checks, failures, unmeasurable, hints)`. Sub-checks: `reader_occt_xde`, `reader_freecad`, `reader_agreement`, `envelope`, `stated_dimensions`, `hole_count`, `hole_diameters`, `volume`, `mass`. `state` is `passed` only if every sub-check that applies passed and nothing is unmeasurable and `record.reviewed` is true.
  - Unit tests on synthetic measurements cover every row of the fixed table above, including each unit-slip hint and the not-reviewed refusal; a Hypothesis property: scaling every measured length by any factor outside the tolerance band never passes.
  - Commit: `feat(j1): intent check against the typed requirements record`.
- [ ] **J1-4 Wire into the pipeline and UI** (deps: J1-3; owns `backend/main.py`, `frontend/app.py`, tests; acceptance: pipeline tests green with readers mocked; routing baseline still equal)
  - `/plan` builds the record (reviewed false), stores it in the `GenerationPlan`, and returns it as `requirements_record`; `/generate` with a `plan_id` marks it reviewed. After the geometry certificate passes, the pipeline runs the readers and `check_intent` on the accepted STEP bytes and passes `intent_check` into `_complete_event`. The plan preview lists the record (stated dimensions, holes, mass limit, unmeasurable items).
  - Commit: `feat(j1): measure free-form results against the reviewed record`.
- [ ] **J1-5 Freeze the seeded corpus** (deps: J1-1; may run beside J1-2 to J1-4, must finish before any corpus run; owns `scripts/build_intent_corpus.py`, `backend/tests/fixtures/intent_corpus/`, `backend/tests/test_intent_corpus_frozen.py`; acceptance: corpus committed and its SHA-256 recorded in section 8 before J1-6)
  - `python scripts/build_intent_corpus.py --seed 20261220 --out backend/tests/fixtures/intent_corpus` writes `cases/<id>/model.py`, `cases/<id>/record.json`, `cases/<id>/case.json` (class and the deliberate error, nothing about the expected measurement), `MANIFEST.sha256` (one line per file, sorted) and `CORPUS.sha256` (SHA-256 of `MANIFEST.sha256`).
  - Classes: `wrong_length` 15, `missing_hole` 15, `open_shell` 12, `unit_slip_25_4` 9, `unit_slip_1000` 9 (60 seeded errors), `control` 20. Base parts: plate with a hole pattern, block, flanged disc, L-bracket, tube. Every script passes the sandbox's AST allowlist.
  - `test_intent_corpus_frozen.py` pins `CORPUS.sha256` and recomputes every file hash, so any later edit fails CI.
  - Commit: `test(j1): freeze the seeded intent corpus` (corpus only, no runner output).
- [ ] **J1-6 Gate run and record** (deps: J1-4, J1-5; owns `scripts/j1_gate.py`, `docs/evidence/j1-gate.json`, section 8)
  - `PYTHONPATH=backend python scripts/j1_gate.py --corpus backend/tests/fixtures/intent_corpus --out docs/evidence/j1-gate.json` checks the frozen hash first and refuses to run on a mismatch. Per case: sandbox run through `accept_script`, both readers, `check_intent`, `assess('freeform_cadquery', ...)`.
  - Gate rows: 60 of 60 seeded errors caught; 0 results at L1 with any failed measurement; 20 of 20 controls at L1 (D12); FreeCAD 1.0 and OCCT XDE versions recorded. Reported, not gated: the share of the eval set reaching L1 (see J1-7).
  - Commit: `docs(j1): record the J1 gate`.
- [ ] **J1-7 Eval-set L1 share (reported)** (deps: J1-6) No model call is allowed, and the repository holds no recorded model scripts for the eval prompts (`backend/eval_harness/runs/baseline.jsonl` keeps only status and time). The share is recorded as "not measured offline" with that reason, and a J3 run that records each script and its reviewed record can be laid out as case directories (`model.py`, `record.json`, `case.json`) and measured with `scripts/j1_gate.py --scratch --corpus <dir>`.
- [ ] **J1-8 PR** (deps: J1-6) Push `unification/j1-intent-check` (based on the J0 branch), open the PR (base: the J0 branch until J0 merges), subscribe, stop.

## 6a. Owner instructions added during the work (2026-12-20)

- 07:28Z: carry on without asking about steps the task needs; add mathematical test cases so the code can be verified with discrete mathematics, and run them after the work.
- 07:29Z: if a gate fails, the lead (this session) decides the fix and carries on. The failure, the decision and the reasoning are recorded next to the gate result in section 8 and in that phase's PR. This never permits tuning a frozen corpus, loosening a threshold, or weakening the re-read, typed refusals, the evidence rule or byte-identical replay.

## 6b. Discrete verification

J0 (`scripts/verify_assurance_exhaustive.py`, evidence `docs/evidence/j0-exhaustive.json`, a J0 gate row). For every family and every required-check list a descriptor can produce, all 2^n pass/not-pass assignments are enumerated (n = 20 for the beam: 1,048,576 assignments) and compared with an independent bitmask oracle written from the definition in section 5:

- E1 `assess()` equals the oracle on every assignment (correctness).
- E2 no assignment exceeds the ceiling (a level never exceeds its claim).
- E3 monotonicity on every covering pair (P minus one check never has a higher level), which gives monotonicity for every subset pair by transitivity.
- E4 all passed reaches the ceiling; any single non-passed check falls below it.
- E5 every non-passed form (failed, not_evaluated, unavailable, missing, duplicated, an unknown string) gives the same level as `failed`, so the binary enumeration covers all six forms.
- Mutation row: four deliberately broken ladders (raised ceiling, not_evaluated counted as passed, a check moved up a rung, an L4 check moved to L3) must each fail the verification. If one passed, the proof would have no teeth.

What this does not prove: that `RUNG_TABLE` assigns each check to the right rung (that is an engineering judgement, written in section 5 and reviewed in the PR), or that a family's own verifier computes each check state correctly (that stays with the family's existing tests and golden pins).

J1 (`backend/tests/test_intent_check.py`, a J1 gate row): exhaustive and boundary cases over finite domains:

- Tolerance boundaries: for stated values on a grid, measured = stated ± tol passes and ± tol·(1 + 1e-9) fails, checked at the exact float boundary.
- Unit slips: for every stated envelope on a grid, measured = stated × f for f in {25.4, 1/25.4, 1000, 1/1000} always fails and carries the matching hint; any other factor outside the tolerance band fails without a hint.
- Envelope assignment: for every permutation of the three extents and every subset of stated dimensions (size 0 to 3), the matcher passes exactly when a one-to-one assignment within tolerance exists, compared with brute force over all 3! assignments.
- Hole matching: for every multiset of up to 6 measured holes over a set of diameters and every requirement list up to 3 entries, `hole_count` and `hole_diameters` equal a brute-force count.
- Reader agreement: symmetric, and fails whenever either reader fails.
- Mutation row (`scripts/verify_intent_mutations.py`, evidence `docs/evidence/j1-mutations.json`): 7 planted bugs (tolerance doubled, an exact hole count read as "at least", a one-way slip hint, an unavailable reader ignored, reader agreement loosened tenfold, outer cylinders counted as holes, half cylinders counted as holes) each make the suite fail. One mutant (dropping the finite check in `matches`) survives because it is equivalent: NaN and infinity already fail the inequality.

What the J1 checks do not prove: that REA extracts the right numbers from a prompt (a model output, measured in J3), that every way of naming a dimension is classified (unclassified names are refused, not guessed), or that the two readers cannot share an OCCT defect (FreeCAD 1.0 is built on OCCT too, so the second read is an independent import and measurement path, not an independent kernel).

## 7. Requirement map

| Owner requirement | Task |
|---|---|
| `assurance.py` with five levels L0 to L4 | J0-2 |
| Highest level whose checks all ran and passed; never set by route, model or label | J0-2 (D4, D5), J0-4, J0-5 |
| `router.py` maps each family's claim to a level | J0-3 |
| Every complete event in `main.py` carries `assurance_level` and its checks | J0-4 (also the dragster stream, J0-5) |
| UI shows the level and its checks | J0-6, J1-4 |
| Gate: eval set routes exactly as today | J0-1, J0-3, J0-7 |
| Gate: every complete event carries a level | J0-4, J0-7 |
| Gate: injecting a failed or skipped check into each family drops its level | J0-2, J0-7 |
| Gate: golden JSON of existing family records byte-identical | J0-7 |
| REA requirements become a typed record (dimensions, holes, mass limit) shown for review | J1-1, J1-4 |
| Re-read STEP with OCCT XDE and FreeCAD 1.0 | J1-2 |
| `intent_check.py` measures envelope, dimensions, hole count and diameters, volume, mass | J1-3 |
| Corpus ≥ 60 seeded scripts, SHA-256 recorded before any run | J1-5 |
| Catch 60 of 60; zero L1 with a failed measurement | J1-6 |
| Report the share of the eval set reaching L1 | J1-7 |
| Record each gate in the repo before moving on | J0-7, J1-6, section 8 |
| Mathematical test cases, verified after the work (owner, 07:28Z) | section 6b, J0-7, J1-6 |
| No live calls, no merge or deploy, one PR per phase | J0-8, J1-8 |

## 8. Gate record

| Stage | State | Result |
|---|---|---|
| J0-1 baseline | frozen 2026-12-20 | `backend/tests/fixtures/assurance/route-baseline-b2526e1.json`, SHA-256 `1f4d9d5069fe488c46394f912d7c9ce98839127673e39b386c2ce664821032cf`, 15093 bytes. Captured on `b2526e1` with only this plan and the gate script added, before any J0 code. 88 prompts, router `capability_router_v1`, 0 routed (as `test_eval_set_routes_as_today` expects). |
| J0 gate | **passed** 2026-12-20 | Code commit `650c4b2`, Python 3.10.20, ladder `mirum_assurance_v1`. Evidence `docs/evidence/j0-gate.json` (`all_pass` true) and `docs/evidence/j0-exhaustive.json`. **Routing**: 88 of 88 prompts equal the frozen baseline (`1f4d9d50…`), 0 routed, router version unchanged; every routed decision's ceiling equals its claim's ceiling. **Complete events**: every `step: complete` dict in `main.py` is built by `_complete_event()` (AST check, 12 sites); driven success is L0, every driven error path (Machinist script error, unexpected error, certificate failure, provider failure) is `none`; `assurance` keeps `unverified_geometry`; the dragster SSE and the v1 job view carry the level (12 tests). **Fault injection**: for all 9 families and every required check, dropping it, failing it, marking it not evaluated or unavailable, or duplicating it gives a level below the all-passed level (0 failures); the beam is also checked through the real `EngineeringRun` record. **Golden bytes**: the six beam golden pins recompute equal; 126 of 126 files under `backend/tests/fixtures/` are byte-identical to `b2526e1`; `contracts.py` and `capabilities.py` are unchanged. **Exhaustive proof**: 2,220,088 assignments over every family and every producible required list, E1 to E5 hold, 4 of 4 planted mutants caught. |
| J1-5 corpus freeze | frozen 2026-12-20, before any run | `backend/tests/fixtures/intent_corpus/`, generated by `scripts/build_intent_corpus.py --seed 20261220`. 80 cases: 60 seeded errors (wrong_length 15, missing_hole 15, open_shell 12, unit_slip_25_4 9, unit_slip_1000 9) and 20 controls. **Corpus SHA-256 (of `MANIFEST.sha256`): `a5f647312a4f21fda0d22e768731776f0ec33af4cd3df36f92ec766c6f67cd69`.** Pinned by `backend/tests/test_intent_corpus_frozen.py`. Committed before the gate runner touched it. |
| J1 gate | **passed** 2026-12-20 | Code commit `5647ede`, Python 3.10.20, OCCT XDE through cadquery-ocp 7.8.1.1.post1, FreeCAD 1.0.0 (official AppImage, extracted). Corpus SHA-256 `a5f647312a4f21fda0d22e768731776f0ec33af4cd3df36f92ec766c6f67cd69`, checked before the run. Evidence `docs/evidence/j1-gate.json` (`all_pass` true). **Seeded errors caught: 60 of 60** (wrong_length 15 by `envelope`, one of them also by `mass`; missing_hole 15 by `hole_count`, 3 also by `hole_diameters`; unit_slip_25_4 9 and unit_slip_1000 9 by `envelope`, each with the matching unit-slip hint; open_shell 12 by the existing geometry certificate before any re-read). **Results at L1 with a failed measurement: 0.** **Readers refuse raw open shells: 12 of 12** (both OCCT XDE and FreeCAD 1.0 return `open_shell` on the STEP exported before acceptance). **Controls at L1: 20 of 20.** No gate failed, so no lead decision was needed. |
| J1 eval-set L1 share (reported, not gated) | not measured offline | No model call is allowed in J1, and the repository holds no recorded model scripts or reviewed records for the 88 eval prompts (`backend/eval_harness/runs/baseline.jsonl` keeps only id, status and time). The share needs a J3 live run that records each script and its reviewed record; `scripts/j1_gate.py` measures any such recorded case the same way. |
