# Grow a whole car

`mirum car` lets Mirum design a complete petrol car, from the engine to the wiring. It starts from random cars, not from one that exists, and lets them grow: engine, its place, seats, body, wing, wheels, brakes, radiators, tank, springs and
gears are searched together, because each of them changes what is best for the others.

```sh
mirum car                          # an hour or two on a laptop
mirum car --effort quick           # some twenty minutes, for a first look
mirum car --drive hybrid           # with electric motors on the front wheels
mirum car --engine my/engine.json  # around an engine of yours (or several to pick from) instead of growing them first
mirum car my-car/car.json          # judge and build a car that you changed
```

A folder comes out with `view.html` (the car in 3D: hide the shell, pull it apart, click any part), `car.step` (every part as a solid with its name), `scorecard.md`, `car.json` (the car as numbers, to change and try again) `parts.md` (every part down to piston rings, fuses and fan blades, and what a real car has beside that) and tables of weights, wires, rods and speeds.

No finished car and no ready-made engine lies in Mirum's code. A search starts by growing its engines from random ones, as [`mirum engine`](../engines/engine.md) does: for a car with one strong engine, for one or two of a middling size, and for two small ones. `car.json` holds the numbers
of its engine too, so the file alone is enough to build the car again.

## Rescoring a saved car

The scorecard identifies the body airflow as a quick estimate or 3D coefficients. Mirum checks the saved coefficients against the plan, engine and dimensions in `car.json`. If any of them changed, or the file predates this check, Mirum discards the saved airflow and uses the quick estimate. Run `mirum car my-car/car.json --air` with OpenFOAM installed for a new solve. The binding detects edits, not the accuracy of the original solve.

The road model uses the high-speed front and rear loads separately. A car that never reaches 400 km/h gets a search penalty, not a reported sprint time. Initial sampling stops when the population fills, so the same seed can take a different path from older versions. Keep the source revision with the seed for comparisons.

## Optional Rust scoring for a local search

From the checkout root, use Python 3.12 with Mirum's dependencies and a stable Rust compiler and linker:

```sh
python scripts/vehicle_scoring.py test
python scripts/vehicle_scoring.py bench my-car/car.json
python scripts/vehicle_scoring.py car --effort quick --seed 3 --no-air
```

`test` also needs pytest and Hypothesis. Omit the file from `bench` to use the repository's test engine. It compares two populations of eight against scalar Python, with a warm-up and five alternating timed pairs. It checks scores and rank order, not manufacturing suitability or solver fidelity.

The launcher compiles `backend/cars/vehicle.rs` into `.vehicle-native/` and selects that library only for this process and its workers. A missing or incompatible requested library is an error. Normal `mirum car` uses Python unless `MIRUM_VEHICLE_LIB` names an absolute path to a trusted build. Rust is not required for normal installs.

Search scores up to 64 candidates at a time, discards crowded plans before track simulation and shares dimensions only for identical shell definitions within the chunk. Rust computes the vertical outline intersections and the fixed-step sprint and lap loops. Python still supplies the force curves and grades the result. The final scorecard, CAD and CFD paths retain the reference implementation. No search result replaces a final check.

## What it is after

A car has to have the power, the gears, the cooling, the tyres and the stability for 530 km/h, the highest speed that any tyre for road cars is reported to be rated for ([sources](sources.md)). Above that speed nothing more is asked for, because no tyre could show it.
It also needs enough in hand to be faster than any car measured so far (503 km/h) in some nineteen of twenty cases, with power, drag and losses as uncertain as they are.
Among the cars that can do that, the fastest on a race track wins: the time for a lap of a test track plus the time from standing to 400 km/h and back.

## How a car is described

- **A plan**: which of the engines that the search grew, or that you gave; behind the seats, in front of them, behind the rear axle, one at each end, or two side by side; seats side by side, staggered or in line; rear or all wheels driven; with or without fans that suck the car to the road (`--fan no` leaves them out: Formula 1 has not allowed them since 1978, and other series may not either); petrol or hybrid.
- **Some 70 numbers**, nearly all of them extras over what people, engine, wheels and crash need. So a random car is odd, but it is a car.

The shell is one smooth surface, melted together from a hull, a canopy over the helmets and four fenders. Its shape is Mirum's own.

Whatever does not help goes: at the end every wing, flap, fin and duct is taken away or made smaller on its own, and stays so if the car is no worse for it.

## How a car is judged

| What | Quick, for every car | Slow, for the finalists |
|---|---|---|
| Air | Learned from 3D solutions of other cars, and always the worse end of what it holds for likely | OpenFOAM on the car itself, with a moving road and turning wheels, in two settings, as the mean of many steps |
| Driving | Every gear and shift, tyres that lose grip with load and speed, weight that moves, a whole lap | the same, with every number |
| Tub | Closed thin tubes, by Bredt | Finite elements for the whole tub |
| Wishbones | | Every rod in 3D, in six load cases, and how the wheel moves |
| Wiring | Wire, fuse and relay for each circuit | The whole net in Mirum's circuit engine, with every relay's coil |
| Crash | Energy over the length that can fold | the same |
| Does it all fit? | Every part has a box that has to lie inside the skin | Every part as a solid, held against its neighbours |

Beside the time, a car has to keep some forty limits: people and parts inside the skin, the crash, the tub's stiffness, tyres that are not overloaded, downforce that never turns into lift, a straight run in a side wind, brakes and radiators that stay cool, a tank for eight minutes at
top speed, a generator that can feed it all.

The simulator was held against real cars before it was used. See [how far off it is](checked.md).

## 3D air on your own computer

The last step solves the finalists' air in 3D when OpenFOAM is installed (`simpleFoam` on the path). Without it the learned estimate has the last word, and the scorecard says so. `--air` solves a saved car again.

## What it is not

A prediction is not a measurement, and this is not a car that is ready to build. Nobody has tested a tyre at these speeds with this car on it, crashed it, or driven it. Seats, dash, pumps, lamps and control units are stand-ins with a sensible size and weight. `scorecard.md` says for each part whether it was designed, sized by a rule or
stands in, and what was not simulated.
