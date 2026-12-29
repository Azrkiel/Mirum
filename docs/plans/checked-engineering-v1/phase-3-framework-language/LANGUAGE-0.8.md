# Reverie 0.8 specification: devices

Status: 2026-12-29, built. Design: [2026-12-29-components-wiring-chips.md](../../2026-12-29-components-wiring-chips.md), stages W1 to W3. Extension: .mir.

Reverie 0.8 adds one kind of file, the **device**: an assembly whose components are wired. It says which placed thing is which part of the circuit, which
terminals are joined, and what the whole has to stand. The assembly itself stays a 0.5 or 0.7 file and its boards stay 0.6. `"0.1"` to `"0.7"` files keep
their front ends, records and diagnostics byte for byte.

## 1. Version selection

`language mirum "0.8";` selects the 0.8 front end. A 0.8 file is a `device`, and nothing else (**MEL-C043**). Keywords: the 0.5 keywords plus
`device`, `net`, `wire` and `simulate`.

```
language mirum "0.8";
device desk_fan {
  use assembly body = desk_fan_body;
  part BT1 = body.battery { charge = 0.8; }
  part F1 = body.fuse_holder;
  part S1 = body.switch { closed = 1; }
  part M1 = body.blower;
  net PLUS = [BT1.plus, F1.a];
  net SAFE = [F1.b, S1.a];
  net ON = [S1.b, M1.plus];
  net GND = [BT1.minus, M1.minus];
  wire GND { size = "22 AWG"; color = "black"; spare = 30 mm; }
  simulate op;
  check current(M1) <= 250 mA;
  check lost <= 200 mV;
  check runtime >= 6 h;
  check wiring;
}
```

**Order.** One `use assembly` first, then parts, nets, wires, simulations, checks. A `let` can stand anywhere before its use. Units are those of 0.6, and for
times `min` and `h`.

## 2. Parts

`part <name> = <the assembly>.<placement> { fields }`. The name is letters and then a number, as on a board. The path goes down as far as it has to:
`body.panel.rocker` is the placement `rocker` in what `panel` places, and `body.lights.3` is the third of an `array`, counted from 1, the first direction of a
grid first. What it leads to is one of three things:

| It is | Its terminals | Fields |
|---|---|---|
| a component of Mirum's own (`fan`, `led_5_white`, ...) | those of the component | what the component can be in: `charge`, `closed`, `load`, `held`, `set`, `bright`, `volts` |
| a circuit board (0.6) | the pins of its connectors, as `PCB1.J1.2` | none |
| anything else with exported points | its points | `voltage` with `resistance` and `gives` for a supply; `resistance` and `inductance` for a load |

`charge`, `closed`, `held`, `set` and `bright` go from 0 to 1 and have no unit.

## 3. Nets and wires

`net <name> = [terminals]` joins two or more terminals. One terminal is in one net at most, and one net is called `GND`. Mirum makes one wire less than the net
has terminals, in the order that is shortest (all orders are tried up to 7 terminals), and calls them `PLUS_1`, `PLUS_2` and so on.

`wire <net> { size; color; spare; }` fixes what Mirum would choose: `size` from `"10 AWG"` to `"30 AWG"` in even numbers, `color` is one of black, red, blue, yellow, green,
white, orange, brown, purple and gray, `spare` is what is added to each length for the hands (20 mm).

## 4. Simulations and checks

`simulate op;` works out the steady state and `simulate transient { step; stop; }` what happens over time. A check of a voltage, current, power, loss or
runtime needs one of them. The limits of a check hold for the whole time of a transient.

| Check | It holds when |
|---|---|
| `voltage(NET)`, `voltage(A, B)` `>=` or `<=` | the voltage of a net to GND, or between two nets |
| `current(M1)` `>=` or `<=` | what flows through a part with two terminals |
| `power(M1) <=` | what a part turns into heat, light or motion |
| `lost <=`, `lost(NET) <=` | the voltage that stays in the wires on the way there and back, or in those of one net |
| `runtime >=` | how long the battery lasts at the mean current, from its `charge` |
| `wiring` | no wire gets hotter than its insulation stands, at the current in use and in a short circuit until the fuse goes; every part stays in what it stands |

`wiring` is checked for every device, and a note says so where the source does not ask for it.

## 5. The record

`mirum_device_ir_v0_1`: `device`, `body`, `parts` (name, path, fields), `nets`, `wires`, `simulate`, `checks` and `provenance`, in canonical JSON. Lengths are in mm,
times in s and the rest in SI units. The compiler looks at nothing outside the source. Whether the assembly holds what a part names is said by whoever builds the device,
with the line of the source.

## 6. Diagnostics

**MEL-C043**: something that a device does not hold, or in the wrong order. The others are those of 0.6: C003 fields, C005 names twice, C006 names nobody
defined, C009 values of the wrong kind, C010 units, C012 limits, C013 choices, C037 names of parts, C038 nets, C039 checks.

## 7. Gate

At least 10 right and 10 wrong sources per word, with the line of each mistake; formatting changes no record; older versions byte for byte the same
(`backend/tests/test_reverie_devices.py`). Resistor circuits of any size against a hand calculation within 1e-6; planted faults are found; a
board does in a device what it does alone, within 1e-6 (`mirum_terminal/tests/test_devices.py`). In random housings every wire finds a way, touches nothing by the exact
solids and keeps its bend (`mirum_terminal/tests/test_routes.py`).
