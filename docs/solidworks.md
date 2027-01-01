# Rebuild a part in SolidWorks, with its steps

A STEP file opens in SolidWorks as one finished lump. A part that Mirum made from a Reverie design, such as the
`motor-housing`, also comes with `<name>-solidworks.swb`. This is a SolidWorks macro, in plain text, that makes the part
again step by step. The steps in the SolidWorks tree have the names and the order they have in Reverie.

**It works in real SolidWorks for the motor housing**, the one part tried there so far: all 19 steps came out with the
volume and the place they have in Mirum. [What is still open](#what-is-still-open) lists what no one has seen there yet.

- To use a script: [run it](#run-it), [what you get](#what-you-get), [what is not the same](#what-is-not-the-same),
  [when it says that something is wrong](#when-it-says-that-something-is-wrong).
- To know or change how it is made: [how a script is written](#how-a-script-is-written),
  [what was tested](#what-was-tested), [add a kind of step](#add-a-kind-of-step).

## Run it

You need SolidWorks 2017 or newer, on Windows.

1. In SolidWorks, open **Tools > Macro > Run**.
2. Choose `<name>-solidworks.swb` and press **Open**. The type next to the file name has to include `*.swb`.
3. Wait for the message that says how many steps were made. A part like the motor housing opens and draws itself.
4. Save the part. The macro does not save anything.

If SolidWorks will not open the file, choose **Tools > Macro > New**, give any name, delete what is there, paste the whole
text of the file and press F5. A file that was sent or downloaded may have become `.swb.txt`. Take the `.txt` off its name.

A part you save in the step editor (`mirum edit`) comes with its script too.

For a part you made before this existed, or a design file:

```bash
mirum solidworks path/to/the/part/folder
mirum solidworks my-part.mir --out some/folder
```

## What you get

| Reverie | SolidWorks |
|---|---|
| `sketch` | Sketch on Front, Top, Right or a plane at a distance from one, fully sized |
| `extrude`, `revolve`, `sweep`, `loft` | The boss of that kind, as a body of its own |
| `pattern` | Linear or circular pattern of bodies |
| `boolean` | Combine: add, subtract or common |
| `fillet`, `chamfer`, `shell` | The same |
| `let` sizes | Named sizes in **Tools > Equations**, which the steps follow |

To change a size, such as `wall`, open **Tools > Equations**, give it a new value and rebuild with **Ctrl+B**. Everything
that depended on `wall` in Reverie is tied to it. You can also edit any step as usual.

At each step that makes a body, the macro compares the volume and the centre of what SolidWorks made with what Mirum
measured. The message at the end names every step that differs or was not made.

## What is not the same

The macro says these things in its first lines, and `mirum solidworks` prints them.

- **The number of copies.** SolidWorks keeps a list of bodies in a Combine step. After you change how many copies a
  pattern makes, open the Combine step after it and pick the copies again.
- **Smooth lofts through three or more outlines** (`smooth` and `fair`). SolidWorks curves them in its own way, so the
  surface differs a little. Straight (`ruled`) ones become one loft for each stretch, joined.
- **An arc with its centre on a corner of the same outline.** That sketch is drawn in the right place without sizes.
- **Steps it cannot make yet.** The macro makes everything before such a step, stops there and says which step it was:
  - `move`, `coil`, `pipe` and `group`;
  - a sketch with a free curve (`curve` or `loop`);
  - a `pattern` of a set of bodies;
  - `intersect` with a pattern, because SolidWorks keeps only what all the copies share.

The macro does not repeat these, which hold for every design:

- A body that the design uses twice, with `copy`, gets a Move/Copy Body step.
- A place that is exactly 0 is lined up with the origin and has no size, so it stays at 0 when a size changes.
- Requirements (`require`) stay in Mirum.
- A design that uses components gets no script. Nor does a part that took longer than a minute to build, until you ask for
  one with `mirum solidworks`.
- An assembly has no script. SolidWorks opens its STEP file as an assembly, and each part in `parts/` can have its own.
- Only parts made from a Reverie design have steps. The rocket chamber, glider, equipment bay and dragsters do not.

## When it says that something is wrong

| The message | What it means | What to do |
|---|---|---|
| `SolidWorks did not open a new part` | There is no default part template | Set one in **Tools > Options > Default Templates** and run it again |
| `Stopped at step "x"` | That step could not be made, so it and the steps after it are missing | Read the reason after it, and the record below. The words after `while` say what the macro was doing |
| `Step "x" does not have the volume or the place that it has in Mirum` | The step was made and kept, but it is not the same | Look at that step before you use the part |
| `SolidWorks did not make the fillet "x"`, or chamfer or shell | That one step is missing, and the steps after it were made without it | Add it by hand |
| `The part is not in millimetres` | SolidWorks kept the units of its template | Choose a millimetre template and run it again |
| `The equations changed the part, so they were taken out` | The shape is right, but the sizes do not follow each other | Edit the steps by hand. The message names the first size that moved, and the record lists them all |
| `3 sizes do not follow the named sizes`, or `The size "x" was not added to the equations` | SolidWorks refused those equations and took the others | The record lists them. Change those sizes by hand |
| `The part holds 2 bodies` | The design itself leaves a body unused | Nothing. The message names the finished one |

**The record:** beside the macro there is a new file with the macro's name and `.txt` after it. It has the version of
SolidWorks, the units, and for each step that makes a body the volume and centre that SolidWorks got next to those of Mirum.

## How a script is written

Mirum does not ask ChatGPT for the script. It is worked out from the design by fixed rules, so the same design with the same
measurements always gives the same file.

### From the design to the file

1. **Compile.** Reverie turns the design into a list of steps with plain numbers.
2. **Measure.** Mirum builds the part once more and takes the volume and the centre of the body after each step.
3. **Read the formulas back.** The compiled steps hold only numbers, such as 51. The design says where a number came from:
   `bore_r + wall`. Mirum reads that from the design again.
4. **Write one call for each step**, in the order of the design, with its name, numbers, formulas and measurements.
5. **Put it together:** a few lines on how to run it, the routines that every script shares, the calls of this part, the
   named sizes, and the message at the end.

| File in `mirum_terminal/solidworks/` | What it does |
|---|---|
| `__init__.py` | Measures the steps and writes the calls, with one method for each kind of step |
| `formulas.py` | Turns the formulas of the design into SolidWorks equations |
| `runtime.bas` | The shared routines, in Basic, that make each feature and check it |

The file is plain ASCII text and names none of SolidWorks' own types, so it runs without anything installed.

### One step, from Reverie to SolidWorks

The holes for the bolts of the motor housing start as one body, `bolt_hole`:

```
let flange_thickness = 9 mm;

extrude bolt_hole {
  profile = bolt_outline;
  distance = flange_thickness;
}
```

In the script this is one line:

```vb
Extrude "bolt_hole", "bolt_outline", 9, """flange_thickness""", 346.36059, 77, 0, 4.5, 0.034636, 0.002207
```

| In the line | What it is |
|---|---|
| `"bolt_hole"` | The name that the feature gets |
| `"bolt_outline"` | The sketch to pull up |
| `9` | The depth in mm |
| `"""flange_thickness"""` | The formula behind that 9. It is empty when the design holds a plain number |
| `346.36059` | The volume that Mirum measured, in mm3 |
| `77, 0, 4.5` | The centre that Mirum measured, in mm |
| `0.034636, 0.002207` | How far off the volume (mm3) and the centre (mm) may be |

The routine `Extrude` in `runtime.bas` then selects the sketch, makes the feature, measures the new body, compares it, names
the feature `bolt_hole` and finds its depth, so that it can be tied to `flange_thickness` later. Every step that makes a
body works this way.

### Names

- A feature and its sketch have the names of their steps in Reverie.
- What SolidWorks needs on top gets a name that says what it is for: `fin_outline_plane`, `axis_z`, `post_copy`. An
  underscore is added when the design uses that name already.
- Front, Top and Right are found by the way they face, because their names depend on the language of SolidWorks. If it does
  not say which way they face, their order in a new part decides.
- A body has no lasting name in SolidWorks, where each step makes a new one. The script knows a body by its volume and the
  place of its centre.

### Sketches

- A sketch lies on Front, Top or Right, or on a new plane at the distance that the design gives.
- The corners are placed first, then lines and arcs between them, and the ends that meet are joined.
- Sides that are level or upright in the design's own formulas are kept so. Every corner that is still free gets its
  distance from the origin. So each place is set once: nothing is loose, and nothing is set twice.
- An arc gets one size more, for its centre, in the one direction in which the centre can still move.

### Sizes

Every size that a step needs goes to **Tools > Equations** under its own name, after the sizes that it needs itself. Then
each size of a feature is tied to its formula:

| In Reverie | In Tools > Equations |
|---|---|
| `let wall = 6 mm;` | `"wall" = 6` |
| `let outer_r = bore_r + wall;` | `"outer_r" = "bore_r" + "wall"` |
| `distance = body_length - flange_thickness - 8 mm;` in `fin` | `"D1@fin" = "body_length" - "flange_thickness" - 8` |

- A formula is used only when it gives the number that the compiler gave. If it does not, or if it is longer than 400
  characters, the plain number is written, and that size does not follow.
- A size that no step needs is left out.
- A name that equations use for something else, such as `pi`, gets an underscore.
- A place on the negative side has its formula turned round, because a size in SolidWorks is never negative.
- The equations go in last, when all the steps are there and checked. The part is then rebuilt and has to stay the same.
  If it does not, the macro takes them all out again and puts each size back.

### The check of each step

- **Volume:** within 0.01 % of Mirum's.
- **Centre:** within 0.0001 mm, plus 0.03 % of the size of the body (the side of a cube with the same volume).
- **Roundings, bevels and shells** may hardly show in the volume of a big part. So they also have to be within 5 % of what
  the step itself took away or added, or within 0.0002 % of the part when that is more. A rounding that did nothing is found
  that way.
- **Smooth lofts through three or more outlines** may be off by 2 % in volume and place, because SolidWorks curves them
  differently.
- **Not checked on their own:** a copied body, and the stretches of a `ruled` loft before they are joined. The steps
  after them are checked.

The help pages of SolidWorks leave open which way some features go. The script makes the feature one way and checks it. If
it does not fit, it takes the feature out and makes it the other way. If that does not fit either, it makes the first one
again, keeps it and names the step in the message. The check is what tells the two ways apart. A chamfer can be asked for in
three ways, which are tried in the same manner.

### Units and directions

- The calls are in millimetres and degrees. SolidWorks itself works in metres and radians, so the routines convert.
- Equations read a plain number in the units of the part, so the new part is set to millimetres, grams and seconds before
  anything is drawn. The macro reads the unit back, and tries four ways of setting it until one holds.
- X, Y and Z are the same in both. `XY` is the Front plane, `XZ` is Top and `YZ` is Right. On `XZ`, a positive offset goes
  towards negative Y, as it does in Reverie.

## What was tested

### In SolidWorks

The motor housing, in SOLIDWORKS Design Standard for Students 2027 SP0.0, on 2027-01-01. It has 19 steps: 6 sketches, 2
revolves, 4 extrudes, 2 circular patterns and 5 Combine steps.

| Run | What happened | What was changed |
|---|---|---|
| 1 | It stopped at the first axis: `Object variable or With block variable not set` | The macro asked a helper of SolidWorks, MathUtility, where the base planes are, and most likely got nothing back. It now does that sum itself |
| 2 | All 19 steps matched, but the equations were taken out | The new part was in inches, the unit of its template, and ignored the one setting that the macro made. So an equation most likely read 9 mm as 9 inches. The macro now sets the unit in four ways and reads it back |
| 3 | All 19 steps matched and the equations stayed in | Nothing. This is the script that Mirum writes now |

Three rules for the routines came out of this:

- **Do the sums in the script.** Ask SolidWorks only for what it alone knows.
- **Set what you rely on and read it back.** A setting that is not taken gives no error.
- **Say what you were doing.** Run 1 gave only the words of Basic. A stop now also says what the macro was busy with, and a
  failed equation names the size that moved.

### On the computers that test Mirum

SolidWorks does not run there. So the tests run every macro, line by line, on a stand-in for SolidWorks that is written from
its help pages: which arguments each call takes, what has to be selected, which way the planes face. Where a real run
showed something else, the stand-in now does what SolidWorks did: a new part is in inches, and the setting that run 2 relied
on is ignored.

On it, the ready-made parts and the Reverie sample designs come back with the same solid. The ready-made parts and made-up
ones follow a changed size the way Mirum itself would. Where the help pages leave a direction open, both are tried.

### What is still open

Only SolidWorks can show these:

- that the part follows when a size is changed in **Tools > Equations**. In run 3 the equations were taken and left the part
  as it was, but no one has reported changing one;
- the steps that the motor housing does not have: `fillet`, `chamfer`, `shell`, `sweep`, `loft`, a linear `pattern`,
  `intersect`, `copy`, a revolve of less than a full turn, and sketches with arcs or slanted sides;
- any version other than 2027;
- how long a large part takes.

## Add a kind of step

1. **Write the call.** In `_Writer` in `__init__.py`, add a method with the name of the step in the compiled design
   (`construct.coil` is `coil`). For a step that the macro stops at today, replace the `_stop` there. Ask for the body of an
   earlier step with `body()`, for a formula with `link()` and for the measurements with `fit()`. If later steps may round or
   open its edges and faces, keep them in `signatures`.
2. **Write the routine.** In `runtime.bas`, add a `Sub` in the shape of `Extrude`: `Begin`, select, make the feature, `Made`,
   `NewKeys`, `Fits`, `Finish`, and `Drive` for each of its sizes. Where the help page leaves a direction open, try both. Set
   `Doing` before a call that can fail. Use only ASCII, and give every `Sub` an argument, because SolidWorks runs the last
   one without.
3. **Teach the stand-in.** In `mirum_terminal/tests/pretend_solidworks.py`, add the SolidWorks call with every argument that
   its help page lists, and the shape it makes. Add that shape to `mimic` there too, which builds what Mirum would. In
   `test_solidworks_cad.py`, add the same shape with the CAD kernel.
4. **Test it.** Designs in `backend/tests/fixtures/mel_v0_2/steps/<kind>/pos_*.mir` are picked up by themselves and run
   with every direction both ways. `sweep` and `shell` are not, because they need real solids. For the CAD kernel, add the
   kind to the list in `test_edges_faces_and_curved_steps_come_back`. Add the step to
   `test_any_part_comes_back_and_follows_its_sizes` if it has sizes of its own.
5. **Run it in SolidWorks** on a part that has the step, and write down here what happened. The stand-in only knows what the
   help pages and earlier runs say.
