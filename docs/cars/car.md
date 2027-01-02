# Grow a whole car

`mirum car` lets Mirum design a complete petrol or hybrid car, from the engine to the wiring. It starts from random cars, not from one that exists, and lets them grow: engine, its place, seats, body, wing, wheels, brakes, radiators, tank, springs and
gears are searched together, because each of them changes what is best for the others.

```sh
mirum car                          # an hour or two on a laptop
mirum car --effort quick           # some twenty minutes, for a first look
mirum car --drive hybrid           # with electric motors, a battery and a generator on the exhaust
mirum car --race --drive hybrid --fan yes --effort deep --log tries  # a car for the track alone; every design that it tries is kept in tries/
mirum car --engine my/engine.json  # around an engine of yours (or several to pick from) instead of growing them first
mirum car --log runs/first         # keep every car of the search, the losers too
mirum car --near my-car runs/first # begin near earlier cars as well as from random ones
mirum car my-car/car.json          # judge and build a car that you changed
```

A folder comes out with `view.html` (the car in 3D: hide the shell, pull it apart, click any part), `car.step` (every part as a solid with its name), `scorecard.md`, `car.json` (the car as numbers, to change and try again) `parts.md` (every part down to piston rings, fuses and fan blades, and what a real car has beside that) and tables of weights, wires, rods and speeds.

No finished car and no ready-made engine lies in Mirum's code. A search starts by growing its engines from random ones, as [`mirum engine`](../engines/engine.md) does: for a car with one strong engine, for one or two of a middling size, and for two small ones. `car.json` holds the numbers
of its engine too, so the file alone is enough to build the car again.

## What it is after

A car has to have the power, the gears, the cooling, the tyres and the stability for 530 km/h, the highest speed that any tyre for road cars is reported to be rated for ([sources](sources.md)). Above that speed nothing more is asked for, because no tyre could show it.
It also needs enough in hand to be faster than any car measured so far (503 km/h) in some nineteen of twenty cases, with power, drag and losses as uncertain as they are.
Among the cars that can do that, the fastest on a race track wins: the time for a lap of a test track plus the time from standing to 400 km/h and back.

## How a car is described

- **A plan**: which of the engines that the search grew, or that you gave; behind the seats, in front of them, behind the rear axle, one at each end, or two side by side; seats side by side, staggered or in line; rear or all wheels driven; with or without fans that suck the car to the road (`--fan no` leaves them out: Formula 1 has not allowed them since 1978, and other series may not either); petrol or hybrid.
- **Some 70 numbers**, nearly all of them extras over what people, engine, wheels and crash need. So a random car is odd, but it is a car.

The shell is one smooth surface, melted together from a hull, a canopy over the helmets and four fenders. Its shape is Mirum's own.

Whatever does not help goes: at the end every wing, flap, fin and duct is taken away or made smaller on its own, and stays so if the car is no worse for it.

How the search itself works, and what it keeps, is in [evolution.md](../evolution.md). Beside the winner a folder has `trade-offs.csv`: other cars of the search that keep every limit and that none beats in lap, sprint and weight at once.

## Hybrids

`--drive hybrid` asks for one, `--drive any` lets petrol and hybrid cars compete. A hybrid has, beside its engine:

- **Motors**: one at each front wheel, one at the gearbox, or all three. The search picks which, how strong they are, and up to which speed the front ones turn along. Motors at the front wheels can't share that place with an engine in front or with shafts to all wheels.
- **A generator on the shaft of each turbocharger.** All exhaust then goes through the turbine, and what the compressor does not need becomes electricity. That raises the pressure before the turbine and costs the engine power, so the engine simulator works out both for every engine.
- **A battery** behind the seats or under the knees, as heavy as its power and its energy ask. It has a limit for giving and one for taking, warms in a sprint, and its cooling has a radiator of its own with its weight and its drag.

A lap ends with as much in the battery as it began with, so that every lap can be repeated: braking, the exhaust, and engine power that the rear tyres can't hold give back what the motors take. Speed for good counts only what the exhaust gives. The motors' and the battery's weights follow machines that are built ([sources](sources.md)).

Not modelled: how a cold or an old battery gives less, the electrical design inside motors and inverters, and what 650 V asks for in a crash.

## Tyres, carbon, open pipes and a rocket

Five choices that a saved car can make in its `plan`; none is taken unless it is asked for.

