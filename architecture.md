# Mirum Architecture

For checked engineering programs, Mirum compiles Reverie, reviews candidate revisions and verifies delivered artifacts through a shared runtime. The equipment-bay plan describes the boundary with the geometry and model research implementation. The diagram below follows the free-form generation path. [Checked-program architecture and integration plan](docs/plans/checked-engineering-v1/phase-3-framework-language/KERNEL-INTEGRATION.md)

Text-to-CAD pipeline that converts natural-language part descriptions into
validated, exportable 3D geometry (GLB + STEP) via a hierarchical
multi-agent system built on the signed-in person's ChatGPT model and CadQuery/OpenCASCADE.

---

## 1. System Overview

```
User prompt
    │
    ├─► REA (Requirements Extraction Agent)   ChatGPT model
    │   └─ DesignRequirements: dims, material, domain, flight_env
    │
    ├─► Planner                               ChatGPT model
    │   └─ AssemblyManifest: parts list + mating rules (MateType×10)
    │
    │   ┌── per part, concurrent ──────────────────────────────────┐
    ├─► │ Domain Classifier                   ChatGPT model        │
    │   │ └─ A / B / C / D / E                                    │
    │   │                                                          │
    │   │ Machinist + Critic Loop             ChatGPT model        │
    │   │ ├─ CadQuery code → AST scan → sandbox subprocess        │
    │   │ ├─ On fail: traceback → retry (max 3)                   │
    │   │ ├─ Domain C: G2 continuity + Gaussian curvature         │
    │   │ └─ Domain D: optional XFOIL polar post-compile          │
    │   │                                                          │
    │   │ Geometry Certificate               OCC (post-compile)   │
    │   │ └─ 6 structural checks + material mass                  │
    │   └──────────────────────────────────────────────────────────┘
    │
    ├─► Assembler (deterministic, zero-LLM)   CadQuery
    │   └─ Loads .step files → applies manifest translations
    │
    └─► SSE "complete" event
        ├─ glb (base64)
        ├─ script (CadQuery source)
        ├─ geometry_certificate
        ├─ aero_report (Domain D, opt-in)
        └─ parameters, export_formats, pmi_detected
```

---

## 2. Five Geometric Domains

The NLP classifier routes each part to a domain before the Machinist runs.
Domain selection controls: which CadQuery strategy template is applied, which
post-compile checks fire, and which retry hints are injected on failure.

### Domain A — Primitives / Structural

Box extrusions, boolean operations, holes, fillets, chamfers. Used for base
plates, L-brackets, enclosures, standoffs, spacers. Key signals: described
by length × width × height and hole patterns.

**Strategy**: single-workplane sketch → `.extrude()` → boolean refinement.

### Domain B — Mechanical / Parametric

Parts requiring mathematical curves: involute spur/helical gears, lead
screws, cams, bearings, threads, sprockets. Key signals: teeth, module,
pressure angle, pitch, helix angle, bore diameter.

**Strategy**: parametric formulas in `cad_utils.py` (`make_involute_spur_gear`,
`make_metric_thread`, `make_hex_bolt`, etc.) + ISO dimension tables (M3–M20).

### Domain C — Organic / Ergonomic

Smooth swept/lofted surfaces: ergonomic handles, mouse shells, bottle bodies,
CO2 dragsters, derby cars, fairing bodies. Key signals: "smooth", "ergonomic",
"organic", cross-sections that vary along an axis.

**Strategy**: loft or sweep along a spine with `.spline()` / `.ellipse()`
cross-sections. `.polyline()` is forbidden.

**Post-compile checks** (in Critic Loop, before STEP save):
1. G2 continuity — `continuity_check.check_g2_continuity()` via OCC BSpline analyser. Fail → VLM zebra feedback → retry.
2. Gaussian curvature — `geometry_analysis.curvature_check_for_critic()`. Saddle-point density > threshold → retry.

### Domain D — Aerospace / Aerodynamics

Airfoil sections (NACA 4-digit), wing segments with ribs and spars, control
surfaces, stabilizer fins, turbine blade blanks. Key signals: "NACA", "airfoil",
"wing", "camber", "chord", "span", "rib", "spar", or any NACA designation
(e.g. `2412`, `0012`, `4415`).

**Priority**: Domain D overrides all other domains when aerospace keywords
are present. "Wing rib" → D (not A). "Airfoil fairing" → D (not C).
"Turbine blade blank" → D (not B).

**Strategy**: `cad_utils.make_naca_airfoil` (80-pt cosine spacing, OCC B-spline
fit) + `make_co2_void` for internal structure.

