# Mirum Engineering Language (MEL) 0.5 specification

Status: approved by Kevin on 2026-12-22 (PR #216; scale plan U3.1 and guarantees plan R4: the spec before any
code). Typed faces and edges (section 2) are implemented ([evidence](evidence/mel-0.5/R4.md)); assemblies (sections 3
to 9) follow. Numbers marked **proposed** are proposals approved with the section. Extension: .mir. Plan:
[2026-12-22-mel-0.5-assemblies.md](../../2026-12-22-mel-0.5-assemblies.md).

MEL 0.5 is [MEL 0.4](LANGUAGE-0.4.md) plus typed faces and edges (section 2, R4) and assembly units (sections 3 to
9, U3). Everything in LANGUAGE-0.4.md applies to `"0.5"` files except where this document says otherwise. `"0.1"`
to `"0.4"` files keep their front ends, records and diagnostics byte for byte: the kind checks of section 2 apply only
to `"0.5"` files, and 0.4 parts keep their 0.4 interface hashes.

## 1. Version selection

`language mirum "0.5";` selects the 0.5 front end. A 0.5 file is a `design`, a `part` (0.4 section 13) or an
`assembly` (section 3). Keywords: the 0.4 keywords plus `assembly`, `place`, `array` and `check`.

## 2. Typed faces and edges (R4)

### 2.1 Kinds

Every selector gets a **kind**, computed exactly at compile time from the step that made it (the exact rational
sketch solution of 0.2 section 7.2), never from the kernel:

| Step | Selector | Kind |
|---|---|---|
| extrude | `start_cap`, `end_cap` | planar face |
| extrude | `side_k` | planar when segment k is a line; cylindrical when it is an arc or the circle |
| extrude | `start_edge_k`, `end_edge_k` | line when segment k is a line; circular when it is an arc or the circle |
| extrude | `side_edge_k` | line |
| revolve | `side_k`, line segment | cylindrical if parallel to the axis, planar if perpendicular to it, conical otherwise; **none** if it lies on the axis |
| revolve | `side_k`, arc segment | spherical if the arc's centre lies on the axis, toroidal otherwise |
| revolve | `start_cap`, `end_cap` (angle < 360 deg) | planar face |
| sweep, loft | `start_cap`, `end_cap` | planar face |

Edge sets (`start_edges`, `end_edges`, `side_edges`) carry the kind of each member. A selector of kind **none**
makes no face, so naming it in any field is an error.

A planar face also gets its **plane** when it is exact: a point on it and an outward normal, both exact rationals.
Extrude and loft caps have one, and so do the sides of an extruded profile made only of lines (its orientation then
comes from the exact signed area). Revolve and sweep caps, and the line sides of a profile with arcs, are planar
without a recorded plane in 0.5. A face without an exact plane is still planar, but section 4's seats cannot use
it.

### 2.2 Fields that ask for kinds

| Field | Rule in 0.5 | 0.4 behaviour |
|---|---|---|
| `shell.remove` | planar faces only (first version) | sent to the kernel |
| `fillet.edges`, `chamfer.edges` | every edge joins two faces that are not tangent along it: `side_edge_k` is refused when segments k−1 and k meet tangentially there (an exact check on the solved sketch); cap edges always qualify | sent to the kernel |
| any face or edge field, and part exports | a selector of kind none is refused | sent to the kernel (a revolve side on the axis can match other faces) |

A wrong kind is **MEL-C033** (**proposed**) at the selector, naming the kind it has and the kind the field needs.
Section 2 never changes the IR of a program it accepts: kinds are compile-time facts, recorded only in the
certificate's obligations and in 0.5 part interfaces.

### 2.3 Part interfaces in 0.5

A 0.5 part's interface adds, for each exported face, its kind and its exact plane when it has one, and for each
exported edge, its kind. Its interface hash covers them. 0.4 parts are unchanged; an assembly may place them, but
their faces have no recorded kind, so a seat on one is MEL-C033.

## 3. Assembly units

