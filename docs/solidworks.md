# Rebuild a part in SolidWorks, with its steps

A STEP file opens in SolidWorks as one finished lump. A part that Mirum made from a Reverie design, such as the
`motor-housing`, also comes with `<name>-solidworks.swb`. This is a SolidWorks macro, in plain text, that makes the part
again step by step. The steps in the SolidWorks tree have the names and the order they have in Reverie.

**It works in real SolidWorks for the motor housing:** all 19 steps came out with the volume and the place they have in
Mirum. So did 15 of 16 parts of an engine, and 6 of the first 7 of the whole one. The other two were right as well: one
limit was too tight, and one measurement of SolidWorks too rough.
[What is still open](#what-is-still-open) lists what no one has seen there yet.

- To use a script: [run it](#run-it), [many parts at once](#many-parts-at-once-and-how-they-go-together),
  [what you get](#what-you-get), [what is not the same](#what-is-not-the-same),
  [when it says that something is wrong](#when-it-says-that-something-is-wrong).
- To know or change how it is made: [how a script is written](#how-a-script-is-written),
  [what was tested](#what-was-tested), [add a kind of step](#add-a-kind-of-step).

## Run it

You need SolidWorks 2017 or newer, on Windows.

1. In SolidWorks, open **Tools > Macro > Run**.
2. Choose `<name>-solidworks.swb` and press **Open**. The type next to the file name has to include `*.swb`.
3. Wait for the message that says how many steps were made. A part like the motor housing opens and draws itself.
4. Save the part. The macro does not save anything.

If SolidWorks will not open the file, choose **Tools > Macro > New**, give any name, delete what is there, paste the
whole text of the file and press F5. A file that was sent or downloaded may have become `.swb.txt`. Take the `.txt`
off its name.

A part you save in the step editor (`mirum edit`) comes with its script too.

For a part you made before this existed, or a design file:

```bash
mirum solidworks path/to/the/part/folder
mirum solidworks my-part.mir --out some/folder
```

## Many parts at once, and how they go together

An [engine drawn with every part](engines/complete.md) has hundreds of parts and thousands of pieces. It gets one
macro and a folder of steps, and the macro makes each part, saves it, and puts all pieces in their places:

```bash
mirum solidworks path/to/engine.json --out some/folder
```

`engine.json` is what [`mirum engine`](engines/engine.md) saved; its folder will do too. Mirum proves the engine again, draws
every part, and builds each once to know what every step should measure. That takes about as long as building the engine,
so `--cores` says how many parts at once. The new folder has the macro, called after the engine (`W12.swb`), the steps, and
`sizes.json`.

- **`sizes.json` holds every size the parts were drawn from.** `mirum solidworks sizes.json` makes the very same engine
  again. `engine.json` does not promise that: Mirum sizes the shafts, rods and pistons anew, and a later version that knows
  more of the gas in a cylinder can come to other sizes.
- It draws engines with three banks on one shaft, and says so of any other. `mirum engine` cannot be asked for three banks.
  It finds them by chance, or they are put into `engine.json` by hand (`"spokes": 3` and a `"gap"` in degrees) and judged
  again with `mirum engine`.
- From Python, for a tree of your own: `engine.whole(tree, 'NAME', engine.measure(tree)).write(Path('NAME'))`, with `engine`
  from `mirum_terminal.solidworks`.

To run it:

1. Keep the macro and the folder `steps` together, on a disk of your own computer.
2. In SolidWorks, choose **Window > Close All**. SolidWorks cannot have two files of one name open.
3. Run the macro with **Tools > Macro > Run** and press **OK** on the first message. The bar at the bottom of the window
   shows which part it is making.
4. The parts and assemblies go to a new folder `SolidWorks` beside the macro. The whole engine is left open at the end.

- **The first few parts** have every kind of step between them. If one of those does not come out right, it asks
  whether to stop there. After that the quick parts come before the long ones, and the assemblies last.
- **To stop it**, close SolidWorks. **Running it again goes on where it was:** parts that are done are not made again.
  A part is left out and named when SolidWorks stopped in it three times without getting any further.
- **A part of a hundred steps or more is saved on the way**, in a folder `partway` that goes away again. When SolidWorks
  closes, the next run opens what was saved last and goes on from there. Do not open what SolidWorks offers to recover.
- **After two hundred new parts it stops and asks for a fresh SolidWorks.** SolidWorks does not clear away all of every
  file that it closes, and it once closed by itself after 150. Close it, open it again and run the macro again. It asks
  sooner when SolidWorks holds more than 8,000 of the 10,000 handles that Windows lets one program have.
- **A step that fails** costs what is made from it and no more. The message at the end names the part and the step.
- **The last message** says how many parts came out like in Mirum and how many pieces are in place. `report.txt` has
  the same, with the numbers of every part that differs, the time each part took, and what SolidWorks itself warns
  about.
- Each piece is fixed in its place, without mates. A part that is used many times is one file.
- There are no named sizes in these parts, because the design files of an engine hold plain numbers. Each feature has its
  own size to edit.

## What you get

| Reverie | SolidWorks |
|---|---|
| `sketch` | Sketch on Front, Top, Right or a plane at a distance from one, fully sized |
| `extrude`, `revolve`, `sweep`, `loft` | The boss of that kind, as a body of its own |
| `pattern` | Linear or circular pattern of bodies |
| `move` | Move/Copy Body, one for each turn and one for the way |
| `coil` | A helix and a sweep along it |
| `pipe` | A 3D sketch and a round sweep along it; for a hollow one a second sweep, taken out |
| `group` | No step of its own. What uses the group uses all its bodies |
| `curve`, `loop` | A spline in the sketch, which is fixed in place |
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
- **Cuts that only just touch.** Two holes that meet along a line, or a hole as wide as the rounding it runs into, leave a
  wall of no thickness. Mirum's kernel keeps such a body and SolidWorks refuses the whole cut. So one of the two is moved
  by 0.02 mm, as a step of its own, and the script says which (`touch.py`). When SolidWorks refuses a cut that the script
  does not know of, the macro tries the six ways itself and names it in the report.
- **Smooth lofts through three or more outlines** (`smooth` and `fair`). SolidWorks curves them in its own way, so the
  surface differs a little, by up to 0.06 % of the volume where it was measured. Straight (`ruled`) ones become one
  loft for each stretch, joined.
- **An arc with its centre on a corner of the same outline.** That sketch is drawn in the right place without sizes.
- **A sketch with a free curve or more than 30 sides** is drawn in the right place and fixed there, without sizes. The
  curve is a spline through so many points of Mirum's own that no more than 0.0005 mm, plus a hundred-thousandth of
  its size, is between them.
- **One kind of step it cannot make yet:** `intersect` with a pattern or a group, because SolidWorks keeps only what
  all the copies share. The macro makes everything before it, stops there and says so.

The macro does not repeat these, which hold for every design:

- A body that the design uses twice, with `copy`, gets a Move/Copy Body step.
- A place that is exactly 0 is lined up with the origin and has no size, so it stays at 0 when a size changes.
- Requirements (`require`) stay in Mirum.
- A design that uses components gets no script. Nor does a part that took longer than a minute to build, until you ask
  for one with `mirum solidworks`.
- An assembly in Reverie gets no script from `mirum solidworks`, which takes one part or a whole engine. SolidWorks opens
  its STEP file as an assembly, and from Python it goes as [above](#many-parts-at-once-and-how-they-go-together).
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
| `"x" is still open in SolidWorks from an earlier run` | SolidWorks cannot have two files of one name open | **Window > Close All**, then run it again |
| `8 of those pieces are of a part that did not come out right` | They are where they belong, but their part differs | The part is named below it |
| `The part holds 2 bodies` | The design itself leaves a body unused | Nothing. The message names the finished one |

**The record:** beside the macro there is a new file with the macro's name and `.txt` after it. It has the version of
SolidWorks, the units, and for each step that makes a body the volume and centre that SolidWorks got next to those of
Mirum.

## How a script is written

Mirum does not ask ChatGPT for the script. It is worked out from the design by fixed rules, so the same design with
the same measurements always gives the same file.

### From the design to the file

1. **Compile.** Reverie turns the design into a list of steps with plain numbers.
2. **Measure.** Mirum builds the part once more and takes the volume and the centre of the body after each step.
3. **Read the formulas back.** The compiled steps hold only numbers, such as 51. The design says where a number came
   from: `bore_r + wall`. Mirum reads that from the design again.
4. **Write one call for each step**, in the order of the design, with its name, numbers, formulas and measurements.
5. **Put it together:** a few lines on how to run it, the routines that every script shares, the calls of this part, the
   named sizes, and the message at the end.

| File in `mirum_terminal/solidworks/` | What it does |
|---|---|
| `__init__.py` | Measures the steps and writes the calls, with one method for each kind of step |
| `formulas.py` | Turns the formulas of the design into SolidWorks equations |
| `curves.py` | Mirum's free curves as points that a spline in SolidWorks goes through |
| `runtime.bas` | The shared routines, in Basic, that make each feature and check it |
| `engine.py`, `engine.bas` | Many parts in one macro with a folder of steps, and how they go together |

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

The routine `Extrude` in `runtime.bas` then selects the sketch, makes the feature, measures the new body, compares it,
names the feature `bolt_hole` and finds its depth, so that it can be tied to `flange_thickness` later. Every step that
makes a body works this way.

### Names

- A feature and its sketch have the names of their steps in Reverie.
- What SolidWorks needs on top gets a name that says what it is for: `fin_outline_plane`, `axis_z`, `post_copy`. An
  underscore is added when the design uses that name already.
- Front, Top and Right are found by the way they face, because their names depend on the language of SolidWorks. If it
  does not say which way they face, their order in a new part decides.
- A body has no lasting name in SolidWorks, where each step makes a new one. The script knows a body by its volume and
  the place of its centre.

### Sketches

- A sketch lies on Front, Top or Right, or on a plane at the distance that the design gives. Sketches at one distance
  share that plane, unless the distance follows a named size. The engine block has 348 such sketches on 40 planes.
- The corners are placed first, then lines and arcs between them, and the ends that meet are joined.
- Sides that are level or upright in the design's own formulas are kept so. Every corner that is still free gets its
  distance from the origin. So each place is set once: nothing is loose, and nothing is set twice.
- An arc gets one size more, for its centre, in the one direction in which the centre can still move.
- SolidWorks gives arcs round one place a single centre. Each then holds both its ends at one distance from there, so
  some sizes follow from others. Those are left out, or the sketch would be set twice.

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
- **Roundings, bevels and shells** may hardly show in the volume of a big part. So they also have to be within 5 % of
  what the step itself took away or added, or within 0.0002 % of the part when that is more. A rounding that did
  nothing is found that way.
- **Curves, threads and smooth lofts**, and what is made from them, get more room: 0.03 %, 0.05 % and 0.2 % of the volume,
  and as much of the size for the centre. A thread is long for its volume, so for its centre that share is of its length.
  The record says when a step passed only because of this.
- **A volume that is off is measured again.** What a body says of itself (`GetMassProperties`) is quick, but rough on curved
  faces. So the macro then asks for the finest measurement (`GetMassProperties2`), which takes longer, and goes by that.
  The record has both.
- **Not checked on their own:** a copied body, and the stretches of a `ruled` loft before they are joined. The steps
  after them are checked.

The help pages of SolidWorks leave open which way some features go. The script makes the feature one way and looks
where its centre is. If that is wrong, it takes the feature out and makes it the other way. If that is wrong too, it
keeps the one that is nearer and names the step in the message. A volume that is off names the step, but never turns
it round. A chamfer can be asked for in three ways, which are tried in the same manner.

### Units and directions

- The calls are in millimetres and degrees. SolidWorks itself works in metres and radians, so the routines convert.
- Equations read a plain number in the units of the part, so the new part is set to millimetres, grams and seconds before
  anything is drawn. The macro reads the unit back, and tries four ways of setting it until one holds.
- X, Y and Z are the same in both. `XY` is the Front plane, `XZ` is Top and `YZ` is Right. On `XZ`, a positive offset
  goes towards negative Y, as it does in Reverie.

## What was tested

### In SolidWorks

**The motor housing**, in SOLIDWORKS Design Standard for Students 2027 SP0.0, on 2027-01-01. It has 19 steps: 6
sketches, 2 revolves, 4 extrudes, 2 circular patterns and 5 Combine steps.

| Run | What happened | What was changed |
|---|---|---|
| 1 | It stopped at the first axis: `Object variable or With block variable not set` | The macro asked a helper of SolidWorks, MathUtility, where the base planes are, and most likely got nothing back. It now does that sum itself |
| 2 | All 19 steps matched, but the equations were taken out | The new part was in inches, the unit of its template, and ignored the one setting that the macro made. So an equation most likely read 9 mm as 9 inches. The macro now sets the unit in four ways and reads it back |
| 3 | All 19 steps matched and the equations stayed in | Nothing. This is the script that Mirum writes now |

**A first set of an engine**, in the same SolidWorks on the same day: a piston with its pin and rings, a rod with its
cap and screws, a valve, a spring, a compressor wheel and a bent pipe. 16 parts with 214 steps, as 19 pieces.

| Run | What happened | What was changed |
|---|---|---|
| 1 | Nothing at all: no message and no part | Some variables were declared after the first `Sub`, which Basic refuses before it starts. They now come first, and the stand-in refuses what Basic refuses |
| 2 | 12 of 16 parts matched, all 19 pieces were put in. Most took 2 to 6 seconds, and the piston with 82 steps 16 | The volumes of curves and threads were 0.010 to 0.024 % off, with a limit of 0.01 %. Each time the macro then tried the step the other way round as well, and kept that, so two bodies ended far from their place. Place and volume are now judged apart, and the limits go by the shape |
| 3 | 15 of 16 parts matched, all 19 pieces were put in, in about a minute and a half | The centre of a thread of 26 turns was 0.006 mm off along its axis, with 0.014 % more volume, so it gets room by its length. Two sketches showed a warning: one with two arcs round one place was set twice, and one had points 0.0016 mm apart, which now stay 0.02 mm apart. That these were the causes has not been seen in SolidWorks yet |
| 4, the whole engine | 6 of the first 7 parts matched, with a linear pattern among them, and the half shell of a rod had no warning any more. The turned curve of a turbine shaft had 0.030 % too much volume, 26.5 mm3 | The exact volume, worked out from the curve without any CAD, is Mirum's. However a spline runs through the points, it changes by no more than 0.23 mm3, and SolidWorks also put the centre of this turned body 0.001 mm off its own axis. So its quick measurement is rough, and the macro now takes the fine one when a volume is off. That the fine one is closer has not been seen in SolidWorks yet |
| 5, the same macro, further | SolidWorks closed by itself during part 111, a small screw, after about five minutes. 109 of the 110 parts before it matched, and the other one was the turbine shaft of run 4 | The two screws before it have the same steps and came out right. It was the 150th new file since SolidWorks was opened, and [others](https://3dswym.3dexperience.3ds.com/question/solidworks-user-forum/macro-crashing-after-opening-and-closing-100-parts_cejM4ngQR6CCVgJXcKdxxw) saw it close after 100 to 113 files. The macro now lets go of everything in a part before it closes it, stops for a fresh SolidWorks in time, and writes down each step before it makes it, and how many handles SolidWorks has after each part. That the number of files was the cause is a guess until the report of a longer run shows it |
| 6, with the fine measurement, from the start | It ran to the end in one go: 289 parts and 34 assemblies, with all 3,432 pieces in place, and 270 of 289 parts matched. Nine exhausts and six housings stayed in loose pieces, and four parts looked right but were named for a step on the way | See below |
| 7, with those corrected | Four of the 19 parts were made again and all four matched, three of them exhausts. Then SolidWorks closed by itself in the fifth, while it drew the circle of a bolt hole | See below |
| 8, the same macro again | 13 more parts, all right. The last of them took 42 minutes and not one, so the computer seems to have slept. Then SolidWorks closed in the crankshaft, after seven turned shapes | See below |
| 9, with nothing drawn while a part is made | The crankshaft came out right in 95 seconds. Then SolidWorks closed in the last part, the engine block, at step 699 of 942. 288 of 289 parts are right | See below |
| 10, the same macro again | The block came out right, with all 942 steps in 374 seconds. Then SolidWorks closed in the fifth assembly, a valve with 5 pieces | See below |
| 11, the same macro again | It put the rest together and ended: **289 of 289 parts match, and all 3,432 pieces are in place**, with no warning of SolidWorks in any part of runs 7 to 11 | Nothing |

What run 6 showed:

- **The number of files alone is not why run 5 closed**, because this one made 323 and did not. The handles of Windows are in the report now, so the next time will say more.
- **Six housings:** SolidWorks refused one cut in each. In all six it only just touches another cut or the outside, so the body would have a wall of no thickness. The stand-in now refuses those as well, and with the old script it then stops at the same cuts with the same words as SolidWorks did. Over the whole engine it finds these six and no others. The cuts are now moved by 0.02 mm.
- **Basic locks an array while one of its elements is handed to a routine.** The way round a refused cut made such an array longer, so it stopped with error 10. The stand-in now locks them too.
- **Nine exhausts:** SolidWorks did not make the two lofts from an outline with sides of 29 mm to one with sides of 0.8 mm. The macro now tries five ways, then makes the same shape in three pieces, and writes down what SolidWorks says each time. In run 7 it said that the loft "would produce self-intersecting geometry", and made all six of them once it did not have to keep the faces tangent. So that way comes first now.
- **Four shafts and wheels:** the quick measurement of a body in the middle of a part was up to 0.13 % and 0.8 mm off. The fine one did not work beside other bodies. A step that is a little off now waits for the finished part, which has one body and is measured finely.

What run 7 showed:

- **It is not the number of files or handles that closes SolidWorks.** This was the fifth file, with 1,500 and 1,850 handles of the 10,000. The same kind of sketch had just come out right in the parts before it.
- **Others see the same.** With SolidWorks 2026 SP4 and programs that sketch, it closed at random while a line was drawn, in the library that draws the window. [One](https://github.com/VincentLF0615/solidworks-mcp-2024/blob/sw2024/Docs/PROGRESS.md) had no more of it in 300 calls once it stopped the drawing of the part, its sketches and its tree and also set `CommandInProgress`. Either of those alone did not help. [Another](https://github.com/Anoymoboy/SolidworksMCP-python/blob/main/docs/agents/com-api-pitfalls.md) saw it mostly two to five minutes after SolidWorks was opened.
- Run 5 had the tree and `CommandInProgress`, and run 7 only the tree. The macro now sets all four while it makes a part. It also lets Windows draw once a second and not after every step, and leaves a part out after three stops and not two. Run 9 closed all the same, so that is not enough, or not the cause.

What runs 8 to 10 showed:

- **No kind of step is behind it.** Two runs ended at the sketch of a bolt hole one at a turned shape and one while an assembly was put together, and each had just made many of the same. Run 6 made all 9,700 steps in two and a half hours without a stop, and runs 7 to 9 stopped three times in about 1,800. The steps were the same. Why it closes is still open.
- So the macro no longer counts on SolidWorks staying open. It saves a long part after fifty steps or twenty seconds, under a new name each time, with a text beside it that says which feature and which body belongs to which step. A row in `progress.txt` comes only after both are written, and the save before stays until then.
- **What is opened again is checked before it is used:** the number of bodies, each body by its name and its measures, and every feature that a later step needs. If anything differs, it takes the save before that, or starts the part again, and says so in the report.
- On the stand-in, the engine block was broken off 8 to 13 times at random places, in eight rounds, and had the same 1,264 features, sizes and body each time. In four of those rounds every body got a new name whenever the file was opened. The assemblies were broken off at each of the 576 calls that SolidWorks gets for them, and ended right each time. Saving on the way came after run 11, so SolidWorks itself has not opened such a part yet.

Run 2 also settled what the help pages leave open: the three angles of Move/Copy Body are about Z, Y and X in that
order, and a distance of 1 in that call moves the body a metre, whatever the way is.

Eight rules for the routines came out of this:

- **Do the sums in the script.** Ask SolidWorks only for what it alone knows.
- **Set what you rely on and read it back.** A setting that is not taken gives no error.
- **Say what you were doing.** Run 1 gave only the words of Basic. A stop now also says what the macro was busy with,
  and a failed equation names the size that moved.
- **Keep the best try, not the last one**, and let only the place decide which way round a step goes.
- **Doubt the measurement before the shape.** Work out a plain case by hand to see which of the two is off.
- **Write down what comes next, not what went well.** When SolidWorks closes, only what is in the file is left.
- **Build the failure before the fix.** When the stand-in fails in the same words as SolidWorks, the cause is found.
- **Declare everything before the first `Sub`.** One fault anywhere stops the whole macro without a word.

### On the computers that test Mirum

SolidWorks does not run there. So the tests run every macro, line by line, on a stand-in for SolidWorks that is
written from its help pages: which arguments each call takes, what has to be selected, which way the planes face.
Where a real run showed something else, the stand-in now does what SolidWorks did: a new part is in inches, a setting
that was not taken there is ignored, and a macro that Basic would refuse is refused before its first line.

On it, the ready-made parts and the Reverie sample designs come back with the same solid. The ready-made parts and
made-up ones follow a changed size the way Mirum itself would. Where the help pages leave a direction open, both are
tried.

### What is still open

Only SolidWorks can show these:

- that the part follows when a size is changed in **Tools > Equations**. In run 3 the equations were taken and left
  the part as it was, but no one has reported changing one;
- that the finest measurement of SolidWorks agrees with Mirum on curved bodies, and that the compressor wheel is without
  its warning;
- an engine other than that one, and a part that is opened again after it was saved on the way;
- `fillet`, `chamfer`, `shell`, `sweep`, `intersect` and `copy`, which no run had;
- any version other than 2027.

## Add a kind of step

1. **Write the call.** In `_Writer` in `__init__.py`, add a method with the name of the step in the compiled design
   (`construct.coil` is `coil`). For a step that the macro stops at today, replace the `_stop` there. Ask for the body
   of an earlier step with `body()`, for a formula with `link()` and for the measurements with `fit()`. If later steps
   may round or open its edges and faces, keep them in `signatures`.
2. **Write the routine.** In `runtime.bas`, add a `Sub` in the shape of `Extrude`: `Begin`, select, make the feature,
   `Made`, `NewKeys`, `Fits`, `Finish`, and `Drive` for each of its sizes. Where the help page leaves a direction
   open, try both. Set `Doing` before a call that can fail. Use only ASCII, declare what several routines share at the
   top of the file, and give every `Sub` an argument, because SolidWorks runs the last one without.
3. **Teach the stand-in.** In `mirum_terminal/tests/pretend_solidworks.py`, add the SolidWorks call with every
   argument that its help page lists, and the shape it makes. Add that shape to `mimic` there too, which builds what
   Mirum would. In `test_solidworks_cad.py`, add the same shape with the CAD kernel.
4. **Test it.** Designs in `backend/tests/fixtures/mel_v0_2/steps/<kind>/pos_*.mir` are picked up by themselves and
   run with every direction both ways. `sweep` and `shell` are not, because they need real solids. For the CAD kernel,
   add the kind to the list in `test_edges_faces_and_curved_steps_come_back`. Add the step to
   `test_any_part_comes_back_and_follows_its_sizes` if it has sizes of its own.
5. **Run it in SolidWorks** on a part that has the step, and write down here what happened. The stand-in only knows
   what the help pages and earlier runs say.
