# Reverie 0.6 specification: boards

Status: 2026-12-26, written before any code; the front end is built (`board.py`), and the gate of section 11 has run. `area` was added on
2026-12-27, and `load`, with both of its forms, `swing`, `frequency` and `pulse` on 2026-12-28, each with their own frozen examples; the record of every board without them is what it was.
Design: [2026-12-26-circuit-boards.md](../../2026-12-26-circuit-boards.md),
stage R1. Numbers marked **proposed** can move until the gate of section 11 has run. Extension: .mir.

Reverie 0.6 adds one unit, `board`: a circuit, the board that carries it, and what both have to stand. The words, numbers,
comments, lets, arithmetic and obligations are those of [0.5](LANGUAGE-0.5.md), and `"0.1"` to `"0.5"` files keep their front
ends, records and diagnostics byte for byte.

## 1. Version selection

`language mirum "0.6";` selects the 0.6 front end. A 0.6 file is a `board`, and nothing else: nothing changed for a `design`, a
`part` or an `assembly`, so those stay at 0.5 (**MEL-C036**, **proposed**). Keywords: the 0.5 keywords plus `board`, `net`,
`source`, `track`, `via`, `hole` and `simulate`. `stack`, `outline`, `limits`, `area`, `load` and `automatic` are only
read as items where an item of a board starts, so they stay free as names.

```
language mirum "0.6";

// A light on a 9 V battery.
board light {
  let supply = 9 V;
  let wide = 0.4 mm;

  stack { layers = 2; thickness = 1.6 mm; copper = 35 um; }
  outline { size = [30 mm, 20 mm]; corner = 2 mm; }
  hole H1 { at = [3 mm, 17 mm]; drill = 2.2 mm; }

  part J1 = connector { package = "header-2"; at = [5 mm, 10 mm]; }
  part R1 = resistor { package = "0603"; at = [14 mm, 14 mm]; value = 680 ohm; }
  part D1 = led { package = "0805"; at = [22 mm, 10 mm]; turn = 90 deg; model = ".model red D (IS=1e-18 N=1.6 RS=2)"; }

  net VCC = [J1.1, R1.1];
  net A = [R1.2, D1.anode];
  net GND = [J1.2, D1.cathode];

  source V1 = dc { plus = VCC; minus = GND; voltage = supply; }

  track VCC { width = wide; points = [J1.1, R1.1]; bend = "y_first"; }
  track A { width = wide; points = [R1.2, D1.anode]; bend = "x_first"; }
  track GND { width = wide; points = [J1.2, [5 mm, 4 mm], [22 mm, 4 mm], D1.cathode]; }

  simulate op;

  check current(D1) <= 20 mA;
  check voltage(A, GND) <= 3 V;
  check rules;
  check works;
}
```

## 2. Units and dimensions

Electric current joins the base dimensions, so a value of any of these takes part in arithmetic, and `supply / (680 ohm)` is a
current:

| Dimension | Units |
|---|---|
| voltage | `uV`, `mV`, `V`, `kV` |
| current | `uA`, `mA`, `A` |
| resistance | `mohm`, `ohm`, `kohm`, `Mohm` |
| capacitance | `pF`, `nF`, `uF`, `mF`, `F` |
| inductance | `nH`, `uH`, `mH`, `H` |
| power | `mW`, `W` |
| frequency | `Hz`, `kHz`, `MHz` |
| time | `ns`, `us`, `ms`, `s` |
| length | those of 0.5, and `um` |

- Unit words are exact: `M` is a million and `m` a thousandth, never the other way around. Every unit's factor is an exact
  power of ten, so the exact arithmetic of 0.3 stays exact.
- A let of these dimensions behaves like every other let, so its number is a size that Mirum shows and changes.

## 3. The board itself

`stack`, `outline` and `limits` stand at most once each. Only `outline` is required.

| Item | Fields |
|---|---|
| `stack` | `layers` (1, 2 or 4; 2), `thickness` (1.6 mm), `copper` (35 um), `inner_copper` (17.5 um), `material` ("FR4") |
| `outline` | either `size = [x, y]` with an optional `corner` radius, or `points`, a list of at least three places |
| `limits` | `clearance` (0.2 mm), `track_width` (0.2 mm), `edge` (0.5 mm), `hole` (0.25 mm), `hole_to_hole` (0.25 mm), `via` (0.5 mm), `ring` (0.1 mm), `drill` (0.3 mm) |
| `hole <name>` | `at`, `drill`: a hole without copper, for a screw |

Places are two lengths `[x, y]`. They count from the lower left corner of the board, `x` to the right and `y` upwards, seen from the
top. Turns go against the clock. This is how a drawing on paper is read, and it is what the shapes of 0.5 do in the XY plane.

## 4. Parts

`part <NAME> = <kind> { fields }`. The name is letters and then a number, as on every circuit board: `R1`, `U12` (**MEL-C037**,
**proposed**).

