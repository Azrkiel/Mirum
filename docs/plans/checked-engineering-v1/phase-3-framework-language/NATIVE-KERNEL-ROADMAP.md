# Native geometry kernel roadmap

Owner decision, 2026-11-24: **go.** Mirum will build its own solid-modeling kernel. This document is the separately scoped roadmap that the [F11 task](tasks/F11-own-kernel-research.md) requires for a go decision. [F11 decision record](handoffs/F11.md)

## Basis of the decision

The go is a strategic owner decision: Mirum wants to own its geometry stack. It is not a finding that OCCT failed. The six measured equipment-bay cases showed no OCCT defect, and the F11 analysis recommended no-go on that evidence alone. Neither this roadmap nor any stage below may claim that OCCT is insufficient unless a stage measures it.

Consequences:

- OCCT stays the reference backend and the differential oracle. Disagreement with OCCT is a triage signal. Settle it with an analytic value or an independent construction before naming a winner.
- The native backend inherits no acceptance. Every capability it serves is qualified from scratch through the same adapter conformance suite, delivered-file verifier and second STEP reader as OCCT.
- Promotion of any capability to the default backend is a separate owner decision with measured evidence (see [Promotion](#promotion-to-default)).

## Ownership

| Repository | Owns |
|---|---|
| `Azrkiel/mirum-kernel` | Kernel implementation for G0–G4, its unit and differential tests, fixtures and benchmarks. The [G-stage plan](https://github.com/Azrkiel/mirum-kernel/blob/main/docs/kernel.md#building-a-native-geometry-kernel) defines the stage contents. |
| `Azrkiel/Mirum` | Backend registration, the adapter, conformance and delivered-file verification, program review, revisions and publication. Changes to shared schemas and product interfaces are made here. |

Keep a process boundary between Mirum and the native engine, as the OCCT and PicoGK workers already have. Mirum never links the kernel in-process.

## Fixed choices

- **Implementation language:** Rust, behind a worker process with a JSON or CBOR request protocol. Reasons: memory safety for untrusted geometry input, a usable open reference (Truck, Apache-2.0) for study, and a WASM path for in-browser preview later. G0 may overturn this only with a written reason in its decision record.
- **Licensing:** original code. Study open implementations, but copy nothing from LGPL OCCT. OCCT is used only as an external oracle process.
- **Units and tolerance:** millimetres and radians on the wire, matching [units.py](../../../../backend/engineering/program/units.py). Linear model tolerance of 1e-6 mm, recorded in every result. Inspection keeps Mirum's existing criteria (0.05 mm for the digital mounting fixture).

## Stages and gates

Each stage starts only after the previous gate passes and the result is recorded in [STATUS](STATUS.md). The bounded prototype is N0 + N1. N2 needs a recorded gate pass. N3 targets are written and approved (2026-11-30); N3 does not start until the owner says so. N4 needs targets written and approved before it starts.

### N0: topology core (kernel G0)

Implement the geometry/topology split: points, oriented curves, parameterized surfaces, vertices, oriented edge uses, wires, trimmed faces, shells, solids, error bounds and units.

Gate (all required):

| Case | Target |
|---|---|
| Box, through-hole block, nested loops | Euler–Poincaré `V − E + F = 2(S − G)` holds; face, edge and vertex counts equal the analytic counts |
| Box and through-hole volume | Relative error ≤ 1e-12 against the analytic value |
| Open shell | Closure check rejects it with a typed diagnostic |
| Reversed face | Orientation check detects it; signed volume of valid solids is positive |
| Fuzzing | 10,000 random malformed topology inputs: no crash, no hang beyond 1 s each, every rejection typed |

### N1: analytic modeling and the first Mirum capability (kernel G1)

Implement planes, lines, circles, cylinders, 2D sketch constraints, profiles, extrude, revolve and rigid transforms. Serve the existing `editable_plate@1.0.0` capability (the M1 four-bore plate) and nothing else.

Gate (all required):

| Check | Target |
|---|---|
| Plate volume | Relative error ≤ 1e-9 against the analytic value, for the nominal plate and both M1 width edits |
| Bore positions and axes | Absolute error ≤ 1e-6 mm against analytic positions |
| Topology | Face, edge and vertex counts equal the OCCT build of the same plan |
| Exchange | The native AP214 STEP is read by OCCT XDE and by FreeCAD 1.0; Mirum's delivered verifier passes with unchanged criteria |
| Edit survival | All four bore references survive both width edits (4/4 IDs stable). The wrong-intent STEP is still refused |
| Sketch constraints | Under-, over- and redundantly constrained sketches return typed diagnostics; none silently picks a solution |
| Adapter conformance | Passes the same P04/P05 suite as OCCT. Unsupported plans return `unsupported` and preserve the last accepted revision; no fallback to OCCT |
| Measurement (recorded, not gated) | p50/p95 wall time and peak RSS over 30 cold and 30 warm runs, native versus OCCT, same machine and cases |

### Mirum registration (during N1)

- The backend ID `mirum-native` needs `mirum_kernel_v0_2` records. `BackendId` in [kernel.py](../../../../backend/engineering/program/kernel.py) is frozen at `occt | picogk` in v0_1. Add a new records version and a new registry version, and leave the frozen v0_2 registry byte-identical. Existing locks and archives must replay unchanged.
- Declare only `editable_plate@1.0.0`, with the same claim scope as the OCCT reference (`geometry_checks_only`). The constant `NATIVE_CLAIMS` pins it, and a test checks every completed native result.
- The backend is selected only by an explicit plan. It is never a default and never a fallback. It is not exposed on public routes; K51 still blocks public enablement.
- The changes touch the program API surface, so each one gets the independent security review before merge.

### N2: Booleans (kernel G2)

Broad-phase rejection, surface intersection, trim curves, face splitting, region classification, stitching and validity checks.

Gate:

| Check | Target |
|---|---|
| Differential corpus | At least 200 fixed cases, including tangency, coplanar overlap, periodic seams, tiny edges, coincident faces and edits near model tolerance. The case set and its hash are frozen before the run |
| Correctness | Relative volume error ≤ 1e-9 where an analytic value exists, otherwise agreement with an independent construction |
| Failure rate | No higher than OCCT's on the same corpus |
| Validity | Zero invalid solids emitted silently. Every failure returns a diagnostic witness |
| Product | The equipment-bay capability builds natively and reproduces all six fixture outcomes, including the four supplier failures at 2 mm |

### N3: NURBS, lofts, sweeps and blends (kernel G3)

Targets approved by the owner on 2026-11-30. The N3a design pass (documents only) was approved the same day. Draft 3 of the design passed review (later edits are wording, the recorded answers and CI usage), and the owner answered its questions on 2026-11-30. Slice N3a-1 (evaluation corpus and its refusal set, oracle and judge, with no kernel code) was approved the same day. No other N3 code (Rust kernel code, or any later slice or corpus) starts until the owner says so. What rows 4 to 7 check follows the G3 acceptance text in the kernel's [docs/kernel.md](https://github.com/Azrkiel/mirum-kernel/blob/main/docs/kernel.md#building-a-native-geometry-kernel). That text sets no numbers. Every number below is owner-approved or is an existing tolerance cited in its row.

**In scope:** B-spline and NURBS curve and surface evaluation; trimmed spline faces; ruled and smooth lofts; sweeps along a path; constant-radius blends (tori are the circular case); Booleans of a spline face with a plane and of a spline face with a cylinder.

**Out of scope:** variable-radius blends; G2 continuity; offsets and shells; every other spline Boolean pair, including spline against spline, which returns a typed refusal.

**Stages.** N3 is split into three stages, each with its own frozen corpus and its own gate on the published binary:

- **N3a:** evaluation and trimmed spline faces.
- **N3b:** lofts, sweeps, and Booleans of a spline face with a plane or a cylinder.
- **N3c:** constant-radius blends.

A stage starts only after the previous stage's gate is recorded in [STATUS](STATUS.md). Corpora are never tuned and are frozen, with their SHA-256 and the OCCT scoring rules, before any run.

| # | Stage | Check | Target |
|---|---|---|---|
| 1 | N3a | Evaluation corpus | At least 200 fixed curves and surfaces (degrees 1 to 5, rational and not, repeated knots, closed and periodic, degenerate poles). The N3a corpus also has a set of trimmed spline faces (trim loops, seams, degenerate poles), which rows 4, 5 and 7 use in N3a. It has at least 120 faces, with at least 20 for each of four tags: `trim_loops` (inner or multiple trim loops, one tag), `seam`, `degenerate_pole` and `rational`. A face may carry more than one tag. Set and SHA-256 frozen before the run. Position within 1e-12, and first and second derivatives within 1e-10, of an exact rational oracle written independently. Errors are relative to a control-net scale. The exact definition of that scale, including degenerate nets, is written in the N3a design pass and frozen with the corpus before the run. The reason: a pointwise relative error is undefined where a derivative is zero or a point is at the origin |
| 2 | N3b, N3c | Construction corpus | At least 120 construction cases in N3b and at least 80 in N3c (together at least 200) of lofts, sweeps and blends, plus the spline face against plane and cylinder cuts in N3b. Cases are tagged singularity, branch change, seam, tiny edge, tangency or near-tolerance edit. Each stage's set, SHA-256 and OCCT rules are frozen before any run |
| 3 | N3b, N3c | Correctness | Expected values use the raw dimensions of the request, never the N2 snap rule. Relative volume error at most 1e-9 where an analytic value exists (coaxial ruled lofts, revolved sweeps, torus by Pappus), otherwise at most 1e-6 against an independent construction that is not the kernel's quadrature |
| 4 | N3a trims, N3b cuts, N3c contact curves | Parent-surface distance | Every trim, cut and blend contact curve is within the 1e-6 mm model tolerance of both parent surfaces (dense samples plus a bound), checked outside the kernel |
| 5 | N3a, N3b, N3c | Topology and validity | Closed loops, correct orientation, valid trims, Euler–Poincaré, positive volume. Zero invalid solids emitted silently. Every failure carries a witness |
| 6 | N3b, N3c | Continuity | G0 or G1 is reported at every loft and blend join. G1 joins are within 1e-6 rad. A G1 request that cannot be met is refused, never silently G0 |
| 7 | N3a, N3b, N3c | Scale | Each case is repeated at scales 1e-2, 1 and 1e2: same outcome, same relative limits |
| 8 | N3b, N3c | Failure rate | No higher than OCCT's on the same corpus. A tie passes only if native has 0 wrong results and 0 silently emitted invalid solids. An OCCT volume counts as correct if its default rule or its adaptive rule (eps 1e-12) is within 1e-6, as in the N2 either-rule, which favours OCCT. This is written before any run. The gated score uses raw dimensions. The OCCT default-rule score and the score under the N2 snap rule are reported alongside and are not gated |
| 9 | N3a, N3b, N3c | Exchange | Every accepted STEP is reread by OCCT (plain and XDE) and FreeCAD 1.0 as a valid solid, volume within 1e-6 |
| 10 | N3a, N3b, N3c | Determinism and limits | Work units are the only outcome limiter; same outcome under 8x load. The gate runs on the published (musl) binary: same outcomes and topology as the gnu run, volumes within 1e-12 relative. Byte equality across libms is not required. A miss of the 1e-12 limit is reported to the owner with its cause; the limit is not retuned to pass |
| 11 | N3b | Product | The `co2_dragster@2.0.0` body for the wedge, teardrop and narrow_waist styles, with the existing validation outcomes: `backend/dragsters/validation_v2.py`; volume against the pure-Python law `law_volume` in `backend/dragsters/profiles.py` within 1% for the lofted styles, and against the closed form in `validation_v2.py` within the larger of 0.1 mm³ and 1e-6 relative for the wedge (existing tolerances, so rows 3 and 4 carry the precise geometry checks); bounds within 0.05 mm for the lofted styles and 0.01 mm for the wedge. The lofted styles are a ruled loft through section stations with a polyline crown, then a pocket and axle bores, so they need cylinder cuts into ruled patches. The wedge is a planar extrusion with the same cuts. The body has no blends, so blends are covered by rows 2 to 8 only |
| 12 | N3a, N3b, N3c | Measurement (recorded, not gated) | p50/p95 wall time and peak RSS, native versus OCCT, same machine and cases |

N3a notes (owner, 2026-11-30):

- The Stage column is confirmed. Row 8 stays on N3b and N3c.
- **Acceptance:** every case in the counted N3a corpus (the evaluation set and the trimmed-face set) must be accepted. Refusals are allowed only in a separate refusal set, which does not count toward any minimum. Without this rule, refusing every face would meet rows 4, 5, 7 and 9 vacuously, because row 8 does not apply to N3a.
- **Faces and solids:** of the at least 120 trimmed faces, at least 30 are also emitted in closed solids (spline faces plus planar caps), at least 30 solids in all, and rows 5, 9 and 10 apply to those solids as written. Every trimmed face that is not in a closed solid is checked as a face. For row 5, closed loops, correct orientation and valid trims apply as written, and positive area replaces positive volume. For rows 9 and 10, a valid face replaces a valid solid, and area replaces volume. The limits are the same, and zero invalid faces may be emitted silently.

N3a design answers (owner, 2026-11-30, recorded before any N3a corpus is frozen). They loosen no numeric limit; the row 4 note adds a stricter one:

- **Row 9, measuring rule in N3a.** The measure is volume for a solid, and area for a face that is not in a solid. The reference is the independent value of the case, computed outside the kernel and OCCT. OCCT (plain and XDE) is gated on exactly one valid solid, or for a face case exactly one valid shell with the expected face count, and on the measure by its adaptive rule (eps 1e-12) only. FreeCAD 1.0 is gated on reading the file with the same validity and counts, and on the shape as FreeCAD holds it, exported as BREP and measured by the same adaptive rule. The value that FreeCAD itself reports is recorded and not gated. The 1e-6 relative limit applies to every gated measurement. For OCCT this is stricter than N2's either-rule. For FreeCAD it relaxes one reading of row 9 (FreeCAD's own reported volume within 1e-6), as the owner accepted. The reason: on correct spline shapes that OCCT 7.8.1 wrote and reread, its default rule was off by 1.7e-6 to 3.3e-4, and its adaptive rule at eps 1e-12 by at most 6.6e-8 (files written by OCCT, not by the kernel; weight ratio up to 10; ratio 100 is not measured). That FreeCAD's own number uses the default rule is inferred, not measured. Row 8's either-rule is not changed.
- **Row 4 under row 7.** At a scale `s` below 1, the parent-surface distance must be at most 1e-6 mm and at most 1e-6 `s` mm (so 1e-8 mm at scale 1e-2). At scales 1 and above the limit stays 1e-6 mm.
- **Which faces count** toward the at least 120 trimmed faces: a spline face with at least one of `trim_loops`, `outer_trim` (an outer loop with a coedge that does not lie on a side of the parameter domain; a part of a side is still on it), `seam` (an edge used twice by the face) or `degenerate_pole` (a pole run in a loop). A complete tube or dome counts by its seam or pole. A natural patch with none of these does not count. `rational` (at least two different weights in the face's surface) alone does not make a face count. The 20 per tag are counted among the faces that count. Planar caps never count. At least 72 counted faces carry `trim_loops` or `outer_trim`. The 120, the 20 per tag and the 30 closed solids are unchanged.

Rows 3 and 8 note: in N2 the raw-dimension score was native 3 failures against OCCT 1 (see the N2 disclosures in STATUS). N3 gates on raw dimensions from the start.

### N4 (kernel G4)

N4 covers feature history, persistent references, selective rebuild, native STEP and optional GPU batching. Write measurable targets for each, in the same form as above, before the stage starts. Record them in STATUS.

## Promotion to default

A capability moves its default from OCCT to `mirum-native` only when all of these hold, and the owner approves it:

1. Its stage gate passed on the release pin, with conformance, the delivered verifier and the second reader.
2. Edit survival is equal to or better than OCCT's on the same edits.
3. One measured benefit: an operation OCCT cannot deliver, or p95 latency or peak memory at least 25 % better on the same cases.
4. A clean release E2E on `main` with the native default.

## Out of scope

- No production use, public exposure or inherited acceptance before a gate passes.
- No general-purpose CAD kernel claim. Each claim is limited to the capabilities qualified.
- Physical acceptance stays a separate owner record.
