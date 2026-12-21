# Mirum Engineering Language (MEL) 0.3 specification

Status: implemented (R1 of the MEL guarantees plan, [plan](../../2026-12-21-mel-r1.md),
[evidence](evidence/mel-guarantees/R1.md)). Extension: .mir. MEL 0.3 is [MEL 0.2](LANGUAGE-0.2.md) plus
arithmetic. Everything in LANGUAGE-0.2.md applies to `"0.3"` files except where this document says otherwise.
`"0.1"` and `"0.2"` files keep their frontends byte for byte: nothing here changes how they tokenize, parse,
format, compile or hash.

## 1. Version selection

`language mirum "0.3";` selects the 0.3 lexer, parser, formatter and compiler. Any other unknown version is still
MEL-P003, with its 0.2 message unchanged (0.1 and 0.2 diagnostics stay byte-identical).

## 2. Lexical delta from 0.2

- Keywords: the 0.2 keywords plus `sqrt`.
- Punctuation: the 0.2 punctuation plus `+ - * / ( )`. `-` is always an operator token; a negative literal such as
  `-2 mm` is unary minus on a number, and the parser folds it into the literal `-2 mm` (the compiled value is the
  same as in 0.2). `//` and `/* */` stay comments.

## 3. Grammar delta

```
value   = expr | string | list | reference
expr    = term { ("+" | "-") term }
term    = unary { ("*" | "/") unary }
unary   = "-" unary | primary
primary = quantity | reference | "(" expr ")" | "sqrt" "(" expr ")"
```

An expression may stand wherever 0.2 takes a quantity: let values, step fields (inside lists too) and requirement
values. A let may read earlier lets. Requirements keep the one-way flow of 0.2: they read lets, never steps.
Expression depth is capped at 32 (MEL-R004, the 0.2 value-depth cap). Each operator and each `sqrt` costs one work
unit. A 0.3 capability design (registered capability items) compiles like a 0.2 one and takes no arithmetic
(MEL-S008).

## 4. Dimensions

`+` and `-` need equal dimension vectors; `*` and `/` add and subtract exponents; `sqrt` halves them and needs every
exponent even. A mismatch is MEL-C010 at the operation. An expression used as a field needs that field's
dimension (MEL-C010, as in 0.2). `degC` converts to kelvin before arithmetic. A let whose dimension is not one of
the 0.2 dimensions (for example an area) may be read by other expressions, but a step field or a requirement that
reads it directly is MEL-C010.

## 5. Operator obligations

Every operator brings obligations the compiler decides at compile time:

| Source | Obligation | Code when it fails |
|---|---|---|
| `a / b` | `b` is not zero | MEL-C024 at `b` |
| `sqrt(x)` | `x` is not negative | MEL-C024 at `x` |
| `+ - * /`, `sqrt` | the binary64 result is finite | MEL-C024 at the operation |
| a field with a limit | the compiled value meets it | MEL-C012 (as in 0.2) |
| any sign obligation | decided exactly | MEL-C026 when it cannot be decided |

**Exact decisions.** A literal's exact value is its decimal times the exact unit factor (the 0.2 conversion).
`+ - * /` are exact over the rationals. `sqrt` of a rational that is a perfect square is exact; otherwise, for the
argument `n / d`, it is enclosed in the interval `[r, r + 1] / (d * 2^k)` with `k = 256 + bitlength(d)` and
`r = isqrt(n * d * 4^k)`, and later operations on it are interval arithmetic. A sign obligation is decided when the
exact value, or the whole interval, lies on one side of zero. An interval that contains zero but is not exactly
zero is undecided: MEL-C026 at the expression whose sign is needed, never a pass.

**Binary64 values.** The compiled value follows rule 4 of LANGUAGE-0.2.md: each literal is rounded to binary64
once, operators are evaluated left to right in binary64 with no reassociation and no fused multiply-add, and `sqrt`
is the correctly rounded IEEE square root. Finiteness is decided on these binary64 results. A field given an
expression behaves exactly as if its binary64 value had been written as the shortest round-trip decimal in the
field's canonical unit (mm for lengths, kg for mass, kg_per_m3 for density, degrees for angles, kelvin for
temperature); field limits (MEL-C012) are decided on that value.

## 6. Diagnostics added

| Code | Category | Meaning |
|---|---|---|
| MEL-C024 | semantic | Operator obligation fails: a divisor is zero, a `sqrt` argument is negative, or a result is not finite |
| MEL-C026 | semantic | Obligation cannot be decided exactly |

MEL-C022 and C023 are left for R2 (linear solids).

## 7. Formatter

As in 0.2, with expressions printed with one space around `+ - * /`, none inside parentheses, `-x` for unary minus
and `sqrt(x)`. Parentheses are kept as written. Formatting is idempotent and preserves the parse tree.

## 8. Records

The IR schema stays `mirum_program_ir_v0_2`, with every expression folded to its compiled value. A 0.3 design
records `language_version` `"0.3"` and `compiler_version` `mirum_mel_compiler_v0_3`. The design certificate lists
one obligation per operator (rule `nonzero`, `nonnegative` or `finite`; discharged `evaluated`) before the design
caps, and the independent rechecker (`mirum_recheck`) decides each one again with its own arithmetic. The source
map adds the node kinds `binary`, `neg`, `sqrt` and `paren`.

## 9. Example

```
language mirum "0.3";
design spacer {
  let w = 100 mm / 4 + 2 * 5 mm;
  let r = sqrt(w * w + 9 mm * 9 mm) / 2;
  sketch s {
    plane = "XY";
    offset = 0 mm;
    profile = [["circle", 0 mm, 0 mm, r]];
  }
  extrude body {
    profile = s;
    distance = w - 5 mm;
  }
  require {
    mass_max = 2 kg * 0.5;
    density = 2700 kg_per_m3;
  }
}
```
