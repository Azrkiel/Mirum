# G1: frozen MEL 0.2 geometry corpus

Status: **frozen** (2026-12-20), before any geometry run.

| Item | Value |
|---|---|
| Location | `backend/tests/fixtures/mel_v0_2/corpus/` |
| Programs | 154 (gate needs >= 150) |
| Generator | `scripts/mel_v0_2_corpus.py` (closed-form answers, independent of the compiler and of `construct_geometry`) |
| Manifest | `manifest.json`, SHA-256 `c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4` |
| Sources | each file's SHA-256 is in the manifest; `sha256sum *.mir \| sha256sum` = `71e3301383adf3bd76bfd07515dadd65b10674e3d553883f2ad1b5121e33490f` |
| Tolerances | volume 1e-6 relative; positions 1e-6 mm |

Families: rectangular prisms on every plane, constraint style and unit (24), cylinders (10), triangles (5),
L sections (5), slots with arcs (5), revolved rectangles incl. partial sectors (10), cones (5), tori (5),
box minus bore (10), union and intersection of boxes (10), lateral-edge fillets and chamfers (20), open-top
shells (10), linear patterns (10), polar patterns (5), sweeps along a line and a quarter arc (10), ruled
lofts (10).

Before freezing, the sources were only compiled (no kernel) to check they are valid MEL 0.2. During that
check one program (`144_sweep_arc_5`, via point 1.6/3.2 mm) failed the exact sweep perpendicularity check
because the compiler solved sketches over the binary64 values of decimal literals. The compiler was changed
to solve over the exact decimal values (as LANGUAGE-0.2.md section 6 already states for conversion), not the
corpus. The corpus was never regenerated after this file was written; it is never edited to make a gate
pass.
