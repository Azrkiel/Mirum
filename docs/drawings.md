# Drawings to machine from

Mirum makes a 2D drawing with every STEP part: `NAME-drawing.pdf` to print or send, and `NAME-drawing.dxf` for CAD and
CAM, with the views at the part's true size in millimetres. It also draws a STEP file from anywhere:

```bash
mirum drawing bracket.step --material "6061-T6 aluminum" --tolerance "±0.1 mm" --finish "as machined"
mirum drawing "C:\Users\you\Mirum\motor-housing-2026-12-24-070041" --thread "7=M8x1"
```

With the folder of a part that Mirum made, the drawing in that folder is replaced. `make`, `build` and `describe` take
the same options, and the menu asks after a build.

## What only you can say

A shape does not show its material, tolerances, finish or threads. Mirum never fills them in: the title block says
**NOT GIVEN** until you say them, because a shop has to ask.

| Option | What it does |
|---|---|
| `--material`, `--tolerance`, `--finish` | Fills in the title block |
| `--thread 5=M6x1` | Puts the thread at every 5 mm hole. `"5=M6x1 deep 12"` gives its depth, `5.1=1/4-20` an inch thread |
| `--fit "20=H7"` | Gives one size its own tolerance; see below |
| `--sizes` | Lists the sizes on the drawing, with the name and place of each |
| `--note "Break sharp edges"` | Adds a line to the notes |
| `--paper a4`, `--first-angle` | A4 and larger ISO sheets, and the views folded out as is usual in Europe |

A thread has to fit its hole. An M6x1 thread is cut into a hole of about 5 mm, so Mirum refuses it for a 6 mm hole.

## A tolerance for one size

The general tolerance covers every size that has none of its own. For the few that need one, such as the hole for a
bearing, write the size as the drawing shows it, and its tolerance:

```
mirum drawing bracket.step --fit "Ø20=H7" --fit "60=±0.05" --fit "8=+0.02/0"
```

It is printed behind that size. In the menu, pick the size from a list instead.

- **How to type it:** `20=H7` means the 20 mm hole when no other 20 can have that fit. `+-` works for `±`, and `D20` for
  `Ø20`.
- **Fits:** a capital letter, such as H7, is for a hole or a slot, and a small one, such as g6, for an outside size. Mirum
  prints the class as you gave it and does not work out its limits.
- **Two sizes with one number:** they are called `10#1` and `10#2`. Mirum says where each is and asks which you mean.
- **A size that is not on the drawing:** Mirum uses it instead of one that it follows from, or says that it can't.
- **When you draw the part again:** give the tolerances again, as with material and threads.

## What is on the page

- **Views:** as many sides as have something on them to see, a section where the inside matters, an enlarged detail where lines
  would run together on paper, and a picture of the part from a corner.
- **Sizes:** each size once, in the view that shows it best, measured on the part. Equal holes and equal steps share one
  note. Many positions along one edge are counted from that edge.
- **Signs:** Ø diameter, R radius, ⌴ counterbore, ⌵ countersink, ↧ depth. `4X` means four times, `EQ SP ON Ø75` equally
  spaced on a circle of 75 mm.
  `THRU` goes through the whole part, `THRU ONE WALL` only through the wall it is drawn on, and `TO Ø16 BORE` stops where it meets that bore.

What the picture shows is not said again: edges that look square are square, and an arc that runs smoothly into two lines
touches both. That a hole looks centred is not enough, so its position has a size, except on the center line of a turned
part, where a note says so.

## Assemblies

An assembly comes with one PDF for all of it, `NAME-assembly.pdf`:

1. **The whole** from the front, from above, from the right and from a corner, with its outside sizes. What a hinge or a slide
   moves is also shown at either end of its way, in thin dashed lines, in the view that shows the way best.
2. **Pulled apart**, with a number on every different part and the parts list: number, name, quantity, material and file. A tall
   stack goes on in a second column. A long list gets sheets of its own.
3. **Each part** that is made, drawn like a single part, under its number from the list. A circuit board is not drawn: it is made
   from the files in the folder that the list names. A bought part is not drawn either: the list says BOUGHT and its part number.

`NAME-assembly.dxf` holds the first sheet at true size, and `parts/PART-drawing.dxf` the drawing of each part.

```bash
mirum drawing "C:\Users\you\Mirum\laptop-enclosure-2026-12-26-214809" --material ABS --material "key=PBT" --material "4=FR4"
```

`--material`, `--tolerance` and `--finish` say it for every part. With a part's name or number and `=` in front, they say it for
that one. Threads, tolerances of single sizes and `--sizes` belong to one part, so give them with its file in `parts/`. If you change
a design in the folder, make the assembly again: Mirum does not draw a new design with old parts.

## When a drawing is not enough

- **Curved surfaces**, such as the body of a dragster, get their outside sizes in brackets and the note
  `WHAT HAS NO SIZE HERE: MAKE TO name.step`. Send the STEP file with the drawing. Bent tubes and rings are treated the same way.
- **Meshes**, such as the rocket chamber and the glider, have no exact edges to measure, so they get no drawing. The glider has its
  own templates.
- **The equipment bay** comes with a drawing of its tray only.

Read the drawing before you send it. Mirum checks that the sizes define the shape of the part, not that the part is what
you need.

## How it decides

`mirum_terminal/drawing/` treats a drawing as a system of linear equations.

1. `solid.py` reads the faces and edges, and works out which are seen from each side.
2. `features.py` lists the unknowns: every position, radius, depth and angle that a machinist needs. It also lists what the
   picture shows without a number, such as tangent arcs, as equations between them.
3. `scheme.py` lists every dimension that each view could carry. Each is one more equation, with a cost for how hard it is to
   read. Taking the cheapest that adds something new, until nothing is left unknown, gives the cheapest complete set: the
   dimensions are a matroid, on which this greedy choice is exact. A set found this way is complete (full rank) and repeats
   nothing (each equation is independent). Views are added while they lower the total cost.
4. `layout.py` and `page.py` place it all on the smallest sheet it can be read on, with no text on a line or on other text.
   If something does not fit, the next smaller scale or larger sheet is tried.
5. `sheet.py` writes the PDF and the DXF.

For an assembly, `whole.py` finds out which part lies past which from where they face each other, moves each one out past those
before it, and takes the largest picture in which a bit of every part is seen. The line of a number ends where its part is in
front. `mirum_terminal/tests/test_whole_drawing.py` checks that by its own line of sight on made-up assemblies, with the counts,
the outside sizes and that nothing overlaps.

`mirum_terminal/tests/test_drawing.py` checks these claims on finished pages: rank, that no dimension can be left out, that the
rounded numbers lead back to the part, that a plate can be made again from the text of its PDF, and that nothing overlaps.
