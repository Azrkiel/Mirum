# Grow a car engine

```bash
mirum engine                       # from random engines to one that stands every check, half an hour or so
mirum engine --effort quick        # some minutes, to see how it goes
mirum engine my-folder             # judge an engine that Mirum saved, or that you changed
mirum engine my-folder --tune my-tune.json   # the same engine with your maps
```

Mirum starts from random engines and knows no real one: how many cylinders, in how many rows, round how many shafts and at which angle is all open, and so are a ring of cylinders round the shaft, opposed pistons, and
two engines that share a car. Where four or more cylinders share a crank pin, one master rod carries the other rods on its flanges, as in the radial engines of aircraft. Good ones have children with one thing changed, weak ones go. The best few are searched on with the slow method, pressure waves in every pipe and a flame in every chamber, and only what
stands there counts. The aim is the most power for the engine's weight.

| Option | What it does |
|---|---|
| `--power 600 --most 1500` | Least and most power, kW. The most is what a car on road tyres can still use |
| `--fuel petrol`, `e85`, `any` | What it burns |
| `--air any`, `natural`, `turbo` | With turbochargers or without |
| `--engines any`, `1`, `2` | One engine, or two that share the work |
| `--effort quick`, `normal`, `deep` | How long it searches |
| `--seed 2` | Other random engines to start from. The same seed gives the same engine |

## What you get

| File | What it is |
|---|---|
| `engine.html` | The engine running, slowed down. Two sliders move the maps for spark and fuel, and the curves follow. Works offline |
| `scorecard.md` | Every number, every check, and every link to the car |
| `engine.json` | The engine as numbers. Change one, give the file to `mirum engine`, and see what becomes of it |
| `tune.json` | The control unit's maps over speed and load: spark, mixture, cams, boost |
| `moving-parts.step` | Crankshaft, rods, pistons, pins and bores as solids |
| `curve.csv`, `fuel-line.csv`, `car.csv` | Power and torque; every part from the tank to the injectors; every link to the car |
| `twist.csv` | How far the crankshaft twists at every speed, and what it has in reserve |
| `piston-shape.csv` | The hot piston's shape, and how much smaller than its bore to make it, at every height |
| `ignition.cir` | The ignition circuit, for `mirum circuit` |
| `search.json` | How the engine grew |

## What is checked

The chamber (knock, whether the flame reaches the mixture in time, also with less turbulence), how hot pistons and head get ([heat.md](heat.md)), whether the head stands being squeezed by its own heat ([bending.md](bending.md)), the crankshaft's own twisting at every speed, with a damper where it needs one, whether valve springs, rods and pistons ring ([vibration.md](vibration.md)), the parts (crankshaft, springs, and on the solids whether pistons, rods, shaft and bores pass each
other all round a turn), the fuel line from the tank to each injector, the time of
every spark from idle to the highest speed, the ignition coil in Mirum's circuit engine, and the car: room, gearbox, mounts, cooling, air, exhaust, fuel, electrics, balance and crash space.

## An engine it grew

`examples/engines/evolved` came out of `mirum engine --seed 1`, on petrol: a star of 12 cylinders in 3 rows, four round each crank pin, with a master rod. 2.5 litres, 219 kg, likely 1,136 kW (1,026 to 1,441), so likely 5.2 kW
for every kilogram. It passes all 59 checks, with a damper of 0.2 kg on its crankshaft. A flat 12 (5.86 predicted against its 6.04) and a W15 (5.76) came next. For comparison, published figures: Koenigsegg's Jesko gives 5.1 kW/kg on petrol and 6.2 on E85, a Formula 1 V8 of
2006 gave 5.9, and Cosworth's V12 for GMA gives 2.7.

## How sure it is

Not very, and it says how much. Real engines gave 0.78 to 1.09 times the power that this model predicts, and `checked.md` lists them. The likely number comes first everywhere, the prediction after it.

Not simulated: the flow inside the cylinder, how block, heads and valve gear shake, how the heat bends block, bores and valves, oil films and wear, sealing, hot spots in the cooling jacket, exhaust clean-up, noise, casting and cost. No engine from here is ready to build.

Sources: [sources.md](sources.md). Design: [the plan](../plans/2026-12-29-engines.md).
