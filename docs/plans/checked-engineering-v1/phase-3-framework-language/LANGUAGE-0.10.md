# Reverie 0.10 specification: threads, tilts, free curves and motions that hang together

Status: 2026-12-31, written before any code. Extension: .mir.

Reverie 0.10 adds what a complete machine needs and [0.5](LANGUAGE-0.5.md) and [0.7](LANGUAGE-0.7.md) cannot draw. Each addition answers one
part of an engine that could not be drawn, or could only be faked:

| Could not be drawn | Why | Added |
|---|---|---|
| A screw thread, a spring | nothing goes round and along at once | `coil` |
| A valve that leans in its head, a plug at an angle | sketches lie on XY, YZ or XZ, and no step turns a solid | `move` |
| A cam, an aerofoil blade | an outline is lines and arcs, and its solver costs the cube of its points | sketch entries `curve` and `loop` |
| An intake runner, a fuel line | a sweep path lies in one plane | `pipe` |
| A block with 300 holes, a ring of rows of holes | 256 copies in a file, and no pattern of a pattern | `group`, patterns of sets, 1,000 copies |
| A crank that drives its rods, pistons, cams and valves | `check moves` turns one joint while all others stand still | joints that `follow` another |

`"0.1"` to `"0.9"` files keep their front ends, records and diagnostics byte for byte.

## 1. Version selection

`language mirum "0.10";` selects the 0.10 front end. A 0.10 file is a `design`, a `part` or an `assembly`. A `solid` stays at 0.7, a board at 0.6, a device
at 0.8 and a chip at 0.9 (**MEL-C040**). The words are those of 0.7. The new steps are step kinds, as `extrude` is, so they stay free as names.

Everything of 0.5 (typed faces, components, imports) and of 0.7 (joints) holds, unless a section below says otherwise. A text without anything
new means the same shape in 0.10 as in 0.5. An assembly of any version may place units of any version.

## 2. Turning and moving a solid

```
move leaning { target = guide; turn = [["Z", 9.5 deg]]; by = [12 mm, 0 mm, 40 mm]; }
```

| Field | Value |
|---|---|
| `target` | a solid or a solid set; it is moved into this step, as by any step that changes it |
| `turn` | a list of 0 to 3 rotations `[axis, angle]` about world axes through the origin, applied in order. `[]` turns nothing |
| `by` | three lengths, applied after the turns |

- The result has every selector of its target, moved with it. A planar face keeps its exact plane only when every turn is a quarter turn
  (LANGUAGE-0.5.md section 2.3). Otherwise it is planar without an exact plane, and a seat on it is refused.
- A move that changes nothing (no turn that is not a multiple of 360 deg, and no way) is refused (**MEL-C012**).
- After the build the volume equals the target's to 1e-9 of it, or to 1e-5 where splines bound it. Otherwise MEL-X002.
- 100 work units for each solid.

## 3. Going round and along: `coil`

```
sketch tooth { plane = "XZ"; offset = 0 mm; profile = [["start", 3.32 mm, 0.0 mm], ["line", "u", 4 mm, "v", 0.4 mm], ["line", "vertical", "dv", 0.16 mm], ["line", "u", 3.32 mm, "v", 0.95 mm], ["close"]]; }
coil thread { profile = tooth; axis = "Z"; pitch = 1 mm; turns = 12; hand = "right"; }
```

| Field | Value |
|---|---|
| `profile` | a closed sketch in a plane that holds the axis, with all of it on one side of the axis and none of it on it |
| `axis` | `"X"`, `"Y"` or `"Z"`, through the origin |
| `pitch` | the way along the axis in one turn, > 0 |
| `turns` | a number > 0 and at most 200 |
| `hand` | `"right"` or `"left"` |

The profile stays in the half plane that holds the axis. That half plane turns about the axis and moves along it, in the positive direction of the axis. A right-hand coil
turns against the clock when the axis points at you. So every cut that holds the axis shows the profile as drawn: a thread's
profile is written as thread tables give it.

