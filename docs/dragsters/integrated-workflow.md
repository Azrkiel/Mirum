# Integrated deterministic wedge workflow

This slice starts from `862aac0871c3cab8e8de7f5a83505a5c8857c0b9` on
`feat/co2-dragster-local-preview`. It adds **CO2 dragster** to the main Mirum
workflow selector. The frozen version-1 wedge contract, geometry implementation,
CLI arguments/exit codes/three-file contract, and standalone editor remain usable.
See [the parameter guide](deterministic-wedge.md) for dimensions and tolerances.

## Setup and launch

Use Linux and Python 3.10+ with the native CAD dependencies. From the repository
root, a reproducible verification environment is supplied by `Dockerfile.verify`:

```sh
docker build -f Dockerfile.verify -t mirum-integrated-verify .
docker run --rm --network none --tmpfs /tmp:rw,size=1g mirum-integrated-verify
```

For native local development, install the repository locks into a virtualenv:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-linux.lock \
  -r requirements-mirum-verification.lock -r requirements-glider.lock \
  -r requirements-dragster-ui.txt
PYTHONPATH=.:backend .venv/bin/python -m uvicorn main:app \
  --host 127.0.0.1 --port 8017
# In a second terminal:
BACKEND_URL=http://127.0.0.1:8017 PYTHONPATH=.:frontend \
  .venv/bin/python -m streamlit run frontend/app.py \
  --server.address 127.0.0.1 --server.port 8518 \
  --server.headless true --browser.gatherUsageStats false
```

Visit `http://127.0.0.1:8518` and select **CO2 dragster**. No provider credentials
are needed to start the backend or use this form. Other provider-based workflows
still need their configured credentials. The existing access-token middleware and
frontend access gate still apply when configured. Do not expose this local
prototype as an unauthenticated public CAD service.

The Compose frontend now builds from the repository root so it can copy the
same spec module, example, and offline preview helper as the standalone editor.
It installs no native CAD kernel: only the backend worker builds CAD. The Fly
frontend image copies the same small shared modules. No hosting was changed.

## API and native execution

### Three-style v2 API

`POST /dragsters/generate` also accepts the complete strict v2 spec for `wedge`,
`teardrop`, or `narrow_waist`. The same five-per-minute limit, bounded worker,
SSE events and atomic four-artifact delivery apply. v2 reports identify their
schema/style/generator and include independent STEP checks, wheel-clearance
evidence, track widths, stock margins when supplied, and body mass when a material
density is supplied. Wheel envelopes are checks/display geometry; they are not
solids in the STEP file. The v1 generator and report contract remain available.

`GET /dragsters/presets` (30 requests/minute) returns
`{styles: [{name, label, preset}]}` in registry order. It loads no CAD kernel.

```sh
curl -N -H 'Content-Type: application/json' \
  --data-binary @backend/dragsters/presets/teardrop.json \
  http://127.0.0.1:8017/dragsters/generate
```

The paragraphs below describe the original v1 path, which stays supported.

`POST /dragsters/generate` takes the complete strict version-1 spec as the JSON
body (not a source script or an envelope). Unknown fields, unsupported
version/style/units, booleans/strings in numeric fields, nonfinite values, and
infeasible relationships return HTTP 422 with validation details. Malformed JSON
also returns 422. The endpoint is limited to five requests/minute per client.

```sh
curl -N -H 'Content-Type: application/json' \
  --data-binary @backend/dragsters/examples/wedge.json \
  http://127.0.0.1:8017/dragsters/generate
```

SSE uses `data: <JSON>\n\n`, with `step=native,status=running` first, comment
heartbeats while running, then exactly one terminal event when connected:

- `step=complete,status=done`: `attempt_id`, `run_id`, `revision_id`, resolved
  `spec`, full `report`, four mandatory `downloads`, and exact byte `digests`.
- `step=complete,status=error`: `attempt_id` and a sanitized useful `message`;
  no accepted run or downloadable artifacts.

Only the dedicated fixed worker receives the canonical JSON on stdin. The worker
uses the existing local transaction: deterministic builder → exported STEP →
reimported STEP checks → fresh import of that STEP → native GLB → report.
Classification, agents, providers, generated Python, and the source-execution
entrypoint do not participate. No sandbox allowlists were changed.

One application-owned `ProcessRunner` limits execution to three simultaneous
workers. Each has a 30-second native deadline, 1536 MiB address-space cap,
1 MiB combined stdout/stderr cap, owned POSIX process group/token cleanup, and a
minimal environment without provider/deployment credentials. Queued work is also
cancelled on shutdown. Disconnect/cancellation reaps native descendants before
removing this attempt's scratch directory. These are resource/lifecycle controls,
not a hostile-code OS sandbox. The API never runs native CAD on its event loop.

## Acceptance and artifacts