```
language mirum "0.5";
assembly bolt_field {
  use part bolt = sha256:3f5a…;          // 64 hex digits, as in 0.4 section 13.2
  use part plate = sha256:9c01…;
  place base = plate;
  place b1 = bolt { turn = [["X", 180 deg]]; attach = [tip, base.hole_1]; seat = [head_face, base.top]; }
  array field = bolt { move = [10 mm, 10 mm, 8 mm]; grid = [[20 mm, 0 mm, 0 mm, 1000], [0 mm, 20 mm, 0 mm, 1000]]; }
  export top = base.top;
  check clearance(field) >= 2 mm;
  check clearance(field, base) >= 0 mm;
  check no_interference;
}
```

- An assembly's body holds, in this order: imports (`use part` and `use assembly`), then `place` and `array` items,
  then `export` items, then `check` items. It holds no sketches, steps, lets of geometry, components or `require`
  block, and it builds no geometry of its own (**MEL-C035**, **proposed**). Lets of plain values are allowed and
  are evaluated as in 0.3.
- `use assembly <name> = sha256:<hex>;` imports another assembly. A part or design that imports an assembly is
  MEL-C035. Imports keep 0.4's rules: content hash only, store and lock file only, acyclic, depth at most 64
  (MEL-C030, MEL-R009).
- A child (an imported part or assembly) is placed by name, any number of times. Placing does not move or consume
  it: R2's linear rule does not apply to placements, since nothing is built or changed.

## 4. Placements and transforms

`place <name> = <child>;` places the child as its own source puts it. `place <name> = <child> { fields }` takes:

| Field | Value |
|---|---|
| `turn` | a list of at most 3 rotations `["X" \| "Y" \| "Z", angle]`, about world axes through the origin, applied in order |
| `move` | a translation `[x, y, z]`, three lengths, applied after `turn` |
| `attach` | `[p, q.r]`: solve the translation so that the child's exported point `p`, after `turn`, lands on export `r` of placement `q` |
| `seat` | `[f, q.g]`: a checked contact: planar face `f` of the child and planar face `g` of placement `q` lie in one plane with opposite normals |

- The placed transform is `T(move) ∘ R(turn)`: a point x of the child goes to R·x + move. `attach` replaces `move`;
  giving both is MEL-C034 (**proposed**).
- **Exactness.** A turn whose angles are all whole quarter turns is an exact rotation (one of the 24 axis
  orientations). Then transforms, attached translations, exported points and planes are exact rationals, and `seat`
  is decided exactly at compile time. Other angles are allowed with `move`, but `attach` and `seat` need quarter
  turns (MEL-C034), because their positions would not be exact.
- `seat` and `attach` name exports only. An unknown export or placement is MEL-C031 at the name; a face that is not
  planar, or has no exact plane, is MEL-C033; faces that are not coplanar and opposed under the placements are
  MEL-C034 with both planes in the message.
- **Canonical form** (the record and the STEP use it): angles reduced to [0, 360) deg, zero rotations dropped,
  neighbouring rotations about one axis merged; a turn of quarter turns becomes its orientation number 0 to 23;
  `move` as three exact decimals in mm. Two placements with equal canonical forms are the same placement.

## 5. Instance arrays

`array <name> = <child> { fields }` places the child many times. It takes `turn` and `move` (the base transform, as
in section 4) and exactly one pattern:

| Pattern | Value | Element transforms |
|---|---|---|
| `grid` | 1 to 3 rows `[dx, dy, dz, n]`, n >= 1 | `T(i·a + j·b + k·c) ∘ base` for every index tuple |
| `ring` | `[axis, step, n]`, with n · step <= 360 deg | `R(axis, i·step) ∘ base`, i = 0 … n−1 |
| `at` | a list of translations `[[x, y, z], …]` | `T(t_i) ∘ base` |

- An array is stored as its child, base transform and pattern, never expanded, so it costs the front end the same
  whatever its count. Its element count is at most 1,000,000 (**proposed**).
- An array element cannot be named singly in 0.5: checks and exports take the whole array or a `place`.

## 6. Exports and interfaces

- An assembly may export points and faces of its own `place` items: `export n = q.r;`. The export is transformed by
  q's placement exactly, so q's turn must be quarter turns (MEL-C034 otherwise: an interface holds no rounded
  values).