- With more than one turn, the profile is lower than the pitch (its extent along the axis), or neighbouring turns would run into each other (**MEL-C017**). Equal is refused too.
- Selectors: `start_cap` and `end_cap`, planar.
- The volume is `area x 2 pi x centroid radius x turns`. The kernel's result has to agree to 1e-3 of it. Otherwise MEL-X002.
- 1,000 work units and 500 for each turn or part of one.

## 4. A tube along a way in space: `pipe`

```
pipe line { points = [[0 mm, 0 mm, 0 mm], [0 mm, 0 mm, 40 mm], [60 mm, 25 mm, 80 mm]]; bend = 16 mm; radius = 5 mm; hole = 4 mm; }
```

| Field | Value |
|---|---|
| `points` | 2 to 100 points; the way goes straight from each to the next |
| `bend` | the radius of the round bend at every inner point, on the centre line; > `radius` |
| `radius` | the outer radius |
| `hole` | the radius of the hole, 0 mm for a rod, < `radius` |

- Two points that follow each other differ. A corner turns by less than 179.9 deg, and its bend has to fit in the straight pieces on both sides:
  the pieces that the bends of one straight use up are at most its length (**MEL-C017**). A corner that turns less than 0.001 deg is no corner and gets no bend.
- Selectors: `start_cap` and `end_cap`, planar.
- The volume is the ring area times the length of the centre line. The kernel's result has to agree to 1e-6 of it. Otherwise MEL-X002.
- 1,000 work units and 100 for each point.

## 5. Several solids as one: `group`, and patterns of sets

```
group holes { solids = [studs, dowels, oil_feed]; }
boolean drilled { operation = "subtract"; target = casting; tool = holes; }
```

- `solids` lists 2 or more solids or solid sets, each once. The result is a solid set and holds all of them. They may touch or overlap.
- A `pattern` takes a solid set too: every copy is a copy of the whole set.
- A set holds at most 1,000 solids, a pattern makes 2 to 1,000 copies, and all patterns of a file make at most 1,000 solids (**MEL-R002**). A pattern costs 1,000 work
  units for each solid that it makes, as before. A group costs 10 for each solid.
- A `boolean` in 0.10 takes all solids of a set in one operation, whether they overlap or not.
- A `boolean` in 0.10 that changes nothing is refused by the worker (**MEL-X002**): a cut that takes nothing away, or a union that adds nothing, means that something is in the wrong
  place. An error of a kernel that hands back its input is caught by the same rule.
- The worker does not take the kernel's word for a `boolean`. It probes every face of the result 0.0002 mm to either side, and every face of the operands, and asks the operands
  themselves whether that point has to lie inside. On a wrong face it asks the kernel again with a margin of 0.00001 mm within which it takes bodies as touching (it can miss that two bodies meet where an edge of one runs along a face of the other), and then takes the tools again, in rounds of tools that do not meet, then one after the other, then in the
  other order. A body that is still wrong is refused (**MEL-X002**, with the place). The kernel does give closed, valid and wrong bodies when tools run through each other.
- A polar pattern goes round at most once: count x step <= 360 deg, with 1e-9 deg of slack, so that `360 deg / 7` can be written.

## 6. Free curves in a sketch

```
sketch lobe { plane = "XY"; offset = 0 mm; profile = [["loop", [17 mm, 0 mm], [16.99 mm, 0.6 mm], ...]]; }
sketch vane { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["curve", [5 mm, 1.2 mm], [12 mm, 1.6 mm], [30 mm, 0 mm]], ["line", "horizontal", "u", 0 mm], ["close"]]; }
```

- `["curve", [u, v], ...]` in a path goes on from the point before it through the given points, 2 to 255 of them, on a cubic spline whose slope and curvature do not jump. Its last point is the
  point from which the path goes on.
- `["loop", [u, v], ...]` with 4 to 255 points is a closed spline and the only entry of its profile. Its slope and curvature do not jump at its first point either. The first point
  is not given again at the end.
- The points are lengths from the origin of the sketch. They do not go through the solver: a curve costs 10 work units for each point, and only its last point counts
  as a point of the path.
