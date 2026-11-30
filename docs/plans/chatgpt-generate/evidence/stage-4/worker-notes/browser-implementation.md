## Browser selection, clarification, and approval wiring

Status: Closed. Evidence is a fixture-backed Streamlit AppTest run.

- The local Generate model flow defaults to ChatGPT. The connection panel's account-model picker also selects the model for generation and retains Describe test part. Disconnected users get sign-in, saved-account reconnect where available, and the explicit Gemini option. Fly and access-gated deployments without a configured ChatGPT service retain Gemini generation.
- `/route` precedes every initial inference request. A checked route opens its deterministic workflow even without a connection. Malformed or unavailable routing fails closed. An authentication failure during `/clarify` stops before planning.
- No clarifications, Skip, and Continue with answers all reach the same preview logic. Continue enriches the prompt and approval sends that exact prompt and plan ID. The selected provider, account model, and private header remain pinned across reruns. Reconnecting discards the pending preview, including a same-handle reconnect in the fixture. A single-part Gemini preview sends the plan ID during implicit approval. The browser has no standalone `/requirements` request. Requirements extraction for its plan runs within `/plan`.
- The ChatGPT handle is sent on a private header only. Gemini uses a separate server-side Streamlit browser session header, and preview/generation calls disable redirects and ambient proxies. The access token remains sourced from the existing access-gate helper.

Exact commands and results from `/workspace/Mirum`:

```sh
/workspace/scratch/stage4/.venv/bin/python -m pytest -q frontend/test_access_gate.py frontend/test_streaming_hardening_ports.py frontend/test_acceptance_evidence_ui.py frontend/test_refinement_review_regressions.py frontend/test_manual_run_state_ports.py frontend/test_workspace.py chatgpt_connection/tests/test_streamlit.py
# 84 passed in 23.85s

git diff --check && /workspace/scratch/stage4/.venv/bin/python -m compileall -q frontend/app.py frontend/chatgpt_ui.py
# exit 0
```
