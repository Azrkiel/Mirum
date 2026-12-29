# Electrical components

Mirum has batteries, screens, fans, motors, speakers, switches, sockets, resistors, capacitors, coils, LEDs, transistors and chip
packages as real parts. Each has its shape piece by piece, the places where wires go on, and a model for the simulation.

```bash
mirum list components                                   # all 32
mirum sizes battery-pack
mirum make battery-pack --set series=4 --set parallel=2
mirum make resistor-axial --set ohms=220                # its rings are red, red, brown and gold
```

In the menu they are under **c**. `mirum edit fan` opens one to change, and **From a file** in the editor places one in an assembly.

You get the folder that every assembly gets, with a STEP file of the whole and of each piece, the 3D view, the parts list and a
drawing. `component.json` is new. It says where the terminals are and which way a wire leaves them, has the model as a SPICE sub-circuit,
and says what the component stands and what these numbers rest on.

## In your own assembly

Name one, and Mirum brings its design along:

```
language mirum "0.5";
assembly cooler {
  use part plate = plate;
  use assembly blower = fan_40;
  use assembly cell = battery_cylindrical;
  place base = plate;
  place fan = blower { move = [0 mm, 0 mm, 3 mm]; }
  place power = cell { move = [60 mm, 0 mm, 3 mm]; }
}
```

`fan` is the usual size. In another size the name goes on with the sizes, in the order in which `mirum sizes` lists them, joined by `_`:
`fan_40`, `battery_pack_18650_4_2`, `resistor_axial_220_0p5`. A point is written `p`, and `SOT-23` is `sot23`. A design of yours with the
same name comes first. The terminals and screw holes are exported points, so `attach` works with them.

`mirum describe` tells ChatGPT about them, so a lamp or a fan gets these parts instead of plain blocks.

## On circuit boards

The parts on a board are drawn by the same code: a chip gets its molded body and its leads, a chip resistor its metal ends, a header its pins,
a capacitor its can. The body fills the outline of its package, and each lead goes to the pad or the hole that it is soldered to.
A board with more different parts than an assembly can hold gets plain bodies for the smallest.

## What is checked, and what is not

Every piece is one closed, valid solid, no two overlap, and nothing floats. The tests also build each component in other sizes and measure that it has the size
it says, that every terminal is on metal with free space where the wire leaves, and that its model draws the current that it says.

What differs from maker to maker is a typical value, such as the capacity of a battery or the speed of a fan, and Mirum says which. It is not the
data sheet of the one that you buy. Threads are plain cylinders. The glass of a screen, the winding of a motor and
the inside of a cell are not drawn.
