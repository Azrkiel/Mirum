# Finishing assemblies: plan

26 December 2026, written against Mirum main at d30e3e7 (boards and circuits merged as 248 and 251). 
Stage A was started when the boards work was in (252). Section 4 says at its end what is built and what differs from this plan.

## 1. What "finished" means here

1. Real circuit boards go inside an assembly, in place of plain blocks.
2. Hinges and slides move, and Mirum finds parts that collide on the way.
3. One drawing shows the whole thing: outside sizes, a numbered pulled-apart picture and the parts list.
4. Bought parts, such as motors and bearings, go in from the STEP files of their makers. Added on 26 December.

One worked example ends up using all four: the lamp board from `mirum board`, in a case with a hinged lid, a battery drawer and a bought part.

## 2. What is there already (checked today, by reading and by small trials)

| Question | Found |
|---|---|
| Does the language have joints? | No. Reverie 0.5 places parts rigidly. 0.6 only added boards. An older part of the backend has joint types, but for the CadQuery pipeline, for one still position, with slides refused. Nothing there can be reused for movement |
| Can a board go in an assembly today? | Almost. `mirum board` already writes its solid as an ordinary assembly, and one placed inside a case compiles down to its parts. It cannot be attached by its screw holes, because the board's assembly does not pass on the points `hole_1`, `hole_2` and `corner` of its plate, although `docs/boards.md` says other parts can use them |
| Is the laptop's lid free to close? | Yes. In a trial, closing it from 110 to 0 degrees took 384 distance measurements and 13 seconds. It only touches its own hinges |
| Can the drawing code draw a whole assembly? | The line projection can: 1 to 16 seconds a view for all 89 parts. The sizing cannot, because it works on one solid. The 18 single-part drawings take about 35 seconds together, and one of them (the key) has a size left open |

## 3. Order

Each stage is one pull request, merged when every check on its last commit is green and its gate has passed. Gate cases are fixed
before the first scored run.

| Stage | Size | Why here |
|---|---|---|
| A. Boards in assemblies, and a new board from a case | Small to medium | Needs no new language, and is closest to working |
| B. Movement: language, engine and check | Large | The riskiest one, so its spec comes first |
| C. Movement in the 3D view, the editor and descriptions | Medium | Needs B |
| D. The drawing of the whole | Medium | Independent of B, but shows end positions when B is there |
| E. Bought parts from STEP files | Medium | Last, as agreed. Its words are written into the 0.7 spec in stage B, so the language changes once |

## 4. Stage A: boards in assemblies

- **Points:** in main today only the bare plate has `corner` and `hole_1`, `hole_2` and so on (screw holes, widest first, on the upper side). The next
  boards pull request gives the whole board the same points, and `at_j1` and so on for connectors, listed by `solid.points(look)`. This stage
  uses those and does not make its own. What it adds is the **lower side** of each screw hole. A board stands on its posts with its lower
  side, and `attach = [hole_1, post.top]` with the upper point would sink the plate into the post by its own thickness.
- **What a board's solid has:** the plate with its outline, thickness and holes, no vias, and a plain box or cylinder for each part. It takes up to 32
  screw hole points, 32 connector points, 120 holes, and an outline of 45 lines and arcs. A board beyond that gets the plain reason.
- **Adding one:** `use assembly lamp = lamp;` finds a board source (`lamp.mir`, Reverie 0.6) or a KiCad board beside the assembly or in
  `parts/`. The app makes its solid with the circuit engine before the CAD work starts, keeps it by the hash of its source, and makes
  it again when the board changes. No new word in the language.
- **In the editor:** "Add from a file" takes a saved Mirum part, assembly or board. Today only a new block or a part that is already
  there can be placed. A board opens its own page, not the step editor.
- **Points by clicking:** pick a face or a round edge of a part and name it, so attaching needs no code. Stage C uses this for axes.
- **What is measured:** a board counts as one thing. What its parts do to each other is the board's own check; what they do to the case is
  measured like any other pair. The assembly also repeats the board's own verdicts (rules, works), and a board that fails makes the assembly fail.
