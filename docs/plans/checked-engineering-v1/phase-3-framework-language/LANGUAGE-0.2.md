# Reverie 0.2 specification

Status: specification (M0 of [the Reverie 0.2 plan](../../2026-12-20-mel-0.2.md), phase J2 of the Mirum unification
plan). M1 implements it. Extension: .mir. Read with [LANGUAGE.md](LANGUAGE.md) (v0.1), which stays in force,
unchanged, for every `"0.1"` file.

Reverie 0.2 turns Reverie from a form for registered capabilities into a small design language: named shape steps that
build a solid on OCCT, and a `require` block that compiles to check predicates. It borrows KCL's modelling ideas
(named steps, faces named by the step that made them, numbers that carry units) and keeps every file finite, pure
and checkable.

## 1. Rules for every version

These rules bind 0.2 and every later version. A later version may add features only inside them.

1. **Termination.** No recursion, `while`, `for`, `map` or `reduce`. A name is defined above its first use.
   Compilation is one pass over a directed acyclic graph of statements in source order.
2. **Purity.** No I/O, clock, randomness, environment or imports. The compile deadline is the only clock and it
   never changes a result, only stops it (resource diagnostic). Strings never build names: no statement turns
   text into a reference.
3. **Units.** Every quantity carries a dimension vector. `+` and `-` need equal dimensions. There is no default
   length unit. A bare number is dimensionless, so a forgotten `25.4` or `1000` conversion fails to compile
   instead of silently scaling a part.
4. **Determinism.** Each literal converts to IEEE-754 binary64 exactly once. Arithmetic is limited to `+ - * /`
   and `sqrt`, evaluated in a fixed left-to-right order, with no reassociation and no fused multiply-add. IR
   numbers are written as the shortest string that round-trips. The same source produces byte-identical IR on
   Linux and Windows.
5. **Size.** Source caps stay 64 KiB and 10,000 tokens. Expanded caps: 2,000 steps, 256 pattern instances, call
   depth 8, expression depth 32 and 1,000,000 work units, beside the 2 s deadline. Exceeding any cap is a
   resource diagnostic; partial IR is never produced.
6. **Requirements flow one way.** Values may flow from `require` into construction, never back. The
   fixed-requirements hash covers `require` and everything it reads.
7. **No silent reinterpretation.** Each language version is frozen once released. 0.1 files compile, format and
   hash byte-identically forever. A meaning change needs a new version and an explicit migration diff.

Reverie 0.2 has no arithmetic operators and no function calls; rules 3 (for `+`/`-`) and 4 (for operators and
`sqrt`) bind the first version that adds them. 0.2 applies rule 5's call-depth cap to chains of `name` aliases.

## 2. Version selection

The header string picks the frontend before any other rule runs.

- After skipping whitespace and `//` comments, the file must start `language mirum "<version>";`.
- `"0.1"`: the v0.1 lexer, parser, formatter and compiler, exactly as frozen in LANGUAGE.md. Nothing in this
  document changes them.
- `"0.2"`: the 0.2 lexer, parser, formatter and compiler below.
- Any other version: MEL-P003. The whole-input checks (size, BOM, UTF-8, NUL, bidi) run first for every
  version, in the v0.1 order.

## 3. Lexical delta from 0.1

Everything in LANGUAGE.md sections 1 to 8 applies, with these changes for `"0.2"` files only:

- Keywords: `language`, `mirum`, `design`, `let`, `name`, `require`. `true`, `false`, `null` stay reserved.
- Punctuation: `{ } [ ] = ; , .` plus the `-` sign of a number. `.` joins the parts of a reference
  (`plate.end_cap`). A `.` directly before a digit is still MEL-L009.
- Comments are kept as trivia with their spans (the 0.2 formatter needs them). They are not tokens and do not
  count toward the 10,000-token cap.
- Step kinds (`sketch`, `extrude`, ...) are not keywords: a step is recognised by its shape
  `identifier identifier {`. An unknown kind is MEL-C002.

