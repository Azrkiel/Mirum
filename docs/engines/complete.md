# An engine drawn with every part

`mirum engine` chooses an engine and draws its main bodies. `backend/engines/complete` draws the rest: screws with their threads and holes, bearings, gears, valve train, pumps, turbochargers, pipes, seals, wires.
Every part is a [Reverie 0.10](../plans/checked-engineering-v1/phase-3-framework-language/LANGUAGE-0.10.md) file and the whole engine is one Reverie assembly.

```python
from engines.complete import sizes, whole

given = sizes.given(q, found, rpm_top=15738)   # the numbers of an engine that the search chose
S = sizes.Sizes(given)                         # the sizes of all parts; refuses with a reason what it cannot draw
engine = whole.Engine(S)
tree = engine.put(40.0)                        # everything in its place, shaft at 40 degrees

for name, part in tree.parts().items():        # one file for each kind of part
    open(name + '.mir', 'w').write(part.text())
for name, group in tree.groups().items():
    open(name + '.mir', 'w').write(group.text())
open('engine.mir', 'w').write(tree.text())
```

To make an engine that Mirum saved in SolidWorks, step by step: `mirum solidworks engine.json`. See [many parts at once](../solidworks.md#many-parts-at-once-and-how-they-go-together).

| Module | What |
|---|---|
| `sizes` | from the search's numbers to the sizes of the parts |
| `loads` | what the critical parts carry against what they stand; pressure and forces over two turns |
| `mir`, `stock`, `fasten` | writing Reverie; materials, bearings, rings, thread sizes; screws with their holes |
| `crank` `block` `head` `cams` `drive` | the engine itself |
| `air` `exhaust` `turbo` `hot` `fuel` `oil` `water` `lines` `misc` | what hangs on it |
| `whole` | every part in its place at any angle of the shaft |
| `check` | parts that run into each other, measured on meshes to 0.1 mm |
| `order` | the steps of the assembly, whether a tool reaches each screw, whether each part has a way in |
| `listing` | the parts list with weights |

## Limits

- Three banks on one shaft. Everything else is refused with the reason.
- The walls of block, heads and housings are usual racing walls. No stress is worked out for them.
- Bought parts (plugs, coils, injectors, sensors, connectors, motors) are drawn from outside only. The parts list calls them stand-ins.
- Reverie cannot turn an engine by its shaft yet: `put(angle)` places every part anew.
- One engine takes 11 minutes to build on four cores, and 15 more as one STEP file.