The parent verifies the returned spec, STEP and GLB digests before publication.
It binds the report to one server-generated revision, adds coordinate-frame
metadata, and stages **all four** exact byte payloads in a private artifact-store
directory. A single rename exposes the complete run only after storage/readback
succeeds. Any required publication failure blocks success and removes only this
attempt. Occupied run IDs are rejected without deleting earlier runs.

`GET /download/{run_id}/{fmt}` serves the existing authenticated download route:

| Format | Saved filename | Meaning |
| --- | --- | --- |
| `step` | `model.step` | Exact reimported/checked B-rep; imports as a solid, not native feature history |
| `glb` | `model.glb` | Mesh from that STEP; metres and glTF Y-up |
| `spec` | `spec.json` | Canonical complete explicit version-1 parameters in mm |
| `report` | `report.json` | Native check evidence, generator/kernel version, spec/STEP/GLB digests, revision ID, frame and preview provenance |

The completion event supplies SHA-256 digests for all four delivered files,
including the report. The report binds its revision to the spec/STEP/GLB digests;
it cannot contain its own byte digest. The client verifies every downloaded byte
set and the report/spec/revision relationship before replacing accepted state.
The GLB's mm→metres scale and OCCT→glTF axis transformation remain explicit;
the offline orbit viewer decodes the actual GLB back into mm/Z-up labels.

Artifacts use the existing TTL (default six hours), run count and size caps.
Downloads return 404 **Artifact not found or expired.** after expiry/eviction.
The main UI retains its already verified four-file snapshot for the session,
so server expiry does not silently erase current downloads. Expiry during the
initial fetch is an attempt failure with a regeneration message. Save the
accepted parameter JSON to regenerate after losing a session. This is a
short-lived delivery buffer, not a permanent document store.

## Editor, cancellation and session state

### Three-style v2 editor

Choose **Low wedge**, **Smooth teardrop**, or **Narrow waist + raised rear housing**.
A clean draft switches directly to its preset. After edits, use **Discard edits
and load preset** to confirm replacement. Edit the grouped body/shape, axle/wheel,
cartridge-pocket, optional stock, and optional material controls. Shape heights
are above the body bottom; pocket Z is above ground; axle Z is half the wheel
diameter, and wheel contact is ground Z=0. Invalid drafts show a field error and
disable Generate. Edits never replace the accepted preview or downloads.

Load v2 JSON directly. Loading v1 JSON upgrades it for review and displays field
provenance, including the default 6 mm wheel width and 1.5 mm side clearance. If
the v1 dimensions cannot upgrade, **Generate as v1** sends the original JSON
unchanged through the v1 generation path.

The accepted result shows check IDs, pass/fail and measured/threshold evidence,
wheelbase, track widths, stock margins and body-only mass. A missing density shows
**— (no density supplied)**. **Show wheel envelopes** overlays four translucent
cylinders labelled **envelope — not in STEP** on the STEP-derived preview.
These results make no manufacturing, cartridge-fit, competition or performance
claims. A failed or cancelled attempt retains the previous accepted revision.

Both frontend Dockerfiles copy the dragster package directory. Imports remain
lightweight: CAD imports happen only inside generation/verification functions.
The standalone local app also accepts v2 JSON and has a minimal style selector;
its original v1 editor and three-file v1 CLI remain supported.

Controls are reactive drafts; generating is explicit. Strict JSON load validates
the whole input before changing controls. **Save edited parameters JSON** exports
a valid draft; **Download accepted parameters** belongs to the displayed revision.
The accepted parameters, report, revision, preview and downloads remain together
when the draft changes or an attempt fails. The UI labels draft/result mismatch.
A first failure explains that there is no accepted result yet.

Requests run in a background client thread while the UI polls progress. **Cancel
wedge attempt** invalidates the attempt token and closes its SSE connection at
the next heartbeat, preserving previous accepted state. Late responses from old
attempts cannot commit state. The native backend handles disconnect cleanup.
Closing the browser tab alone does not cancel the background HTTP thread; use
Cancel for explicit cancellation. There is no durable job/resume service; closing/reloading the browser loses the
session selection. An abrupt browser/server shutdown may leave a fully published
but undelivered run until normal expiry, and an abandoned client thread is
bounded by its HTTP timeout. Partial native results are never published.

The main form reuses the baseline standalone offline Plotly orbit viewer. This
avoids the generic viewer's external Babylon.js CDN dependency; other Mirum
viewers/workflows retain their existing behavior.

## Text input

CO2 dragster intent is detected before the generic planner. A matching prompt
produces one SSE event with `step=route`, `status=done` and
`workflow=co2_dragster`; that routing step makes no provider call. Pinewood/derby
cars without CO2, full-size race cars, and standalone cartridge/nozzle requests
retain their existing paths. The dragster UI handoff follows D7's merge.

`POST /dragsters/interpret` takes `{prompt, base_spec}` with a 1–2000-character
prompt and an optional complete strict v2 base spec, at 10 requests/minute.
It returns reviewable JSON only; it never builds CAD. Name one style, or supply
a base spec when refining. Explicit quantities become allowlisted numeric patches;
inch/cm/density conversions and set/add/scale operations are deterministic.
Qualitative edits ask how much. Unsupported features apply nothing. Invalid
geometry returns clarification with field names rather than widening bounds.