| Field | Value |
|---|---|
| `package` | the name of a package, as text: `"0805"`, `"SOIC-8"`, `"header-2x5"` |
| `at` | the place of its middle. With `automatic` it can be left out, and `turn` with it |
| `turn` | an angle; 0 deg |
| `side` | `"top"` or `"bottom"`; `"top"` |
| `value` | a resistance for a resistor, a capacitance for a capacitor, an inductance for an inductor, text for every other kind |
| `model` | one line of SPICE, `.model NAME TYPE (...)`, for a diode or a transistor |
| `pins` | rows `[number, name]` or `[number, name, does]` of text: which pin is which, and what it does in KiCad's words (`"power_in"`, `"output"`, …) |

- Kinds: `resistor`, `capacitor`, `polarized_capacitor`, `inductor`, `diode`, `zener`, `led`, `npn`, `pnp`, `nmos`, `pmos`,
  `potentiometer`, `crystal`, `fuse`, `button`, `connector`, `chip`.
- A value of the wrong dimension is MEL-C010, as everywhere: `value = 100 nF` on a resistor cannot pass.
- Which package names exist, and which pins a package has, is the engine's to say. The front end does not carry a copy of
  that list, so it cannot disagree with it. An unknown one is refused when the board is made, at the field's place in the
  source (section 8).

## 5. Nets, sources and copper

- `net <name> = [<pin>, …];` joins pins. A pin is `<part>.<number>` or `<part>.<name>`: `J1.1`, `D1.anode`, `U1.OUT`. A pin that is in
  no net stays free on purpose, and the drawing gets a cross there. A pin in two nets is **MEL-C038** (**proposed**), a part that
  the board does not have is MEL-C006.
- A board with a `source` has a net called `GND`. Every voltage is measured from it.
- `source <V1> = dc { plus; minus; voltage; }` or `= sine { plus; minus; peak; frequency; offset; }` is a supply that is not on
  the board. `plus` and `minus` are nets, and `offset` can be left out.
- `track <net> { width; points; layer; bend; }`: `points` holds at least two places or pins of that net. `layer` is `"top"` (the
  default), `"bottom"`, `"inner1"` or `"inner2"`. `bend` says how a track gets from one point to the next: `"none"` (straight, the
  default), `"x_first"`, `"y_first"`, or `"diagonal"` (straight, then at 45 degrees).
- `via <net> { at; size; drill; }`.
- `load <connector>` stands with the sources, and is something that is plugged into that connector. It has two forms, and a field of one in the other is refused (MEL-C003).
  `{ from; current; }` draws `current` from the dc source
  that is plugged into the connector `from`. Both connectors need a pin on both ends of that source (MEL-C039). A connector has at most one load
  (MEL-C005). It changes nothing in the simulation: its current counts in `check works`.
  `{ resistance; inductance; }` is part of the simulation: a resistance, in series with an inductance if one is given, between the two pins of the connector
  that are in a net. It needs exactly two, on different nets (MEL-C039), and both values are above zero (MEL-C012). In the record, `between` gives the two pins.
- `area <net> { layer; points; clearance; least_width; pads; gap; spoke; }` is a large area of copper, and every field can be left out.
  It fills what is free inside `points`, at least three places in order, or on the whole board without them. `layer` is as for a track.
  `clearance` (0.3 mm) is the distance from other nets, where that of `limits` is not larger. Copper thinner than `least_width` (0.25 mm)
  is left out, and so is every piece that nothing of its net touches. `pads` is `"spokes"` (four bridges across a gap, the default) or
  `"solid"`. `gap` (0.5 mm) and `spoke` (0.5 mm), the width of a bridge, go with `"spokes"`, and `spoke` is at least `least_width`
  (MEL-C012). Where two areas of one layer overlap, the later one is there.
- `automatic;` lets the engine do the rest: it finds a place for each part without `at`, and lays tracks for the pins that no copper
  joins yet. What the source says itself stays. `automatic { width; widths; via; }` sets the width of its tracks, that of single
  nets as `[[GND, 0.5 mm]]`, and the size and drill of its vias. It stands at most once, among the tracks, vias and areas.
- Without `automatic`, copper is never made up. A net whose pins no copper joins is a fault of `check rules`, not something that is
  quietly mended, and a part without `at` is MEL-C004.

## 6. Simulations

| Item | Meaning |
|---|---|
| `simulate op;` | the voltages and currents at rest |
| `simulate transient { step; stop; }` | over time, with `step` and `stop` as times |
| `simulate ac { from; to; points; }` | over frequency, with `points` for each factor of ten |

Each kind stands at most once.

## 7. Checks

| Check | Holds when |
|---|---|
| `check voltage(n) <= v;` | the voltage of net n against GND never goes above v |
| `check voltage(n) >= v;` | it never goes below v |
| `check voltage(a, b) <= v;`, `>= v` | the same for the voltage of a against b |
| `check current(P) <= i;`, `>= i` | the same for the size of the current through part P, whichever way it flows |
| `check power(P) <= p;` | the average power that part P turns into heat is at most p |
| `check swing(n) >= v;`, `<= v` | net n moves at least, or at most, so far between its lowest and its highest voltage |
| `check frequency(n) >= f;`, `<= f` | net n goes up again at least, or at most, so often |
| `check pulse(n) >= t;`, `<= t` | net n stays up for at least, or at most, so long each time |
| `check rules;` | the rule check of the board and the check of its drawing find nothing |
| `check works;` | the voltage test says that every net works with the voltages and currents of the simulation |

