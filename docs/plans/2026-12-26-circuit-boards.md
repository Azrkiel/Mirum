# Circuit boards: Morpheus designs, simulates and tests them, and reads and writes KiCad's files

Date: 2026-12-26. Status: design, second version (boards written in Reverie and made by Morpheus, and the voltage test,
are new).
Basis: Mirum `main` at `6c25830`, Morpheus (`Azrkiel/mirum-kernel`) `main` at `fc31e55`, KiCad 10.0.9.

What Kevin asked for on 26 December 2026, in Kevin's words:

> build assemblies then boards next. board should follow kicad's format, capable of simulating electrical current.
> everything should be owned within morpheus's design

> owned i meant morpheus can simulate voltage like kicad

> and not just voltage and current but everything else like it too

Asked whether Mirum should also design a circuit from a description, Kevin answered:

> yes, be able to produce the same results as kicad and be able to write with it. that should be a feature within morpheus:
> capable of doing pcb. it can test wether certain voltages will work on certain board types. with reverie, the
> engineering language, it should be able to code for morpheus' electrical boards. mirum should own the entire stack

Kevin also agreed that the compiled engine may be public while Morpheus's source stays private (section 6).

Kevin left the design choices to the lead ("you are the team lead so you got these two tasks, take them to completion").
Section 2 records each choice, so that any of them can still be changed.

## 1. In short

- **Morpheus gets a circuit simulator of its own.** It aims at everything KiCad's simulator offers. Section 4 lists all of
  it, from KiCad's manual, with the stage that brings each item.
- **Morpheus reads and writes KiCad's files itself.** Mirum never needs KiCad or ngspice installed. Both serve as outside
  checks in the tests, the way OCCT is the outside check for the geometry kernel.
- **Boards can start in either place.** Written in Reverie, Morpheus makes the board and saves it as KiCad files. Drawn in
  KiCad, Mirum opens that file. Section 5 says which file is the source.
- **Morpheus tests whether a voltage and a current will work on a board**, says where it fails and which rule says so.
- **A board becomes a part in an assembly**, with its outline, holes and components.
- **Current spreading through copper planes** is a later stage. KiCad has nothing like it.

## 2. Choices taken, and why

