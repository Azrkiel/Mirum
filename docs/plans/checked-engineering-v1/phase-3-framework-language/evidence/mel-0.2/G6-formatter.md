# G6: formatter

Status: **passed** (2026-12-20). Result: [G6-formatter.json](G6-formatter.json).

Sources: the 154 corpus programs and the 213 fixtures (367 sources), plus the same 367 with comments
injected (a seeded random choice of own-line comments above lines and trailing comments after lines):
734 sources, of which 734 parse (fixtures with lexical or syntax errors are not formatted). 4,716 injected
comments were checked.

For every source: `format(format(s)) == format(s)` (idempotent), `parse(format(s)) == parse(s)` (the tree is
unchanged) and the sequence of comment texts is unchanged. No failures. The 0.1 formatter is untouched (G4).
