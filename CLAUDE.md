# Mirum / T2CIII — Claude Working Notes

This file is always in your context. Keep it lean.

## What this project is

Mirum is a multi-agent text-to-CAD orchestrator: `Planner → REA → [Machinist + Critic] × N → Assembler → exporters`. Backend = FastAPI + Pydantic (Python 3.11). Geometry = CadQuery / OpenCASCADE. Frontend = Streamlit. The pipeline executes LLM-generated CadQuery scripts in a sandboxed subprocess.

## Critical files

| File | Role |
|------|------|
| `backend/main.py` | FastAPI endpoints, SSE pipeline, rate limits, `_safe_error` traceback redaction |
| `backend/agents.py` | Planner, Machinist, Critic, REA, Refiner, Assembler — all LLM calls |
| `backend/compiler.py` | **Security-critical sandbox.** AST allowlist, banned builtins, `RLIMIT_AS`, 30s timeout |
| `backend/schemas.py` | Pydantic models — `AssemblyManifest`, `MatingRule`, `MateType` |
| `backend/strategies.py` | Domain-specific system prompts injected into Machinist |
| `backend/cad_utils.py` | Deterministic geometry helpers (NACA, involute gears) — IS in sandbox allowlist, do not let it import dangerous modules |
| `backend/telemetry.py`, `backend/debug.py` | Append-only JSONL logs (debug log is local-only, never returned to clients) |
| `frontend/app.py` | Streamlit UI |
| `data_pipeline/`, `training/` | Dataset prep + RLAIF training |
| `backend/eval_harness/runner.py` | Reliability measurement floor |

## Runtime facts

- **Three-tier model layout** (strings live in `backend/config.py`):
  - `GEMINI_MODEL_PRO = "gemini-3.1-pro-preview"` — Planner, REA (architecture reasoning). Key: `GEMINI_API_KEY_PRO` (optional; falls back to `GEMINI_API_KEY_HEAVY` if unset).
  - `GEMINI_MODEL_HEAVY = "gemini-3.5-flash"` — Machinist, Critic, Refiner, eval. Key: `GEMINI_API_KEY_HEAVY` (required).
  - `GEMINI_MODEL_LITE = "gemini-3.5-flash"` — domain classifier, PMI extraction, clarifier. Uses the same key as Heavy. (Was `gemini-3.1-flash-lite-preview`, retired by Google 404 in May 2026.)
  - `GEMINI_API_KEY_HEAVY` is the only **required** env var. `GEMINI_API_KEY_PRO` is optional — set it only if your Pro quota bucket is on a separate key. The `GEMINI_API_KEY_LITE` references in `data_pipeline/` are for offline dataset scripts, not the live pipeline.
- **Writable scratch**: `/tmp/mirum/work` (env: `MIRUM_WORK_DIR`). The container's `/app` is read-only; named volumes are root-owned. Never write outside `/tmp/mirum/...`.
- **Run**: `docker compose up --build` → backend at `:8000`, frontend at `:8501`.
- **Sandbox is Linux-only enforcement**: on Windows the `resource` module is missing, so `RLIMIT_AS` doesn't apply. Production must run in Docker.

## Read discipline (token cost)

1. **Never read** `backend/__pycache__/`, `backend/telemetry_logs/`, `/tmp/mirum/telemetry/*`, `/tmp/mirum/work/*` (binaries), or eval-harness JSON runs in `output/` whole — use `Grep` with `head_limit` or `Read` with `offset`/`limit`.
2. **`output/mirum-implementation-todo.md` is ~42K tokens.** Always `Grep` for headers (`^##? `) first, then read only the tier you need.
3. **`backend/main.py` is ~900 lines.** Full read OK for cross-endpoint changes; otherwise `Grep` for the endpoint name.
4. **Grep before Read; Glob before listing.** Parallelize independent reads in one message.
5. Detailed rules: `.claude/rules/token-optimization.md`. Compaction triggers: `.claude/skills/strategic-compact/SKILL.md`.

## Security guardrails

