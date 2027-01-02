# Mirum in the terminal

Pick a part or describe one, set its sizes, and get the CAD file. Mirum runs on your own computer: Windows, macOS or
Linux, with no Docker. The finished part opens in your browser in 3D.

## Install

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings its own Python.

   Windows (PowerShell):

   ```powershell
   winget install --id=astral-sh.uv -e
   ```

   macOS or Linux:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Open a new terminal and install Mirum:

   ```bash
   uv tool install --python 3.12 https://github.com/Azrkiel/Mirum/archive/refs/heads/main.zip
   ```

3. Start it:

   ```bash
   mirum
   ```

If the terminal does not find `mirum`, run `uv tool update-shell` and open a new one. To remove it, run
`uv tool uninstall mirum`.

It needs Windows 10 or later, a Mac with macOS 14 or later (13 with an Intel processor), or a Linux from about 2020 on.
Installed, it takes about 1 GB, most of it the CAD kernel. On Windows, a missing `VCRUNTIME140.dll` message means the
[Visual C++ runtime](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) is not installed.

## Update

```bash
mirum update
```

It says what changed, installs the newest version from Mirum's GitHub repository, and names the build you now have. Close
other Mirum windows first. `mirum update --check` only looks. Your sign-in and your saved parts stay. A saved part
keeps the 3D view it was made with, so make it again to get a newer one.

If Mirum answers `invalid choice: 'update'`, it is older than this command. Run this once instead. It also repairs an
install that does not start:

```bash
uv tool install --reinstall --python 3.12 https://github.com/Azrkiel/Mirum/archive/refs/heads/main.zip
```

The menu says when a newer version is out. For that, it asks GitHub (`api.github.com`) at most once a day, in the
background, which commit is the newest and what changed since yours. GitHub sees your IP address and the commit you have, and
nothing about you or your parts goes along. Nothing is installed until you run `mirum update`. To turn it off:

```bash
mirum update --notice off
```

`MIRUM_NO_UPDATE_CHECK=1` in the environment does the same. Only the menu checks. Other commands never do, apart from
`mirum update` itself.

If you installed another branch to try it, `mirum update` asks before it replaces that with the main version. In a
checkout, use `git pull`.

## What works without signing in

`mirum list` shows the ready-made shapes. Every one is built by fixed code from the sizes you set, and measured
before you get it. A rocket chamber, glider, bay or dragster that fails a check is not saved. A STEP part from a
design is saved with the failed check marked, and the command reports failure.

| Shape | What you get | Checked against your sizes |
|---|---|---|
| `rocket-chamber` | Chamber and nozzle with spiral cooling channels in the wall, STL | Whole surface, every channel open, wall and rib thickness, volume |
| `glider` | The best glider of a search, STL parts and full-size cutting templates | Balance, trim, stability, stall, your size and mass limits (predictions) |
| `motor-housing` | Finned motor housing, STEP | One valid solid, same volume when read back |
| `valve-manifold` | Hydraulic valve block with crossing galleries, STEP | One valid solid, same volume when read back |
| `laptop-enclosure` | A laptop case of 89 parts with a board, battery, cooler, keys and screen as plain blocks, STEP assembly and parts list | Every part valid, no two overlap, gaps around the battery and the cooler |
| `equipment-bay` | Tray with 8 to 12 modules, STEP assembly and parts list | Fits the bay, every hole lines up |
| `dragster-*` | Three CO2 dragster bodies, STEP | Size, volume, wall around the cartridge and axles |
| `race-car` | The fastest legal TSA dragster that Mirum found, complete with wheels, axles, bearings, eyes and cartridge, STEP assembly, drawing and scorecard | Every competition rule, every part valid, no two overlap, wheels turn free |

```bash
mirum make rocket-chamber --set channel_count=40 --set wall_thickness_mm=8
mirum sizes motor-housing
mirum build my-part.mir
```

