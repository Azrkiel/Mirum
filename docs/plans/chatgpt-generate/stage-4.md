# Stage 4 implementation and evidence

Base commit `acb82157afb38ccec85b655f16a5943e3eb83921` is the merge of #164. The fresh clone did not contain the untracked `.claude/handoffs/2026-11-30-0818.md`. Stage 4 follows the supplied task and [integration plan](README.md).

| Task | Owner | Status | Evidence |
| --- | --- | --- | --- |
| API selection and stored-plan approval | Integration | Complete | Deterministic routing precedes model dispatch. Preview stores the validated manifest and extracted requirements. Approval resolves the session-bound snapshot before opening the generation stream. Account switches retire the previous ChatGPT handle. |
| Browser selection, clarification, and approval wiring | Browser implementation | Complete | 286 frontend tests passed. Fixtures traced no-question, Skip, Continue, approval, disconnected Gemini choice, checked routing, and connection changes. |
| API fixture and regression coverage | API fixtures | Complete | 13 Stage 4 API tests passed with both Gemini keys unset. Native approval checked the manifest, selected model through repair, one planner call, and matching STEP and GLB hashes. |
| Docker browser fixture and acceptance evidence | Browser fixture | Complete | Skip and Continue passed on `fixture-alternate` with one planner call and one repair each, zero Google calls, and matching viewer and download artifacts. |
| Live account acceptance | Live browser checks | Complete | The GPT-6.2-Sol baseline and GPT-6.2-Astra High each passed with one planner call, zero repairs, a verified FASTENED joint, and matching viewer and download artifacts. |
| Read-only approval and security audit | Review | Complete | Independent rerun passed all 13 Stage 4 API tests. The audit found a cross-account handle reuse path. The service now retires the previous handle, and five targeted connection tests passed. |

## API behavior

The free-form endpoints accept `provider: "chatgpt"` and the selected account `model` slug. Streamlit passes the private connection handle through an internal request header. Explicit `provider: "gemini"` and requests that omit `provider` use the existing Gemini agent model registry. `/route` stays provider-free.

`/plan` returns the existing preview fields and a random `plan_id`. The single API process retains the validated snapshot for up to 10 minutes. To approve a plan, send that ID to `/generate` with the same prompt and selection. API clients using Gemini can retain the HttpOnly session cookie issued by `/plan`. Streamlit uses a separate server-side session binding for Gemini. Unusable IDs return HTTP 409 before model dispatch or CAD execution. With no plan ID, `/generate` extracts requirements and invokes the planner once.

## Live account acceptance

The GPT-6.2-Sol baseline and GPT-6.2-Astra with High requested each passed with one planner call across preview and approval and zero repairs. The FASTENED joint between the mounting plate and square spacer verified in both runs. Babylon rendered the downloaded GLB byte for byte, and each downloaded STEP and GLB matched its acceptance certificate.

Independent native STEP reopening verified two solids, an 80 × 50 × 10 mm envelope, and four Ø6 mm through-holes at all combinations of X ±30 mm and Y ±15 mm. Each hole spans the plate from Z −3 to +3 mm.