## 4. Grammar

```ebnf
program        = header, "design", identifier, "{", { item }, "}" ;
header         = "language", "mirum", string, ";" ;
item           = assignment | let | step | name_decl | require ;

(* capability design: only assignments; the v0.1 field rules and capability profiles apply *)
assignment     = identifier, "=", value, ";" ;

(* construction design: let, step, name and at most one require; no assignments *)
let            = "let", identifier, "=", literal, ";" ;
step           = identifier (* kind *), identifier (* name *), "{", { field }, "}" ;
field          = identifier, "=", value, ";" ;
name_decl      = "name", identifier, "=", reference, ";" ;
require        = "require", "{", { field }, "}" ;

value          = quantity | string | list | reference ;
literal        = quantity | string | "[", [ literal, { ",", literal } ], "]" ;
quantity       = number, [ unit ] ;          (* unit: identifier on the same line *)
list           = "[", [ value, { ",", value } ], "]" ;
reference      = identifier, { ".", identifier } ;
```

- A design is a **capability design** (assignments only) or a **construction design** (let, step, name,
  require only). Mixing is MEL-C001 at the first item of the second kind.
- A capability design compiles exactly like v0.1 (same capability schemas, same MEL-S codes, ProgramIR
  `mirum_program_ir_v0_1`); its compiled record carries language version `"0.2"`.
- Field and step rules carried over from v0.1: no defaults, unknown fields are errors, each field appears once
  (MEL-C005).
- Duplicate names among steps, lets and `name` declarations are MEL-C005. The names `require` and `design` are
  keywords and cannot be declared.

## 5. Names and references

- A reference is `n` or `n.selector` or `require.field`. `n` must be a let, a step or a `name` declared
  **above** the reference (MEL-C006 otherwise, also for forward references).
- `name alias = target;` declares `alias` for a step, a selector of a step, or another alias. Using the alias is
  using its target. An alias chain deeper than 8 is MEL-R003.
- A let is a constant: `let wall = 3 mm;`. Its value is a literal (quantity, string or list of literals): no
  arithmetic, no references. A let can be used anywhere a value of its kind is expected, including inside
  lists.
- `require.<field>` reads a requirement value into construction (one-way flow, section 9). It must appear below
  the `require` block.
- Faces and edges are named by the step that made them, never by kernel index: `plate.start_cap`,
  `plate.side_edge_2`. The selector set of each step kind is fixed (section 7). An unknown selector is MEL-C008.
  A selector keeps naming the same face or edge after later steps change the body; if a later step removed it,
  execution fails with MEL-X003 at the step that uses it.
- A reference to the wrong kind of thing (a solid where a sketch is needed, a face where an edge is needed) is
  MEL-C007.

## 6. Units and dimensions

A dimension is a vector of exponents over (length, mass, time, temperature, angle). Canonical units in IR:

| Dimension | Vector | Units accepted in 0.2 construction designs | Canonical |
|---|---|---|---|
| length | L | `mm`, `cm`, `m`, `um`, `in` | `mm` |
| angle | A | `deg` | `deg` |
| mass | M | `kg`, `g` | `kg` |
| density | M L^-3 | `kg_per_m3`, `g_per_cm3` | `kg_per_mm3` |
| temperature (absolute) | Θ | `K`, `degC` | `K` |
| dimensionless | 0 | bare number | `1` |

- A bare number is dimensionless. A length field given a bare number is MEL-C010 ("needs a length unit").
- An unknown unit is MEL-C011; a known unit of the wrong dimension is MEL-C010.
- Conversion: the literal is read as an exact decimal, multiplied by the exact decimal factor (plus the exact
  `273.15` offset for `degC`), and rounded to binary64 once.
- `rad` is not accepted in 0.2: converting it needs π, which comes with the trigonometry decision. Angles are
  exact decimals in degrees in IR; the kernel adapter converts to radians at the kernel boundary.
- Capability designs keep the v0.1 unit table (LANGUAGE.md, Type and semantic checks).

