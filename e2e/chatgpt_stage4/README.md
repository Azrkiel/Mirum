# Stage 4 browser smoke

This smoke uses a synthetic ChatGPT account and canned Responses streams. Mirum handles the browser session, model discovery, planning, repair, assembly, native acceptance and downloads. The backend runs on an internal Docker network and rejects construction of either Google model client. The browser blocks all requests outside loopback.

From the repository root, build the fixture stack's images and start it.

```bash
docker build -f backend/Dockerfile --target deps -t mirum-stage4-backend:fixture .
docker build -f chatgpt_connection/Dockerfile -t mirum-stage4-connection:fixture .
docker build -f frontend/Dockerfile -t mirum-stage4-frontend:fixture .
export COMPOSE_PROJECT_NAME=mirum-stage4
export MIRUM_ACCESS_TOKEN=stage4-fixture-local-gate
export MIRUM_FIXTURE_UID="$(id -u)" MIRUM_FIXTURE_GID="$(id -g)"
unset GEMINI_API_KEY_HEAVY GEMINI_API_KEY_PRO
docker compose -f e2e/chatgpt_stage4/compose.yml up -d --wait
```

Install Playwright with `e2e/requirements.lock` and run `python -m playwright install chromium`, or set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to a locally installed Chromium binary. Then exercise Skip and Continue in separate runs.

```bash
python e2e/chatgpt_stage4/smoke.py /tmp/mirum-stage4-skip --clarification skip
docker compose -f e2e/chatgpt_stage4/compose.yml down
docker compose -f e2e/chatgpt_stage4/compose.yml up -d --wait
python e2e/chatgpt_stage4/smoke.py /tmp/mirum-stage4-continue --clarification continue
docker compose -f e2e/chatgpt_stage4/compose.yml down
```

Each run captures the two-part preview, the downloaded STEP and GLB, and the accepted result. The evidence records planner and repair call counts, the selected account model, joint validation, both artifact hashes and independent STEP measurements.
