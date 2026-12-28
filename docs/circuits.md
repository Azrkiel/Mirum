# Simulate a circuit

```bash
mirum circuit my-board
```

`my-board` is the folder of a KiCad project, a schematic (`.kicad_sch`, KiCad 6 to 10) or a SPICE deck (`.cir`). Mirum works out
the voltage of every net and the current and power of every part, prints the main ones, and saves a folder with a page. You need
neither KiCad nor ngspice.

Try the ones that come with the source: `mirum circuit examples/circuits/amplifier`, and a counter with digital parts,
`mirum circuit examples/circuits/counter.cir`.

## What it runs

The first of these that is there:

1. `--run ".tran 1u 10m"`, what you say now
2. the setup that you saved on the page
3. the analysis that stands as text on the schematic, or in the deck
4. the analysis and the signals of KiCad's own simulator (its `.wbk` workbook)
5. the voltages at rest

| Analysis | What it does |
|---|---|
| `.op` | The voltages and currents at rest |
| `.tran 1u 10m` | 10 ms over time, with a point at least every 1 µs |
| `.ac dec 20 10 1meg` | Small signals from 10 Hz to 1 MHz, 20 points for every factor of ten |
| `.dc V1 0 12 0.1` | V1 from 0 to 12 V in steps of 0.1 V |
| `.noise V(out) V1 dec 20 10 1meg` | The noise at `out`, how much of it each part gives, and the same noise as if it came in at V1 |
| `.pz in 0 out 0 vol pz` | The poles and zeros between `in` and `out`, and whether the circuit is stable |
| `.tf V(out) V1` | How far `out` moves for one volt more at V1, at rest, and the resistance that each of the two shows |
| `.sens V(out)` | How far each value of each part moves `out`, at rest: which resistor has to be exact, and which can be a cheap one |
| `.sens V(out) ac dec 10 10 1meg` | The same for small signals over frequency |
| `.disto dec 10 1k 1meg` | The second and third harmonic that the circuit adds to a small wave. Every source with `ac 1` sends one of that size, or of the size behind `distof1`. It holds for small waves, and says so when they are too large |
| `.disto dec 10 1k 1meg 0.9` | What two waves make of each other: their sum, their difference, and the third order beside them. The second one stays at 0.9 times the first frequency |
| `.sp dec 20 1meg 1g` | What goes through and what comes back between ports (S-parameters). A port is a voltage source with `portnum 1 z0 50` |
| `.tran 1u 10m .four 1k V(out)` | The harmonics of 1 kHz in V(out), and its distortion |
| `.tran 1u 10m .fft V(out)` | The spectrum of V(out) |

## On the page

The page is one file. It holds the schematic, the circuit and the engine, works offline and can be sent to somebody.

- **The schematic** shows the voltages at rest, and the currents if you tick them. Click a wire to plot its voltage, or a part for its
  currents and its power.
- **Signals** takes formulas too: `V(out) * I(R1)`, `V(a, b)`, `max(V(a), 0)`.
- **Values** gives a part a slider. It moves through E6 to E192 values or freely, and the plot follows. Type several values to compare
  them in one plot.
- **Plots:** click to put cursor A, or B with Shift. Drag to look closer. **Measured** gives the lowest, highest, mean and RMS value and
  the area of what you see.
- **Digital nets** stand below the plots of a run over time: high, low, not driven (a line in the middle) or unknown (a dashed box).
- **Spectrum** takes the place of the plots over time where the analysis has `.fft`. Harmonics, poles, gains, the values that move
  the output most, and the sums of the noise are tables at the left.
- **Save** writes the points as CSV, a picture, or the setup. Put the setup file beside the circuit, and Mirum starts from it next time.

A slider shows a quick look while it moves: about 400 points, within 2% of the full height. The full run follows when you let go. A run
that took more than five seconds does not start by itself. Press **Run** for it.

## Models

Each part needs a model, as in KiCad's simulator: the simple ones from their value, the others from the part's simulation settings or a
model file. Model files may be in the circuit's folder or come with an installed KiCad. A schematic from somebody else could name any
file on your computer, and what it names ends up in the page, so other folders are closed until you open them:

```bash
mirum circuit my-board --models ~/spice-models
```

**Digital parts** and the other code models of ngspice's XSPICE work, in a deck as lines that begin with `A` and in KiCad's symbols:
gates, flip-flops, latches, state machines, memory, counters, and blocks like gain, limit and integrator. Where digital and analog parts
share a net, Mirum puts a bridge between them, for 3.3 V unless the circuit has `.param vcc=5`.

**Pins of chips** work from the IBIS file of the maker, with KiCad's symbols for IBIS: a pin that listens, or one that is high, low,
switches or sends bits that look like chance. A pair of opposite pins works too.

**Transistors inside chips** work from the files that chip makers give to designers, with the BSIM3 and BSIM4 models of the University of
California, Berkeley (levels 8, 49, 14 and 54). A file with a model for each range of sizes (`NCH.1`, `NCH.2`) and `.option scale=1u` are
read as ngspice reads them. Mirum brings no such file with it: a maker's data stays the maker's.

Not simulated, and refused by name: other transistor models for chips (BSIM-SOI, HiSIM, HICUM, VBIC), a BSIM channel that takes time to
fill (`TRNQSMOD`, `NQSMOD`), code models that run other programs, and encrypted model files.

## The engine

The numbers come from Morpheus's circuit engine, a [single WebAssembly file](https://github.com/Azrkiel/morpheus-circuit) that Mirum
fetches on first use, checks against the hash in its own source, and keeps. The engine is not open source and has a license of its own,
which comes with it. It gets no access to your files or the network. A page that you saved carries the engine along, and you may share
such pages.

It gives the same digits on Windows, macOS and Linux. It is checked against ngspice and KiCad: every net of 175 decks within a millionth
at rest and a thousandth over time, digital circuits drawn at random change by change, and the same connections as KiCad 10 in 120 of its
example designs.

`MIRUM_CIRCUIT_ENGINE` can name another engine file, for those who build it themselves.