## 7. Step kinds

Every field below is required (no defaults). "length > 0" means a quantity of dimension length, finite, strictly
positive (MEL-C012 otherwise). Choices are exact, case-sensitive strings (MEL-C013 otherwise). The last step of
the file is the design's output and must produce one solid (MEL-C020).

| Kind | Fields | Produces |
|---|---|---|
| `sketch` | `plane` ("XY", "YZ", "XZ"); `offset` length; `profile` list | closed or open sketch |
| `extrude` | `profile` closed sketch; `distance` length > 0 | solid |
| `revolve` | `profile` closed sketch; `axis` ("X", "Y", "Z"); `angle` angle in (0, 360] deg | solid |
| `boolean` | `operation` ("union", "subtract", "intersect"); `target` solid; `tool` solid or solid set | solid |
| `fillet` | `target` solid; `edges` edge selector or list of them; `radius` length > 0 | solid |
| `chamfer` | `target` solid; `edges` edge selector or list of them; `distance` length > 0 | solid |
| `shell` | `target` solid; `remove` face selector or list of them; `thickness` length > 0 | solid |
| `pattern` | `target` solid; `arrangement` ("linear", "polar"); `count` dimensionless whole number 2..256; linear: `direction` ("X", "Y", "Z") and `spacing` length > 0; polar: `axis` ("X", "Y", "Z") and `step` angle > 0 with count × step <= 360 deg | solid set |
| `sweep` | `profile` closed sketch; `path` open sketch | solid |
| `loft` | `profiles` list of >= 2 closed sketches; `mode` ("ruled", "smooth", "fair") | solid |

`loft` modes: "ruled" has straight walls between neighbouring profiles. "smooth" is OpenCASCADE's own approximation, which may swell
well past the profiles between them; it is kept as it was for designs that use it. "fair" (added 2026-12-29) goes through every
profile with continuous curvature and is held between neighbours (at most about 0.2 % of the whole change past them). Corners that a
profile has become edges along the body. An end profile smaller than 12 % of its neighbour closes the body to a rounded tip. See
`docs/smooth-bodies.md`.

The field set of `pattern` depends on `arrangement`; a field of the other arrangement is MEL-C003.

### 7.1 Sketch planes

| Plane | u axis | v axis | normal | `offset` moves along |
|---|---|---|---|---|
| XY | +X | +Y | +Z | +Z |
| YZ | +Y | +Z | +X | +X |
| XZ | +X | +Z | -Y | -Y |

The normal is u × v. A point (u, v) on a sketch is the world point origin + offset·normal + u·u_axis + v·v_axis.

### 7.2 Sketch profiles and the constraint set

`profile` is a list of entries. Each entry is a list whose first element is a tag string.

| Entry | Meaning |
|---|---|
| `["start", u, v]` | First point, explicit coordinates. Must be the first entry of a path. |
| `["line", c...]` | Straight segment from the previous point to a new point constrained by `c...`. |
| `["arc", "via", du, dv, c...]` | Three-point arc from the previous point, through (previous + (du, dv)), to a new point constrained by `c...`. |
| `["close"]` | Closes the path: a straight segment from the last point back to the start, or nothing when the last point already is the start (for example after an arc that ends there). Last entry of a closed path. |
| `["circle", u, v, r]` | A full circle, centre (u, v), radius r > 0. The only entry of a circle profile. |

Constraints `c...` on the new end point (each at most once per entry):

| Constraint | Equation |
|---|---|
| `"u", q` / `"v", q` | the point's u (or v) equals q |
| `"du", q` / `"dv", q` | the point's u (or v) equals the previous point's plus q |
| `"horizontal"` | v equals the previous point's v |
| `"vertical"` | u equals the previous point's u |

All coordinates are lengths. Every constraint is a linear equation in the unknown point coordinates, so a profile
is a linear system. The compiler solves it exactly over the rationals (every decimal literal, times its exact unit
factor, is an exact rational), in source order, then rounds each coordinate to binary64 once. The exact checks
below (collinear arcs, crossings, the sweep and revolve preconditions) use the same exact values:

