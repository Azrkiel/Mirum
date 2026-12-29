# Components, wiring and chips: from a single resistor to a layout that a factory reads

Date: 2026-12-29. Status: design.
Basis: Mirum `main` at `58f591e`, `describe/devices` at `0f5b68b`, Morpheus (`Azrkiel/mirum-kernel`) at `aace844`, circuit engine 0.4.0.
It goes on from [circuit boards](2026-12-26-circuit-boards.md) and [assemblies](2026-12-26-finish-assemblies.md).

What Kevin asked for on 29 December 2026, in Kevin's words:

> the next step is to be able to create advanced and sophisticated integrated circuits and potentially even chips in a design output. this
> will be in addition to the advanced assembly aspect of mirum.

> for the next step, mirum should be able to produce electrical components like batteries, screens, resistors, capacitors, fans, etc.
> including all of the wiring.

> feel free to look up patents and look what ever resources you need to create the product

## 1. In short

- **Components become real.** A battery, a screen or a fan is a design in Reverie with its true form, its terminals, a model for the
  simulation, and what it stands. Today they are plain blocks (section 3).
- **Wiring is a design of its own.** A new Reverie unit, `device`, says what is joined to what. Mirum chooses the wires, finds their way through
  the housing, builds them as solids, and simulates the whole device: battery, wires, boards and loads together.
- **Chips are designed down to the layers of a real factory process.** A new unit, `chip`, says what a digital circuit does. Mirum turns it into
  gates, places and wires them, and writes GDSII, the file that chip factories read.
- **Every result is checked by a program that did not make it**, the way KiCad and ngspice check the boards.

## 2. Choices taken, and why

Kevin left the choices to the lead. Each stands here so that it can still be changed.

| # | Choice | Why | What it costs |
|---|---|---|---|
| 1 | A component is an ordinary Reverie design that Mirum writes from sizes | It can be edited, placed, drawn, saved as STEP and sliced like everything else, with no new geometry code | Forms follow what Reverie's steps can do |
| 2 | Forms come from published standard sizes, not from makers' CAD files | Those files have licences of their own, and Mirum wants to own what it gives away | A component is a typical one. The exact one comes from the maker's STEP file, as today |
| 3 | A component carries its sources and says what is typical | A battery's resistance depends on the maker, its age and the cold | Numbers have to be replaced by those of the part that is bought |
| 4 | `device` is a unit beside `assembly`, not a change to it | Assemblies keep their records and certificates byte for byte, as every version did | One more file |
| 5 | A wire is a solid in the assembly like a bought part | Overlaps, the parts list, the STEP file and the 3D view work at once | A wire does not bend when a lid opens |
| 6 | Mirum does not design clips, channels or frames for the wires | See section 5: a patent in force covers working those out from the routes | A person adds them |
| 7 | The first process is SkyWater's SKY130, 130 nm | Its rules, cells and transistor models are public under Apache 2.0, chips are made in it, and its BSIM4 transistors run in Morpheus's engine already (section 6) | An old process: slow and large beside today's processors |
| 8 | The first chips use the factory's own standard cells | They have been made and measured. A cell that Mirum drew has not | Mirum's own transistors come in K4 |
| 9 | The files of the process are fetched, pinned by SHA-256, and not kept in this repository | As with the engine. A chip can then name exactly what it was made from | The first chip needs a network |
| 10 | Chip layout starts in Python in this repository | It can be read, tested and changed quickly. It moves to Morpheus when speed asks for it | About a thousand cells for now |

## 3. What exists today

| | Can | Cannot |
|---|---|---|
| Circuits | Simulate at rest, over time and frequency, noise, digital parts, BSIM3 and BSIM4 transistors, KiCad drawings | Anything about the space around the circuit |
| Boards | Write in Reverie, place, route (about 40 parts), check, test voltages, KiCad files, a solid | Pins in a grid, matched lengths, controlled impedance |
| Parts on a board | A box or a cylinder with the size of the package | Leads, lenses, windings, markings |
| Batteries, screens, fans, motors, switches | A plain block that somebody draws, or a maker's STEP file | Terminals, voltage, current, limits |
| Wires | On `describe/devices`: whether a wire 2 mm thick would find a way | The wire itself: way, length, thickness, color, voltage lost, heat |
| Several boards | Placed together | Simulated together |
| Chips | A board can hold one, and its pins can be named | What is inside |

