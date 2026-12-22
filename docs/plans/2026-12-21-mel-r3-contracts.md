# MEL 0.4, phase R3: component contracts

Date: 2026-12-21. Basis: `main` with M3 (components) merged. Branch: `mel-0.4/r3-contracts`.
Sources: Kevin's doc "MEL and Rattle: compile-time guarantees" (section "R3: component contracts (0.4)" and its
acceptance row) and the MEL roadmap's M3 component rules. Written by hand: the `xvant-plan` skill is not available
in this session. Kevin started MEL 0.4 on 2026-12-21 ("yes, start mel 0.4") and left the design calls to the lead.

## 1. What R3 delivers

```
language mirum "0.4";
component boss(r: length where 0 mm < r and r <= 20 mm, h: length where h > 0 mm)
  requires h >= r;
  ensures value r * 2 <= 40 mm;
  ensures measured volume(pin) <= 3.2 * r * r * h;
{
  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, r]]; }
  extrude pin { profile = c; distance = h; }
}
design plate_with_boss {
  ...
  use boss left { r = 3 mm; h = 4 mm; }
}
```

`use boss left { r = 30 mm; h = 4 mm; }` is refused at the call: MEL-C025, "boss left: r where 0 mm < r and r <=
20 mm fails with r = 30 mm".

## 2. Design calls (lead engineer, 2026-12-21)

1. **Where contracts go.** Between the parameter list and the body: `where` on a parameter, then any number of
   `requires`, `ensures value` and `ensures measured` clauses, each ending in `;`. New 0.4 keywords: `where`,
   `requires`, `ensures`, `and`; `value` and `measured` are read in place, not reserved. A clause is comparisons
   (`< <= > >= == !=`) joined by `and`, over 0.3 arithmetic. No `or`, no negation: a contract is a list of facts.
2. **Who may read what.** `where` reads its own parameter and the parameters before it; `requires` reads the
   parameters; `ensures value` reads the parameters and the body's lets; `ensures measured` applies a registered
   measure to the body's solid steps and compares it with a value of the parameters. Anything else is MEL-C006.
3. **Decided exactly, at each use.** `where` and `requires` are decided at each `use` with the evaluated arguments,
   by R1's exact evaluation (the sign of `b - a`). A false clause is MEL-C025 at the call (the argument for `where`,
   the instance name for `requires`), naming the clause and the evaluated arguments. A clause that cannot be
   decided exactly is MEL-C026, as in R1. A `where` is checked before the body expands, so nothing of a refused
   call reaches the IR.
4. **`ensures value` is decided at expansion.** False is MEL-C025 at the clause in the component, naming the
   instance and its arguments: it guards the author against a body that no longer matches its contract.
5. **Measures for `ensures measured` in 0.4** (the doc's open question 2): `volume(s)`, `extent_x(s)`,
   `extent_y(s)`, `extent_z(s)` and `distance(s, t)`, the quantities the OCCT worker already measures for
   `require`. Volume may be bounded above or below; extents above; distance below. Hole counts and face measures
   wait for typed faces (R4, 0.5).
6. **Measured clauses are CheckPlan predicates scoped by instance**, with id `ensures.<instance>.<n>` (n counts the
   component's measured clauses from 1), subjects the instance's expanded steps (`left__body`), evaluation
   `measured`, and the limit evaluated at expansion. The delivered verifier measures them like a `require`
   predicate; a kind it cannot measure is `not_evaluated`, never passed.
7. **Requirements stay the design's own.** `fixed_requirements_sha256` covers the `require.*` predicates only, so
   using a component never changes a design's fixed requirements. For every 0.1 to 0.3 design (and any design with
   no measured ensures) the hash is byte-identical, since all its predicates are `require.*`.
8. **Interface hash.** Per component, the SHA-256 of the canonical JSON of its name, its parameters (name, type,
   canonical `where` text) and its clauses in order (kind, canonical text as the formatter prints it). The compiled
   design lists the interface hash of every component it declares; the certificate carries them.
9. **Contract changes go to review.** A `ConstructSession` proposal reports `contract_changes`: every component
   whose interface hash is new, changed or gone compared with the accepted revision. With `fixed_contracts=True`
   (the setting for an AI or patch proposal), such a proposal is refused with reason `contract_changed` and the
   accepted revision is kept; a body-only edit keeps every interface hash and goes through. M4's structured patches
   do not exist on `main`; when they land they take this path.
10. **Records.** Obligations `contract.<instance>.where.<param>`, `contract.<instance>.requires.<n>` and
    `contract.<instance>.ensures.<n>` (rule `contract`, discharged `evaluated`) in the certificate; the
    independent rechecker parses the clauses from the source map and decides each again with its own arithmetic.
11. **Contract-free components are unchanged.** A component with no clauses compiles exactly as in M3: the M3
    gate's verdict digest must stay `522aaad3…`.

## 3. Inputs, frozen before the first scored run

| Input | Use |
|---|---|
| R3 corpus (new, `backend/tests/fixtures/r3/corpus.json`): contract programs with their expected outcome; seeded `where`, `requires` and `ensures value` violations with code, span and the evaluated arguments the message must name; measured-ensures programs with their expected subjects and analytic values; interface edits with their expected hash change | items 1 to 5 |
| M3 corpus | item 1 (unchanged verdicts) |

## 4. Gate (the doc's R3 acceptance, plus this repo's items)

1. Expansion equivalence still holds for contract-free components: the M3 gate passes with its verdict digest
   unchanged.
2. Every seeded refinement and `requires` violation refused at the call site with MEL-C025, the clause and the
   evaluated arguments; every seeded `ensures value` violation refused at its clause; at least 10 of each, and at
   least 10 accepted programs per clause kind with no false refusal.
3. Every `ensures measured` clause appears in the CheckPlan scoped to its instance, and in the gate image is
   measured (passed or failed, matching the analytic value) or `not_evaluated`.
4. Every seeded interface edit changes the interface hash and is reported as a contract change (refused with
   `fixed_contracts=True`); every seeded body-only edit keeps it and is accepted.
5. M4 patches that touch an interface are refused: not applicable as no M4 exists; item 4's guarded path is the
   rule they will use.
6. This repo: compiler and rechecker agree on every R3 program; the formatter round-trips every one; 0.1 to 0.3
   unchanged (G5, G6, G8, R1 and R2 digests); R5's gate passes.

Evidence: `docs/plans/checked-engineering-v1/phase-3-framework-language/evidence/mel-0.4/R3.md` and `R3.json`.