- fewer independent equations than unknowns: **under-constrained**, MEL-C014, naming the first point that still
  has a free coordinate and which one (u or v);
- an equation that is a combination of earlier ones: **over-constrained (redundant)**, MEL-C015;
- an equation that contradicts earlier ones: **over-constrained (conflicting)**, MEL-C015.

Both carry the span of the entry that introduced the offending equation. A path without `["close"]` is open
(usable only as a sweep path); a path with it is closed. Further structure rules (MEL-C016): `start` exactly
once and first; at least one segment in an open path and three in a closed path (two when one of them is an
arc); an open path may not end at its start (end it with `["close"]`); no zero-length segment; no collinear arc; no two non-adjacent line segments
of a closed path that intersect. Arc-arc and arc-line intersections are checked by the kernel at build
(MEL-X002).

### 7.3 Selectors

`n` is a step name; `k` is a segment number counted from 1 in profile source order (the closing line of a closed
path is the last segment; a circle has one segment).

| Step | Faces | Edges |
|---|---|---|
| extrude | `start_cap` (on the sketch plane), `end_cap`, `side_k` (swept by segment k) | `start_edges`, `end_edges` (all edges of a cap), `side_edges` (all lateral edges), `start_edge_k`, `end_edge_k`, `side_edge_k` (lateral edge at the start point of segment k; none for a circle) |
| revolve | `side_k`; when angle < 360: `start_cap`, `end_cap` | none in 0.2 |
| sweep, loft | `start_cap`, `end_cap` | none in 0.2 |
| other steps | none; the step name itself refers to the solid | none |