- `tyres`: `car` is the highest rating that a car tyre is reported to have, 530 km/h. `slick` is a racing slick: more grip, and no faster than 413 km/h. `both` is two sets of wheels, slicks for the lap and the sprint and the car tyre for the top speed. `record` is a tyre of the record cars on salt: far more speed, a narrow patch, less grip. `wish` is a car tyre for 600 km/h that nobody makes, to see what it would be worth. With another tyre the whole car is judged at that tyre's speed: power, cooling, side wind, a straight run.
- `carbon`: engine frame, roll hoop, gearbox housing, cam covers and sump of carbon in place of steel, aluminium and magnesium, each only where its strength holds (`backend/cars/carbon.py`, which also says what stays metal and why).
- `straight`: open pipes behind the turbochargers, without catalysts and silencer. The engine simulator works the engine out again with less pressure behind the turbine.
- `race`: for closed tracks and records alone. Nothing for comfort, light or rain, plastic for glass, a lid for doors, a tank for three minutes at top speed in place of eight, and up to 5.6 m of length. A search for such cars (`Brief(race=True)`) also tries `seats: one`, a single seat in the middle.
- `passenger`: two seats, and every limit (tyres, brakes, cooling, tank, tub, crash) is kept with 75 kg in the second one too, on the same springs. Lap and sprint stay those of the driver alone; the scorecard gives both. `mirum car --passenger` searches for such cars.
- `lag`: laps and sprints of a hybrid wait for its turbochargers, see below. `mirum car --lag` sets its finalists for that.
- A cold gas rocket is no part of the plan yet: `road.Runner` takes its push, its angle, its gas and how long that lasts, for the sprint.

## Turbochargers that take their time

The quick judge gives an engine its full power at once, apart from a fixed 0.35 s at the start of a sprint. That flatters a car with large turbochargers: one with 1,800 kW from two of them, 112 mm across, gains 3 to 4 s on a lap of 84 s that way. With `lag` in its plan a hybrid drives with what its turbochargers have ready at that moment (`backend/cars/turbo.py`):

- **The shafts** have the inertia of their wheels. What the turbine gives, what the compressor takes and what a motor adds decide how quickly they turn up, in steps of 10 ms on the lap and 4 ms in the sprint.
- **The engine** is a map from Mirum's own engine simulator: power, air and heat of the exhaust over speed, boost and the pressure before the turbines. It takes a minute, once for each engine.
- **Four numbers** more are open then: how much smaller the turbines are than the engine was made with, the power of a motor on each shaft, how much of it gives electricity back, and how fast it keeps the shaft while the driver brakes. Smaller turbines wake sooner and cost power at the top; motors weigh something, share the front motors' battery and warm the cooling loop.
- **Two limits** more: exhaust no hotter than the turbines stand, and motors on the shafts that stay cool.

Without a lag the model drives the same lap as `road.lap`, to a few hundredths of a second. Against engines of 1985 it takes 0.7 to 2.4 s to wake, where drivers told of one to three. No measured run of turbochargers this large was found, so the difference between two versions is surer than the seconds themselves. A petrol car keeps the fixed 0.35 s.

On a drawn engine the motor stands in the pipe before the compressor, and the air goes round it. Not checked: the first bending speed of the longer shaft, and how the magnets are cooled.

## An engine that is drawn with every part

An engine grown by Mirum is a block with its heads, and its turbochargers, pumps and pipes get the room that the car has. Once somebody has drawn all of it (`backend/engines/complete`), the engine's numbers can carry what it really takes under `drawn`: its outline for the search, and for the drawing its room in cubes of 12 mm with the places where pipes end (`backend/cars/drawn.py`). Then the tank gets a pocket for the pumps, the rear axle and the wishbones stay behind the turbochargers, and every pipe, duct and wire of the car finds its way round the real engine.

## Against the quickest real cars

`backend/cars/rivals.py` holds published marks of race cars, tuned cars, dragsters and fan cars, each on its own test, and `against` drives a car on those that can be driven here. It says "yes" for a win only when the car still wins with the simulator 14 % off. Three race cars are there as the simulator sees them: a Formula 1 car comes out 14 to 21 % too slow on eight tracks, the 919 Hybrid Evo 13 % too slow at Spa, the McMurtry Speirling 5 % too quick at Hockenheim.

## How a car is judged