If you touch `backend/compiler.py`, `backend/main.py` endpoints, `backend/schemas.py`, or anything that handles `GEMINI_API_KEY_HEAVY`:

- Walk the checklist at `.claude/skills/mirum-security-review/SKILL.md` for the relevant section.
- Dispatch `mirum-security-reviewer` agent (`Agent` tool with `subagent_type: "mirum-security-reviewer"`) before merging.
- Sandbox invariants you must NOT regress: `_ALLOWED_MODULES = {"cadquery", "cq", "math", "cad_utils", "cad_aero"}`, `_BANNED_BUILTINS` (eval/exec/open/getattr/etc.), 1.5GB `RLIMIT_AS`, 30s default timeout (`CADQUERY_TIMEOUT_S`, clamped to 5-60s), no `GEMINI_API_KEY_HEAVY` in subprocess `env`.
- Path-safety reference pattern: `backend/main.py:870-873` (resolve + startswith `_WORK_DIR`).

## Testing (every change)

Tests are part of the change, not a later pass. `AGENTS.md` points Codex sessions here.

- **A change that alters behaviour ships its tests in the same PR.** Docs-only changes need none.
- **Bug fix:** write the regression test first and run it on the old code to see it fail (say so in the PR body), then fix. If a Hypothesis test found the bug, pin the failing input with `@example(...)`.
- **Geometry and numeric code** (`cad_utils`, `cad_aero`, CEM, regen, units, kernel adapters): one or two exact example tests plus a Hypothesis property test of what must always hold (closed-form volume, Euler count, validity, determinism, rigid-motion invariance, round trips). See `backend/tests/test_property_*.py`. Set each property's CI budget with `examples(n)` from `backend/tests/hypothesis_profiles.py` (about 25 when every example builds CAD, 200 for pure logic) and leave seeds, deadlines and the database to the shared profiles (`HYPOTHESIS_PROFILE=ci` by default, `dev` to explore locally).
- **Pure logic** (spec validation, proposers, routing, hashing): unit tests for the stated cases, plus a property test where a rule is obvious (totality, round trip, order independence).
- **API endpoints and schemas:** an offline API test with fixtures (see `test_engineering_api_*.py`), plus the security review in `.claude/rules/worktree-merge-gate.md`.
- **Agent prompts and pipeline behaviour:** the eval-harness regression slice, run by hand with a live key. The offline gate can't judge LLM output.
- **Native kernel:** `cargo test` and the seeded fuzz in `Azrkiel/mirum-kernel`; update `test_property_native_kernel.py` in the pin-bump PR when the CLI contract changes.
- **Never get green by weakening.** A new skip, a looser tolerance or a changed expected value goes under "Behaviour changes" in the PR body. A known bug you aren't fixing is `pytest.mark.xfail(strict=True, reason=...)`, never a skip.
- **Before pushing:** run the test files you touched (`python -m pytest -q <files>`) and `pre-commit run --all-files` if `.pre-commit-config.yaml` exists. CAD tests need the gate image (`Dockerfile.verify`); CI runs them.
- **Done means green on the head commit:** don't call a change done, or mark a PR ready, until every CI check passes on its latest commit.
- **PR body:** fill the Tests section of `.github/pull_request_template.md`: what was added, which rule each property checks, and where it ran (locally, quick checks, CAD gate).

## Workflow defaults

- **TDD when adding features** (per superpowers), with the tests the Testing section below asks for. Eval harness in `backend/eval_harness/` is the regression net for pipeline behaviour.
- **Verification before completion**: run the actual change end-to-end (`docker compose up`, hit the endpoint, eyeball the GLB) before claiming done. Type checks alone aren't sufficient for pipeline changes.
- **Plan-first for non-trivial work**: use `superpowers:writing-plans` or enter plan mode. The `output/mirum-implementation-todo.md` already breaks the roadmap into Tier 1/2/3 — pick from there when "what's next" is unclear.
- **Commits**: only when explicitly asked. Don't `--no-verify`. Don't commit `.env` or anything in `output/wiki-*` without confirmation.