| # | Choice | Why | What it costs |
|---|---|---|---|
| 1 | Order: simulate, open KiCad's files, test voltages, check rules, make boards, route them | Each step is used by the next. The voltage test needs the simulated currents, and a router needs the rule check | Automatic routing comes late |
| 2 | The engine is a new crate, `circuit/`, in the Morpheus repository | It shares nothing with the geometry code, so the geometry kernel that Mirum pins stays the same | Two programs in one repository |
| 3 | It reaches Mirum as one compiled WebAssembly file that the app downloads. Section 6 has the conditions | The app runs on Windows, macOS and Linux and ships no Morpheus binary today. One file serves all three, runs in the page too, and cannot open files or the network by itself. An unsigned `.exe` can be stopped by Windows | About half native speed, to be measured. Needs the `wasmtime` package |
| 4 | The circuit comes from the schematic (`.kicad_sch`), the shape from the board (`.kicad_pcb`) | That is where KiCad keeps the simulation models. The two are compared by reference and net name, and a mismatch is reported | A board without a schematic can be placed but not simulated |
| 5 | KiCad 6 to 10 are read. An edited file keeps its own version. A new board is written in the KiCad 9 form (`20241229`) | KiCad 10.0.3 is reported to refuse the stamp that 10.0.4 writes, and 9 and 10 both open the KiCad 9 form ([report](https://github.com/2AMLogic/kicad-tools/issues/4378)) | New KiCad 10 items cannot be written in a new board |
| 6 | Newer files are refused with a reason, not guessed | KiCad 11's development format changes how footprint coordinates are stored (`20260616`), so an old reader would place parts wrongly without noticing | KiCad 11 needs its own small stage |
| 7 | One board has one source: a Reverie file or a KiCad file, never both. Section 5 has the rule | Two sources for one board would drift apart without anyone noticing | After an edit in KiCad, a Reverie board has to be handed over to KiCad or the edit is lost, and Mirum asks which |
| 8 | Transistor models for designing chips (BSIM, SOI, HiSIM, HICUM, VBIC) are left out. BSIM3 and BSIM4 came later, on request | They describe transistors inside a chip and come with a chip maker's data, not with a part you solder on a board. Each is a large project | A circuit that uses one is refused by name |
| 9 | Morpheus draws its own footprints from a package's dimensions, and also reads `.kicad_mod` files | KiCad's libraries carry a share-alike licence as a collection, and Kevin wants the whole stack owned | Common packages first. A rare one needs its dimensions or a file |
| 10 | The router is Morpheus's own | KiCad has no automatic router inside, people use a separate program for it | Simple boards only. Section 8 says how far it goes |

Choice 8 narrows what Kevin asked for, and the summary to Kevin named it.

## 3. What exists today

- Neither repository has any circuit, netlist or KiCad code.
- Morpheus is Rust with one direct dependency family (`serde`). It has sketches, extrusions, Booleans and an AP214 STEP
  writer. Its physics so far is Python: a beam, a structure and a thermal bar.
- The app people install (`mirum_terminal`) builds shapes with CadQuery and OCCT. Its package holds no Morpheus binary.
- Circuit work in the Morpheus repository publishes nothing by itself.

## 4. What KiCad's simulator covers, and when Morpheus does

From the Simulator chapter of [KiCad 10's Schematic Editor manual](https://docs.kicad.org/10.0/en/eeschema/eeschema.html) and
the device list in KiCad's [published reference](https://docs.kicad.org/doxygen/sim__model_8h.html). KiCad itself hands the
calculation to ngspice.

| What KiCad offers | Stage |
|---|---|
| **Analyses** | |
| Operating point (OP) | C1 |
| DC sweep over one or two of: voltage source, current source, resistor, temperature | C1 |
| AC small-signal | C1 |
| Transient, with start time, longest step and given initial conditions | C1 |
| Noise, with the share of each part | C5 |
| Poles and zeros | C5 |
| S-parameters, with Y and Z | C5 |
| FFT, Fourier analysis and distortion (THD) | C5 |
| Transfer function, sensitivity and small-signal distortion | C7 |
| Several analyses in one run (custom) | C1 |
| **Parts** | |
| R, C, L, coupled inductors, potentiometer | C1 |
| Voltage and current sources: DC, AC, sine, pulse, exponential, piecewise linear, AM, FM | C1 |
| Controlled sources E, F, G, H, polynomial ones included | C1 |
| Voltage- and current-controlled switches | C1 |
| Diodes, with breakdown, capacitance and temperature | C1 |
| Bipolar transistors (Gummel-Poon) | C2 |
| MOSFETs: levels 1, 2, 3, 6 and 9, and power MOSFETs (VDMOS) | C2: 1, 3, VDMOS. C5: 2, 6, 9 |
| JFETs (Shichman-Hodges, Parker-Skellern) | C2: first. The second is left out and refused by name |
| MESFETs (Statz, Ytterdal, HFET1, HFET2) | C5: Statz. Others on request |
| Behavioural R, C, L, V and I (formulas) | C2 |
| Random and noise sources | C5, from a fixed seed so that a run can be repeated |
| Transmission lines, without and with loss | C5 |
| BSIM3 and BSIM4 (levels 8, 49, 14 and 54) | Yes, without a channel that takes time to fill |
| BSIM1, BSIM2, SOI, HiSIM, HICUM, VBIC | Left out (choice 8) |
| Model files: `.model`, `.subckt`, `.param`, `.include`, `.lib` | C1: `.model`, `.subckt`, `.param`. C2: files and the LTspice and PSpice spellings |
| XSPICE code models and digital events | C6. Left out: `d_process` and `d_cosim`, which start other programs, nets of the kinds `real` and `int`, and a dozen rare analog blocks. Each is refused by name |
| IBIS pins: device, DC, rectangular wave and PRBS driver | C6 |
| **In use** | |
| Values as KiCad writes them (`4k7`, `10M` is mega) and as SPICE does (`10M` is milli) | C3 and C1 |
| Models guessed for R, L and C from the value field | C3 |
| Pin assignment, parts left out of the simulation, directives in schematic text | C3 |
| Signals: voltage of a net, current into a pin, power of a part | C1 |
| Signals from a formula | C4 |
| Plots, cursors, click to probe, OP values on the drawing | C4 |
| Measurements: min, max, RMS, peak to peak, their times, integral | C4 |
| Tuning a value by slider, many runs at once, E24 to E192 values | C4 |
| Save the setup (workbook), CSV and PNG | C4. KiCad's own workbook is read, not written |
| Convergence options (`gmin`, `abstol`, `reltol`, `cshunt`) | C1 |

## 5. KiCad's files

KiCad documents its formats at [dev-docs.kicad.org](https://dev-docs.kicad.org/en/file-formats/). They are text: nested lists in
parentheses. The page covers all versions from 6.0 and leaves some tokens marked "DOCUMENT ME".

| KiCad | Board stamp | Schematic stamp |
|---|---|---|
| 6 | 20211014 | 20211123 |
| 7 | 20221018 | 20230121 |
| 8 | 20240108 | 20231120 |
| 9 | 20241229 | 20250114 |
| 10 | 20260206 | 20260306, inferred from the release date |

Differences that a reader meets: KiCad 10 names a net where older versions number it (since `20251028`), KiCad 7 replaced the
simulation fields, and KiCad 8 turned the `Sim.Enable` field into an attribute.

**Nothing is lost.** The reader keeps every token and all the white space, known or not. An edit replaces only the bytes of
the value that changed. So the proof of a round trip is simple: a file that was read and written without an edit has the same
SHA-256, and after an edit every other byte is unchanged.

A first trial of that idea, 24.2 MB in 68 files (every board, schematic and symbol library of KiCad 7's demo projects),
came back identical. KiCad 8, 9 and 10 files still have to be tried. C3's gate asks for them.

**Schematic to circuit.** Morpheus follows wires, junctions, labels, power symbols, sheets and their pins, and gives each net the
name KiCad gives it. The check is KiCad's own netlist export of the same file.

**Board.** Outline (`Edge.Cuts`), holes, stack-up, footprints with their pads, tracks, arcs, vias and filled zones. Zones are
used as KiCad filled them. Mirum does not refill them, and it says so when a board has unfilled zones.

### Which file is the source

| The board starts in | Source | What Mirum writes | What happens after an edit in KiCad |
|---|---|---|---|
| Reverie | The `.mir` file | The KiCad files, marked with the hash of the `.mir` they came from | Mirum sees that the KiCad file is no longer the one it wrote. It never overwrites it. It asks: take the KiCad file as the source from now on, or make it new from Reverie |
| KiCad | The KiCad files | Only what the person asks to change | Nothing special. Reverie imports the board by content hash, as it does every other part |

### A board in Reverie

A new unit beside `design`, `part` and `assembly`, in the next language version. Its spec is written and checked against how
assemblies left the language before any code, as every Reverie version was. This is a sketch, not the grammar:

```
board blinker {
  let supply = 9 V;
  stack = { layers = 2; material = "FR-4"; thickness = 1.6 mm; copper = 35 um; }
  outline = { size = [50 mm, 30 mm]; corner = 3 mm; holes = [[4 mm, 4 mm, 3.2 mm], [46 mm, 26 mm, 3.2 mm]]; }
  part J1 = connector { pins = 2; package = "header-2.54"; at = [4 mm, 15 mm]; }
  part R1 = resistor { value = 330 ohm; package = "0805"; }
  part D1 = led { model = "red.lib"; package = "0805"; }
  net vin = [J1.1, R1.1];
  net led = [R1.2, D1.anode];
  net gnd = [J1.2, D1.cathode];
  source J1 = { supply = [vin, gnd, supply]; }
  route auto { width = 0.3 mm; clearance = 0.2 mm; }
  check current(D1) <= 20 mA;
  check voltage_spacing;
  check heating <= 10 K;
}
```

The Reverie front end stays in Mirum, as for shapes: it checks names, units and limits. Morpheus gets a plain board
description, and does the circuit, the footprints, placement, tracks, rule checks and KiCad files. ChatGPT can write such a
file from a description the way it writes parts today. Trying that with a live model needs Kevin's own yes first.

## 6. The engine

The engine solves the circuit's equations the way every SPICE program does (modified nodal analysis, Newton's method, implicit
steps in time). What a user and a reviewer can rely on:

- **No silent failure.** A circuit that does not settle, or a part that is not supported, gives a refusal that names the place. A
  result that did not converge is never shown.
- **Checks in every result:** how far the currents into each net are from summing to zero, and the power delivered against the
  power used at the operating point.
- **The same everywhere.** A work budget, not a clock, stops a run, and the same circuit gives the same digits on every computer.
- **Protocol** `morpheus_circuit_v1`: JSON in, JSON out. The file needs nothing from outside: no files, no network.

**How the app gets it.** Only the compiled engine becomes public. Morpheus's source stays private.

- The app downloads the file from its own place. It is not in this repository or its package, because this repository is under
  the MIT licence and the engine is not.
- The app pins the version and the SHA-256, and uses no other file.
- The file has its own licence, which does not allow copying or reuse. Names, debug information and source paths are stripped.
- It is out since 26 December 2026, at [Azrkiel/morpheus-circuit](https://github.com/Azrkiel/morpheus-circuit). Kevin saw the
  licence before it, and made the switch. A new version is shown to Kevin the same way.

**Original code.** KiCad is under the GPL, version 3 or later ([licences](https://www.kicad.org/about/licenses/)). Copying its
code would put Morpheus under the GPL. So Morpheus is written from KiCad's format pages, its manual and files it saved, and from
published descriptions of the models. No KiCad or ngspice code is copied or translated. Both run only as separate programs in
the checks.
KiCad's symbol and footprint libraries are CC-BY-SA 4.0 with an exception for designs made with them
([licence](https://www.kicad.org/libraries/license/)): a board may hold them, and Mirum does not ship them as a collection.

### Will this voltage work on this board?

Input: the board's material, thickness and copper, its tracks and gaps, and the voltages and currents of each net, taken from the
simulation or typed in. Output for each net: works, fails (where, by how much, and what would fix it) or cannot be told.

| Question | Rests on | How sure |
|---|---|---|
| Is the gap between two nets wide enough? | The spacing table of IPC-2221 (Table 6-1), the one KiCad's calculator uses: inner, outer bare, outer coated, above 3050 m | A design rule. Not a safety standard |
| Does a track get too hot? | IPC-2221: I = k dT^0.44 A^0.725, with k = 0.048 outside and 0.024 inside. [KiCad's calculator](https://docs.kicad.org/10.0/en/pcb_calculator/pcb_calculator.html) uses the same source | An estimate. Later measurements (IPC-2152) found it [too careful for inner tracks](https://resources.altium.com/p/ipc-2221-vs-2152-truth-about-pcb-trace-current-ratings), and it was tested to about 20 A |
| How much voltage is lost on the way? | Resistance of the copper at its temperature, from its length, width and thickness, vias included | Good for tracks. Planes come with B2 |
| Does the voltage go through the board? | Thickness times the electric strength on the laminate's data sheet, with a margin | An estimate. Age and damp lower it |
| Does the board take the heat? | The laminate's temperature limit on its data sheet: FR-4, high-temperature FR-4, aluminium core, polyimide | A comparison with the sheet |
| Does each part take it? | Voltage, current and power from the simulation against the limits given for the part | Only as good as the limits given |

Above 50 V AC or 120 V DC, or when a net is marked as mains, the answer is never a plain "works". It says that a safety standard
(IEC 62368-1, IEC 60664-1 or the product's own) asks for more than this table, and that someone qualified has to check it.

## 7. Where Kevin sees it

- `mirum circuit <project folder | .kicad_sch | .cir>` runs the analysis that the schematic asks for, prints the main values and
  saves a folder with a page. The page is offline like `view.html`: the schematic with voltages and currents on it, plots,
  sliders. The engine runs in the page, so a slider answers at once.
- `mirum board <.mir | .kicad_pcb>` makes or opens a board: the KiCad files, the rule check, the voltage test, the 3D shape as a
  STEP file and a page to look at.
- In an assembly, a board is one more part. Its mounting holes and connector positions are named points, so a case can be
  fitted to them. How exactly it is added follows the assemblies pull request, which is still being written.
- Mirum can also start a board from a case: outline and mounting holes as a new board, in Reverie or as a `.kicad_pcb`.

**Component bodies.** KiCad stores only a link to each component's 3D model. If the file is on the computer it is used. If not,
the component is a plain box from its outline in the footprint, and the height is asked for or marked as assumed.

## 8. Stages and gates

One pull request for each stage. A stage merges when every check on its last commit is green and its gate has passed.
Each gate's cases are frozen, with their SHA-256, before its first scored run. "K" is the Morpheus repository, "M" is Mirum.

| Stage | Where | Delivers | Gate |
|---|---|---|---|
| **1. C1** | K | `circuit/`: SPICE deck reader, OP, DC, AC, transient, the C1 parts of section 4 | See below |
| **2. C2** | K | Transistors, formulas, model files | Six circuits from KiCad's demos match ngspice. At least 40 single-device curves within 0.1% of ngspice |
| **3. C3** | K | KiCad files, schematic to circuit | Same SHA-256 after a round trip on at least 100 files, with at least 10 saved by each of KiCad 7 to 10. Same nets as KiCad's own netlist on every demo schematic. 10,000 damaged files: no crash |
| **4. C4** | M | `mirum circuit`, the page | Runs on Windows, macOS and Linux in the app's checks, same results on all three. A slider answers within 200 ms on the demo circuits |
| **5. V1** | K, M | The voltage test of section 6 | Every cell of the spacing table and at least 50 track sizes equal the formulas worked out by separate code. Voltage drop within 0.1% of closed forms. At least 30 boards with one planted fault each: all found, and named at the right place. No fault reported on their 30 repaired twins |
| **6. D1** | K | Rule check: clearance, track width, holes and rings, board edge, overlapping parts, unconnected and shorted nets. Circuit check: unconnected pins, outputs tied together, nets without a supply | On KiCad's demo boards and at least 60 boards with planted faults: every error of those kinds that KiCad 10's own check reports is reported, and nothing it does not, or the difference is explained case by case and frozen |
| **7. D2** | K | Makes a board from a description with places and tracks given: footprints, schematic, board, all as KiCad files | KiCad 10 opens and saves every file. Its rule check (`kicad-cli pcb drc`, with the schematic compared) and circuit check report no error. Footprints within 0.05 mm of the maker's or KiCad's own for at least 20 packages |
| **8. R1** | M | Circuits and boards in Reverie. After its spec | At least 10 right and 10 wrong examples for each new word. Older versions stay byte for byte the same. The blinker above goes from `.mir` to a KiCad board that passes KiCad's checks |
| **9. D3** | K | Places parts and routes tracks by itself, on one or two layers | On 30 frozen boards of 5 to 40 parts: at least 90% fully routed within the work budget, and every board it calls finished passes KiCad's rule check. A board it cannot finish is handed back with its open connections listed, never as finished |
| **10. B1** | K, M | The board's 3D shape, boards in assemblies. A new board from a case goes with the assemblies. **After assemblies are merged** | Volume within 1e-9 of the closed form. Hole positions within 1e-6 mm. Same bounding box as KiCad's own STEP export within 0.01 mm |
| **11. C5** | K, M | The remaining analyses and parts | Closed forms, and ngspice where it has the same analysis |
| **12. B2** | K, M | Copper planes: voltage drop, current density and an estimate of heating | Closed forms within 1% (strip, ring, via). Halving the mesh changes the answer by less than 2%. **Met:** 0.9% and 1.5% |
| **13. C6** | K, M | Digital XSPICE parts, IBIS | Digital: on 30 random circuits of each of 28 kinds, every change at the same moment as in ngspice, or the difference explained. IBIS: with other loads than those of the measurement, within 0.4% of the supply of a separate program, and of KiCad's own circuit for a ramp. **Met:** 0.2% and 0.03% |
| **14. C7** | K, M | Transfer function, sensitivity, small-signal distortion | Closed forms. On 13 circuits, each value changed a little and the circuit solved again: within 3e-5 of the largest. Slow waves sent through them: harmonics within 0.3%. ngspice where it agrees with itself, and each place where it does not has its reason. **Met** |
| **15. B3** | K, M | Large areas of copper on boards from a description and in Reverie, on every layer, with automatic tracks that lead to them | On 60 boards at random the same copper as a second program within 0.02 mm, and within 2% of what KiCad fills. The 30 boards of stage 9 with areas: at least 90% finished, none with a fault. **Met:** all 30. KiCad 10's own rule check of them is still to run |

**What the router can and cannot do.** It is meant for boards like a sensor, a small motor driver or a blinker: up to about 40
parts on two layers. It does not do chips with pins in a grid (BGA), matched lengths, controlled impedance, or quiet layouts for
radio and sensitive analogue parts. Its tracks pass the rules but are not what an experienced designer would draw. The places and
tracks that a person gives are kept as they are, and the result opens in KiCad to be improved by hand.

**C1's gate**

| Check | Target |
|---|---|
| Linear circuits with a closed form (dividers, bridges, ladders), OP and AC | 1e-9 relative |
| Diode and resistor, against the Lambert W form | 1e-9 relative |
| RC, RL, RLC and coupled coils in time, against the closed form | 1e-3 of the peak at default settings (5e-3 with Gear), and at least 20 times better with `reltol` 1000 times smaller. The ringing circuits ask for 250 steps a period |
| At least 60 frozen circuits against ngspice with tight settings | OP and AC: 1e-6 of the largest voltage plus 1 nV. Transient: 1e-3 of the peak plus 10 uV on every net |
| Currents into every net at every OP | At most 1e-9 of the largest current, plus 1 pA and the rounding of the voltages across a small resistor |
| 10,000 random and damaged decks | No crash, no run past its budget, every refusal typed |
| Native against WebAssembly | The same report, digit for digit |
| Speed | Recorded, not gated |

Three of these were settled while C1 was built, and each has a reason outside Morpheus:

- ngspice uses the values of two physical constants from before 2019. That moves a junction's voltage by about 3e-7, which adds up in
  a chain of diodes, so voltages at rest are judged against the largest one in the circuit.
- At the edge of a switch, picoseconds count as volts. A curve may be early or late by a millionth of the run.
- In a circuit that rings, any rule of the second order runs late by a known amount for each step, whatever the tolerance.

An earlier version left out nets on which ngspice disagrees with itself. C1 does not need that, and no net is left out.

## 9. What this does not cover

- **What a chip does inside.** A chip is only as good as the model its maker gives. Without one it cannot be simulated.
- **Firmware.** No code runs on a simulated microcontroller. A computer's CPU, GPU or memory is out of reach for any circuit
  simulator of this kind, KiCad's included.
- **High-frequency effects of the layout:** crosstalk, antennas, impedance of real traces. V1 and B2 are direct current.
- **A drawing window.** Mirum writes boards from text and shows them. Moving things with the mouse stays in KiCad.
- **Buying and making.** Mirum does not check stock or prices, and makes no order. KiCad exports the files a factory needs.
- **A good schematic drawing.** Schematics that Mirum writes join their parts by net names. They are right but plain.
- **Encrypted models.** KiCad cannot read them either.
- **Safety.** A simulated circuit has not been tested. Mains voltage, batteries and anything a person depends on need a real
  check by someone who knows how.

## 10. Risks

| Risk | What is done about it |
|---|---|
| Makers' model files use spellings of many simulators | C2 tests real ones. An unknown statement is refused by name, never skipped |
| A circuit does not converge | Typed refusal that names the place, and KiCad's own advice (options in section 4) |
| Net names differ from KiCad's in odd cases | C3 compares with KiCad's export, which also catches the next KiCad version |
| KiCad 11 is near | Its files are refused with a reason until a small stage reads them |
| A board passes every rule and still does not work | The rules check that it can be made. Only the simulation and a real board show that it works, and the report says so |
| Someone trusts the voltage test with mains | Section 6: never a plain "works" there |
| The page and the terminal give different results | Both run the same WebAssembly file |
| The download is missing or changed | The app says so and runs nothing. It accepts only the pinned SHA-256 |
