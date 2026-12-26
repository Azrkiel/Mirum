# Circuit boards: KiCad files, and Morpheus does what KiCad's simulator does

Date: 2026-12-26. Status: design. Basis: Mirum `main` at `6c25830`, Morpheus (`Azrkiel/mirum-kernel`) `main` at
`fc31e55`, KiCad 10.0.9.

What Kevin asked for on 26 December 2026, in Kevin's words:

> build assemblies then boards next. board should follow kicad's format, capable of simulating electrical current.
> everything should be owned within morpheus's design

> owned i meant morpheus can simulate voltage like kicad

> and not just voltage and current but everything else like it too

Kevin then left the design choices to the lead ("you are the team lead so you got these two tasks, take them to
completion"). Section 2 records each choice, so that any of them can still be changed.

## 1. In short

- **Morpheus gets a circuit simulator of its own.** It aims at everything KiCad's simulator offers. Section 4 lists all of
  it, from KiCad's manual, with the stage that brings each item.
- **Morpheus reads and writes KiCad's files itself.** Mirum never needs KiCad or ngspice installed. Both serve as outside
  checks in the tests, the way OCCT is the outside check for the geometry kernel.
- **KiCad's file stays the board.** Kevin draws in KiCad, and Mirum opens, simulates and builds around that same file.
- **A board becomes a part in an assembly**, with its outline, holes and components.
- **Current through the copper itself** is a later stage. KiCad has nothing like it.

## 2. Choices taken, and why

| # | Choice | Why | What it costs |
|---|---|---|---|
| 1 | Circuit simulation first, copper later | Kevin's second and third message | Hot traces are not shown at first |
| 2 | The engine is a new crate, `circuit/`, in the Morpheus repository | It shares nothing with the geometry code. The geometry binary that Mirum pins stays byte for byte the same, and its long gates do not rerun for circuit work | Two programs in one repository |
| 3 | It reaches Mirum as one WebAssembly file | The app runs on Windows, macOS and Linux and ships no Morpheus binary today. One file serves all three, runs in the page too, and cannot open files or the network by itself. An unsigned `.exe` can be stopped by Windows | About half native speed, to be measured. Needs the `wasmtime` package |
| 4 | The circuit comes from the schematic (`.kicad_sch`), the shape from the board (`.kicad_pcb`) | That is where KiCad keeps the simulation models. The two are compared by reference and net name, and a mismatch is reported | A board without a schematic can be placed but not simulated |
| 5 | KiCad 6 to 10 are read. An edited file keeps its own version. A new board is written in the KiCad 9 form (`20241229`) | KiCad 10.0.3 is reported to refuse the stamp that 10.0.4 writes, and 9 and 10 both open the KiCad 9 form ([report](https://github.com/2AMLogic/kicad-tools/issues/4378)) | New KiCad 10 items cannot be written in a new board |
| 6 | Newer files are refused with a reason, not guessed | KiCad 11's development format changes how footprint coordinates are stored (`20260616`), so an old reader would place parts wrongly without noticing | KiCad 11 needs its own small stage |
| 7 | Reverie does not get a language for drawing circuits. An assembly imports a board by content hash, like any other part | Two sources for one board would drift apart | Circuits are drawn in KiCad |
| 8 | Transistor models for designing chips (BSIM, SOI, HiSIM, HICUM, VBIC) are left out | They describe transistors inside a chip and come with a chip maker's data, not with a part you solder on a board. Each is a large project | A circuit that uses one is refused by name |

Choices 7 and 8 narrow what Kevin asked for, so the summary to Kevin names both.

## 3. What exists today

- Neither repository has any circuit, netlist or KiCad code.
- Morpheus is Rust with one direct dependency family (`serde`). It has sketches, extrusions, Booleans and an AP214 STEP
  writer. Its physics so far is Python: a beam, a structure and a thermal bar.
- The app people install (`mirum_terminal`) builds shapes with CadQuery and OCCT. Its package holds no Morpheus binary.
- Every merge that touches `native/**` in the Morpheus repository publishes a new public image
  (`native-publish.yml`). The `circuit/` crate lies outside that path, so its merges publish nothing.
- Morpheus's geometry crate does not compile for WebAssembly today: one 64-bit shift in `spline/cert_cell.rs` overflows a
  32-bit word. The circuit crate is built for WebAssembly in its checks from its first pull request.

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
| Several analyses in one run (custom) | C1 |
| **Parts** | |
| R, C, L, coupled inductors, potentiometer | C1 |
| Voltage and current sources: DC, AC, sine, pulse, exponential, piecewise linear, AM, FM | C1 |
| Controlled sources E, F, G, H, polynomial ones included | C1 |
| Voltage- and current-controlled switches | C1 |
| Diodes, with breakdown, capacitance and temperature | C1 |
| Bipolar transistors (Gummel-Poon) | C2 |
| MOSFETs: levels 1, 2, 3, 6 and 9, and power MOSFETs (VDMOS) | C2: 1, 3, VDMOS. C5: 2, 6, 9 |
| JFETs (Shichman-Hodges, Parker-Skellern) | C2: first. C5: second |
| MESFETs (Statz, Ytterdal, HFET1, HFET2) | C5: Statz. Others on request |
| Behavioural R, C, L, V and I (formulas) | C2 |
| Random and noise sources | C5, from a fixed seed so that a run can be repeated |
| Transmission lines, without and with loss | C5 |
| BSIM 1 to 4, SOI, HiSIM, HICUM, VBIC | Left out (choice 8) |
| Model files: `.model`, `.subckt`, `.param`, `.include`, `.lib` | C1: `.model`, `.subckt`, `.param`. C2: files and the LTspice and PSpice spellings |
| XSPICE code models and digital events | C6 |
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

## 6. The engine

```
.kicad_sch + model files ─┐
                          ├─> circuit ─> equations ─> OP / DC / AC / TRAN / … ─> signals
SPICE deck (.cir) ────────┘
```

- **Equations:** modified nodal analysis, the textbook method behind SPICE: one unknown for each net and one for each
  source and inductor current.
- **Linear solver:** own sparse LU with a pivot order chosen for few new entries and checked against growth. Real and complex.
- **Nonlinear parts:** Newton's method with junction limiting. If it fails: `gmin` stepping, then source stepping. If those
  fail too, the answer is a typed refusal that names the net or part that does not settle. A result that did not converge is
  never shown.
- **Time steps:** trapezoidal and Gear 2, with the step chosen from the estimated error and cut at every corner of a source.
- **Checks in every result:** the currents into each net sum to zero within the tolerance, and the power delivered
  equals the power used at the operating point. Both numbers are in the result.
- **Limits:** a work budget, not a clock, stops a run, so the same input gives the same outcome on any computer.
- **Protocol** `morpheus_circuit_v1`: JSON in, JSON out, a process or a WebAssembly call. No in-process linking.

**Original code.** KiCad is under the GPL, version 3 or later ([licences](https://www.kicad.org/about/licenses/)). Copying its
code would put Morpheus under the GPL. So Morpheus is written from KiCad's format pages, its manual and files it saved, and from
published descriptions of the models. No KiCad or ngspice code is copied or translated. Both run only as separate programs in
the checks.
KiCad's symbol and footprint libraries are CC-BY-SA 4.0 with an exception for designs made with them
([licence](https://www.kicad.org/libraries/license/)): a board may hold them, and Mirum does not ship them as a collection.

## 7. Where Kevin sees it

- `mirum circuit <project folder | .kicad_sch | .cir>` runs the analysis that the schematic asks for, prints the main values and
  saves a folder with a page. The page is offline like `view.html`: the schematic with voltages and currents on it, plots,
  sliders. The engine runs in the page, so a slider answers at once.
- `mirum board <.kicad_pcb>` makes the board's 3D shape, a STEP file and a 3D view.
- In an assembly, a board is one more part. Its mounting holes and connector positions are named points, so a case can be
  fitted to them. How exactly it is added follows the assemblies pull request, which is still being written.
- Mirum can also start a board from a case: outline and mounting holes as a new `.kicad_pcb`, for the circuit to be drawn in KiCad.

**Component bodies.** KiCad stores only a link to each component's 3D model. If the file is on the computer it is used. If not,
the component is a plain box from its outline in the footprint, and the height is asked for or marked as assumed.

## 8. Stages and gates

One pull request for each stage. A stage merges when every check on its last commit is green and its gate has passed.
Each gate's cases are frozen, with their SHA-256, before its first scored run. "K" is the Morpheus repository, "M" is Mirum.

| Stage | Where | Delivers | Gate |
|---|---|---|---|
| **C1** | K | `circuit/`: SPICE deck reader, OP, DC, AC, transient, the C1 parts of section 4 | See below |
| **C2** | K | Transistors, formulas, model files | Six circuits from KiCad's demos match ngspice. At least 40 single-device curves within 0.1% of ngspice |
| **C3** | K | KiCad files, schematic to circuit | Same SHA-256 after a round trip on at least 100 files, with at least 10 saved by each of KiCad 7 to 10. Same nets as KiCad's own netlist on every demo schematic. 10,000 damaged files: no crash |
| **C4** | M | `mirum circuit`, the page | Runs on Windows, macOS and Linux in the app's checks, same results on all three. A slider answers within 200 ms on the demo circuits |
| **C5** | K, M | The remaining analyses and parts | Closed forms, and ngspice where it has the same analysis |
| **B1** | K, M | The board's 3D shape, boards in assemblies, a new board from a case. **After assemblies are merged** | Volume within 1e-9 of the closed form. Hole positions within 1e-6 mm. Same bounding box as KiCad's own STEP export within 0.01 mm. KiCad opens a board that Mirum wrote |
| **B2** | K, M | Copper: voltage drop, current density and an estimate of heating in tracks, planes and vias | Closed forms within 1% (strip, ring, via). Halving the mesh changes the answer by less than 2% |
| **C6** | K, M | Digital XSPICE parts, IBIS | Written when C5 is done |

**C1's gate**

| Check | Target |
|---|---|
| Linear circuits with a closed form (dividers, bridges, ladders), OP and AC | 1e-9 relative |
| Diode and resistor, against the Lambert W form | 1e-9 relative |
| RC, RL, RLC and coupled coils in time, against the closed form | 1e-3 of the peak at default settings, and at least 20 times better with `reltol` 1000 times smaller |
| At least 60 frozen circuits against ngspice with tight settings | OP and AC: 1e-6 relative plus 1 nV. Transient: 1e-3 of the peak plus 10 uV on every net |
| Currents into every net at every OP | At most 1e-9 of the largest current, plus 1 pA |
| 10,000 random and damaged decks | No crash, no run past its budget, every refusal typed |
| Native against WebAssembly | Same outcomes, values within 1e-9 relative |
| Speed | Recorded, not gated |

The transient limit comes from a trial: ngspice's own answers on the demo circuits move by up to 3e-5 of the peak on the
circuit's nets when its tolerances are made 1000 times tighter, and by up to 6e-4 on nets inside a chip model. Two nodes inside
the AD8009 model moved by 40 to 70%. Nothing ties them down while the diodes next to them are off, so they are left out by a rule
that is frozen with the cases: a node on which ngspice disagrees with itself by more than 1e-3.

## 9. What this does not cover

- **What a chip does inside.** A chip is only as good as the model its maker gives. Without one it cannot be simulated.
- **Firmware.** No code runs on a simulated microcontroller. A computer's CPU, GPU or memory is out of reach for any circuit
  simulator of this kind, KiCad's included.
- **High-frequency effects of the layout:** crosstalk, antennas, impedance of real traces. B2 is direct current.
- **Drawing or routing.** Mirum does not place parts, route tracks or check design rules. KiCad does.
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
| The page and the terminal give different results | Both run the same WebAssembly file |
| The compiled engine has to be public for the app to install it | Asked of Kevin before C4 merges. The source stays private |