- Points that follow each other differ, and the straight lines through the points cross neither each other nor a line of the path (MEL-C016).
- The side face of a curve is of kind `freeform`, and its edges at the caps are of curve kind `spline`. An edge between a curve and its neighbour cannot be shown to be a corner, so it cannot be rounded or bevelled
  (MEL-C033). A loop has no `side_edge`, as a circle has none.
- `extrude`, `revolve`, `sweep` (as profile), `coil` and `loft` take such profiles. A sweep's path is of lines and arcs. A `fair` loft takes outlines of lines and arcs (MEL-C017).

## 7. Joints that follow

```
joint crank_turns = hinge { moves = [crank]; axis = "Z"; through = [0 mm, 0 mm, 0 mm]; from = 0 deg; to = 720 deg; }
joint cam_turns = hinge { moves = [cam]; axis = "Z"; through = [20 mm, 180 mm, 0 mm]; follows = crank_turns; ratio = 0.5; }
joint piston_goes = slide { moves = [piston]; axis = [0, 1, 0]; follows = crank_turns; crank = [25.3425 mm, 106.617 mm, 0 deg]; }
joint rod_swings = hinge { moves = [rod]; axis = "Z"; through = piston.pin; on = piston; follows = crank_turns; crank = [25.3425 mm, 106.617 mm, 0 deg]; }
joint valve_goes = slide { moves = [valve]; axis = [0.165, 0.986, 0]; follows = crank_turns; table = intake_lift; }
check moves(crank_turns);
```

A joint with `follows = <joint>;` has no `from`, `to` or `at`: its value comes from the joint that it follows (its driver), by exactly one law:

| Law | Value of the joint when its driver is at `x` |
|---|---|
| `ratio = k;` | `k x`. `k` is a number when both are hinges or both slides, a length per degree when a slide follows a hinge, an angle per mm the other way round |
| `crank = [r, l, p];` | the driver is a hinge. With `a = x + p`: a slide goes `r cos a + sqrt(l^2 - r^2 sin^2 a) - r - l`, the way of a piston from its top; a hinge turns by `asin(r sin a / l)`, the swing of its rod. `0 < r < l` |
| `table = [[x, y], ...];` | on straight lines between the points, 2 to 256 of them, `x` rising. Before the first and after the last point it starts again from the other end when the first and the last `y` are the same, with a period of `x_last - x_first`. When they differ, the driver has to stay within the table |

- `start = <value>;` may stand with any law and is added to it. The value of a law is always counted from where the parts are placed.
- The driver may follow another joint. A ring is refused (**MEL-C041**). It does not have to be the joint that it rides on.
- A hinge that others follow may go round more than once: `from` and `to` are at most 7,200 deg apart when it is a driver.
- `axis` may be a direction, three plain numbers that are not all zero, of any length. The direction is their quotient by its length. In 0.10 this holds for every hinge and slide.
- `at` of the driver puts every follower where its law says.
- At most 512 joints in an assembly. They cost 10 work units each, and a table 1 for each point.

`check moves(j);` for a joint that others follow moves all of them together, over the whole way of `j`. It asks that no two parts whose places to each
other change share room anywhere on the way. A pair that keeps its place to each other (two parts of the crank) is not asked. A joint that follows cannot be named in `check moves` (**MEL-C041**): name its driver. A check with a driver takes one joint.

### How the way is measured

- Each joint has a largest speed over each stretch of the way, taken from its law: `|k|`; for a crank the largest of its derivative over the stretch; for a table the steepest of its lines there.
  The speed of a moving part is bounded by the sum over the chain of joints that it rides on: for a slide its speed, for a hinge its speed in radians times the largest distance of the part from the hinge line anywhere in the stretch.
- Where two parts are `d` apart, they cannot meet before the driver has gone by `d / (v_a + v_b)`. The next place is there, and never further than 5 deg or 5 mm of the driver (**proposed**).
- Everything else is as in 0.7: closer than 0.1 mm the common volume is measured, and the next place is at 0.1 mm of way between the parts; a collision is narrowed to 0.01 mm.
- Two pairs of the same two parts that do the same to each other are measured once. They are the same when the place of one to the other is the same to 1e-9 at the start and all laws, axes and lines between them are the
  same, shifted by the same way of the driver or not.