Every STEP part comes with a 2D drawing to machine it from, as PDF and DXF. See [Drawings](drawings.md).

A part made from a Reverie design also comes with a script that rebuilds it in SolidWorks, with the same steps to edit
there. `mirum solidworks FOLDER` writes one for a part you made before. With an engine that `mirum engine` saved, it makes
every part of that engine and puts them together. See [SolidWorks](solidworks.md).

### What a design asks for

A design in Reverie 0.11 can ask for a number instead of holding it: `ask plastic: density = "petg";`. Mirum has the typical densities of 20
materials, and says so when it does not know one. With `--answers` it takes them from a file of yours:

```bash
mirum build examples/shapes/cable-tray.mir
mirum build examples/shapes/cable-tray.mir --answers workshop.json
```

```json
{"schema": "mirum_answers_v0_1", "name": "Workshop, January",
 "answers": {"density": {"petg": "1.25 g_per_cm3"}, "length": {"clearance for M6": "6.6 mm"}}}
```

The table is kept beside the part as `answers.json`. When you build or edit the design in that folder again, the same table answers.

### Compare two parts

```bash
mirum compare ~/Mirum/cable-tray-20270101-101500 ~/Mirum/cable-tray-20270101-103000
```

says which results moved and what differs in what went in, such as `size wall: 3 mm -> 4 mm`. Every part from one Reverie design has a
`run.json` with its sizes, steps, limits, results and the versions of Mirum and the CAD kernel, and that is what is compared. Results may
move by 0.0001 % without being named; `--accept 0.1%` allows more. The command reports failure when a result moved further or a requirement
changed from passed to failed or back. Assemblies have no such record yet.

`mirum engine` grows a car engine from random ones, in any layout, simulates it down to the flame, the fuel line and the
sparks, and shows it running on a page where you can tune it. See [Grow a car engine](engines/engine.md), and [an engine drawn with every part](engines/complete.md).

`mirum car` grows a whole car from random ones: engine and where it sits, seats, body, wheels, brakes, cooling and wiring together. It
judges and builds it part by part as solids. See [Grow a whole car](cars/car.md).

`mirum race` goes further: it searches for a new car from random shapes, under the rules of the season you name, and builds the
best one. `mirum race my-car.json` measures and builds a car you changed. See [the race car](dragsters/race.md).

Parts are saved in a new folder in `Mirum` in your home folder, or where `--out` says. `view.html` in that folder is
the 3D view. It has the mesh inside it and works offline. **Cut through** shows the inside, and **Steps** lists how it was made.

Its **Slice** tab turns the part into a print: choose the material, infill and wall thickness, see the weight and about how
much force breaks it, compare settings, and save a 3MF for Bambu Studio. **Test bar** breaks
a bar of the material, and takes the result of one that you broke yourself. See [Slice a part](slicing.md).

## Change the steps of a part

```bash
mirum edit                        # pick one of your parts
mirum edit "C:\Users\me\Mirum\bracket-20261226-101500"
mirum edit motor-housing          # or start from a ready-made design, or a .mir file
```

This opens an editor in your browser, on your own computer, with the steps on the left as in Inventor or SolidWorks:
each sketch inside the extrude that uses it, and each tool inside the cut or join that uses it. The steps are the part's
Reverie design. Everything you describe to ChatGPT has them, and so do `motor-housing` and `valve-manifold`.

- **Change a step:** click it, or click a face of the part to open the step that made it. Type a number, a unit such as
  `0.5 in`, or a formula such as `width / 2`. The part is built again from that step on.
- **Sizes** are shared by the steps that use them. A step's panel says so, and can use its own value instead.
- **Sketches:** change every point, line, arc and circle by its numbers, split a line, or change the plane. Openings and rounded edges stay
  on the line they were on when you split another one or take it away.
- **Add** a boss, cut, hole, fillet, chamfer, shell, pattern, or under **More** a taper, tube or turned shape. It starts at
  a size that fits, and you change it from there.
