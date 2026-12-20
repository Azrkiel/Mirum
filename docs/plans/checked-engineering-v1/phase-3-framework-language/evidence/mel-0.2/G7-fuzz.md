# G7: fuzz

Status: **passed** (2026-12-20). Result: [G7-fuzz.json](G7-fuzz.json).

10,000 sources made by seeded mutation (seed 20261220) of the corpus and fixtures: deleted and inserted
characters (including NUL, bidi controls, CR, non-ASCII, `|>`, `%`, parentheses, keywords, overlong and
non-finite numbers), duplicated, deleted and swapped lines and words, truncation, and numbers replaced with
edge values. Each source went through `compile_construction`, `compile_source` and `format_source`
(30,000 calls).

| Check | Result |
|---|---|
| Crashes (any exception other than a MEL diagnostic) | 0 |
| Calls over the 2 s deadline | 0 |
| Slowest call | 0.0124 s |
| Mutated sources still accepted as construction designs | 358 |

The diagnostic codes reached are listed in the JSON (39 distinct codes across L, P, C and S).
