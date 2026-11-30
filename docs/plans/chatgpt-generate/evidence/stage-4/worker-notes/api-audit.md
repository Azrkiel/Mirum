## Read-only approval and security audit

Reviewed Stage 4 API selection and plan storage against the Mirum Security Review checklist. The cache binds the validated manifest and extracted requirements to the exact prompt, effective provider, model and source-specific session digest. The approval endpoint looks up a supplied ID before it constructs the SSE pipeline. Unknown, expired and mismatched IDs share a safe 409 response. Valid approval takes the cached requirements and manifest, while direct generation calls REA and the Planner once. Plans are local to the single worker, bounded by count and monotonic TTL, and copied for builds that might refine their manifest.

The HTTP request schemas omit the ChatGPT session and OAuth credentials. The handle only crosses the trusted internal header path, the store retains its digest, and the Stage 4 assembly fixture scans response bodies, headers, provider prompts and logs for secrets. Gemini keeps its existing role-based model registry for explicit and legacy requests. The existing model-call, subprocess policy, native artifact acceptance and download path remain shared by direct and approved builds.

Account-switch issue identified and fixed during review. The connection service previously reused its handle if an existing session reconnected with another saved registration. Stage 4 now retires that prior handle when the account changes, including new sign-in after disconnect. A prior plan cannot be approved with the new handle even if both accounts offer the same model slug. The independent connection check passed (5 passed, 41 deselected), including same-slug account switch, revoked reconnect and disconnect:

```bash
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short chatgpt_connection/tests/test_connection.py -k 'account_switch or revoked_access or disconnect_clears'
```

The first Stage 4 API audit run collided with another process holding the default engineering volume lock. The isolated rerun passed the same-session two-part approval, then encountered transient `ENOSPC` during native export and test setup while the Docker image was staged.

With per-run engineering and pytest directories, the independent rejection and routing check passed (3 passed, 10 deselected):

```bash
audit_root=$(mktemp -d /workspace/scratch/stage4/api-validation.XXXXXX)
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO MIRUM_ENGINEERING_DATA_DIR="$audit_root/engineering" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short --basetemp "$audit_root/pytest" backend/tests/test_chatgpt_stage4.py -k 'invalid_plan or expired_plan or checked_capability'
```

The final independent Stage 4 fixture run passed all 13 cases in 132.57 seconds. It covered same-session two-part approval with matched STEP and GLB hashes, selected-model repair, one planner in each preview/approval or direct run, mismatches, cross-session and expired plan rejection, account-switch isolation, selected-provider failure, zero-inference checked routing, explicit Gemini and legacy requests. No live account was used.

```bash
audit_root=$(mktemp -d /workspace/scratch/stage4/api-audit.XXXXXX)
env -u GEMINI_API_KEY_HEAVY -u GEMINI_API_KEY_PRO MIRUM_ENGINEERING_DATA_DIR="$audit_root/engineering" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /workspace/scratch/stage4/.venv/bin/python -m pytest -q --tb=short --basetemp "$audit_root/pytest" backend/tests/test_chatgpt_stage4.py
```

Audit complete. No remaining Stage 4 API security findings after the account-switch fix.
