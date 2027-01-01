# Grow a car engine

```bash
mirum engine                       # from random engines to one that stands every check, up to an hour
mirum engine --effort quick        # some minutes, to see how it goes
mirum engine --goal power-to-weight                       # only the most power for its weight
mirum engine --weights weight=50,life=30,use=20           # your own mix
mirum engine my-folder             # judge an engine that Mirum saved, or that you changed
mirum engine my-folder --tune my-tune.json   # the same engine with your maps
```

Mirum starts from random engines and knows no real one: how many cylinders, in how many rows, round how many shafts and at which angle is all open, and so are a ring of cylinders round the shaft, opposed pistons, and
two engines that share a car. Where four or more cylinders share a crank pin, one master rod carries the other rods on its flanges, as in the radial engines of aircraft. Good ones have children with one thing changed, weak ones are parked and may be picked up again ([how all of Mirum's searches work](../evolution.md)). The best few are searched on with the slow method, pressure waves in every pipe and a flame in every chamber, and only what
stands there counts.

| Option | What it does |
|---|---|
| `--power 600 --most 1500` | Least and most power, kW. The most is what a car on road tyres can still use |
| `--fuel petrol`, `e85`, `any` | What it burns |
| `--air any`, `natural`, `turbo` | With turbochargers or without |
| `--engines any`, `1`, `2` | One engine, or two that share the work |
| `--goal all`, `power-to-weight`, `economy` | What to be best at, see below |
| `--weights weight=40,curve=15,...` | Your own mix in place of a goal |
| `--duty sports`, `race`, `road`, `aircraft` | What the engine does all day, for its fuel and its life, see [life.md](life.md) |
| `--effort quick`, `normal`, `deep` | How long it searches |
| `--log FOLDER` | Keeps every engine of the search in a folder, the losers too |
| `--log FOLDER --go-on` | Takes that search up again |
| `--seed 2` | Other random engines to start from. The same seed gives the same engine |

## The score

`--goal all` counts five factors together. The score is their product, each over its yardstick and to the power of its weight: 100 is an engine as good as every yardstick, and 1 % more power for the weight is worth as much as 4 % less fuel at full power.

| Factor | Weight | Yardstick |
|---|---|---|
| `weight`: power for the engine's weight | 40 % | 5 kW/kg |
| `life`: hours to a rebuild on its duty, h, as h / (h + 300) | 20 % | 0.5, which is 300 h |
| `curve`: mean power from 40 % of full speed up, over full power | 15 % | 0.70, the same torque all the way |
| `use`: share of the fuel that becomes work over a day of its duty | 15 % | 30 % |
| `fuel`: the same at full power | 10 % | 30 % |

`--goal economy` turns it round: fuel over the day 40 %, fuel at full power 20 %, power for weight and life 15 % each, the curve 10 %. `--goal power-to-weight` is the search as it was, and still what `engine.Brief` asks for when a program says nothing.

The rest counts through these or as a limit, because more of it is not better in itself:

| Factor | How it counts |
|---|---|
| Volumetric efficiency | Through the power it makes. The scorecard shows it |
| Peak cylinder pressure | Through the weight of the parts, their hours, and knock |
| Displacement, engine mass | Through power for weight, and the room in the car |
| Mechanical stress | Through the hours of bearings, pistons and rods. The crankshaft has to last for ever, the oil film may not get too thin |
| Heat | Limits for piston, head, exhaust, radiators and charge coolers. A hot piston also costs hours |
| Operating limits | Piston speed, valve springs, knock, boost, twist, shaking, clearances: every one has to be kept |

With this goal the search may also make parts stronger than the loads ask (`stout` in `engine.json`): that costs weight and buys hours.

## What you get

| File | What it is |
|---|---|
| `engine.html` | The engine running, slowed down. Two sliders move the maps for spark and fuel, and the curves follow. Works offline |
| `scorecard.md` | The score, the hours of each part, every number, every check, and every link to the car |
| `engine.json` | The engine as numbers. Change one, give the file to `mirum engine`, and see what becomes of it |
| `tune.json` | The control unit's maps over speed and load: spark, mixture, cams, boost |
| `moving-parts.step` | Crankshaft, rods, pistons, pins and bores as solids |
| `curve.csv`, `fuel-line.csv`, `car.csv` | Power and torque; every part from the tank to the injectors; every link to the car |
| `twist.csv` | How far the crankshaft twists at every speed, and what it has in reserve |
| `oil.csv` | The oil film in the bearings at every speed |
| `piston-shape.csv` | The hot piston's shape, and how much smaller than its bore to make it, at every height |
| `ignition.cir` | The ignition circuit, for `mirum circuit` |
| `search.json` | How the engine grew: the leading layouts after every part of the search, then every layout that was tried, what it came from and how its numbers got better, and what the finalists did in the slow method |

## What is checked

The chamber (knock, whether the flame reaches the mixture in time in the turbulence that its own intake makes ([airflow.md](airflow.md)), also with less of it), how hot pistons and head get ([heat.md](heat.md)), whether the head stands being squeezed by its own heat ([bending.md](bending.md)), the crankshaft's own twisting at every speed, with a damper where it needs one, whether valve springs, rods and pistons ring ([vibration.md](vibration.md)), the oil film in its bearings from idling to 5 % over full speed ([oil.md](oil.md)), the parts (crankshaft, springs, and on the solids whether pistons, rods, shaft and bores pass each
other all round a turn), the fuel line from the tank to each injector, the time of
every spark from idle to the highest speed, the ignition coil in Mirum's circuit engine, and the car: room, gearbox, mounts, cooling, air, exhaust, fuel, electrics, balance and crash space.

## An engine it grew

`examples/engines/evolved` came out of `mirum engine --goal power-to-weight --seed 1`, on petrol: a star of 12 cylinders in 3 rows, four round each crank pin, with a master rod. 2.5 litres, 215 kg, likely 1,111 kW (1,003 to 1,409), so likely 5.2 kW
for every kilogram. It passes all 61 checks, with a damper of 0.2 kg on its crankshaft. A flat 12 (5.86 predicted against its 6.04) and a W15 (5.76) came next. For comparison, published figures: Koenigsegg's Jesko gives 5.1 kW/kg on petrol and 6.2 on E85, a Formula 1 V8 of
2006 gave 5.9, and Cosworth's V12 for GMA gives 2.7.

## How sure it is

Not very, and it says how much. Real engines gave 0.78 to 1.09 times the power that this model predicts, and `checked.md` lists them. The likely number comes first everywhere, the prediction after it.

How long an engine lasts is less sure than its power: [life.md](life.md).

Not simulated: the flow inside the cylinder in 3D ([two equations](airflow.md) stand for it), how block, heads and valve gear shake, how the heat bends block, bores and valves, wear of valve gear and turbochargers, sealing, hot spots in the cooling jacket, exhaust clean-up, noise, casting and cost. No engine from here is ready to build.

Sources: [sources.md](sources.md). Design: [the plan](../plans/2026-12-29-engines.md).