- An assembly's interface is its name, its exports (as in 0.4 section 13.1, transformed) and its checks as the
  formatter writes them. Its interface hash is the SHA-256 of their canonical JSON. An edit that keeps a child's
  interface hash changes nothing in its parents' records.

## 7. Checks

| Check | Meaning |
|---|---|
| `check clearance(A) >= d;` | every two distinct leaf solids of A are at least d apart |
| `check clearance(A, B) >= d;` | every leaf solid of A is at least d from every leaf solid of B |
| `check no_interference;` | no two leaf solids of the assembly overlap in volume; touching is allowed |

- A and B are `place` or `array` names; a placed sub-assembly contributes all its leaf solids. d is a length >= 0
  written as a constant.
- Checks are measured obligations, like 0.4's `ensures measured`: compiled to CheckPlan predicates in the assembly's
  certificate and measured after the build, never assumed. Until measured they are not_evaluated, never passed.
- **How they are measured** (U3.5): a bounding-volume hierarchy over the placed leaves' boxes, enlarged by d, gives
  candidate pairs; only those pairs get the exact distance in the measure worker. Two pairs whose parts and exact
  relative transform are equal (a **pose class**) have the same distance, so it is measured once per pose class and
  the record lists every pair it covers. A pair whose relative transform is not exact is measured on its own.
  Overlap is a common volume above 1e-6 mm³ (**proposed**) on a pair at distance 0.
- The verdict is the minimum distance found, with the pair that gave it. A failing check names its pair.

## 8. Records, certificates and output

- **Record** `mirum_assembly_ir_v0_1` (**proposed**): the assembly's name, its children by content and interface
  hash, its placements and arrays in canonical form, its exports, its checks and its interface hash.