- **A new board from a case** (left to this work by the boards plan): pick a flat face or a pocket and the posts of a case, and Mirum writes a board in
  Reverie 0.6 with that outline, less a gap you set, and a screw hole over each post. It is placed on those posts at once. An outline that a board
  cannot have is refused with the reason. Built last in this stage, and in a pull request of its own if the first is large.
- **Limits:** boards use many small bodies, so they no longer count towards the limit of 100 different and 2,000 placed parts one by one.
- **Said, not hidden:** component heights that nobody gave are marked as assumed. Leads under the board are not in the solid.

**Gate A**
- Ten boards (four from the frozen boards fixtures, six drawn at random within limits) in a case: every hole of the board lies on its post
  within 1e-6 mm, on both sides, at four quarter turns.
- Five planted collisions (a tall part against the lid, a connector against a wall) are all found and named by part. Their five repaired twins show none.
- A changed board is made again, an unchanged one is not. A KiCad board and a Reverie board both work.
- Saved, moved to another folder and opened again: same hashes.
- Ten cases turned into new boards: outline within 1e-6 mm of the pocket less the gap, every hole over its post, and no overlap once placed.
- Without the engine and without a network: one plain sentence, nothing half made.

**Built in the first pull request:** boards in assemblies, adding from a file, and points by clicking. What differs from the text above:
the points of the whole board had come with 252. A board is known by the text of its solid, so its checks stop counting when someone
edits the solid by hand. The parts on a board get no STEP file of their own. 

**Built in the second:** a new board from a case. It uses named points on the posts rather than picked faces, because the points are also what the board
is attached to. The posts have to point along Z of the case's own design.

## 5. Stage B: movement

**Language.** Reverie 0.7, written down before any code, as 0.5 and 0.6 were. For movement it adds one item to an assembly (bought parts, stage E, are its
other addition):

```
joint lid_hinge = hinge { moves = [upper_half]; axis = "X"; through = tray.hinge_line; from = 0 deg; to = 135 deg; at = lid_angle; }
joint drawer = slide { moves = [battery_tray]; axis = "Y"; from = 0 mm; to = 60 mm; at = 0 mm; }
check moves(lid_hinge);
```

- `from` and `to` count from where the parts are placed. `at` is the position that is built, saved and drawn, and can be a size.
- What is attached to a moving part moves along. A joint whose line or parts are on another joint's parts rides on that joint, so a
  drawer in a door works. Every part belongs to one joint at most.
- Hinge lines and slides run along X, Y or Z of the assembly, through a named point. 0.1 to 0.6 files stay byte for byte the same.
- Refused with a reason: loops (four-bar linkages), a joint of a joint of itself, and a range the wrong way round.

**The check.** Looking at a few positions can miss a thin part between two of them. So the check uses the distance itself: if two parts
are d apart and no point of the moving one is further than r from the hinge line, nothing can touch before it has turned by d / r. It jumps
that far and measures again. This proves the way free without gaps. Parts that touch all along, such as a pin in its hole, are measured
for shared volume in steps so small that nothing can go more than 0.1 mm into another unseen. The report says that number.

Mirum's own code does the stepping, the placing and the choice of pairs. Distances and shared volumes still come from the open-source
geometry library, as today. Morpheus does neither yet.

**Several joints.** Each joint is checked over its whole way with the others where they are built, and then at every combination of end
positions, up to 6 joints. Two joints moving at the same moment are not proven, and the report says so.

**Record and proof.** The assembly's record and certificate get the joints and each verdict, and the independent rechecker recomputes them.

**Gate B**
- At least 10 right and 10 wrong examples for each new word, fixed first; each wrong one refused with its code and place.
- 500 random hinges and slides of boxes and round pins with a known answer: the first position of contact is right within 0.1 mm, no
  collision deeper than that is missed, and none is reported where there is none.
- Twenty cases made to fool sampling (a 0.3 mm fin in the way): all found.
- The rechecker agrees on all of them. The laptop's lid is checked in at most 60 seconds on the checks' computers.

## 6. Stage C: movement you can see and change

- **3D view:** a slider for each joint. Positions where parts collide are red on the slider, and the parts turn red.
- **Editor:** "Make it a hinge" or "Make it a slide" on a placed part, with the line picked on a round edge or a named point, and the
  range typed or dragged. The check runs in the background as the overlap check does now.
