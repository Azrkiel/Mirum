# Mirum Engineering Language (MEL) 0.4 specification

Status: components implemented (M3 of the MEL roadmap; [plan](../../2026-12-21-mel-0.4-components.md),
[evidence](evidence/mel-0.4/M3.md)). Contracts (R3) and part imports (U2) are planned and will be added here, each in
its own section, before their code merges; the imports section goes to Kevin for approval first. Extension: .mir.
MEL 0.4 is [MEL 0.3](LANGUAGE-0.3.md) plus components. Everything in LANGUAGE-0.3.md applies to `"0.4"` files except
where this document says otherwise. `"0.1"`, `"0.2"` and `"0.3"` files keep their frontends byte for byte.

## 1. Version selection

`language mirum "0.4";` selects the 0.4 lexer, parser, formatter and compiler. Any other unknown version is still
MEL-P003 with its 0.2 message.

## 2. Lexical delta from 0.3

- Keywords: the 0.3 keywords plus `component` and `use`.
- Punctuation: the 0.3 punctuation plus `:`.

## 3. Grammar delta

```
program   = header {component} "design" name "{" {item} "}"
component = "component" name "(" [param {"," param}] ")" "{" {body_item} "}"
param     = name ":" type
type      = "length" | "angle" | "mass" | "density" | "temperature" | "number" | "count" | "solid"
body_item = let | name_decl | step | use
item      = (0.3 items) | use
use       = "use" name name "{" {name "=" value ";"} "}"
```

Components come after the header and before the design, in any number. A capability design (registered capability
fields) takes no components (MEL-C027 at the first component).

## 4. Scope and termination

- A component body sees only its own parameters, its own earlier items and the components declared above it. A name
  from the calling design is MEL-C006, with a message saying it is not a parameter or an item defined above.
- A component that uses itself, or one declared below it, is MEL-C006 at the called name, so recursion and cycles
  cannot be written.
- A chain of calls more than 8 deep is MEL-R007 at the call that goes past 8. The design is refused whole: no IR is
  produced.
- A body holds `let`, `name`, steps and `use`. A `require` block, a capability field or an unknown parameter type is
  MEL-C027.

## 5. Calls and arguments

- Every argument is a keyword and every parameter is required: an unknown argument is MEL-C003, a missing one
  MEL-C004 (at the instance name), a repeated one or a repeated instance name MEL-C005.
- Value arguments are expressions evaluated in the caller's scope at the call, then checked against the parameter's
  type: a wrong dimension is MEL-C010, a `count` that is not a whole number MEL-C012, a step given where a value is
  expected MEL-C009.
- A `solid` argument names a whole solid in the caller's scope (a selector is MEL-C007; a quantity MEL-C009). It is
  lent by name: inside the body the parameter is an alias of that body, so R2's linearity applies across the call.
- An instance costs 10 work units, plus the work of its expanded body.

## 6. Names

Item `x` of instance `inst` becomes `inst__x` in the IR (`a__b__x` for nested calls), and a value parameter `p`
becomes the let `inst__p`. The caller reads `inst.x` for a step or `name` declared directly in the body, and
`inst.x.selector` for a selector of it. A bare instance is MEL-C007 and an unknown export MEL-C008. A 0.4 name may
not contain `__` (MEL-C027), so expanded names never meet written ones; an expanded name over 64 characters is
MEL-R008 at the item whose name would be too long.

## 7. Expansion equivalence

A design with components compiles to the same IR as its longhand 0.3 form, in which each instance's parameters are
written as lets and its items under their expanded names: same steps, fields, names, check plan and output; only
spans, the version fields and the source hash differ. Changing one call's arguments changes only that instance's
steps.

## 8. Diagnostics added

| Code | Category | Meaning |
|---|---|---|
| MEL-C027 | semantic | Not allowed in a component or a 0.4 name: `require` or a capability field in a body, an unknown parameter type, a name with `__`, components in a capability design |
| MEL-R007 | resource | Component calls nested deeper than 8 |
| MEL-R008 | resource | Expanded name longer than 64 characters |

Diagnostics inside a body point at the body where the text is written.

## 9. Formatter

As in 0.3, with components printed before the design: `component name(p: type, q: type) {`, the body indented two
spaces, then `}`; and `use component instance { p = value; ... }` on one line. Formatting is idempotent and preserves
the parse tree.

## 10. Records

The IR schema stays `mirum_program_ir_v0_2`. A 0.4 design records `language_version` `"0.4"` and `compiler_version`
`mirum_mel_compiler_v0_4`. The source map adds `components` and `use` items. The certificate and the independent
rechecker (`mirum_recheck`, which expands components itself) work on the expanded design; an operator obligation
inside an instance carries the instance in its id (`op.<line>.<column>.<rule>.<instance>`).
`engineering.language.migrate.migrate_v0_3_to_v0_4` rewrites the header only and reports `clean` (same IR apart
from versions and the source hash) or `refused`.

## 11. Example

```
language mirum "0.4";
component boss(r: length, h: length, at: length) {
  let d = r * 2;
  sketch c { plane = "XY"; offset = at; profile = [["circle", 0 mm, 0 mm, d / 2]]; }
  extrude body { profile = c; distance = h; }
}
design bracket {
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 40 mm, "horizontal"],
    ["line", "vertical", "dv", 20 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }
  extrude plate { profile = s; distance = 10 mm; }
  use boss left { r = 3 mm; h = 4 mm; at = 10 mm; }
  boolean out { operation = "union"; target = plate; tool = left.body; }
}
```

The call expands to the steps `left__c` and `left__body`, the same IR as the longhand design that writes
`let left__r = 3 mm;`, `let left__h = 4 mm;`, `let left__at = 10 mm;`, `let left__d = left__r * 2;` and the two steps
under those names.
