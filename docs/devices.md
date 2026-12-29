# Wire a device

Mirum puts the wires into an assembly. You say which terminals belong together. Mirum chooses the thickness of each wire, simulates the whole circuit,
finds a way for each wire through the finished housing, and gives you the list to cut them by.

```bash
mirum build examples/devices/desk-fan/desk-fan.mir      # battery, fuse, switch and fan
mirum build examples/devices/lantern/lantern.mir        # eight lights on a circuit board of its own
```

## Write one

A device is a short Reverie file next to the assembly that it wires:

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

  simulate op;
  check current(M1) <= 250 mA;
  check runtime >= 6 h;
  check wiring;
}
```

`battery`, `switch` and so on are names of placements in the assembly. Mirum knows the terminals of [its own components](components.md) and how they behave. A
[circuit board](boards.md) in the assembly has the pins of its connectors, such as `PCB1.J1.2`, and its whole circuit takes part in the simulation. Anything else has
the points that it exports, and you say its `resistance` or `voltage`. [The specification](plans/checked-engineering-v1/phase-3-framework-language/LANGUAGE-0.8.md) lists every word.

## What you get

The folder of every assembly, with the wires as solids in the STEP file, the 3D view, the parts list and the drawing, and also:

| File | What it is |
|---|---|
| `wiring.html` | the wiring diagram and a table of the wires, to look at or print |
| `wires.csv` | from where to where, thickness, color, and the length to cut and to strip |
| `circuit.cir` | the whole circuit with the resistance of its wires, for any SPICE |
| `device.json` | all of it for other programs, with the way of each wire |
| `device/` | the source, to change and build again |

## How a wire is chosen

It is the thinnest that passes all of these:

- It stays below 60 °C in still air of 40 °C, with the current that it carries and with the other wires beside it.
- It also stands what flows in a short circuit until the fuse goes. A battery that nothing stops is a failed check.
- The wires together lose at most 2 % of the voltage, or what your `check lost` says.

Copper comes from ASTM B258, insulation is PVC. `wire GND { size = "22 AWG"; }` fixes a size yourself.

## How its way is found

Mirum measures the free room in and around the finished parts on a fine grid and looks for the shortest way, along walls rather than through the open. Every
bend is at least 2.5 times as wide as the wire, and wider where there is room. When there is no way, Mirum says which wire is stuck and how wide a gap it needs.

## What is checked, and what is not

The finished solids are measured, wires included: no wire goes through a part or another wire. The simulation is the same engine that `mirum circuit` uses.

The way is one that works. Nobody has judged whether a hand can reach it, and in what order you put things together is up to you. A real wire has some
play, so each one gets 20 mm to spare. Wires do not move with the joints of an assembly. Clips, plugs and cable ties are not drawn, and radio noise is not looked at.
Before you connect a lithium battery, check its data sheet and use one with a protection circuit.
