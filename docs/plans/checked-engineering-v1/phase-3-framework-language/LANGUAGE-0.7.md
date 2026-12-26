# Reverie 0.7 specification: joints and bought parts

Status: 2026-12-26, written before any code. Joints and solids are built. Design: [2026-12-26-finish-assemblies.md](../../2026-12-26-finish-assemblies.md), stages B
and E. Numbers marked **proposed** can move until the gates of section 9 have run. Extension: .mir.

Reverie 0.7 adds two things to [0.5](LANGUAGE-0.5.md): **joints**, so that parts of an assembly turn and slide and their whole way is
checked, and **solids**, so that a part someone else made goes in from its STEP file. `"0.1"` to `"0.6"` files keep their
front ends, records and diagnostics byte for byte.

## 1. Version selection

`language mirum "0.7";` selects the 0.7 front end. A 0.7 file is an `assembly` or a `solid`, and nothing else: nothing changed for
a `design` or a `part`, so those stay at 0.5, and boards stay at 0.6 (**MEL-C040**, **proposed**). Keywords: the 0.5 keywords plus
`joint` and `solid`. A 0.7 assembly without a joint means exactly what the same text means in 0.5.

```
language mirum "0.7";
assembly lamp {
  use part case = sha256:3f5a...;
  use part lid = sha256:9c01...;
  use part tray = sha256:77de...;
  place body = case;
  place cover = lid { attach = [barrel, body.hinge_line]; }
  place battery = tray { attach = [back, body.slot]; }
  joint lid_hinge = hinge { moves = [cover]; axis = "X"; through = body.hinge_line; from = 0 deg; to = 110 deg; }
  joint drawer = slide { moves = [battery]; axis = "Y"; from = -60 mm; to = 0 mm; }
  check no_interference;
  check moves(lid_hinge, drawer);
}
```

## 2. Joints

`joint <name> = hinge { fields }` and `joint <name> = slide { fields }` stand after the `place` and `array` items and before the exports.

| Field | hinge | slide |
|---|---|---|
| `moves` | one or more names of `place` or `array` items above it | the same |
| `axis` | `"X"`, `"Y"` or `"Z"` of the assembly | the same |
| `through` | a point on the hinge line: `placement.point`, or three lengths | not allowed |
| `from`, `to` | angles, `from` < `to`, at most 360 deg apart, each from -360 to 360 deg | lengths, `from` < `to`, each from -10,000 to 10,000 mm (**proposed**) |
| `at` | the angle that is built, saved and drawn. Without it 0 deg, or the end nearest to 0 when 0 is not in the range | the same, a length |
| `on` | a `place` item: the joint rides on whatever moves that | the same |

- **Zero is where the parts are placed.** `place` and `attach` say where a part is at 0, and `from`, `to` and `at` count from there. A positive
  angle turns against the clock when the axis points at you, as `turn` does.
- **What moves along.** Whatever is attached to a moving item (`attach` or `seat`), directly or through others, moves with it, unless a joint
  of its own names it. An item belongs to one joint at most, and a joint that moves nothing is refused.
- **Joints on joints.** A joint rides on the joint that moves its `on` placement, or without `on` the placement that its `through` names.
  The axis and the line are where they are with every joint at 0. A drawer in a door says `on = door;`. When something that a joint names is attached
  to an item of another joint, it has to ride on that joint, because otherwise the first joint would pull the two apart (MEL-C041).
- **Exactness.** The line, the range and `at` are exact decimals. A position is exact when every angle on the way to it is a quarter turn,
  and a floating-point rotation otherwise, as `turn` in 0.5.
- An export of an item that a joint moves is refused (MEL-C041), because its place depends on `at`. A joint inside a placed assembly
  stays at its `at` there. Its way is checked in its own assembly.
- At most 32 joints in an assembly (**proposed**), each 10 work units.

`place`, `array`, checks and the STEP file all use the position of every joint at its `at`. STEP has no joints that other programs read, so
the file holds that one position.

## 3. The check

`check moves(a);` holds when, with every other joint at its `at`, no part that `a` moves shares room with any part that it does not
move, on the whole way from `from` to `to`. `check moves(a, b, ...);` takes 2 to 6 joints (**proposed**). It asks the same of each of them, and also of
every combination of their ends.

- Sharing room is a common volume above 1e-6 mm3, as `no_interference` has it. Touching is allowed.
- **What is proven.** A pair that never comes closer than 0.1 mm (**proposed**) is proven free on the whole way, with nothing left out between the places that were
  measured. A pair that comes closer, such as a pin in its hole, is measured for common volume at places so near to each other that
  no point of either part moves more than 0.1 mm between two of them where the parts can meet. So a collision that is less deep or less long than that can be missed there.
  The result says for each check which of the two it was.
- **What is not said.** Two joints that move at the same time are not covered, only their ends. Nor are forces, bending and play.

## 4. How the way is measured

For one pair, a part A that stands and a part B that moves:

1. **Only where they can meet.** Turning keeps the distance of a point from the hinge line and its place along the line. So
   when the ranges of A and B of either do not overlap, the pair can never meet. For a slide the same goes for the box that B sweeps.
2. **Steps from the distance.** Let `d` be the distance now. A point of B can only reach A at a radius that A has too, so it moves at most
   `r` per radian, with `r` the smaller of the largest radii of A and B. So nothing meets before the joint has moved by `d / r` (for a slide by `d`), and
   the next place to measure is there. No sampling can miss anything thin in between.