- A check that is cut short by its time or by the 200,000 measurements says `not_evaluated`, with how far it came.

**The fast measure.** When the Morpheus kernel is there, it may stand in for the exact kernel where parts are far enough apart. It measures the distance of two triangle meshes. A mesh is made with
a bound `e` on how far it is from the real surface, so the real distance is at least `d - e_a - e_b`. That is what counts as the distance. A pair is given to the exact kernel wherever
this is below 0.1 mm. So the fast measure can never call something free that is not. The result says how many places each of the two measured.

## 8. Records, certificates and the rechecker

- A design or a part has the record `mirum_program_ir_v0_2` with `language_version` `"0.10"`, `compiler_version` `mirum_mel_compiler_v0_10` and `registry_version`
  `mirum_operation_registry_v0_11`. That registry is v0_9 with `construct.move`, `construct.coil`, `construct.pipe`, `construct.group` and new versions of
  `construct.sketch`, `construct.pattern` and `construct.boolean`, all at operation version `0.10.0`. All other steps keep `0.2.0`.
- An assembly has the record `mirum_assembly_ir_v0_3`: the 0.7 record, with `axis` a name or three numbers as decimal text, and `follows`, `law` and `start` for a joint that follows.
- The rechecker derives all of it again with code of its own. For a check with a driver it goes over the places as in 0.7 and computes the speeds itself.
- New obligations: `<coil>.pitch`, `<coil>.turns`, `<pipe>.radius`, `<pipe>.bend` > 0 and `<pipe>.hole` >= 0; `int[2,1000]` for a pattern's count and `once:<n>` for its step.

### Measuring free curves

The kernel's adaptive volume integral takes every face for one smooth piece. Along a spline of many pieces it is wrong and does not notice: a cam through 96 points
comes out 4.4 % too small, with a reported error of 1e-16. Bodies with such a spline are therefore measured by the integral that goes piece by piece, whose
result is right to 1e-6 of the volume. This holds for bodies of every version, because a wrong weight helps nobody. Bodies without such a spline are measured as before, to the last bit.

## 9. Caps

Those of 0.5, except: 1,000 pattern copies (section 5), 512 joints (section 7), and what follows. A crankshaft with its oil holes and threads has more than
10,000 tokens, and a cylinder head with its ports, jackets and 150 holes several times that.

| Cap | 0.2 to 0.9 | 0.10 |
|---|---|---|
| Source | 64 KB | 1 MB |
| Tokens | 10,000 | 200,000 |
| Elements of a list | 256 | 2,000 |
| Work units | 1,000,000 | 10,000,000 |
| Compile deadline | 2 s | 20 s |

- A sketch costs `10 + 10p + (2m)^3` work units, with `p` its points and `m` the points whose own entry does not give both of their coordinates. Only those make work for the solver: an outline of
  40 points that all stand at given coordinates cost 512,000 units before and costs 410 now.
- The caps are those of the version that the first line names, so a file of another version is refused where it was before.

## 10. Gates

- At least 10 right and 10 wrong examples for each of `move`, `coil`, `pipe`, `group`, `curve`, `loop` and `follows`, frozen before the first scored run. Every wrong one is refused with the code and at the place that it was written for.
  `format(parse(x))` keeps every record, and the rechecker gets every record again.
- 200 random coils, 200 random pipes and 200 random moves: volume and centre as the closed forms have them.
- Loops through points of circles and ellipses: the area is right to the order that a cubic spline gives.
- 200 random boxes and holes, cut one by one and as a group: the same volume to 1e-9.
- 100 random crank drives of boxes and pins whose first contact is known by calculation: found within 0.1 mm of way, none missed, none reported where there is none.
- The 11 trial parts of the engine that led to this version: each builds as the shape that it stands for.
- Files of 0.1 to 0.9: every record, diagnostic and format byte for byte as before.