**Post-compile (opt-in)**: XFOIL polar analysis via `analysis.airfoil`
(Cl, Cd vs. AoA). Requires `run_aero=True` flag. Results in `aero_report`
(PolarReport) and frontend PerformanceCard.

### Domain E — Sheet Metal / Thin-Wall

Parts from thin flat stock: enclosure panels, PCB trays, bent-plate brackets,
chassis panels, air-duct flanges. Key signals: sheet metal, gauge (0.8–3.0 mm),
bend radius, flange depth, stamped.

**Priority**: Domain E overrides Domain A when gauge/bend keywords appear.
"Sheet metal bracket" → E (not A).

**Strategy**: `cad_utils.make_bent_bracket` / `make_enclosure_panel` with
`material_thickness` parameter.

---

## 3. Subagent System

`backend/subagents/` is a typed multi-agent framework on `SubagentBase` (ABC).

Each subagent provides:
- `agent_type` property — string identifier used in telemetry
- `async _run(ctx: SubagentContext) → SubagentMessage` — domain logic
- Public `run()` wrapper — catches all exceptions, never raises, captures timing
- `TelemetryMixin._emit_span()` — writes `SubagentSpan` JSONL to `/tmp/mirum/telemetry/subagent_spans.jsonl`

Every agent uses the ChatGPT model selected on the page.

| Subagent | Model | Role |
|---|---|---|
| `PlannerSubagent` | ChatGPT | Wraps `run_planner` |
| `MachinistSubagent` | ChatGPT | Wraps `run_machinist` |
| `CriticSubagent` | ChatGPT | Wraps `run_critic_loop` |
| `AssemblerSubagent` | `""` deterministic | Wraps `run_assembler` |
| `REASubagent` | ChatGPT | Wraps `run_rea` |
| `ClarifierSubagent` | ChatGPT | Wraps `run_clarifier` |
| `AeroSubagent` | `""` | Wraps `_run_aero_stage` (Domain D only) |
| `OrchestratorSubagent` | — | Top-level coordinator |

Model calls go through one factory, `generation_model()` in `backend/generation_provider.py`, to the
private connection service (`chatgpt_connection/`) with the session and model of the person who made the
request. Mirum holds no model key. Without a sign-in the call is refused.

---

## 4. AST Security Scanner

`compiler._check_ast_security()` gates all LLM-generated code before subprocess
execution. Uses an allowlist architecture — anything not explicitly permitted is
rejected.

**Import allowlist**: `{"cadquery", "cq", "math", "cad_utils"}` — all other
modules rejected on `import` / `from … import`.

**Banned builtin calls**: `eval`, `exec`, `open`, `compile`, `__import__`,
`getattr`, `setattr`, `delattr`, `globals`, `locals`, `vars`, `breakpoint`,
`input`, `memoryview`, `type`.

**Banned dunder attributes**: `__import__`, `__subclasses__`, `__globals__`,
`__builtins__`, `__loader__`, `__spec__`, `__code__`.

**Banned bare names** (importlib gap fix — added 2026-05-15): `importlib`,
`ctypes`, `subprocess`, `socket`, `shutil`, `pickle`, `pathlib`, `tempfile`,
`pty`, `fcntl`, `mmap`, `multiprocessing`, `threading`. These are caught as
`ast.Name` nodes even without an import statement, preventing pre-loaded
reference exploitation.

**Subprocess sandbox**:
- Code delivered via stdin (`python -`) — no temp file, no AV-scanner window
- 30 s timeout (`CADQUERY_TIMEOUT_S`)
- 1.5 GB `RLIMIT_AS` memory cap
- `SIGKILL` to process group on timeout (`os.killpg` + `os.setpgrp`)
- Writable `cwd` = `/tmp/mirum/work` (tmpfs) so OCC temp files don't hit the read-only `/app` mount

---

## 5. Geometry Certificate

Every compiled STEP file (all domains) receives a `GeometryCertificate` from
`backend/verification/geometry.py`. Six OCC checks:

| Check | Condition |
|---|---|
| `volume_positive` | solid volume > 0 mm³ |
| `surface_area_positive` | surface area > 0 mm² |
| `no_degenerate_faces` | every face area > 1×10⁻⁶ mm² |
| `bounding_box_finite` | extents finite and < 10⁶ mm |
| `brep_valid` | `BRepCheck_Analyzer` reports no errors |
| `is_solid` | shape contains ≥ 1 solid sub-shape |