- **Order:** drag a step up or down, or use Earlier and Later. The arrow beside a step shows the part as it was after it,
  and new steps then go there.
- **Rename**, **delete**, **undo** and **redo** work on every step, and **Reverie code** has the same design as text.

A change that cannot be built is marked on its step, with the part shown as it is before it. **Save part** builds and checks the
part as `mirum build` does and puts it in a new folder, with its STEP file and drawing. The part you opened stays as it was. If you
stop without saving, the design is kept as a `.mir` file.

What it cannot do yet:

- The rocket chamber, glider, equipment bay and dragsters are made by fixed code, so they have no steps. Change their sizes instead.
- Sketches change by their numbers, not by dragging points.
- New features go on flat faces that look straight along X, Y or Z.
- Edges can be picked where an extrude made them, and faces also on turned, swept and lofted steps. In a pattern only the first copy has them.
- A step cannot be switched off for a while. Delete it and undo.
- A design that uses components can be built, but not opened here. Change its `.mir` file instead.

The page is served by the `mirum` you started, to your own computer only, under a new secret address each time, and goes away
when you press Enter there. Nothing is sent anywhere.

## Electrical components

`mirum list components` has batteries, screens, fans, motors, switches, sockets, resistors, capacitors, coils and chip packages, each with its
leads and a model for the simulation. `mirum make fan --set frame=40` builds one. See [Components](components.md).

A short file next to an assembly wires it: Mirum chooses the wires, simulates the whole, finds the way of each wire through the housing and gives you the list to cut them by.
`mirum build examples/devices/desk-fan/desk-fan.mir` shows it. See [Devices](devices.md).

`mirum chip examples/chips/processor.mir` makes a chip: from registers and formulas to its gates, its layout on four layers of metal and the GDSII file that a factory reads. See [Chips](chips.md).

## Assemblies: things made of several parts

```bash
mirum make laptop-enclosure                 # a ready-made one, to look at and change
mirum edit laptop-enclosure                 # move its parts, or start your own from it
mirum describe "an open box 100 x 70 x 40 mm with a screwed-on lid"
mirum build examples/assemblies/lamp-case/lamp-case.mir   # a circuit board in its case
```

An assembly is one design that places others. Mirum builds each different part once, puts every copy in its place, and
measures between all of them. You get:

| File | What it is |
|---|---|
| `NAME.step` | All the parts in place, as one assembly with named parts, for any CAD program |
| `parts/` | The design and a STEP file of each different part, and of each whole circuit board. The file of a bought part is there as it came |
| `boards/` | What Mirum knows about each circuit board: its source, its checks and its solid |
| `parts-list.csv` | Every part with its quantity, size and volume, and for bought parts the maker and the part number |
| `NAME.mir`, `mirum.lock` | The design that places the parts. Keep the folder together: it names the ones in `parts/` |
| `report.json` | Which parts touch and which overlap, and every measurement |

**Parts that overlap** are named, with how much, as a failed check. Parts that touch nothing are only mentioned, because a
gap can be meant. A design can also ask for a smallest gap, such as `check clearance(battery, board) >= 2 mm;`.

**In the 3D view**, **Pull apart** moves the parts away from each other to look inside, and **Slice** prints one part at a time.

**In the editor** the list on the left has the parts instead of steps:

- Click a part to move it, turn it, repeat it in rows or in a ring, or attach a point of it to a point of another part.
  What is attached moves along.
- **New part** adds a block to change into what you need. **Place** adds one more of a part you have.
- **From a file** adds something you have already: a part or an assembly that Mirum made, a ready-made one, a circuit board, or a STEP file.
  Pick it from the list, or type where the file or folder is.
- Double-click a part to change its own steps. All copies of it change.
- A size with the same name and value in several parts is one size: make the box longer and its lid follows.
- Parts that overlap are marked as soon as they do.
- **Points**, under the sizes of a part, are where other parts attach. **Add** one and click a flat face for its middle, or the round
  edge of a hole. A point follows a size of the part when it lies exactly there, and its numbers can be changed.

