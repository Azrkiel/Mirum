# Design a chip

Mirum turns a description of what a chip does into the drawing that a factory reads. You write registers and formulas. Mirum finds the gates, puts them into rows, lays the wires
on four layers of metal, measures the finished drawing and works out how fast it is.

```bash
mirum chip examples/chips/dimmer.mir       # 47 cells, done in two seconds
mirum chip examples/chips/processor.mir    # an 8 bit processor: 5,238 transistors on 0.09 x 0.08 mm, in under a minute
```

`mirum build` with such a file does the same. No model is asked, and nothing is sent anywhere.

## Write one

```
language mirum "0.9";

// Dims a light: the output is on for level of every 256 ticks of the clock.
chip dimmer {
  process = "sky130";
  clock clk = 50 MHz;
  input reset;
  input level[8];
  output light;

  register count[8] = 0;
  register on = 0;

  count <- count + 1;
  on <- count < level;
  light = on;

  test half {
    level = 128;
    step 2;
    expect light;
    step 128;
    expect !light;
  }

  check timing;
  check layout;
}
```

`count[8]` has eight bits. `<-` says what a register holds after the next tick of the clock, and `=` says what an output is right now. A `test` starts after a reset, sets inputs,
lets time pass and says what it expects. [The specification](plans/checked-engineering-v1/phase-3-framework-language/LANGUAGE-0.9.md) lists every word.

## What you get

| File | What it is |
|---|---|
| `chip.html` | every layer to look into, the checks, the tests as diagrams and the slowest way |
| `<name>.gds` | the drawing, for the factory and for KLayout |
| `<name>.v`, `<name>-source.v` | the gates, and what the source says, both in Verilog |
| `<name>.spice` | every transistor, for a comparison with the drawing or a simulation |
| `cells.csv` | where each cell is |
| `chip.json` | the checks, sizes and speeds for other programs |
| `<name>.mir` | the source, to change and make again |

## What is checked

| Check | How |
|---|---|
| Your tests | The formulas run tick by tick |
| The gates do the same as the source | Both run side by side on 512 cases, at random and at the corners |
| The rules of the process | The finished file is read again and measured: widths, gaps, areas, holes and contacts of four layers of metal, and how the cells stand |
| The wiring | The metal of the finished file is followed: every net is whole, and none touches another |
| The speed | The factory's measured tables for its slow corner (100 °C, 1.6 V), with the resistance and capacitance of every wire |

A check that fails is shown first and the command ends with an error. Nothing with an open or a shorted wire is called finished.

## Checked with other tools

Mirum needs none of these, and they are not in it. 94 chips from 4 to 753 cells, 80 of them out of random formulas, went through all four: KLayout and Magic, with the process's own rule files, found
no fault in any drawing. Netgen compared the transistors in the drawing with the netlist, and they are the same. Yosys proved that the gates do what the source says.
`mirum_terminal/tests/chips_outside.py` does it again.

The speeds were held against a simulation of the transistors in ngspice, with the capacitances that Magic reads out of the drawing. Along the slowest way of 14 chips, Mirum's delay is between 1 %
shorter and 14 % longer, and usually 2 to 4 % longer (`chips_spice.py`).

## What it does not show

- **That a factory accepts it.** A factory asks for more than this: a frame and pads or a place on a shared chip, filling, and a look at antennas. Mirum orders and sends nothing.
- **That a real chip is as fast.** The numbers come from the factory's tables. No chip from Mirum has been made.
- **Radiation, aging, static discharge**, and anything that safety depends on.

## How large

Up to 4,000 cells and one clock. The time goes into the wires: about half a minute for 800 cells. A phone's processor has billions of transistors in a process whose rules are secret, so that
is out of reach. Memories, several clocks and transistors that Mirum draws itself are not built yet
([the design](plans/2026-12-29-components-wiring-chips.md) says in which order they come).

## The process and its cells

`sky130` is SkyWater's process with lines of 130 nm. Its rules and cells are open. 69 cells of the library `sky130_fd_sc_hd` are part of Mirum, with their drawings, transistors and measured
speeds, in `mirum_terminal/chips/sky130_hd.json.xz`. `pack_sky130.py` beside it makes that file from the process's own files. The cells are © SkyWater PDK Authors, under the
[Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0). A `.gds` that Mirum makes contains them, and `LICENSE-CELLS.txt` beside it says so.
