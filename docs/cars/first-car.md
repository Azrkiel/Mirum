# The first car that Mirum grew

`examples/cars/evolved` holds the first car that came out of `mirum car`: flat 16 in front of the seats, seats side by side, rear wheels driven, fan. `mirum car examples/cars/evolved` builds it again, part by part.

A prediction, not a measurement, and not a car that is ready to build or to drive on a road. Not simulated: crash with folding parts (energy and lengths are summed), tyres above the speed that their makers test, how the body bends in the wind, gusts and other cars, noise, exhaust clean-up, wear, and everything that comfort asks for. Seats, dash, pedals, lamps, pumps and control units are stand-in shapes with a sensible size and weight.

| | |
|---|---|
| Top speed | 530 km/h, where the tyres set the end |
| what power, air and gears would allow | 539 km/h, likely range 503 to 572 km/h |
| Fastest measured car that is sold (Yangwang U9 Xtreme, one way) | 503.2 km/h |
| Highest speed that a tyre is reported to be rated for | 530 km/h |
| 0 to 100, 200, 300, 400 km/h | 2.1, 4.4, 7.0, 11.3 s |
| 0 to 400 to 0 km/h | 15.2 s |
| Lap of the test track | 94.1 s |
| the same lap, real cars in the same simulator | Czinger 21C 116.5 s, Mercedes-AMG ONE 124.2 s, Rimac Nevera 124.4 s, Bugatti Chiron Super Sport 300+ 130.6 s |
| Power, likely | 1710 kW (2293 hp) |
| likely range | 1544 to 2169 kW |
| Weight, full of fuel, no driver | 1262 kg |
| with driver and half a tank | 1305 kg |
| On the front wheels | 58% |
| Drag area at top speed | 0.606 m2 |
| Drag area on the track | 0.753 m2 |
| Pressed down at 250 km/h on the track | 1732 kg, 1640 of them by the fan |
| Length, width, height | 4.96 x 2.01 x 1.10 m |
| Tub, finite elements | 30,335 Nm per degree |

## What sets the top speed

The tyres do. 530 km/h is the highest speed that any car tyre is reported to be rated for ([sources](sources.md)). With its likely power and air the car itself could do 539 km/h, and between 503 and 572 km/h in nine of ten cases.
Of 400 cars with other power, drag and losses inside their likely ranges, 94% are faster than the fastest measured car, 503.2 km/h. Only a run on a long track could prove it.

## Where the engine ended up, and why

The engine, how many there are and where they sit were part of the search, and a place was judged by the whole car. Lower is better: seconds for a lap plus seconds from standing to 400 km/h and back, and a thousandth of a limit missed counts as a second.

| Place | Best found there | Score | |
|---|---|---|---|
| **In front of the seats** | **flat 16, 1,710 kW** | **109.3** | a flat engine lies under a low nose, so this body has the least drag of all, and both axles carry their share of the weight |
| Behind the seats | W18, 1,842 kW | 114.7 | power for 568 km/h, but its body has more drag and it is 65 kg heavier; a lap takes 5 s longer |
| Two side by side behind the seats | two stars of 12, 1,136 kW each | 118.5 | the most power, but 174 kg heavier, with more drag and twice the heat; a lap takes 9 s longer |
| One at each end | two W9, 631 kW each | about 203 | stops at 496 km/h: small engines, and shafts to all four wheels cost power |
| Behind the rear axle | star of 12, 1,136 kW | about 273 | stops at 463 km/h. Heavier engines there leave too little weight on the front wheels, and side wind turns the car round |

The first three had their air solved in 3D. The last two have only the quick estimate and a shorter search, because they were so far behind.

The first engines from `mirum engine` had 570 to 1,270 kW. No car with only one of them reached 530 km/h, so two star engines side by side led for a long time. Then `mirum engine` grew bigger ones for the tank and radiators that this car has (`backend/cars/engines`: `flat-16`, `v16`, `w18`), and one of those beat every pair: it saves the weight, the drag and the cooling of a second engine.

## What presses it down

| Taken away | Lap | 0 to 400 to 0 km/h | Limits |
|---|---|---|---|
| Nothing | 94.1 s | 15.2 s | all kept |
| Fan | 132.1 s | 33.9 s | weight on the front wheels (9% over), power for the top speed (1% over) |
| Lift of the wing | 94.4 s | 15.3 s | runs straight at top speed (79% over), power for the top speed (11% over), weight on the front wheels (3% over) |
| Air for the brakes | 93.9 s | 14.9 s | front brakes (70% over), rear brakes (39% over), power for the top speed (1% over) |

On the track the fan does most of the work: 1640 kg at any speed, even standing still. The air adds 92 kg at 250 km/h, 43 of them on the front wheels. For top speed the fan is shut, and at 530 km/h the air alone presses 54 kg on the front and 597 kg on the rear wheels.
The search was free to use a fin and left it out: the wing and the wheels keep this car straight.
Formula 1 has not allowed fans since 1978, and other series may not either. `mirum car --fan no` grows cars without one.