### Bought parts, such as motors and bearings

Download the STEP file that the maker offers, open your assembly with `mirum edit`, choose **From a file** and type where the file is
(`.step` or `.stp`). The part is placed like any other: moved, turned, repeated and attached.

- **Points.** Double-click it, choose **Add** under Points, and click a flat face or the round edge of a hole. Other parts attach there. Its shape
  stays as the maker made it.
- **Maker and part number** go there too. They come in the parts list and on the drawing, which lists the part as bought and does not draw it.
- **It counts as one part**, however many bodies the file has. What those do to each other is not checked. What they do to everything else is:
  overlaps, gaps, hinges and slides work as for a part made of steps.
- **What is refused:** a file without a closed solid, with surfaces that close no body, with a broken body, with more than 500 bodies or over 50 MB.
  Mirum says which it is. The file is read in a separate process with a time and memory limit.
- **Where the file is.** The saved assembly has it in `parts/` as it came, so the folder works on another computer. Mirum also keeps a copy beside its
  settings, in `mirum-solids`, for assemblies that are not saved yet. A copy that nothing used for half a year is deleted.

In Reverie it is a design of its own, `motor.mir`, that names the file by its hash (SHA-256):

```
language mirum "0.7";
solid motor
  export shaft = [0 mm, 0 mm, 48 mm];
{
  file = sha256:be11...;
  maker = "Some maker";
  number = "17HS4401";
}
```

With your ChatGPT plan, `mirum describe "a bracket that holds this motor" motor.step --as fit` can place the file as it is in what it designs. ChatGPT gets
its sizes, its holes and pictures of it, not the file and not its name.

### Circuit boards in an assembly

An assembly can hold a [circuit board](boards.md), written in Reverie or saved by KiCad. In the editor, choose **From a file** and give its
`.mir` file, its `.kicad_pcb` file or the folder that `mirum board` made. In Reverie, name the board like any other design and
keep its file beside the assembly:

```
use assembly lamp = lamp;                                  // from lamp.mir or lamp.kicad_pcb
place lamp_board = lamp { attach = [under_hole_1, case_body.post_1]; }
```

Mirum makes the board, simulates and checks it as `mirum board` does, and then builds it into the assembly:

- **Its size, holes and parts are real.** The parts on it are plain boxes and cylinders of the size of their packages, and count as
  one part with the board in the parts list. Whatever touches or hits one of them is found and named, such as
  `Lamp board: J1 and Cover overlap by 12 mm3`.
- **Its checks count.** A board that breaks a rule, or that does not stand its voltages and currents, fails the assembly.
- **It is kept with the assembly.** Opening or building the saved folder again needs neither the circuit engine nor a network. After you change the
  board's file, select the board and choose **Make it again**. What is attached to it stays attached. Mirum also makes it again when you
  change the copy of its source in `boards/`. **Change its Reverie text** does the same inside the editor.

**A new board for a case.** Give the case a point on top of each post, select it in the assembly and choose **Make a board for it**. Say how much
gap you want and how thick the board is. The new board has the outline of the inside less the gap and a screw hole over each post,
and stands on the posts at once. It has no circuit yet: add its parts and nets in its Reverie text.

- The posts have to point up in the case's own design, and their tops have to be at one height.
- The case has to be closed all round at that height, with nothing standing up through the board.
- A board has straight sides, or is a rectangle with round corners. At any other round wall it becomes short straight lines that stay inside, and
  the editor says how far.

### Hinges and slides

A part of an assembly can turn or slide, and Mirum checks its whole way. Add a joint after the parts, in the Reverie text of the assembly. The first
line has to say `language mirum "0.7";` for that.