A selector is resolved at execution by its defining geometry (a point on the face or edge and its normal or
tangent, computed from the step's own inputs), not by kernel topology order.

### 7.4 Geometry preconditions checked at compile time (MEL-C017)

- revolve: the sketch offset is 0, the axis lies in the sketch plane, and no profile point lies strictly on both
  sides of the axis.
- sweep: the path is open; the profile plane contains the path's start point and its normal is parallel to the
  path's start tangent.
- loft: all profiles are closed, on the same plane kind, with strictly increasing offsets, and have the same
  number of segments.

## 8. Caps and work units

| Cap | Limit | Code |
|---|---|---|
| Steps | 2,000 | MEL-R001 |
| Pattern instances (sum over all patterns) | 256 | MEL-R002 |
| Alias chain depth (the 0.2 call depth) | 8 | MEL-R003 |
| Expression (value nesting) depth | 32 | MEL-R004 |
| Work units | 1,000,000 | MEL-R005 |
| Compile deadline | 2 s | MEL-R006 |

Work units are counted at compile time from the source alone, before any kernel runs:

| Step | Units |
|---|---|
| sketch | 10 + (2p)³, p = number of points |
| extrude, revolve | 100 + 10 × segments |
| boolean | 1,000 |
| fillet, chamfer | 500 + 200 × edges selected |
| shell | 2,000 + 200 × faces removed |
| pattern | 1,000 × count |
| sweep, loft | 1,000 + 100 × total segments |
| let, name | 1 |
| require field | 10 |

## 9. Requirements: the `require` block

At most one per design. Its fields are optional, but each present field is checked strictly; an unknown field,
a wrong dimension or a missing companion field is MEL-C018.

| Field | Value | Predicate | Evaluated by |
|---|---|---|---|
| `mass_max` | mass > 0 (needs `density`) | output volume × density <= mass_max | measured (M1) |
| `density` | density > 0 (needs `mass_max`) | input of `mass_max` | |
| `envelope` | `[x, y, z]` lengths > 0 | output bounding box extent along X, Y, Z <= x, y, z | measured (M1) |
| `clearance` | `[a, b, d]`: two step references and a length > 0 | minimum distance between the solids of a and b >= d | measured (M1) |
| `min_wall` | length > 0 | minimum wall thickness of the output >= min_wall | registered analysis (not evaluated in M1) |
| `safety_factor` | dimensionless > 0 | minimum safety factor >= value | registered analysis (not evaluated in M1) |
| `temperature` | `[low, high]` absolute temperatures, low < high | operating range bound to later thermal checks | registered analysis (not evaluated in M1) |

One-way flow:

- A require field may read lets declared above the block. It may not read a step, a selector or a `name`
  alias as a value (MEL-C019). `clearance` names two steps as the subjects of a check, which is not a value
  read; the subject names go into the hash.
- Construction may read `require.<field>` (for example `thickness = require.min_wall;`).
- The fixed-requirements hash is the SHA-256 of the canonical JSON of the predicates (without spans) and of
  every let value they read. Editing a let that a requirement reads changes it; editing construction never does.

The block compiles to CheckPlan `mirum_check_plan_v0_2`: one predicate per check, with its id
(`require.<field>`), kind, subjects, limit (canonical quantity), comparison, evaluation mode and span. A
predicate that is not evaluated is reported `not_evaluated`, never passed.

## 10. Diagnostics

Every diagnostic has a code, a category, a message, a hint and a span (byte offset, 1-based line and column in
Unicode scalar values, end inclusive), plus the field or step it concerns. Compilation stops at the first error,
as in 0.1. Lexical (L) and syntax (P) codes are unchanged; P003 accepts `"0.1"` and `"0.2"`.

| Code | Category | Meaning |
|---|---|---|
| MEL-C001 | semantic | Capability items and construction items in one design |
| MEL-C002 | semantic | Unknown step kind |
| MEL-C003 | semantic | Unknown field for this step kind |
| MEL-C004 | semantic | Missing required field (no defaults) |
| MEL-C005 | semantic | Duplicate field or duplicate name |
| MEL-C006 | semantic | Undefined name, or a name used above its definition |
| MEL-C007 | semantic | Reference to the wrong kind of thing |
| MEL-C008 | semantic | Unknown selector for this step |
| MEL-C009 | semantic | Wrong kind of value (quantity, string, list, reference) |
| MEL-C010 | semantic | Wrong dimension, including a bare number where a unit is needed |
| MEL-C011 | semantic | Unknown unit |
| MEL-C012 | semantic | Value out of range |
| MEL-C013 | semantic | Invalid choice for a text field |
| MEL-C014 | semantic | Sketch under-constrained |
| MEL-C015 | semantic | Sketch over-constrained (redundant or conflicting) |
| MEL-C016 | semantic | Invalid sketch profile |
| MEL-C017 | semantic | Geometry precondition not met |
| MEL-C018 | semantic | Invalid requirement |
| MEL-C019 | semantic | Requirement reads construction |
| MEL-C020 | semantic | The last step does not produce one solid |
| MEL-C021 | semantic | Text contains a control, format or separator character |
| MEL-R001..R006 | resource | Caps of section 8 |
| MEL-X001 | execution | Step not supported by the backend (names the step and the backend) |
| MEL-X002 | execution | Kernel operation failed at a step |
| MEL-X003 | execution | A selector no longer matches the body |
| MEL-X004 | execution | Result is not exactly one valid solid |
| MEL-X005 | execution | Backend unavailable |

Execution diagnostics carry the span of the step. After each step the adapter checks that the result is one valid
solid and checks the step's mathematical post-conditions: a union never loses volume, a subtraction or an
intersection never gains it, and a fillet, chamfer or shell must change the volume (a shell must reduce it). A
kernel result that breaks one is MEL-X002, never accepted; OCCT can return its input unchanged instead of failing.
An adapter answers `supports()` for the whole program before running anything; an unsupported step is MEL-X001 and there is no fallback to another backend. A failed
proposal (any diagnostic) never replaces the last accepted revision.

## 11. The 0.2 formatter

Canonical layout: the header line; `design <name> {`; items indented two spaces; a step as `kind name {` with
fields indented four spaces and `}` at two; `require {` likewise; `name = value;` and `let x = value;` on one line;
numbers exactly as written plus one space and the unit; strings as ASCII JSON escapes; references as written;
lists inline (`[a, b]`), except a list of two or more lists, which puts each inner list on its own line indented
two more spaces; one blank line between top-level items is not added or kept (no blank lines); LF line endings;
one trailing newline.

Comments:

- A comment on its own line belongs to the statement below it and is printed on its own line directly above
  that statement, at that statement's indentation. A statement is the header, a let, a name, a step header, a
  field, the require header or a closing brace.
- A comment after code on the same line belongs to that statement and stays at its end, after one space.
- Comments after the last `}` stay at the end of the file.
- The formatter keeps every comment, in order, with its text unchanged. Formatting is idempotent. The syntax
  tree and the IR are unchanged; the source hash changes.

The 0.1 formatter is unchanged and still drops comments for `"0.1"` files.

## 12. Structured patches

An AI or a tool may propose either a whole file or a structured patch. Patches sit beside whole-file proposals;
they do not replace them. A patch is an ordered list of edits addressed by name, never by line number:
`set_field <step>.<field> <value>`, `insert_step_after <name> <step source>`, `remove_step <name>`,
`set_let <name> <literal>`. Applying a patch produces a whole new file through the 0.2 formatter; that file is
compiled and reviewed like any other. Both the patch and the resulting source hash are recorded. A patch that
names a missing statement, or whose result fails to compile, is rejected with the diagnostic and the last
accepted revision stays. Patches never edit `require` unless the edit is reviewed as a requirement change (the
fixed-requirements hash shows it).

## 13. Records

| Record | Version | Notes |
|---|---|---|
| ProgramIR (construction) | `mirum_program_ir_v0_2` | language and compiler version, design, construction graph, names, output, CheckPlan, fixed-requirements hash, provenance, span |
| Construction graph | `mirum_construction_graph_v0_2` | steps with operation `construct.<kind>@0.2.0`, typed canonical args (sketches as solved coordinates), inputs, span |
| CheckPlan | `mirum_check_plan_v0_2` | section 9 |
| Operation registry | `mirum_operation_registry_v0_8` | strict superset of v0_7; adds `construct.*@0.2.0` with `executable=True`; `construct.*@0.1.0` stay reserved |
| Compiler | `mirum_mel_compiler_v0_2` | |

`mirum_operation_registry_v0_3` was proposed for this in the J2 task text, but that version already names the
frozen equipment-bay registry, so 0.2 uses the next free version (v0_8). ProgramIR v0_1, registries v0_1 to v0_7
and CheckPlan v0_1 are unchanged.

## 14. Example

```mir
language mirum "0.2";
design bracket {
  let wall = 3 mm;
  require {
    mass_max = 0.2 kg;
    density = 2700 kg_per_m3;
    envelope = [80 mm, 50 mm, 40 mm];
  }
  // Base plate outline, counter-clockwise from the origin.
  sketch outline {
    plane = "XY";
    offset = 0 mm;
    profile = [
      ["start", 0 mm, 0 mm],
      ["line", "du", 80 mm, "horizontal"],
      ["line", "vertical", "v", 50 mm],
      ["line", "horizontal", "u", 0 mm],
      ["close"]
    ];
  }
  extrude plate {
    profile = outline;
    distance = 10 mm;
  }
  name mount_face = plate.start_cap;
  fillet rounded {
    target = plate;
    edges = plate.side_edges;
    radius = 5 mm;
  }
  sketch bore_outline {
    plane = "XY";
    offset = 0 mm;
    profile = [["circle", 40 mm, 25 mm, 6 mm]];
  }
  extrude bore {
    profile = bore_outline;
    distance = 10 mm;
  }
  boolean body {
    operation = "subtract";
    target = rounded;
    tool = bore;
  }
}
```

Left out on purpose and not to be added in 0.2: pipelines (`|>`, `%`), mutable variables, loops, if/else,
closures, modules or file imports, trigonometry, physics equations in source.