3. **Close by.** Where `d` is below 0.1 mm, the common volume is measured too, and the next place is `0.1 mm / r` further.
4. **A collision** is narrowed down by halving to 0.01 mm of way (**proposed**), and its end is found to within 1 mm of way (**proposed**).

Where the boxes of the two parts are more than 1 mm apart, the gap between the boxes stands for the distance, because no distance is smaller. The largest radius of a part is taken from the corners of its box, so it is never too small. A check that needs more than 200,000 measurements (**proposed**) or more
than its time says `not_evaluated`, never `passed`.

## 5. Records, certificates and the rechecker

- **Record** `mirum_assembly_ir_v0_2` (**proposed**) for 0.7 assemblies: the 0.5 record and `joints`, each with its name, kind, axis, line, range, `at`, the joint that it
  rides on, and every item that it moves, in the order of the source. The compiler version is `mirum_mel_compiler_v0_7`.
- **Certificate.** Each check has its verdict, and for every pair that can meet the places that were measured, with distance and common volume, and the
  radius that was used.
- **The rechecker** derives the record again from the source map. It works out the moving items, the radii and the pairs that can meet from the
  measured boxes with code of its own, and goes over the places of each pair: the first is `from`, the last is `to`, and no step is longer than section 4 allows. It
  recomputes each verdict from that. The kernel's distances and volumes are trusted, as in 0.5.

## 6. Solids

```
language mirum "0.7";
solid motor
  export shaft = [0 mm, 0 mm, 48 mm];
  export mount_1 = [15.5 mm, 15.5 mm, 40 mm];
{
  file = sha256:be11...;    // the STEP file, by what is in it
  maker = "Some maker";
  number = "17HS4401";
}
```

- `file` is required and names a STEP file by its content hash, as imports do. `maker` and `number` are optional text of at most 200 characters.
  Lets of plain values are allowed. Nothing else is: a solid has no steps (MEL-C042, **proposed**).
- `file` takes a content hash and nothing else (MEL-C042): no path and no URL, as for imports. A solid imports nothing, and a part or a design cannot import one
  (MEL-C032), because a shape from a file has no steps to go on from.
- Its exports are points. Faces and edges of a file have no names that stay, so they cannot be exported (MEL-C042).
- An assembly imports it with `use part`. It is placed, attached and repeated like a part, and is one leaf whatever number of bodies the file has. What
  those bodies do to each other is not judged.
- The record `mirum_solid_ir_v0_1` (**proposed**) holds the name, the file's hash, the points, maker and number. Its certificate says what was measured in the file (bodies, box, volume,
  whether every body is closed and valid) and has at most level L1, because nothing states what the part should be.
- A file without a solid body, with an open or a broken one, or over the limits of the reader is refused by the worker with **MEL-X007** (**proposed**).
  A surface beside the bodies that closes none is a refusal too, because leaving it out would change the shape without a word. Curves and points are left out.
  The limits (**proposed**): 50 MB, 500 bodies, 50,000 faces, 100 m from the origin of the file.
- Its certificate is `mirum_solid_certificate_v0_1` (**proposed**). The rechecker derives the record again and compares the certificate with it and with what the worker
  measured. The worker compares the hash of the file before it opens it.
- The distance and the shared volume of a solid with several bodies are taken body by body: the smallest distance, and the sum of the shared volumes.

## 7. Caps

The caps of 0.5 hold.

## 8. Diagnostics (codes **proposed**)

| Code | Meaning |
|---|---|
| MEL-C040 | A 0.7 file that is no assembly and no solid |
| MEL-C041 | A joint that cannot be: neither hinge nor slide, a range the wrong way round, `at` outside it, an item in two joints, joints that ride on each other in a ring, something attached that would be pulled apart, an export of a moving item; or a `check moves` that names something else than 1 to 6 different joints |
| MEL-C042 | A solid with steps, without a file, with something else than a hash as its file, or with an export that is no point |
| MEL-X007 | The STEP file of a solid cannot be used |

Names that are not known, values of the wrong dimension, unknown, missing and doubled fields, and numbers out of range keep their codes
(MEL-C006, C010, C003, C004, C005, C012), and items out of order stay MEL-C035.

## 9. Gates

**Joints**
- At least 10 right and 10 wrong examples for each of `joint`, `hinge`, `slide` and `check moves`, frozen before the first scored run. Every wrong one is refused with the code
  and the place that it was written for, and with no partial record. `format(parse(x))` keeps every record.
- 500 random hinges and slides of boxes and round pins whose first contact is known by calculation: found within 0.1 mm of way, no collision deeper than that is
  missed, and none is reported where there is none.
- 20 cases made to fool sampling, with a fin of 0.3 mm in the way: all are found.
- The rechecker agrees on all of these, and refuses each of 10 certificates with one number changed.
- The lid of the ready-made laptop is checked over its whole way in at most 60 seconds on the computers of the pull request's checks.
- Files of 0.1 to 0.6: every record, diagnostic and format byte for byte as before.

**Solids**
- At least 10 right and 10 wrong examples for `solid`, frozen first.
- 30 STEP files written by the kernel in millimetres, inches and with parts inside parts: volume within 1e-9 and place within 1e-6 mm after saving and opening, at every quarter turn.
- 20 damaged or hostile files: each gives one plain sentence, inside the limits, with nothing half made.
- A part from steps and its own STEP file give the same answers in every overlap and movement check.