## 4. Components (stages P1 and P2)

`mirum make battery-cylindrical --set size=21700` makes one. `mirum list components` shows them all. In an assembly, `use assembly cell = battery_cylindrical;`
places one with its usual sizes and `battery_cylindrical_21700` another, and a file of that name beside the assembly comes first.

| Group | Components |
|---|---|
| Batteries | Cylindrical cell (18650, 21700, AA and others), coin cell, lithium pouch with its leads, 9 V block, a pack of cells in series and parallel with holders and nickel strips |
| Screens | OLED and TFT modules: glass, frame, active area, board, pin row |
| Air and movement | Axial fan with twisted blades, motor and struts, DC motor, loudspeaker, buzzer |
| Resistors, capacitors, coils | With leads and for the surface: axial, chip, electrolytic, disc, film, drum and ring coils, trimmer |
| Semiconductors | LED, diode, TO-92, TO-220, SOT-23, SOIC, LQFP, QFN, DIP |
| To touch and to join | Rocker, slide and push switch, USB-C socket, barrel jack, pin rows, screw terminals, JST plugs, fuse with its holder |

Each has:

1. **A form** as one Reverie part, or an assembly where the pieces are really separate, such as the rotor of a fan.
2. **Terminals**, exported as points, each with the direction from which a wire comes. `cell.plus` and `cell.minus`, not coordinates.
3. **A model**: a sub-circuit in SPICE. A battery is its voltage at a charge, behind its resistance. A fan is the current that it draws at a voltage.
4. **Limits**: volts, amps, watts, degrees. A check compares the simulation with them.
5. **Where the numbers come from**, and which of them are typical ones.

**P2: the same forms on circuit boards.** A SOIC-8 on a board gets its body and eight bent leads in place of a box. The size that a housing has to
respect does not change, so nothing that fitted stops fitting.

## 5. Wiring (stages W1 to W3)

```
language mirum "0.8";

device desk_fan {
  use assembly body = desk_fan_body;

  part BT1 = battery { at = body.pack; charge = 0.8; }
  part S1 = switch { at = body.rocker; closed = 1; }
  part M1 = fan { at = body.blower; }

  net PLUS = [BT1.plus, S1.a];
  net ON = [S1.b, M1.plus];
  net GND = [BT1.minus, M1.minus];

  wire GND { size = "22 AWG"; color = "black"; }
  automatic;

  simulate op;
  check current(M1) <= 250 mA;
  check lost(PLUS, ON, GND) <= 200 mV;
  check runtime >= 6 h;
  check wiring;
}
```

- **Which wires.** A net of n places gets n - 1 wires, along the shortest tree between its terminals, unless the source says which. The thickness comes
  from the current: the thinnest common size that stays cool enough and loses little enough voltage.
- **The way.** The free room of the finished assembly is a grid. A search finds the shortest way that keeps clear of every part, prefers to run along walls
  and beside other wires, and bends no tighter than the wire allows. The result is a line with round bends, and then a solid.
- **What comes out:** the assembly with its wires as STEP, a list to cut them by (from, to, size, color, length with something to spare), a wiring diagram and
  the page.

| Check | Rests on |
|---|---|
| Does the wire get too warm? | Its resistance (ASTM B258 sizes, copper at temperature) against heat given to still air at 10 W/m²K, the figure that the board test uses. Wires in a bundle share it |
| How much voltage is lost? | The simulation, with every wire in it as a resistance |
| Is there something that stops a short circuit? | A battery that can give more than its wires stand needs a fuse or a protected pack before anything else |
| Is each part inside its limits? | The simulation against the limits of section 4 |
| Does it fit? | Measured on the solids: no wire goes through a part, and no bend is tighter than two and a half times the thickness, counted from the middle of the wire |

**W3: several boards at once.** A board in Reverie is a sub-circuit between the pins of its connectors. Its own test sources and loads fall away, and what the
device joins to it takes their place.

### Patents that were read

