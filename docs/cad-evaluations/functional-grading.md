# How to grade what a CAD design does

Start with what the part has to do in service. A valid STEP and a matching outline can establish basic geometry. A functional grade needs a specified job, a way to measure the result, and evidence that the measurement can distinguish a working part from a defective one.

BenchPCB follows this pattern for tasks such as voltage drop. A case freezes the source, load, conditions, limit, and solver. The evaluator measures the submitted copper geometry under those conditions. For mechanical CAD, the equivalents are the mounting interfaces, applied loads, materials, operating conditions, and measurable limits. [BenchPCB metric authoring](https://github.com/sunzhenchuan007/BenchPCB/blob/main/docs/METRIC_AUTHORING.md)

## Author and qualify one functional case

1. **Publish the job and limits.** Give the designer the datum frame, interface geometry, material data, allowable envelope, loads, operating conditions, and tolerances. Name which measurements are mandatory. Keep held-out answers and the evaluator environment private. If material, loads, or another mandatory input is unknown, the affected check stays `pending`.
2. **Check the delivered artifact.** Read the submitted STEP independently and verify basic integrity. Resolve named mounting faces, load regions, connectors, and obstacles against that geometry. Ambiguous or missing required interfaces need a visible diagnostic. Attach the report to the submitted artifact digest so an earlier simulation cannot pass a revised part.
3. **Measure performance using the appropriate model.** For fit, sweep the real board, connector, and tool envelopes along the published assembly paths. For stiffness, solve displacement under the stated load and clamp. For thermal clearance, solve heat flow, transfer the field into expansion, then measure remaining gap. Apply the same model, material data, and operating cases to every candidate and reference.
4. **Qualify the measurement before scoring submissions.** Use an analytic result, independent solver, or measured specimen as a reference. Check convergence and a physical invariant such as force or energy balance. Publish the numerical uncertainty allowance and account for it at the pass limit. If the uncertainty spans the limit, report an inconclusive check and withhold a final pass.
5. **Test the evaluator with defects and alternatives.** Run a known-good design, a different design that also meets the brief, and deliberately damaged parts targeting each requirement. Record the expected failed check for each defect. For example, close a connector opening while leaving the outside dimensions intact. Also test a stale analysis attached to changed geometry and an ambiguous load face.
6. **Freeze and report the run.** Bind the input, case rules, solver versions, and grader to a version before evaluating candidates. Run the deterministic grader apart from the authoring agent. For each check, publish the measured value, units, limit, signed margin, and status. A failed mandatory check blocks acceptance regardless of a secondary mass or cost grade. Keep `invalid`, `pending`, `not_applicable`, and grader failures visible. A measured zero is a separate outcome.

## Worked example · Support a 50 N load

Define a 100 mm cantilever with a fixed mounting face, a 50 N transverse tip load, and a maximum tip deflection of **0.50 mm**. For an illustrative synthetic material, supply **70 GPa** Young's modulus. The grading fixture defines the force direction, support, and where to read displacement. A production bracket case would also need its actual mounting and material assumptions reviewed.

For a uniform rectangular control section, use the closed-form result `δ = FL³/(3EI)`, where `I = bt³/12`. The controls below use a 20 mm width and the same load and material.

| Grader calibration control | Expected free-tip displacement | Verdict before numerical allowance |
| --- | --- | --- |
| 8 mm thick reference beam | 0.279 mm | Pass |
| 6 mm thick weakened beam | 0.661 mm | Fail |

Bind the solver to each submitted part. Use a beam solver only for the geometry it supports. A topology-changing candidate such as a ribbed bracket needs a suitable meshed model and its own validated extraction of the same tip displacement. Design the repair task so it can preserve the mounting interface while restoring stiffness. Record displacement and the clamp reaction, then run at least three mesh resolutions before admitting the case. Mirum already has a bounded structural replay with named interfaces and revision-bound evidence. [Structural verification fixture](../plans/checked-engineering-v1/phase-3-framework-language/handoffs/structural-cantilever.md)

## Extend the board enclosure task

The current suite checks hole clearances, wall material, an insertion prism, and connector access. To grade assembly function, publish the actual board, fastener, plug, and driver envelopes with their mating datums and clearances. Define the assembly order and allowable motions. For each step, measure minimum clearance and detect interference along the full path. A connector can have a visible opening and still fail because the plug cannot seat or the driver cannot reach a screw.

Use a blocked plug path, an unreachable screw, and a board that fits at its final position but cannot enter as separate negative controls. Accept a different enclosure shape if every required motion and interface passes. A temperature limit requires additional published power dissipation, airflow and ambient assumptions, and validated heat-transfer evidence. The existing [thermal replay](../plans/checked-engineering-v1/phase-3-framework-language/handoffs/thermal-bar.md) demonstrates part of that evidence chain.

The frozen public `mirum-mechanical-v1` suite measures geometric fit and clearance. The separately versioned [public stiffness case](stiffness-v1.md) adapts the worked example to the solver's validated section dimensions.
