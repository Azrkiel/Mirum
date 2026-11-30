# API fixtures

The new `backend/tests/test_chatgpt_stage4.py` uses the Stage 3 mock Responses transport, real private connection-service HTTP, public FastAPI routes, and native CAD acceptance and artifact downloads. Both Gemini keys are removed and Gemini model construction and scoring fail the ChatGPT cases. Gemini compatibility uses a separate fixture model factory.

The two-part approval checks HTTP clarification and requirements, one planner call, the approved manifest and stored requirements, repair on the selected model, joint checks, and downloaded STEP and GLB hashes. Other cases exercise direct generation, unknown, expired, provider/model/prompt/session mismatches, rejection after an account switch, checked routing with no model calls, selected errors, explicit Gemini, and legacy direct and preview clients.

`env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO /workspace/scratch/stage4/.venv/bin/python -m pytest -q backend/tests/test_chatgpt_generation.py::test_selected_model_reaches_preview_assembly_repair_and_closure backend/tests/test_acceptance_delivery.py` passed all 4 tests with the Stage 3 and native acceptance fixtures.

| Task | Status | Evidence |
| --- | --- | --- |
| API fixture and regression coverage | Closed | `env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short --basetemp=/workspace/scratch/stage4/api-fixtures-pytest backend/tests/test_chatgpt_stage4.py` passed all 13 tests in 136.52 seconds. |