The certificate is augmented with **material mass** via
`backend/verification/material.py`: 20-entry density table
(`resolve_material(material_class)` → density kg/m³ → `mass_properties()` → mass_g).

Delivered in SSE `complete` event as `geometry_certificate`. Rendered in
the frontend as a collapsible card (`_render_geometry_cert_card`).
Certificate is advisory — a failing cert never blocks GLB delivery.

---

## 6. VLM Zebra Rendering

`backend/rendering.py` provides shared `render_zebra()` used by Domain C
post-compile checks:

- `continuity_check.check_g2_vlm_zebra()` — G2 continuity feedback
- `geometry_analysis.check_curvature_via_vlm()` — Gaussian curvature scoring

**Pipeline**:
1. STEP → OCC `STEPControl_Reader` + `BRepMesh_IncrementalMesh` → STL
2. STL → `trimesh` → `pyrender` scene, normal-encoded vertex colours
3. Rendered image → post-process: green channel (normal-Y) → zebra stripes
   `stripe_idx = int(normal_y * n_stripes) % 2`
4. PNG bytes → the signed-in ChatGPT model → parsed JSON verdict (skipped without a sign-in)

**Graceful degradation** (6 levels): pyrender+OSMesa → numpy synthetic stripes
→ stdlib minimal PNG. `MIRUM_NO_PYRENDER=1` forces synthetic path in CI/dev.

---

## 7. Prompt Rules

Four invariants applied on every model call:

1. **Context isolation** — each subagent receives only the context it needs; no cross-agent contamination.
2. **System-first** — system prompt establishes domain constraints before any user content.
3. **Schema in the instructions, checked locally** — structured replies carry their JSON schema in the instructions and are validated by Pydantic after the reply completes.
4. **Traceback-injected retries** — retry prompt includes full traceback + active strategy rules from `get_active_rules()`.

---

## 8. OCC Crash Prevention Directives

Five rules enforced in all CadQuery generation strategies:

1. **Loft chaining** — all loft cross-sections must chain on a single `cq.Workplane` stack; never assign intermediate cross-sections to separate variables.
2. **Shelling** — use `.shell(-thickness)` on a selected face; never boolean-subtract a scaled copy ("Russian doll" pattern produces non-manifold BRep).
3. **Fillet radius** — `radius < (thinnest_edge_length / 2)`; validate before calling `makeFillet()` / `chamfer()`.
4. **Mesh before STEP** — call `BRepMesh_IncrementalMesh` before `STEPControl_Writer` when the shape has not been tessellated.
5. **Explorer safety** — never modify the shape being walked by `TopExp_Explorer`; collect results first, process after loop.

---

## 9. Retrieval-Augmented Generation

`backend/retrieval.py` maintains a FAISS-backed index of successful
(description, code) pairs:

- `retrieve_few_shots(description)` — injects similar examples as few-shot demonstrations into the Machinist prompt
- `retrieve_for_failure(traceback, code)` — injects failure-specific examples on retry
- `add_to_index(description, code, domain)` — called on every successful compilation
- `extract_techniques(code)` — extracts method signatures for retry context

---

## 10. RLAIF Scoring

`backend/evaluation.py` implements LVM scoring. Runs no longer score themselves in the background, because
that would spend the person's plan on a call they did not ask for:

- `RLAIF_EXEC_WEIGHT = 0.7` — execution success
- `RLAIF_PREF_WEIGHT = 0.3` — model-graded design quality

Scores logged for offline RLAIF fine-tuning of the Machinist.

---

## 11. API Surface

| Endpoint | Method | Description |
|---|---|---|
| `/generate` | POST | Full SSE pipeline (main generation flow) |
| `/plan` | POST | Planner only — preview AssemblyManifest |
| `/run` | POST | Execute CadQuery script directly → GLB |
| `/refine` | POST | Multi-turn conversational refinement |
| `/clarify` | POST | Pre-planner clarifier questions |
| `/requirements` | POST | REA extraction only |
| `/pmi/extract` | POST | Extract PMI annotations from STEP |
| `/pmi/annotate` | POST | Annotate STEP with PMI callouts |
| `/export/parasolid` | POST | Export compiled STEP as Parasolid .x_t |
| `/analysis/plots` | POST | XFOIL polar plots as base64 PNGs |
| `/stats` | GET | Failure-rate statistics by domain + operation |
| `/admin/model-config` | POST | Update per-agent model configuration (admin) |
| `/admin/model-config` | GET | Read current ModelRegistry snapshot (admin) |
