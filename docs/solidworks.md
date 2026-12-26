# Rebuild a part in SolidWorks, with its steps

A STEP file opens in SolidWorks as one finished lump. A part that Mirum made from a Reverie design, such as the
`motor-housing`, also comes with `<name>-solidworks.swb`. This is a SolidWorks macro, in plain text, that makes the part
again step by step. The steps in the SolidWorks tree have the names and the order they have in Reverie.

**No one has run these macros in SolidWorks yet.** They follow the SolidWorks help pages and were run on a stand-in. See
[What was tested](#what-was-tested).

## Run it

You need SolidWorks 2017 or newer, on Windows.

1. In SolidWorks, open **Tools > Macro > Run**.
2. Choose `<name>-solidworks.swb` and press **Open**. The type next to the file name has to include `*.swb`.
3. Wait for the message that says how many steps were made. A part like the motor housing opens and draws itself.
4. Save the part. The macro does not save anything.

If SolidWorks will not open the file, choose **Tools > Macro > New**, give any name, delete what is there, paste the whole
text of the file and press F5.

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

Change `wall` in **Tools > Equations** and everything that depended on `wall` in Reverie moves. You can also edit any
step as usual.

At each step the macro compares the volume and the centre of what SolidWorks made with what Mirum measured. The message
at the end names every step that differs or was not made. It also writes what it did to `<name>-solidworks.swb.txt`
beside the macro.

## What is not the same

The macro says these things in its first lines, and `mirum solidworks` prints them.

- **The number of copies.** SolidWorks keeps a list of bodies in a Combine step. After you change how many copies a
  pattern makes, open the Combine step after it and pick the copies again.
- **Smooth lofts through three or more outlines.** SolidWorks curves them in its own way, so the surface
  differs a little. Straight (`ruled`) ones become one loft for each stretch, joined.
- **An arc with its centre on a corner of the same outline.** That sketch is drawn in the right place without sizes.
- **`intersect` with a pattern.** SolidWorks has no such step. The macro stops there, and says so.
- A `copy` becomes a Move/Copy Body step.
- A fillet, chamfer or shell that SolidWorks refuses is left out and named, and the steps after it go on.
- Requirements (`require`) stay in Mirum.
- Only parts made from a Reverie design have steps. The rocket chamber, glider, equipment bay and dragsters do not.

## What was tested

SolidWorks does not run on the computers that test Mirum. So the tests run every macro, line by line, on a stand-in for
SolidWorks that is written from its help pages: which arguments each call takes, what has to be selected, which way the
planes face. On it, the ready-made parts and the Reverie sample designs come back with the same solid, and follow a changed
size the way Mirum itself would. Where the help pages leave a direction open, both are tried.

That leaves open what only SolidWorks can show:

- that SolidWorks accepts each call the way its help page says, in the version you have;
- that it treats the corners and sizes of a sketch as the stand-in does;
- how long a large part takes.
