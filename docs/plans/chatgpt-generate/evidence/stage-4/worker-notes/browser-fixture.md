# Stage 4 Docker browser fixture

Status complete for the independent Skip case. Synthetic OAuth exchange and ChatGPT Responses streams. Live account consent was unavailable, so live qualification remains pending.

The standard image builds below hit the environment proxy's TLS certificate check. Retrying with its CA supplied as a BuildKit secret got past TLS. The backend and frontend then hit `[Errno 28] No space left on device` in pip. The connection image completed. Cleared this task's failed BuildKit cache and relaunched all three services in local Docker with a Debian trixie-slim base and read-only binds for the prepared Python dependencies and vendored Babylon assets. The fixture backend ran inside a private network and installed failing guards on both Google model SDK constructors. Both Gemini keys were absent in the running backend.

```bash
docker build -f backend/Dockerfile --target deps -t mirum-stage4-backend:fixture .
docker build -f frontend/Dockerfile -t mirum-stage4-frontend:fixture .
docker build --secret id=mirum_ca,src=/etc/ssl/certs/ca-certificates.crt -f /workspace/scratch/stage4/backend.stage4.Dockerfile --target deps -t mirum-stage4-backend:fixture .
docker build --secret id=mirum_ca,src=/etc/ssl/certs/ca-certificates.crt -f /workspace/scratch/stage4/frontend.stage4.Dockerfile -t mirum-stage4-frontend:fixture .
docker build --secret id=mirum_ca,src=/etc/ssl/certs/ca-certificates.crt -f /workspace/scratch/stage4/connection.stage4.Dockerfile -t mirum-stage4-connection:fixture .
docker builder prune --all --force
export COMPOSE_PROJECT_NAME=mirum-stage4 MIRUM_ACCESS_TOKEN=stage4-fixture-local-gate
export MIRUM_FIXTURE_COMPOSE_OVERRIDE=/workspace/scratch/stage4/compose.host-deps.yml
export PLAYWRIGHT_CHROMIUM_EXECUTABLE=/usr/bin/chromium
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" up -d --wait
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO /workspace/scratch/stage4/.venv/bin/python e2e/chatgpt_stage4/smoke.py /workspace/scratch/stage4/browser-skip
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO PYTHONPATH=e2e/chatgpt_stage4 /workspace/scratch/stage4/.venv/bin/python -c 'from pathlib import Path; from smoke import validate; validate(Path("/workspace/scratch/stage4/browser-skip"), "skip")'
```

Chromium selected the account's alternate model, used Skip, displayed the two-part plan, approved it and downloaded both CAD files. The original post-capture validator encountered a missing diagnostic field added while the connection container was running. Rechecking the same browser artifacts and accepted result succeeded. Run `291fe909ddd6427297b4a2e1a9ce8510` issued one clarification, one requirements extraction, one planner, two classifications, two initial Machinist calls and one repair carrying the failing operation diagnostic. All used `fixture-alternate`. Google calls were zero. The preview and delivered manifest agreed. The FASTENED joint passed. The STEP hash `43afe72d54885bad3649ce9c3c515cf467090b9fbabe8c451703092cf375e31a` and GLB hash `c1dfcbefc33323fa55524f196612ba80ff1fb0353999a06b14684f01cc1f301b` match the same run's acceptance certificate. Reopened STEP had two solids, an 80 × 50 × 10 mm assembly envelope and four Ø6 mm holes at X ±30 mm and Y ±15 mm.

Evidence is at `/workspace/scratch/stage4/browser-skip/evidence.json`. Reproducible harness and standard Docker commands are in `e2e/chatgpt_stage4/`.

The fresh final Skip run with the viewer MIME fix passed end to end. Chromium waited for a ready Babylon scene with a non-ground mesh, captured the renderer, and compared its embedded GLB bytes with the actual download. The native STEP and acceptance certificate checks also passed. Run `c6dab222dc214df1bd2e067ef926e6ac`, STEP SHA-256 `93a52b690a4158cd154f0bf4a4747232d2c4dfaa84e9060e75b1d7d12787a74f`, GLB SHA-256 `ba5d011cd410dc6450f926eae53451e8887a69c82d439560e26b1c6fe35713c2`. The count, selected model, bounds, holes and verified joint matched the first run. Evidence and screenshot are under `/workspace/scratch/stage4/browser-skip-verified/`. The fixture stack was removed after validation.

```bash
docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" down
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" up -d --wait
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO /workspace/scratch/stage4/.venv/bin/python e2e/chatgpt_stage4/smoke.py /workspace/scratch/stage4/browser-skip-verified --clarification skip
docker compose -f e2e/chatgpt_stage4/compose.yml -f "$MIRUM_FIXTURE_COMPOSE_OVERRIDE" down
```