- "Never" covers `op` and `transient`, whichever the board has. A check of a voltage, a current or a power, and `check works`, need
  one of the two (**MEL-C039**, **proposed**).
- `swing`, `frequency` and `pulse` need `simulate transient` (MEL-C039), and look at its second half, so that a start does not count. Up is above the middle between
  the lowest and the highest voltage, and a ripple of a tenth of the way around the middle does not count. A net repeats when it goes up at least
  three times there and has not stopped by the end. The first of these rounds is left out of the numbers. A net that does not repeat fails `frequency` and `pulse`,
  whichever way the limit goes.
- `works` takes the currents of the simulation. In a net with two connectors, the current enters where its source is plugged in: at the connector `from` of a load,
  or at the only connector that has both ends of the source and no load. Where that is not clear, `works` is undecided.
- `current` and `power` take a part with two pins (MEL-C039), and `current` a connector whose load has a resistance, too. The current of a chip's pin is measured through a resistor or
  a source.
- Checks are measured obligations, as in 0.5: until the engine has answered they are **not_evaluated**, never passed. `works` can
  also be **undecided**, where the voltage test says `needs_an_expert` or `cannot_be_told`. Undecided is not passed.

## 8. Order, record and output

- **Order.** `stack`, `outline`, `limits` and `hole` first, then parts, nets, sources and loads, copper (`track`, `via`, `area` and `automatic`), simulations, checks. Lets
  stand anywhere before their use. So every name is known before it is used, and one board has one way to be written.
  Another order is MEL-C036.
- **Record** `mirum_board_ir_v0_1` (**proposed**): the board description of the engine's protocol `morpheus_make_v1` in the engine's
  units (mm, degrees, volts, seconds, hertz), and the checks with their limits. A number is the exact value of 0.3, rounded
  once to binary64 and written as its shortest decimal. The record's SHA-256 is the board's identity, and the same source
  gives the same record, byte for byte.
- **Areas** are in the record as `areas`, and only where the source has one. **Loads** are in it as `loads`, beside the board, with the pins that their
  current takes. The engine makes the same board with and without them.
- **No certificate yet.** 0.6 has no rechecker for boards, so a board shows no level. Every answer of the engine names the hash of
  the record that it belongs to.
- **Output.** The engine makes the KiCad project of the record: drawing, board, limits and library, with the record's hash in their
  title block. A KiCad file that no longer has the text that Mirum wrote is never overwritten.
- **Refusals of the engine** name what they are about (a part, a net, a track). The adapter turns that into the place in the
  source and says **MEL-X006** (**proposed**; it comes with the `mirum board` command of stage B1), so a wrong package name points at the text `"SOIC-9"` and not at a file that the
  person has never seen.

## 9. Caps

The caps of 0.5 hold: 64 KB and 10,000 words in a file, 256 entries in a list, 2 seconds. That is a board with about 200 parts
or 1,000 places in tracks. A larger one starts as KiCad files, which the engine reads up to 192 MB. A board is at most
2,000 mm wide.

## 10. Diagnostics (codes **proposed**)

| Code | Meaning |
|---|---|
| MEL-C036 | A 0.6 file that is not a board, an item that a board cannot hold, one that stands twice or out of order |
| MEL-C037 | A part, source or hole whose name is not letters and then a number |
| MEL-C038 | A net or a track that cannot be: a pin in two nets, fewer than two pins with no source, a track that goes to a pin of another net |
| MEL-C039 | A check or a simulation that cannot be judged: no simulation, no net GND, a part without two pins |
| MEL-X006 | The engine refused the board |

Names that are not known, values of the wrong dimension, unknown, missing and doubled fields, and numbers out of range keep
their 0.2 to 0.5 codes (MEL-C006, C010, C003, C004, C005, C012).

## 11. Gate

- At least 10 right and 10 wrong examples for each new word (`board`, `stack`, `outline`, `limits`, `hole`, `part`, `net`, `source`, `track`,
  `via`, `area`, `load`, `automatic`, `simulate`, and each check), frozen with their SHA-256 before the first scored run. Every wrong one is refused with the
  code and the place that it was written for, and with no partial record.
- The record of every right example passes through the engine's own reader. A package or a pin that the engine does not know is
  the one thing that it may refuse there (section 4). The board above, and three more with 1, 2 and 4
  layers, go from `.mir` to KiCad files that KiCad 10 opens and checks with no error.
- `format(parse(x))` keeps every example's record, and formatting twice changes nothing.
- 2,000 damaged boards each give a record or one diagnostic at a place inside the source, and nothing else.
- Files of 0.1 to 0.5: every record, diagnostic and format byte for byte as before.
- The front end takes at most 500 ms for a board that fills all 10,000 words (**proposed**).
- No live model is asked, and nothing that costs money runs.