```
joint lid_hinge = hinge { moves = [lid]; axis = "X"; through = case.hinge_line; from = 0 deg; to = 110 deg; at = 30 deg; }
joint pull = slide { moves = [drawer]; axis = "Y"; from = 0 mm; to = 60 mm; }
check moves(lid_hinge, pull);
```

- **Where it stands.** `place` says where a part is at 0, and `at` is the position that is built and saved. Without `at` it stays at 0.
- **What moves along.** Whatever is attached to a moving part goes with it. A joint can ride on another one: a drawer in a door says `on = door;`.
- **What is found.** A collision is a failed check, such as `Pull: Drawer hits Stop from 20 mm to 30 mm`. Mirum measures how far the parts are apart and
  goes on only as far as they could not meet, so that a thin part in between is found too.
- **Parts that touch,** such as a pin in its hole, are looked at every 0.1 mm of the way. A collision smaller than that can be missed there, and Mirum says so.
- **Several joints** in one check are also tried at all their ends together, but not on every way between. Forces, bending and play are not checked.

**In the 3D view** there is a slider for each joint. It is red where something is hit, and what hits there turns red too.

**In the editor**, select a part and choose **Make it a hinge** or **Make it a slide**. Then set its range, its axis and, for a hinge, the point that its line goes
through. Drag the slider to look, and let go to keep that position. What is in the way is listed under it a few seconds later.

**The STEP file** holds one position and no movement. `mirum build chest.mir --at lid_hinge=45` builds another one.

`mirum make laptop-enclosure` has a lid that opens. [The language](plans/checked-engineering-v1/phase-3-framework-language/LANGUAGE-0.7.md) says exactly what is checked.

What each thing does with an assembly:

