# G8: unsupported requests

Status: **passed** (2026-12-20) after one fix; see below. Rows: [G8-unsupported.json](G8-unsupported.json).

Each case starts a `ConstructSession`, has one accepted revision, then proposes the unsupported request.
Pass rule: a typed diagnostic with the expected code and a span, and the accepted revision is the same
object as before (no new revision).

| Case | Code |
|---|---|
| Construction design sent to the capability interface (`compile_source`) | MEL-X001 |
| Backend mirum-native | MEL-X001 (names the step and the backend) |
| Backend picogk | MEL-X001 |
| Fillet radius larger than the body | MEL-X002 |
| Selector removed by an earlier step | MEL-X003 |
| Union of disjoint solids | MEL-X004 |
| Shell thicker than the body | MEL-X002 |
| Unknown step kind (`thread`) | MEL-C002 |
| Trigonometry unit (`rad`) | MEL-C011 |
| Pipeline operator `\|>` | MEL-L005 |
| Loop (`for ... in`) | MEL-P004 |
| File import | MEL-P004 |
| Reassigned name (`let h` twice) | MEL-C005 |
| Unknown version `"0.3"` | MEL-P003 |

## Failure on the first run and the fix

First run: "shell thicker than the body" was **accepted**. OCCT's `MakeThickSolidByJoin` returned the input
block unchanged (volume 8000 mm³ = 40 × 20 × 10) instead of failing, and the result was one valid solid, so
nothing caught it. That is a wrong shape accepted silently.

Fix (lead's choice, per the owner's gate rule): the OCCT worker now checks each step's mathematical
post-conditions and refuses a result that breaks one as MEL-X002: a union never loses volume, a subtraction or
an intersection never gains it, a fillet, chamfer or shell must change the volume, and a shell must reduce
it; every intermediate solid must also be valid. The spec (LANGUAGE-0.2.md section 10) records the rule. The
plan did not need to change. After the fix G8 passes, and G2/G3 and G5 were run again on the final code with
the same results (154/154 and 213/213, 101 positives built).