An existing material name must be supplied in the parameter form before changing
its density; the extractor does not invent names. A new stock block needs all
three dimensions. Explicitly switching styles starts from the new style preset.
Responses include changed values and per-field provenance. Provider failures or
a missing ChatGPT sign-in return a fixed safe message; the parameter form
remains usable. Extraction uses the account and model of the request
(`X-Mirum-ChatGPT-Session` and `X-Mirum-ChatGPT-Model`).

Spend guard: besides the 10/minute per-IP limit, the route has a process-wide
cap on provider calls per rolling 24 hours, set by `MIRUM_DRAGSTER_INTERPRET_DAILY_CAP`
(read once in `backend/config.py`; default 200; `0` disables the endpoint's
provider path; negative or non-numeric values fall back to 0 or 200 respectively).
Only requests that would call the provider count; style clarifications do not.
The counter is in memory, per worker process, and resets on restart. A reached cap
returns the same fixed 503 as a provider failure, without calling the provider.

The `unsupported` and `questions` strings come from the model (or, for validation
messages, from the spec validator). The server strips control characters and angle
brackets and limits each to 200 characters, but they are still model text: the UI
must render them as plain text, never as HTML or Markdown.

The opt-in sample lives in `backend/dragsters/eval/`, separate from the generic
eval corpus. It contains 15 prompts. Run `python -m dragsters.eval.run_live`
only after user approval; it spends your ChatGPT plan and writes a markdown comparison
under `output/qa-reports/`. Live sample: not run, awaiting user approval.

## Limits

These are the limits of this body builder. A whole car with wheels, judged by competition rules and searched for speed, is
[another part of Mirum](race.md).

Wedge only; no wheels, assemblies, added hardware dimensions, stock constraints,
density/mass, text extraction/refinement, routing changes, or manufacturing
claims. Example dimensions are demonstration values. Analytic wall/separation
checks apply to this exact wedge/cylinder topology and are not whole-body
manufacturing, cartridge-fit, pressure, strength, competition, or performance
certification. Regenerated STEP bytes may differ because of export metadata;
compare measured geometry and per-revision evidence.

## Session verification

See `work/final-focused-tests.log`, `work/final-regression-tests.log`,
`work/docker-build.log`, and `work/docker-gate.log` for exact local results.
Machine-readable browser evidence and the downloaded files are retained under
`work/integrated-evidence/`; the exercise is `work/exercise_integrated_ui.py`.
The final session report records counts, skips, environment warnings and gate
outcome. Generated evidence is intentionally outside the commit.

Verified on 2026-11-05 in this worktree with Python 3.12.14, CadQuery 2.6.1,
CadQuery-OCP 7.8.1.1.post1, Pydantic 2.9.2, pytest 8.3.3 and Streamlit 1.39.0
(the exact interpreter version is also recorded in the session report):

```sh
work/native/bin/python -m pytest -q \
  backend/tests/test_dragster_spec.py backend/tests/test_dragster_geometry.py \
  backend/tests/test_dragster_cli.py backend/tests/test_dragster_local.py \
  backend/tests/test_dragster_ui.py backend/tests/test_dragster_integrated.py \
  backend/tests/test_dragster_api.py frontend/test_dragster_state.py \
  frontend/test_dragster_ui.py
# 207 passed, zero skips, 33 warnings
work/native/bin/python -m pytest -q \
  backend/tests/test_process_lifecycle_ports.py backend/tests/test_process_descendant_ports.py \
  backend/tests/test_native_api_hardening_ports.py backend/tests/test_acceptance_delivery.py \
  backend/tests/test_structural_acceptance_routes.py frontend/test_acceptance_evidence_ui.py \
  frontend/test_streaming_hardening_ports.py frontend/test_manual_run_state_ports.py \
  frontend/test_access_gate.py frontend/test_refinement_review_regressions.py
# 69 passed, zero skips, 17 warnings
```

Warnings concern dependency deprecations and an existing Pydantic protected
namespace. The native environment reused installed CAD transitive dependencies;
it is not a complete lockfile installation. Browser evidence at
`work/integrated-evidence-final/` records real Chromium generation, a visible
2712-vertex/2700-triangle mesh, four verified downloads, explicit cancellation,
rejection of `pocket_center_z_mm=40.0` with identical prior file hashes, and a
new accepted revision after correcting the edit. No browser JavaScript errors.

The prescribed Docker offline gate was **blocked before execution**: the 7.9 GiB
VFS-backed environment ran out of disk while preparing the layer following the
pinned native dependency install (`ResourceExhausted: no space left on device`).
No verification image was produced and no gate tests ran. Owned build-cache
cleanup recovered space without removing existing worktrees or containers.
`work/docker-build.log` and `work/docker-gate.log` retain the concrete failure.