| What | Quick, for every car | Slow, for the finalists |
|---|---|---|
| Air | Learned from 3D solutions of other cars, and always the worse end of what it holds for likely | OpenFOAM on the car itself, with a moving road and turning wheels, in two settings, as the mean of many steps |
| Driving | Every gear and shift, tyres that lose grip with load and speed, weight that moves, a whole lap | the same, with every number |
| Tub | Closed thin tubes, by Bredt | Finite elements for the whole tub |
| Wishbones | | Every rod in 3D, in six load cases, and how the wheel moves |
| Wiring | Wire, fuse and relay for each circuit | The whole net in Mirum's circuit engine, with every relay's coil |
| Crash | Energy over the length that can be crushed; walls of the crash tubes from it, and that no tube buckles | The crash in steps of 0.02 ms, with weak, likely and strong carbon, and what the belts do to the people. See [the crash](crash.md) |
| Body in the wind | Every panel as a plate under the strongest suction that its place can see; the core and the stays that hold it, and their weight | The same told panel by panel, the wing as a beam, and the air left under the bent floor. See [the body in the wind](wind.md) |
| Does it all fit? | Every part has a box that has to lie inside the skin; so does the top of each tyre with the wheel 50 mm up, and in front turned by 28 degrees either way | Every part as a solid, held against its neighbours. The skin has to be whole but for the openings that air, wheels and light need, since the air is solved round a whole one; skirts and the wall under the nose have to reach up to it |

Beside the time, a car has to keep some forty limits: people and parts inside the skin, the crash, the tub's stiffness, tyres that are not overloaded, downforce that never turns into lift, a straight run in a side wind, brakes and radiators that stay cool, a tank for eight minutes at
top speed, a generator that can feed it all.

The simulator was held against real cars before it was used. See [how far off it is](checked.md).

## 3D air on your own computer

With a fan, the air of the track goes round the closed chamber under the car, and not through it. The skirts that close it are a wall in the wind: they turn a floor that pulled the car down into a box that the air goes over, and the suction on top then lifts it. In 3D air the hybrid with a fan and slicks loses 2.3 m² of downforce at the front axle that way, and 3.7 s a lap.

So a car for the track alone may have a wall under its nose (`dam`), with its own shape from a ship's bow to a line along the skin (`keel`). It keeps the wind out of the gap in front of the skirts and wins back about 2.6 of the 3.7 s. Such cars have their own quick estimate (`fitted-walled.json`, `fit_air.py --walled`), learned from cars of the search that were solved in 3D. A solution that runs away, or that ends at a drag that no car has, is solved once more on slightly smaller cells.

The search ends in four steps (`cars/search.py`):

1. **Down the slopes** (`slide`). Random steps leave most kinds of car 4 to 20 s short of their best, so their order says little. The best car of every kind, the parked ones too, goes down the slopes of its time along the limits that it meets.
2. **Short 3D air** (`qualify`). The leaders are solved roughly, which is good enough to sort them, and judged on a good and a bad day.
3. **Short steps in long 3D air** (`refine`). A finalist is solved, set right under its skin, and taken down its slopes again with a learned air that now knows its solution, but only so far that this can be trusted. What comes out is solved next. The steps grow while the car gets better and shrink when it doesn't. At top speed nearly equal cars give answers 0.03 to 0.05 m² apart, so a finalist keeps its limits with that against it. At the end what sits under its skin is set once more for every answer that the air could give there, more in front and less behind too (`steady`).
4. **Bad days** (`cars/harsh.py`) and **rivals** (`cars/rivals.py`). The scorecard says what the car does with cold tyres, a dead fan or an empty battery, and holds it against the quickest cars that anybody timed. A win counts only if it stands with the simulator as far off as it has been.

With `--effort deep` the first step runs twice, and the learned air takes up the leaders' solutions in between. With `--log` every 3D solution is kept in `air.jsonl`. `python -m cars.tools.fit_air fit --log FOLDER` (and once more with `--walled`) then teaches them to the learned air for good.

These steps use 3D air when OpenFOAM is installed (`simpleFoam` on the path). Without it the learned estimate has the last word, and the scorecard says so. `--air` solves a saved car again.

## What it is not

A prediction is not a measurement, and this is not a car that is ready to build. Nobody has tested a tyre at these speeds with this car on it, crashed it, or driven it. Seats, dash, pumps, lamps and control units are stand-ins with a sensible size and weight. `scorecard.md` says for each part whether it was designed, sized by a rule or
stands in, and what was not simulated.