- **Certificate**: each assembly has its own (R5's record). It cites its children's certificates by hash and adds
  only its own obligations: seats, attaches, exports and checks. Its level is never higher than its lowest child's.
  The rechecker recomputes the record from the source map, every transform, every seat exactly, the candidate pairs
  from the measured boxes (its own sweep over the boxes, not the compiler's index) and every check verdict from the
  measurement records.
- **Build once**: each distinct part hash is built and certified once per request, whatever its placement count.
- **STEP**: one product definition per distinct part and per distinct sub-assembly, one instance per placement or
  array element under its parent, each with its transform. The delivered verifier re-reads it in OCCT and checks the
  instance count and each placement against the record within 1e-6 mm.
- **Memory**: parts are built, written to the store and released one at a time. A worker that would exceed 4 GiB
  (**proposed**) stops with **MEL-R012** (**proposed**) and no partial output.

## 9. Caps

- Every unit keeps 0.4's per-unit caps. An assembly costs 10 work units per import, `place`, `array`, `export` and
  `check`, whatever an array's count.
- The assembly graph is acyclic with depth at most 64, and a model holds at most 10,000,000 units, as in 0.4.
- A model's leaf placements (every array element and sub-assembly expanded) are at most 100,000,000 (**proposed**):
  more is **MEL-R011** (**proposed**) at the import or array that passes it, counted from the records without
  expanding.

## 10. Diagnostics (codes **proposed**)

| Code | Meaning |
|---|---|
| MEL-C033 | A selector of the wrong kind for its field: a non-planar face to `shell.remove` or `seat`, a tangent edge to `fillet` or `chamfer`, a selector that makes no face |
| MEL-C034 | A placement that cannot be built exactly or does not hold: `attach` with `move`, `attach` or `seat` without quarter turns, a seat whose faces are not coplanar and opposed |
| MEL-C035 | An assembly with geometry of its own, or a part or design that imports an assembly |
| MEL-R011 | More than 100,000,000 leaf placements in a model, or an array of more than 1,000,000 elements |
| MEL-R012 | A worker went over its memory cap |

MEL-C030 (cycle), MEL-R009 (depth), MEL-C031 (unknown export) and MEL-C028/C029 (imports) keep their 0.4 meanings
for assemblies.

## 11. Gates

**R4** (guarantees plan): every selector of every step kind in the corpus gets the kind an exact check on the built
B-rep confirms, 0 mismatches; at least 20 seeded wrong-kind requests (**proposed**) refused at compile time that 0.4
sends to the kernel; MEL-X002 failures on the frozen M3 corpus measured before and after.

**U3** (scale plan): at least 10 positive and 10 negative fixtures per new construct (**proposed**), including a
placement on an unknown face, a face of the wrong kind, an assembly cycle and depth 65; the bolt field (1,000,000
identical bolts on a grid, known clearance); the mixed assembly (10,000 distinct parts, 1,000,000 placements) and a
10,000,000-step model of 100,000 parts; brute-force samples of 10,000 placements. Criteria as the plan states them:
negatives refused with code and span and no partial record; the bolt's build and certificate queries run exactly
once; placement data at most 150 bytes per instance; indexed clearance equals all-pairs on every sample; clearance on
the bolt field within 5 minutes on 16 cores; front end on the mixed assembly within 60 s cold and 200 ms for a
one-step edit that keeps its unit's interface; the delivered STEP holds one bolt definition, re-reads with 1,000,000
instances and matches within 1e-6 mm; no worker over the memory cap and a seeded over-cap part refused with MEL-R012;
MEL 0.1 to 0.4 byte-identical.

## 12. As built (U3)

Choices the implementation made where the sections above leave room, recorded with the U3 gate
([U3.md](evidence/mel-scale/U3.md)).

- **Orientation numbers.** The 24 rotation matrices of the quarter turns, each a signed permutation with
  determinant 1, sorted by their rows in descending order; number 0 is the identity. The compiler
  (`engineering/language/assembly.py`) and the rechecker (`mirum_recheck/sweep.py`) build the list independently
  and a test checks they are equal.
- **Diagnostics.** An unknown placement named by `attach`, `seat` or an export is MEL-C031, as section 4 says; a
  point named where a face is wanted, or a face where a point is wanted, is MEL-C033; naming an array where one
  placement is wanted, an item out of order, a check operator other than `>=` and a check with more than two
  subjects are MEL-C035; an unknown check subject is MEL-C006 (an undefined name); a count, ring or limit out of
  range is MEL-C012; a limit that is not a length is MEL-C010. The rechecker refuses each at the same code.
- **The spatial index** (`engineering/program/spatial.py`) is implicit: each assembly's items get one binary
  hierarchy in the assembly's own frame (sorted by box centre, split at the median of the longest extent), built
  once however often the assembly is placed; an array is split by its index ranges, a grid's range box is computed
  from its rows without visiting elements. A whole grid array's pairs come from its lattice: element e and e + o
  are a candidate pair exactly when the element box and the box moved by o's offset meet, so each offset is one
  pose class covering prod(n_k - |o_k|) pairs.
- **Pose classes** are keyed by both parts' content hashes and the exact relative transform, in the canonical
  direction (the smaller of the two keys); a pair with a transform that is not exact (a ring of 30 degree steps) is
  its own class, keyed by its two paths in order. The certificate lists every class with its pair count.
- **Building.** Each distinct part is built once in the construct worker and certified once; the measure worker
  reads each part's delivered STEP (it does not rebuild it) and takes one BRepExtrema distance per pose class,
  and a common volume for pairs at distance 0.
- **STEP.** OCCT's XCAF writer writes one instance per item; each further array element's instance entities are
  written by copy with its own placement, and directions are shared. The delivered verifier parses the whole file
  with OCCT's STEP reader and walks OCCT's typed entities (every CONTEXT_DEPENDENT_SHAPE_REPRESENTATION, its
  transform and the products it joins) from the root to every placed part, comparing each placement with the
  record within 1e-6 mm. OCCT's B-rep transfer (TransferRoots) is quadratic in the instances of one shared
  definition (each instance searches every other user of the definition), so it also runs on every file of at most
  10,000 instances, where it must give the same solids at the same placements.
- **Placement data per instance** is measured on the record: each place or array entry's canonical JSON bytes
  divided by the instances it places (1 for a place, its element count for an array).
- **Memory cap.** A worker's data segment is capped with RLIMIT_DATA at 4 GiB; a memory failure is MEL-R012 and the
  request's files are removed.