- **Drawing:** `NAME-assembly.pdf` has the whole with its outside sizes, the parts pulled apart with numbers and the parts list, and
  the drawing of each part. [Drawings](drawings.md#assemblies) says how to give each part its material.
- **SolidWorks:** open `NAME.step` there as an assembly. `mirum solidworks` makes the step-by-step script of one part, from its
  file in `parts/`.

What it cannot do yet:

- Each circuit board is simulated on its own. Nothing is simulated from one board to another, and chips and screens that are not on
  a board are plain blocks.
- The heat of a board does not reach the parts around it.
- A bought part is its shape, its points and what you write about it. Mirum does not find, price or order parts, and does not know what
  they weigh or can hold. Meshes (STL, OBJ, 3MF) cannot be placed.
- An assembly takes up to 400 different parts and 6,000 placed ones. A circuit board counts as one of each.

## Describe a part, with your ChatGPT plan

```bash
mirum login
mirum describe "a 90 degree bracket, 60 x 40 x 5 mm, two M6 holes on each side, with a rib"
mirum describe "a board that holds a hobby servo in the middle, from 5 V"
```

`mirum login` opens your browser at OpenAI, where you sign in and allow Mirum to use your plan. The plan has to
include that; OpenAI decides which do. Mirum never sees your password.

ChatGPT answers with sizes for a ready-made shape, or with a design in Reverie, Mirum's design language: one part, an
assembly of several, [a circuit board](#describe-a-circuit-board), or [a device](#describe-a-device) with both. When parts of an assembly overlap, or collide when they
move, Mirum tells ChatGPT which, as part of the same two repairs. Reverie is data:
the compiler checks it and the CAD kernel builds it. **Mirum does not run code that a model wrote here**, which is
why this needs no sandbox. If the compiler or the kernel refuses a design, Mirum sends the reason back at most twice,
so each time you describe something or answer a question uses one to three requests. A device may go back four times, which makes five. You see the sizes and what was assumed before anything is built.

Mirum checks that the result is one valid solid. It cannot check that it is what you meant, so look at it first.

- Your sign-in is kept in one file in a folder that only your user can open: `%LOCALAPPDATA%\Mirum` on Windows,
  `~/.config/mirum` elsewhere. `mirum logout` revokes it.
- Your description goes to OpenAI, and so do pictures and sizes made from files you add. Nothing goes to Mirum, which has no server here.
- See or limit what Mirum uses at <https://chatgpt.com/settings/usage>.
- `mirum models` lists the models your plan offers, and `mirum models --use NAME` picks one.

A build stops at its time limit and, on Windows and Linux, at 6 GB of memory. macOS does not enforce the memory limit.

### Describe a device

Ask for a thing that runs on electricity, and you get both halves of it, the circuit board and the housing, made to fit each other:

```bash
mirum describe "make me a motor"
```

That is, for example, a case with its lid and screws, a motor with its shaft, and a board that drives it. If you want only one half, say so: "the circuit for a
motor", or "a housing for a motor". Before anything is built you see the parts of the board, what the simulation shows, and where each wire goes.

A board that merely overlaps nothing does not fit yet. So Mirum also checks, on the finished parts:

| Check | What it takes |
|---|---|
| The board is held | A post or a shelf touches the board around every screw hole. A board without screw holes has to touch something |
| Its soldered legs are free | 2 mm of room under each |
| A plug goes on | 17 mm of room above the board at a pin header |
| Every wire has a way | A wire 2 mm thick finds a way from each connector to the outside, or to the part it goes to. A round opening of 5 mm is enough, and in a device of more than about 15 cm Mirum may ask for a wider one |

What does not fit goes back to ChatGPT, and so does a circuit that does not do its job, up to four times for a device. If something still does not fit
then, Mirum builds it with that check marked as failed.

In any other assembly with a circuit board Mirum does not know where the wires should go. There it tells you in a note what does not seem to fit, and fails
nothing.

- **What you buy is a plain shape**: the motor itself, a battery, a screen. In the simulation a motor is the resistance and the inductance of its winding, so you see
  the current it takes at most, and not how fast or how strongly it turns.
- **Screws are plain cylinders**, and Mirum does not check that a shaft, a bearing or a gear carries its load.

### Describe a circuit board

Say what the circuit has to do, and what it runs from:

```bash
mirum describe "blink two red LEDs in turn, about once a second, from a 9 V battery"
```

ChatGPT writes the board in Reverie. Mirum then lays the tracks and simulates the circuit, which takes a few seconds, and only after that shows it to you:

1. **ChatGPT asks** when you have to decide something, such as what feeds the board.
2. **Mirum tries the board.** If the circuit does not do what it has to, what the simulation showed goes back to ChatGPT, as part of the same two repairs.
3. **You check it.** You see what was assumed, what each pin of a connector is, the parts and their values, and what the simulation shows
   at the connectors, such as `SIGNAL goes between 100.7 mV and 4.15 V at 49.21 Hz, and is up for 1.488 ms each time.`
4. **Change a value** by its number, and Mirum simulates the board again before it asks you once more. Enter builds it.

You get the same files as from [`mirum board`](boards.md): the page, the KiCad project, the solid and the source. `--yes` leaves out step 3.

A board that breaks no rule can still do nothing. So Mirum refuses a described board whose checks do not say what it has to do, and tells you what
the simulation showed whether they hold or not. If something still does not hold after two repairs, you can see the board, marked as not right.

What Mirum cannot do here:

- **Chips, potentiometers, buttons, fuses and crystals are not simulated.** They are placed and wired. Mirum names them and says that nothing is known
  about what the board does with them. It cannot write or run the program of a microcontroller.
- **Motors, speakers and sensors are only a load.** They are not on the board. In the simulation each is a resistance, with an inductance if it is wound, or a
  current that it draws from the supply. Mirum checks the tracks for that, and says at which connectors nothing was plugged in.
- **Nothing over 60 V.** Have mains voltage designed by an expert.
- **The parts are ordinary ones, not a certain maker's.** Compare them with their datasheets before you order.

## Add a drawing, picture, 3D file or video

Put the file's path in the description. In the menu, press `d` and drag the file into the window, or drag it in at the
first question. In a command, it is a word like any other:

```powershell
mirum describe "C:\My parts\bracket.png" --as make
mirum describe "make it 20 mm longer and add a rib" "C:\My parts\bracket.step" --as change
mirum describe "a cover that fits this" "C:\My parts\walk around.mp4" --as fit
```

Quotes are only needed around a path with spaces. `@bracket.png` works too. Up to two files at a time.
Mirum does not open a path on a network share (`\\server\...`): copy the file over, or use its drive letter.

| File | What Mirum takes from it |
|---|---|
| STEP, IGES, 3MF | Exact size, volume and, for STEP and IGES, every round hole, measured on your computer |
| STL, OBJ | The same without holes. They store no unit, so Mirum asks for it |
| PDF, DXF | The printed sizes, checked against the numbers in the file's own text |
| PNG, JPEG, WebP, BMP | The printed sizes and the form, as ChatGPT reads them. You check them |
| MP4, MOV, WebM, MKV, AVI | Up to 8 still pictures, read like a photo |

**Limits:** 20 MB for a file, 1 GB and 10 minutes for a video, 6 pages of a PDF, and 2.5 minutes to read one file.

**Video:** the ChatGPT sign-in takes pictures but no video or sound, so Mirum picks sharp frames spread over the video and
leaves out the ones that repeat. Walk slowly around the part, and hold a ruler or a drawing with sizes in view. What you
say in the video is not heard, so type it. Eight pictures cover a short video best.

**What the file is for** changes the result, so Mirum asks, or you say it with `--as`:

- `make`: this is the part to make. The only choice that takes sizes from the file as fixed.
- `change`: start from this part and change it as you described.
- `fit`: the new part has to fit this one.

**Which sizes count:** your own words always win. After them come sizes measured on a 3D file, then printed ones that the
file's own text or you confirm. Mirum lists what ChatGPT read. Press Enter if it is right, or type `2 45` to correct
number 2. An estimate is never treated as a fixed size. With `--yes` nobody checks the list, so sizes that were only read
from a picture stay a guide.

With `make`, the finished STEP part is measured and compared with those sizes, and with a 3D file's size, volume and
number of holes. A difference is shown as a failed check. Matching numbers do not prove that the shape is the same.

ChatGPT gets pictures that Mirum drew again from the file, and the sizes. The file itself, its name, its folder and its
hidden data, such as where a photo was taken, stay on your computer. A picture shows what it shows, so look at what else
is in the photo. Files are read in a separate process with a time and memory limit and no access to your sign-in through
its environment; it is not a sandbox, so add only files you would also open yourself. Each picture, drawing or video costs
one more request (two if the first answer is unusable), and its pictures go along with every request for the design, so it
uses more of your plan than text.

## Simulate a circuit

`mirum circuit my-board` simulates a KiCad schematic or a SPICE deck and opens a page with the voltages on the schematic, plots and
sliders. See [Simulate a circuit](circuits.md).

`mirum board my-board` makes a circuit board from Reverie, or opens one that KiCad saved. It checks the board, tests its voltages and
currents, and builds its solid. See [Make a circuit board](boards.md).

## What still needs the Docker version

- Mirum's older pipeline, where the model writes CadQuery code. That code must run in the Linux sandbox.
- The PicoGK builder for the rocket chamber. The terminal version builds the same shape from the same sizes with its
  own mesher, because Mirum has PicoGK's runtime only for Linux. The same checker judges both.
- The beam, plate and heat pages, and the CAD evaluations.

## For developers

`pyproject.toml` packages `mirum_terminal/` with the parts of `backend/` it uses. From a checkout:

```bash
uv venv --python 3.12 && uv pip install -e . pytest==8.3.3 hypothesis==6.168.5
uv run --no-sync pytest mirum_terminal/tests
```

`.github/workflows/terminal.yml` installs it as above on Windows, macOS and Linux and builds every shape.