Artifact hashes and exact commands are in the [Windows fixture, 102 regressions, and Sol baseline evidence](https://github.com/Azrkiel/Mirum/pull/165#issuecomment-7288058880) and the [Astra High comparison](https://github.com/Azrkiel/Mirum/pull/165#issuecomment-7288854242).

## Regression commands

Run from the repository root. The Python environment was created with `uv venv --system-site-packages /workspace/scratch/stage4/.venv` and `uv pip install --python /workspace/scratch/stage4/.venv/bin/python -r requirements-dev.txt`. It inherited the workspace's native CadQuery and Playwright installations.

```bash
git fetch origin main
git status --short --branch
git merge-base --is-ancestor acb82157afb38ccec85b655f16a5943e3eb83921 origin/main
git switch -c codex/chatgpt-generate-stage-4 origin/main

mkdir -p /workspace/scratch/stage4/integration-regressions
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  MIRUM_ENGINEERING_DATA_DIR=/workspace/scratch/stage4/integration-regressions \
  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short \
  chatgpt_connection/tests backend/tests/test_chatgpt_generation.py \
  backend/tests/test_generate_routing.py backend/tests/test_acceptance_delivery.py

env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short \
  --basetemp=/workspace/scratch/stage4/frontend-pytest frontend

env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short \
  --basetemp=/workspace/scratch/stage4/api-fixtures-pytest backend/tests/test_chatgpt_stage4.py

audit_root=$(mktemp -d /workspace/scratch/stage4/api-audit.XXXXXX)
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  MIRUM_ENGINEERING_DATA_DIR="$audit_root/engineering" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short \
  --basetemp "$audit_root/pytest" backend/tests/test_chatgpt_stage4.py

git diff --check
```

The base check passed. Connection, Stage 3, routing and native delivery passed 87 tests. The frontend suite passed 286 tests, including the access gate. The Stage 4 API fixture suite passed 13 tests in each run, including the independent audit. An earlier parallel run hit disk exhaustion during Docker builds and competed for the default engineering data directory. The reruns passed after space was recovered and test directories were isolated.

The private connection and generation requests also disable redirects. The final focused rerun passed 55 tests.

```bash
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short \
  --basetemp=/workspace/scratch/stage4/frontend-connection-pytest \
  chatgpt_connection/tests/test_streamlit.py frontend/test_streaming_hardening_ports.py \
  frontend/test_access_gate.py
```

The full frontend suite passed a second time after the viewer asset fix. The existing local Babylon asset test also passed.

```bash
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short \
  --basetemp=/workspace/scratch/stage4/frontend-viewer-pytest frontend
/workspace/scratch/stage4/.venv/bin/python -m pytest -q e2e/test_image_pins.py -k babylon_is_local
```

The Windows follow-up passed 102 regressions in network-isolated Linux Docker, covering the Stage 4 API, Stage 3 generation, routing, connection, access gate, and native acceptance. [Results and exact commands](https://github.com/Azrkiel/Mirum/pull/165#issuecomment-7288058880).

## Synthetic Docker browser fixture

The fixture uses synthetic account consent and provider responses with native CAD and artifact acceptance. On Windows, both Skip and Continue passed after the smoke runner began sending a POSIX path to Linux `cat`. Each used `fixture-alternate` with one planner call and one repair. Both Gemini keys were unset, the guarded Google clients received zero calls, Babylon rendered the downloaded GLB byte for byte, and both downloads matched their acceptance certificates. Independent native STEP reopening confirmed two solids, an 80 × 50 × 10 mm envelope, and four Ø6 mm through-holes at X ±30 mm and Y ±15 mm. The [Windows acceptance comment](https://github.com/Azrkiel/Mirum/pull/165#issuecomment-7288058880) records the fixture hashes and exact commands.

[Reproduction instructions](../../../e2e/chatgpt_stage4/README.md) use the checked-in fixture stack. The standard pinned backend and frontend builds failed at dependency TLS verification in this environment. Retrying with the environment CA passed TLS and then ran out of disk space. The connection image built on that retry. The passing smoke used a Debian trixie-slim override with read-only mounts for the prepared Python dependencies and viewer assets. The backend, connection service, and Streamlit each ran in Docker. Chromium ran locally against loopback.

```bash
docker build -f backend/Dockerfile --target deps -t mirum-stage4-backend:fixture .
docker build -f frontend/Dockerfile -t mirum-stage4-frontend:fixture .
docker build --secret id=mirum_ca,src=/etc/ssl/certs/ca-certificates.crt \
  -f /workspace/scratch/stage4/backend.stage4.Dockerfile --target deps -t mirum-stage4-backend:fixture .
docker build --secret id=mirum_ca,src=/etc/ssl/certs/ca-certificates.crt \
  -f /workspace/scratch/stage4/frontend.stage4.Dockerfile -t mirum-stage4-frontend:fixture .
docker build --secret id=mirum_ca,src=/etc/ssl/certs/ca-certificates.crt \
  -f /workspace/scratch/stage4/connection.stage4.Dockerfile -t mirum-stage4-connection:fixture .

export COMPOSE_PROJECT_NAME=mirum-stage4 MIRUM_ACCESS_TOKEN=stage4-fixture-local-gate
export MIRUM_FIXTURE_COMPOSE_OVERRIDE=/workspace/scratch/stage4/compose.host-deps.yml
export PLAYWRIGHT_CHROMIUM_EXECUTABLE=/usr/bin/chromium
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" up -d --wait
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  /workspace/scratch/stage4/.venv/bin/python e2e/chatgpt_stage4/smoke.py \
  /workspace/scratch/stage4/browser-skip-verified --clarification skip
docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" down
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" up -d --wait
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO \
  /workspace/scratch/stage4/.venv/bin/python e2e/chatgpt_stage4/smoke.py \
  /workspace/scratch/stage4/browser-continue --clarification continue
```

Both fixture runs had one clarification, one requirements extraction, one plan, two classifications, two first build attempts, and one repair. Every call used `fixture-alternate`. Both Gemini keys were absent and the guarded Google SDKs received zero calls. The preview and delivered manifest agreed, the FASTENED joint passed, and independently reopened STEP files had two solids, an 80 × 50 × 10 mm envelope, and four Ø6 mm holes at X ±30 mm and Y ±15 mm. Downloaded file hashes matched each run's acceptance certificate.

The smoke exposed a viewer issue in Streamlit 1.39. Its general static route served the vendored Babylon scripts as `text/plain` with `nosniff`, so Chromium refused to execute them. The viewer now uses Streamlit's component asset handler for the same local files. The browser fixture checks that the viewer loads the mesh and that the GLB embedded in its iframe matches the downloaded GLB byte for byte.

The cloud fixture's screenshots, downloads, and measurements are preserved in the [Stage 4 evidence branch](https://github.com/Azrkiel/Mirum/tree/codex/chatgpt-stage-4-evidence/docs/plans/chatgpt-generate/evidence/stage-4).

| Cloud fixture path | Accepted run | STEP SHA-256 | GLB SHA-256 |
| --- | --- | --- | --- |
| Skip with viewer validation | `c6dab222dc214df1bd2e067ef926e6ac` | `93a52b690a4158cd154f0bf4a4747232d2c4dfaa84e9060e75b1d7d12787a74f` | `ba5d011cd410dc6450f926eae53451e8887a69c82d439560e26b1c6fe35713c2` |
| Continue | `7fad1659983646acaa6f06a88c2729f9` | `1513d5992e0dd698663938223a3e03a90444fc05cf3ac7165d3633679906ee18` | `4f38c243446b64bae4240a520a629ac2938bed1372eaed8330375bafae3b225b` |
