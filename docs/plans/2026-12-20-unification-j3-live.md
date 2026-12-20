# Unification J3: live model run of the eval set, share of prompts at L1

Using xvant-plan to write the implementation plan. Branch `unification/j3-live`, stacked on `unification/j1-intent-check` (PR #198).

**Goal.** Run all 88 eval prompts once through the real free-form path with a live model, and report the share that reaches L1 and the blocking reason for each prompt that does not.

**Architecture.** `scripts/j3_live_eval.py` drives the FastAPI app in process: `/route`, `/plan`, save the record, `/generate` with `record_reviewed: true`. Every provider call passes one ledger that reserves the call on disk before it is sent and refuses call `cap + 1`. Rehearsal and live differ only in the function behind the ledger: fixture replies, or the real client.

**Tech stack.** Python 3.10, FastAPI through `httpx.ASGITransport`, CadQuery 2.6.1 (OCCT 7.8.1 XDE), FreeCAD 1.0.0, the repository's `chatgpt_connection` service, pytest, Hypothesis, Docker.

## 1. Owner approval (2026-12-20, written, in the lead session)

| Question | Answer |
|---|---|
| Approval and cap | Yes. All 88 prompts, hard cap **530 provider calls**, cumulative over every resume; retries count |
| Key and environment | The owner's ChatGPT plan ("use ChatGPT tokens for the testing"), through Mirum's own ChatGPT sign-in. No Gemini key is used |
| Where | Locally in Docker on the owner's PC. The ChatGPT credential never goes to GitHub |
| Merge order | J3 is stacked on #198. The owner merges #197, #198, then J3 |

This replaces handoff step 6 (owner dispatches a workflow on `main`) for this run. `j3-live.yml` is still delivered for a later Gemini run; it needs its own approval and is not dispatched here.

## 2. Decisions (owner can override)

| # | Decision | Reason |
|---|---|---|
| J3-D1 | Model `gpt-6.2-sol` for every agent | It is the baseline the repository accepted live in ChatGPT stage 4. The ChatGPT path uses one selected model for all agents |
| J3-D2 | The result describes `gpt-6.2-sol`, not the Gemini models in `backend/config.py` | Different provider, no temperature control. It must never be quoted as the Gemini share |
| J3-D3 | The harness approves every record automatically | There is no human reader for 88 records. L1 here means "the solid matches the record REA extracted", not "the record matches the prompt". The evidence says so, and each record is saved for reading |
| J3-D4 | One attempt per prompt. A model or timeout failure is a result and is never rerun | Rerunning failures would inflate the share |
| J3-D5 | Account-level failures (usage limit, sign-in, plan, connection) pause the run; that prompt runs again on resume and its spent calls stay counted | They say nothing about the prompt. Codes are fixed in `PAUSE_CODES` before the run |
| J3-D6 | Three provider failures in a row pause the run | Stops a systemic fault from spending the cap |
| J3-D7 | A case directory is saved when a single-part script exists. Multi-part results and prompts with no script have none | `j1_gate.py` replays one self-contained `result` script. A multi-part script needs part files that are not kept, and its verdict (`multi_part_assembly`) does not depend on geometry |
| J3-D8 | Few-shot indexing and the LVM scorer are off, and `genai` raises if touched on a ChatGPT run | Both are side effects. The scorer would be an uncounted call |
| J3-D9 | `MIRUM_XFOIL_BIN=/usr/bin/xfoil` in the J3 image | The gate image points at a mock; the product uses the real binary |

## 3. Flow

```
 j3_slice.json (88 ids + hashes) --hash mismatch--> refuse, 0 calls
        | ok
 preflight: FreeCAD 1.0, session connected, model listed --fail--> refuse, 0 calls
        | ok
 for each prompt without a final result (3 in parallel)
   /route --matched--> result: routed_family
        | null
   /plan (REA, Planner) --provider error--> PAUSE_CODES? --yes--> pause, exit 3, resumable
        |                                       | no --> result: provider:<code>
   record saved --> /generate {plan_id, record_reviewed: true}
        |            classifier, Machinist x1..3, acceptance, OCCT XDE, FreeCAD, intent check
        v
   complete event --> result row (level, reason, states, calls) + case dir --> evidence JSON
                                                                     |
 every provider call:                                                v
   ledger.reserve() --count == cap--> CapReached, run stops     j1_gate.py --scratch (offline)
        | fsync, then send                                           |
        v                                                       compare: same level, same state
   ChatGPT service | Gemini | fixture
```

## 4. Files

| File | Responsibility |
|---|---|
| `backend/generation_plans.py`, `backend/tests/test_generation_plans_record.py` | J1 defect fix (section 6) |
| `backend/eval_harness/j3_slice.json` | Frozen slice: ids, domains, prompt hashes, SHA-256 of `prompts.json` |
| `scripts/j3_live_eval.py` | Harness: ledger, driver, reasons, rehearsal, live, compare |
| `backend/tests/test_j3_live_eval.py` | Unit, property and rehearsal tests |
| `Dockerfile.j3` | Gate image plus FreeCAD 1.0.0, pinned by SHA-256 |
| `.github/workflows/j3-live.yml`, `backend/tests/test_j3_live_workflow.py` | Manual Gemini run, static checks |
| `scripts/j1_gate.py` | Commit stamp without git (section 6a) |
| `docs/evidence/j3-live.json`, `docs/evidence/j3-replay.json` | Result and offline replay |

## 5. Harness interface (fixed before the workflow is written)

```
python scripts/j3_live_eval.py --mode rehearsal --out DIR [--require-freecad]
python scripts/j3_live_eval.py --mode live --provider chatgpt|gemini --model SLUG --cap N --out DIR \
    --run-id ID --authorization ID --source-sha SHA --image-id ID [--credential-file F]
python scripts/j3_live_eval.py --mode compare --evidence DIR/j3-live.json --replay GATE.json --out FILE
```

Exit 0: every prompt has a final row. 3: paused, resumable with the same `--out`. 1: refused or failed. `--credential-file` (Gemini only) holds one `GEMINI_API_KEY_HEAVY=` line. ChatGPT reads `MIRUM_CHATGPT_URL`, `MIRUM_ACCESS_TOKEN` and `MIRUM_J3_CHATGPT_SESSION` from the environment. `DIR` holds `j3-live.json` or `j3-rehearsal.json` (safe JSON), `ledger.jsonl`, `rows/` and `cases/<id>/{model.py,record.json,case.json}`.

Ledger rules: the header binds run id, cap, provider, model, slice SHA-256 and prompt count, and a resume with any difference is refused. A file lock stops two processes sharing one ledger. `reserve()` writes and fsyncs before the send, so a crash can overcount and never undercount.

## 6. J1 defect found before the run

`GenerationPlans.lookup()` (called by `/generate`) rebuilt the plan without its `record`. `_pipeline` then built a new unreviewed record, so `record_reviewed` was always `not_evaluated` and **no result could reach L1 through the real endpoints**. The J1 tests passed plans straight to `_pipeline` and never crossed `lookup()`. The frozen J1 gate is unaffected because it calls `check_intent` directly. Lead decision: fix it here with a property test that fails on the old code (`f55e6bc`). Running without the fix would have spent the budget on 88 "not reviewed" rows.

## 6a. Findings before the run, and the decisions taken

| Found by | Finding | Decision |
|---|---|---|
| Mutation check | Sending `record_reviewed: false` survived, because without FreeCAD the missing reader hides it | The rehearsal checks `record_reviewed` on its own. The mutant now fails. 8 of 8 caught |
| Rehearsal | `j1_gate.py` calls `git`, which the image lacks, so no replay could run there | The commit comes from `MIRUM_SOURCE_SHA` when git is absent. No verdict logic changed |
| Security review (HIGH) | Model-written CAD code shares the harness user and can export files over rows or the ledger | Results live in memory and are never read back from disk during a run. The ledger file is compared with memory, and the replay checks each case's hash and record |
| Security review (MEDIUM) | CadQuery importers let sandboxed code open files the harness user can read. This is existing sandbox behaviour | Not changed here (production sandbox, own review). This run's container is on an internal network that reaches only the ChatGPT service |
| Codex cap audit | `CAP VERDICT: HOLDS`: 9 of 9 calls, no mismatch. The ledger has no lock on Windows | Live mode refuses to start outside Linux |
| Follow-up to the audit | The Gemini SDK retries a 503 for up to 600 s, which the ledger would not count | Retries are disabled for Gemini runs. The ChatGPT path has none |
| Workflow review | The credential file was unreadable for the container user | Containers run as the runner's user, as in `f09-live.yml` |

## 7. Tasks

- [x] **J3-1 Keep the reviewed record** (acceptance: test fails on the old code, passes on the new). Old: 1 failed. New: 39 passed with the stage 3, stage 4 and J1 pipeline tests. Commit `f55e6bc`.
- [x] **J3-2 Plan and frozen slice** (owns this file, `j3_slice.json`; acceptance: committed and pushed before any call). Slice SHA-256 `92efcc703dbb16230cf985d156c0a1ef6beffa59316fb5addae93972c0218099`; prompts SHA-256 `099439ec797f979e4c97e37ba2079ebef9fb6ec1112b7c6bc6f26698e0c2f584`.
- [x] **J3-3 Harness and tests** (deps J3-2; owns `scripts/j3_live_eval.py`, `backend/tests/test_j3_live_eval.py`; acceptance: tests green in the gate image)
  - Property: for any cap and any sequence of reservations across resumes, exactly `min(cap, requested)` are granted, checked against a plain counter.
  - Exhaustive: `blocking_reason` is `None` exactly when the level is L1, over every combination of intent check states.
  - Rehearsal: L1 plate, wrong dimension, repair loop, unmeasurable item, multi-part, provider failure, pause and resume, and a capped run that stops at exactly the cap.
- [x] **J3-4 Image and workflow** (deps section 5; owns `Dockerfile.j3`, `.github/workflows/j3-live.yml`, `backend/tests/test_j3_live_workflow.py`; acceptance: workflow test green)
  - Like `f09-live.yml`: dispatch only, `main` only, environment `b13-live`, rehearsal before the atomic `j3-live-` tag, cumulative cap of one run, safe JSON upload only.
- [x] **J3-5 Rehearsal in the J3 image** (deps J3-3, J3-4; acceptance: verdict passed with both readers and one L1 row; `j1_gate.py --scratch` gives the same verdicts; an independent Codex check confirms the ledger stops at exactly the cap)
- [x] **J3-6 PR** (deps J3-5) Base `unification/j1-intent-check`. `ci.yml` runs only for PRs into `main`, so CI starts after the owner merges #197 and #198 and the PR is retargeted.
- [x] **J3-7 Live run** (deps J3-5; acceptance: 88 final rows, at most 530 calls)
- [x] **J3-8 Replay and record** (deps J3-7; acceptance: replay gives the same level for every saved case; section 8 filled in)

## 8. Gate record

| Stage | State | Result |
|---|---|---|
| J3-2 slice freeze | frozen 2026-12-20, before any provider call | 88 prompts, SHA-256 above |
| J3-5 rehearsal | **passed** 2026-12-20 | Image `sha256:77d48fcf…` built from `6e7ec7e`, FreeCAD 1.0.0, no network. Full path, pause and resume, `record_reviewed` and stop-at-cap all passed (9 of 9 calls). Offline replay 5 of 5 equal. Independent Codex audit: `CAP VERDICT: HOLDS`. |
| J3-7 live run | **complete** 2026-12-20 | Run `j3-live-20261220-a`, authorization `owner-20261220-chatgpt-530`, source `6e7ec7e`, `gpt-6.2-sol` through the owner's ChatGPT plan. Docker on an internal network that reaches only the ChatGPT service. **88 of 88 prompts have a final row. 463 of 530 calls, no pause, cap not reached.** Evidence `docs/evidence/j3-live.json`. |
| J3-8 replay | **80 of 80 equal** | `j1_gate.py --scratch` on the 80 saved cases (`docs/evidence/j3-cases/`) gives the live level and intent states for every one (`docs/evidence/j3-replay.json`). The other 8 have no case under J3-D7 (4 multi-part, 2 more multi-part with failed parts, 1 provider timeout, 1 more multi-part). |

## 9. Result

**5 of 88 prompts reach L1 (5.7 %).** By domain: A 4 of 16, C 1 of 20, B, D, E, F and G 0. Levels: L1 5, L0 48, none 35.

| Blocking reason | Prompts | Meaning |
|---|---|---|
| `script_failed` | 34 | No accepted solid. 18: the Machinist gave up after 3 attempts (loft, extrude or boolean failures). 11: the in-loop check passed but the final acceptance check refused the solid ("Structural geometry validation failed"). 1: the acceptance worker exceeded its budget. 4: a part of a multi-part plan failed |
| `no_stated_dimensions` | 20 | The record states no overall dimension the envelope rule can use (for example chord, span or radius only) |
| `unmeasurable_item` | 16 | The record holds an item intent_check cannot measure (51 unclassified dimension names in all, 1 thread size without a diameter, 1 non-positive value) |
| `envelope` | 7 | A measured bounding box does not match a stated dimension |
| `multi_part_assembly` | 3 | Delivered assembly. intent_check covers single parts only |
| `hole_count` | 2 | Wrong number of holes for a stated count |
| `provider:stream_timeout` | 1 | ChatGPT did not finish in time. A result, not rerun (J3-D4) |

What it means:
- The largest block is the record, not the geometry. 36 prompts (`no_stated_dimensions` and `unmeasurable_item`) produced a solid but stated something intent_check cannot measure, mostly aerospace and organic parameters (chord, span, radius, wall thickness). Classifying those names is J1 rule work. Lowering the bar is not an option.
- 11 acceptance refusals got through the Machinist's own certificate and then failed acceptance. A second offline replay with 6 GB of memory and 2 GB of scratch gave the same refusal on all 12 rows tried, so the container's limits are not the cause.
- The live pipeline labels those refusals `sandbox_execution: failed`, while the offline acceptance path labels them `geometry_certificate: failed`. The level is `none` either way. This is J0 labelling of the export path in `main.py`, recorded here and not changed in J3.
- The share describes `gpt-6.2-sol` with harness-approved records (J3-D2, J3-D3). It is not the Gemini share and not a human-reviewed share.