- **Descriptions:** ChatGPT learns the new item, and gets collisions back to fix like overlaps today.
- **Files:** the STEP file holds the position `at`. `--at lid_hinge=0` saves another one. STEP does not carry the movement, and the command says so.
- **Laptop:** its lid becomes a real hinge.

**Gate C**
- In Chrome: the slider moves the right parts, and 50 positions compared with the engine agree within 1e-3 mm.
- A planted collision is shown on the slider, in the list and in the saved report, with the same position.
- An edit, undo and save round trip keeps every joint. The page needs no network.
- Not covered: a live ChatGPT answer. It uses the owner's plan, so it needs the owner's go-ahead.

## 7. Stage D: the drawing of the whole

`mirum make` and `mirum drawing FOLDER` write `NAME-assembly.pdf` and `.dxf`:

1. **Sheet 1:** the whole from the sides that matter and from a corner, with its outside sizes and, for a joint, its end positions in thin
   dashed lines.
2. **Sheet 2:** pulled apart, a number on every different part, and the parts list: number, name, quantity, material (NOT GIVEN until said)
   and file. Bought parts and boards are marked as such.
3. **After that:** the drawing of each part that is made, as today, numbered as in the list. A board refers to its KiCad files.

Long lists go on to more sheets. The one part drawing with a size left open (the key) is looked into here.

**Gate D**
- On 12 assemblies (the laptop, the box, the lamp case, nine random): every different part has exactly one number, the list's
  quantities equal the model's, and no text lies on a line or on other text.
- Outside sizes equal the measured box within the rounding shown.
- Every number's line ends on its own part, checked by what is seen there.
- The laptop's full set takes at most 3 minutes on the checks' computers. The PDF opens in the reader that the tests use.

## 8. Stage E: bought parts from STEP files

- **How it is written:** a small design of its own, so it is placed, repeated and attached like any other part:

```
language mirum "0.7";
solid motor
  export shaft = [0 mm, 0 mm, 48 mm];
{
  file = sha256:<the STEP file>;
  maker = "..."; number = "...";
}
```

- **Adding one:** "Add from a file" in the editor takes a `.step` or `.stp` file. Mirum measures it, shows it, and you name its points by
  clicking a face or a round edge. The file is copied into `parts/` as it came, and is known by its hash.
- **As one thing:** a motor file often holds many bodies. They count as one part, and what they do to each other is not judged.
- **What is refused, with the reason:** a file without a solid, one with open or broken solids, and one that is too large. Files from
  makers are not trusted: they are read in the separate process with its time and memory limits that reads added files today.
- **In the rest of Mirum:** overlaps, hinges and slides, the 3D view and the drawing treat it like any part. It has no steps, so the editor
  shows its points and nothing to change. The parts list marks it as bought, with maker and number, and it gets no drawing to make it from.
- **Descriptions:** ChatGPT can use a bought part that is in the assembly already. It never gets the file, only size and points.
- **Not covered:** meshes (STL, OBJ), and finding or ordering parts.

**Gate E**
- At least 10 right and 10 wrong examples for the new word, fixed first.
- 30 STEP files, written by the kernel here in millimetres, inches and with parts inside parts: volume within 1e-9 and place within 1e-6 mm after
  a save and a reload, at every quarter turn. Plus real maker files if any are free to use in tests.
- 20 damaged or hostile files: each gives one plain sentence, inside the limits, with nothing half made.
- Overlap and movement checks give the same answers for a part from steps and for its own STEP file.

## 9. Not planned

- **Not planned:** gears, linkages, springs, and forces while moving.

## 10. Risks

| Risk | What is done about it |
|---|---|
| Sizes of boards: hundreds of small bodies slow the overlap check | Pairs inside a board are left out; time is measured in gate A |
| A hinge touches its pin the whole way, so the fast proof does not apply | Shared volume in 0.1 mm steps, only for the pairs that touch, with the number in the report |
| The boards work changes `mirum board` while this is built | Stage A starts after its next pull request is merged, from main, and checks the points above again |
| Makers' STEP files are large and untidy | Limits and a plain refusal; the picture is simplified, the measuring is not |
| Too much on one drawing sheet | Larger paper or more sheets, never smaller text |
