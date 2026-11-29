# Stage 1 agent task · Sign in and describe one part

Implement the first vertical slice in one pull request against `Azrkiel/Mirum`. From a fresh local Docker install, a user must be able to click **Sign in with ChatGPT**, grant plan usage, select an available model, and get one validated JSON description of a mechanical part. Use the user's subscription through the public Responses API. Stage 1 ends when the UI displays that description. The Generate model pipeline, CadQuery execution, STEP export and geometry measurements start in later stages.

## Build

1. **Add an opt-in connection panel to Streamlit.** Include sign-in, connection status, a model picker and a **Describe test part** action. Make the action explicit so a Streamlit rerun cannot spend another model call. Use a local Compose setup that can bootstrap with both `GEMINI_API_KEY_HEAVY` and `GEMINI_API_KEY_PRO` unset. Document the exact startup and smoke-test commands in the implementation PR. [Streamlit app](../../../frontend/app.py) · [Local release configuration](../../../compose.release.yml)
2. **Complete browser sign-in.** Use the documented open-source OAuth registration with a persistent per-installation host ID, app name Mirum and a browser-reachable loopback callback such as `http://127.0.0.1:1455/auth/callback`. Start the listener before opening the browser. Bind a single-use state, nonce and PKCE verifier to the initiating Mirum session. Request `openid profile email offline_access resource.invoke chatgpt.tokens.use.direct` for the resource `https://api.openai.com/v1`. Exchange the code with the issued client ID. Verify the ID token signature, issuer, audience, expiry and nonce, then check the granted inference scope. An identity-only grant should show **Enable plan usage**. [Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
3. **Keep credentials inside the local connection service.** Give that service private storage for its host and registration state. Use protected storage for credentials and an opaque handle for Mirum's UI session. Preserve the existing API access gate. Bind the callback port to host loopback and keep internal inference endpoints private. Redact callback queries and credentials from logs and test evidence. The CAD worker and Streamlit must receive zero OpenAI tokens. [Session guidance](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
4. **Make one subscription-backed inference call.** Fetch `GET https://api.openai.com/v1/models` with the selected account's OAuth access token. Show visible model display names and send the selected slug to `POST https://api.openai.com/v1/responses`. Supply an input array, `store: false` and `stream: true`. Accumulate text through `response.completed`, then parse and validate the JSON locally. Surface denied consent, an unavailable model, usage limits and incomplete streams as distinct outcomes. [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [Preview constraints](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

## Fixed smoke test

> Describe a rectangular mounting plate, 80 mm long in X, 50 mm wide in Y and 6 mm thick. It has four 6 mm diameter through-holes with centers at the four combinations of X = ±30 mm and Y = ±15 mm, measured from the plate center.

Request a JSON object with `length_mm`, `width_mm`, `thickness_mm`, `hole_diameter_mm`, `through_holes` (boolean) and `hole_centers_mm` (array of XY pairs). Validate the field types and finite numbers. The smoke test must also compare the dimensions to the prompt, require four unique centers matching the expected set in any order, and require through-holes. Label the displayed result **Part description**. These checks establish that the model interpreted the brief. Geometry measurement belongs to the later STEP test.

## Definition of done

- [ ] A signed-in user selects a model and receives the expected part description in Docker with both Gemini keys unset. One click produces one inference request. Reloading or rerendering the panel does not repeat it.
- [ ] Offline automated tests use a fake provider for valid completion, denied scope, callback state mismatch or replay, a usage-limit failure after streaming starts, and a truncated response. Only a completed, valid reply can display success.
- [ ] A second session cannot use the first session's pending sign-in or connected account. The implementation records no OAuth codes or tokens in logs, browser storage or CAD-worker inputs.
- [ ] The PR includes reproduction commands, automated test results and a redacted live smoke-test result with the selected model, validated dimensions and confirmation that Gemini was unconfigured. The account holder completes browser consent for the live test. If live consent is unavailable, report the automated results and mark the live check pending.

[Full integration plan](README.md)

## Run Stage 1 in local Docker

Use the same terminal from the repository root. The ChatGPT Compose overlay adds the
connection service and enables the panel. The local overlay skips the browser
access-token prompt. Compose passes a generated token to the servers for API requests.
Use the local overlay with the loopback port bindings in the release configuration.

```sh
unset GEMINI_API_KEY_HEAVY GEMINI_API_KEY_PRO
docker buildx bake -f picogk-builder/docker-bake.hcl backend-release --load
docker build -f frontend/Dockerfile -t mirum-frontend:release .
export MIRUM_ACCESS_TOKEN="$(openssl rand -hex 32)"
docker compose -f compose.release.yml -f compose.chatgpt.yml -f compose.chatgpt.local.yml up -d --build --wait
docker compose -f compose.release.yml -f compose.chatgpt.yml -f compose.chatgpt.local.yml exec -T backend python -c \
  'import os; assert all(name not in os.environ for name in ("GEMINI_API_KEY_HEAVY", "GEMINI_API_KEY_PRO")); print("Both Gemini keys are unset")'
```

1. Open http://127.0.0.1:8501 in a browser on the Docker host.
2. Select **Sign in with ChatGPT** and **Continue to ChatGPT**. In the new tab,
   the account holder signs in and grants plan usage. The callback returns to the
   same browser on `127.0.0.1:1455`.
3. Return to Mirum and select **Check sign-in**. If Mirum offers **Enable plan
   usage**, select it and complete consent. Select a model by its display name.
4. Click **Describe test part** once. Under **Part description**, confirm the
   80 × 50 × 6 mm dimensions, four Ø6 mm through-holes and their four XY centers.
   Record the model and validated JSON alongside the Gemini check. Leave account
   identifiers, access tokens and OAuth callback URLs out of the evidence.

If port 1455 is occupied, set `MIRUM_CHATGPT_CALLBACK_PORT` to a free port before
starting Compose. The host ID and owner-only registration records live in the
connection service’s named volume. A fresh Streamlit session requires browser
sign-in. Stage 1 requests sign-in again when the access grant expires.

Run the offline checks in a Python 3.10 virtual environment.

```sh
python -m pip install --require-hashes --no-deps -r frontend/requirements.lock
python -m pip install -r chatgpt_connection/requirements.in pytest==8.3.3 pytest-asyncio==0.24.0
python -m pytest -q chatgpt_connection/tests frontend/test_access_gate.py
```

If the describe request fails, check the latest redacted connection-service diagnostic.

```sh
docker compose -f compose.release.yml -f compose.chatgpt.yml -f compose.chatgpt.local.yml logs --tail 50 chatgpt
```

Share the selected model and the `ChatGPT describe failed` line, if present.
The line contains the failure category, HTTP status and request ID when available.
