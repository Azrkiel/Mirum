# Make a circuit board

You can [describe a board in plain words](terminal.md#describe-a-circuit-board), write it yourself as below, or open one from KiCad.

```bash
mirum board examples/boards/lamp.mir
```

This makes the board that a Reverie file describes, checks it, tests its voltages and currents, builds its solid and opens a page that
shows it. `mirum board my-board` does the same with a board that KiCad saved: the folder of the project, or its `.kicad_pcb` file. You
need no KiCad.

The command ends with an error when a check does not hold, so a script can use it too.

## Write a board

A board in Reverie names its parts, says which pins belong together, and what has to hold:

```
language mirum "0.6";

board light {
  outline { size = [30 mm, 20 mm]; corner = 2 mm; }

  part J1 = connector { package = "header-2"; }
  part R1 = resistor { package = "0603"; value = 680 ohm; }
  part D1 = led { package = "0805"; model = ".model red D (IS=1e-18 N=1.6 RS=2)"; }

  net VCC = [J1.1, R1.1];
  net A = [R1.2, D1.anode];
  net GND = [J1.2, D1.cathode];

  source V1 = dc { plus = VCC; minus = GND; voltage = 9 V; }
  automatic;
  simulate op;

  check current(D1) <= 20 mA;
  check rules;
  check works;
}
```

`automatic;` finds a place for every part and lays the tracks. Give a part its own `at`, or write a `track` yourself, and it stays as you
wrote it. When a connection finds no way, the page and the command say which one, and the board does not pass.
[The language](plans/checked-engineering-v1/phase-3-framework-language/LANGUAGE-0.6.md) lists everything that a board can say.

`area GND { layer = "bottom"; }` fills the whole bottom with copper for GND, as far as other copper, holes and the edge leave room. Give it
`points`, and it fills only what is inside them. Where two areas of one layer overlap, the one written later is there. The pads of its net
are joined by narrow bridges, so that they can be soldered, or in full with `pads = "solid"`. With `automatic`, every pad of the net gets a
short way to the area, by a via if it has to.

`mirum board examples/boards/heater.mir` shows one that carries 1.2 A in areas alone. The example with planes is a KiCad board, and its page
shows where the voltage goes in filled copper: `mirum board examples/boards/plane`.

## What is checked

| Check | What it does |
|---|---|
| `rules` | The rule check of the board and of its drawing, with the limits and the names that KiCad uses |
| `works` | Whether each net stands its voltage and current: how warm its tracks get, and whether the gaps are wide enough |
| Filled copper | How much voltage each filled area loses, where its current is the densest, and how warm it gets. The page can color it by the voltage lost or by the current |
| `voltage`, `current`, `power` | What you ask for, at the hardest moment of the simulation |
| `swing`, `frequency`, `pulse` | How far a net goes up and down, how often, and how long it stays up each time. For `simulate transient` |

The command also says what the simulation shows at the connectors. Read that line too: a circuit that does nothing can pass every check that nobody
thought of, and `works` only says that the copper stands the current. An oscillator that never starts draws hardly any.

**What is plugged in.** When the supply goes on to another connector, say what that one draws. Mirum then checks the tracks for it, together with what the
board itself draws:

```
load J2 { from = J1; current = 500 mA; }
```

Something that the circuit itself drives, such as a motor on a transistor, gets its resistance instead, and an inductance if it is wound. It is then part of the
simulation, and `check current(J2)` holds its current against a limit:

```
load J2 { resistance = 6 ohm; inductance = 2 mH; }
check current(J2) <= 1.1 A;
```

With the resistance of its winding, a motor counts as one that something holds still. That is its largest current. While it turns, it takes less.

Chips, potentiometers, buttons, fuses and crystals are not simulated. The simulation runs as if they were not on the board, and a note names them.

A board of KiCad gets the first three. The second and third need a drawing beside the board, and a simulation model for every part
([Models](circuits.md#models)). A check that could not be decided does not count as passed.

A board that works by these numbers can still fail: heat from other parts, damp, dust and radio noise are not in them. Have mains voltage
and anything that people rely on for their safety looked at by an expert.

## What you get

| File | What it is |
|---|---|
| `board.html` | The board from both sides. Point at copper for its net, voltage and current. Click a fault to go there |
| `kicad/` | The project for KiCad 8 or newer: drawing, board, rules and library. Only for a board in Reverie |
| `<name>-solid.step`, `view.html` | The solid, as one assembly, and its 3D view. `--no-solid` leaves them out |
| `board.json` | What an assembly needs to know about the board, so that adding this folder to one takes no time |
| `automatic.json` | The places and tracks that were found, where the source says `automatic` |

The solid has the exact outline, thickness and holes. Vias are left out. A part has the size of its package, and its leads go
to its own pads and holes. [Components](components.md) says how they are drawn. Where the name of its footprint does not say how high it is, it gets 1 mm, and a note names it. `<name>-solid.mir` is an ordinary
assembly in Reverie, so a case can be built around it. The board, and its plate alone, name these points for other parts:

| Point | Where it is |
|---|---|
| `corner` | The lower left corner, on the lower side |
| `hole_1`, `hole_2`, ... | The middle of each screw hole on the upper side, the widest first. The head of a screw goes here |
| `under_hole_1`, `under_hole_2`, ... | The same holes on the lower side. The board stands on a post here |
| `at_j1`, `at_j2`, ... | The middle of each connector, by its name, on the side of the board where it stands |

So `place board = pcb { attach = [under_hole_1, post.top]; }` stands the whole board on a post.
[Circuit boards in an assembly](terminal.md#circuit-boards-in-an-assembly) says how to put one in a case, with its checks. For an example, see
`examples/assemblies/lamp-case`. The editor can also start a new board from a case, with its outline and screw holes already right.

An outline of more than 45 lines and bows has no solid yet, and a solid takes the 120 widest holes.