Not a legal opinion. Mirum uses none of the claims as they were read, and the search ideas are far older: Lee's wave (1961) and A\* (1968).

| Patent | About | What follows |
|---|---|---|
| [US 11,748,547](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11748547) (priority 2018) | Routes for the connections of a large electric component without conflicts, **and from those the frame that carries them** | Every independent claim that was read includes the frame. Mirum designs none (choice 6) |
| [US 7,792,662](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7792662) (2006, Caterpillar) | Hoses and harnesses routed by simulated ants and genetic search | Listed as [expired](https://patents.google.com/patent/US7792662B2/de) for fees. Mirum uses neither method |
| [US 7,403,876](https://patents.justia.com/patent/7403876) (2003, Yazaki) | Correcting a path with the larger of two bending radii, one from what a worker's hands can do | Mirum has one radius, from the wire |
| [US 11,893,320](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/11893320) (Dassault Systèmes) | Laying a harness flat for a drawing, around angled backshells | Mirum gives a list of lengths and no flattened harness |
| [US 5,856,927](https://patents.google.com/patent/US5856927) (1995) | Placing and wiring chips with boundaries that grow | Expired. The chip router follows PathFinder (McMurchie and Ebeling, 1995), as the board router does |

US 7,437,688 (element routing) could not be read. Someone who sells a product built on this should have a patent lawyer look.

## 6. Chips (stages K1 to K6)

```
language mirum "0.9";

chip dimmer {
  process = "sky130";
  clock clk = 50 MHz;
  input reset;
  input level[8];
  output light;

  register count[8] = 0;
  count <- count + 1;
  light <- count < level;

  check behaves;
  check timing;
  check layout;
}
```

| Step | What Mirum does | Checked inside by | Checked outside by |
|---|---|---|---|
| 1. Meaning | Reads the registers and formulas, and can run them | Reverie's own evaluation | |
| 2. Gates | Turns each formula into gates of the factory's library | Both versions run side by side on random and corner inputs | Yosys proves both equal. Icarus runs the factory's own cell models |
| 3. Places | Rows of cells with supply rails and ties to the wells | No overlap, every cell on the grid | |
| 4. Wires | Four layers of metal on the process's own grid, by negotiated congestion | Its own reading of the drawn shapes: every net whole, none touching | KLayout and Magic with the process's own rules. Netgen compares the transistors |
| 5. Speed | Delays from the factory's measured tables, and from each wire's own resistance and capacitance | | Transistors of the slowest path in Morpheus's engine, and in ngspice |
| 6. Files | GDSII, Verilog, SPICE, a page that shows every layer | Read back and compared shape by shape | The same tools open them |

**The first test, before any of this was built.** An inverter of SKY130 in Morpheus's engine 0.4.0, with the factory's BSIM4 models: the output is within 1.1 mV of
ngspice 41 over the whole curve, and falls after 30.36 ps against 30.35 ps. The run takes 0.3 s.

### What a layout from Mirum shows, and what it does not

| It shows | It does not show |
|---|---|
| The drawing follows the rules that the process publishes | That a factory accepts it. A factory runs its own rules and asks for more: seal ring, filling, antennas, pads |
| The transistors and wires in the drawing are the circuit that was meant | That the circuit meant is the right one. That is what the tests of `behaves` are for |
| It is fast enough by the factory's tables at the corners that were computed | That a real chip is. There is no measurement until one is made |
| The size, and an estimate of the power | Aging, static discharge, radiation, or anything safety depends on |

**How large.** About a thousand cells at first. That is a motor controller, a decoder or a very small processor. A phone's processor has billions of
transistors in a process whose rules are secret, and is out of reach for anything open. Mirum says so instead of drawing something that looks like one.

**Making one** costs money and takes months. Shared runs on SKY130, GF180 and SG13G2 go on in 2026 ([Tiny Tapeout](https://tinytapeout.com/),
[a guide to the routes](https://asicinventor.com/guides/rtl-to-gds-open-source)). Mirum orders nothing and sends nothing anywhere.

### Licences

| What | Licence | How Mirum uses it |
|---|---|---|
| [SKY130 cells](https://github.com/google/skywater-pdk-libs-sky130_fd_sc_hd) and [transistor models](https://github.com/google/skywater-pdk-libs-sky130_fd_pr) | Apache 2.0 | The cells that Mirum uses are packed into the repository, so that a chip needs no network. A chip's GDSII contains them, so the notice goes with it. The transistor models are only used in checks outside |
| [SKY130 rules](https://skywater-pdk.readthedocs.io/en/main/rules/periphery.html) | Apache 2.0 | The numbers are in Mirum's code, with their names |
| KLayout, Magic, Netgen, Yosys, Icarus, ngspice | GPL, MIT-like, ISC, BSD | Run beside Mirum in checks. No code is copied, and nobody needs them installed |

## 7. Stages and gates

One pull request for each stage. The cases of each gate are frozen before its first scored run.

| Stage | Delivers | Gate |
|---|---|---|
| **P1** | The component library, `mirum list components`, terminals, models, limits | Every component at its usual sizes and at 5 random valid ones: one closed, valid solid for each piece, no overlap, outside sizes within 0.01 mm of what was asked, every terminal on its metal within 0.01 mm. Every model runs in the engine and gives its rated current within 1% |
| **P2** | The same forms on boards | Each body has the size that its package had before, and each lead ends on its own pad or in its own hole. The example boards still pass every check |
| **W1** | `device`: names, nets, simulation, checks | At least 10 right and 10 wrong examples for each new word. Voltages and currents within 1e-6 of the circuit solved by hand. Files of 0.1 to 0.7 stay byte for byte the same |
| **W2** | The way of every wire, its solid, thickness, the list and the page | On 30 housings at random: every wire that can be laid is laid, none overlaps a part by exact solids, and no bend is too tight. Length at most 1.3 times the shortest way on the same grid |
| **W3** | Boards inside the simulation of a device | The board alone and the board in a device with the same supply give the same voltages within 1e-6 |
| **K1** | From `chip` to GDSII, for one clock and SKY130 | 12 frozen chips of 5 to 600 cells: every one wired, no fault by KLayout's and Magic's rules, Netgen finds the same circuit, Yosys proves the gates equal to the source. 30 layouts with one planted fault each: Mirum's own check finds all |
| **K2** | Speed from tables and wires, the slowest path as transistors | Delay of each cell within 5% of the factory's table by an own reading, and of the path within 15% of ngspice with the same wires |
| **K3** | A chip in its package, on a board, in a device | The chain of files from `chip` to the assembly, each named by the hash of the one before |
| **K4** | Transistors that Mirum draws: amplifier, oscillator, voltage reference | No fault by both rule decks, the same circuit by Netgen, and simulated with the extracted wires |
| **K5** | Memories, several clocks, a thousand times more cells, in Morpheus | To be set when K1 to K4 are done |
| **K6** | What a shared run asks for: frame, pads or tile, filling, antennas | The checker that the run itself publishes finds nothing. Paying and sending stay with the person |

## 8. What this does not cover

- **Chemistry and light.** A battery is a voltage and a resistance, not a cell that ages. A screen shows no picture.
- **Air.** The flow of a fan is its published figure. What a housing does to it is not worked out.
- **Radio.** Antennas, and what one wire does to its neighbor.
- **Safety.** Lithium cells burn when they are shorted, crushed or charged wrongly. Mirum asks for a fuse and names the limits, and that is no approval. A pack that people
  carry or sleep beside, and everything on mains voltage, needs someone qualified and the tests of the standard (IEC 62133-2, IEC 62368-1).

## 9. Risks

| Risk | What is done about it |
|---|---|
| Somebody takes a typical value for the value of their part | Each component says which numbers are typical, on the page and in the file |
| A wire finds a way that no hand can reach | The page shows the way. Mirum says that it does not check how the device is put together |
| A chip looks finished because it has a picture | The page says first which checks ran and which did not. A layout with an open net is never called finished |
| The factory's files move or change | Pinned by SHA-256. Mirum keeps what it fetched, and refuses anything else |
| The chip router is slow in Python | A work budget with a clear refusal. K5 moves it |
| Two sessions change the same files | `device` and `chip` are new files. What they touch in `cli.py` and `assembly.py` is small |
