# How far off the car simulator is

Before it was used to design anything, the simulator was given real cars: their published weight, power, gears where known, tyres, drag and downforce ([sources](sources.md)). What nobody publishes (often the drag with the wing up, the balance, the height of the middle of the weight) was guessed, so not every gap below is the
simulator's own.

| Car | What | Simulated | Published | Off by |
|---|---|---|---|---|
| Bugatti Chiron Super Sport 300+ | 0 to 100 km/h, s | 2.3 | 2.4 | −3.7% |
| Bugatti Chiron Super Sport 300+ | 0 to 200 km/h, s | 5.3 | 5.8 | −7.9% |
| Bugatti Chiron Super Sport 300+ | 0 to 300 km/h, s | 11.0 | 12.1 | −9.3% |
| Bugatti Chiron Super Sport 300+ | 0 to 400 km/h, s | 24.8 | 28.6 | −13.3% |
| Bugatti Chiron Super Sport 300+ | 400 to 0 km/h, s | 8.5 | 10.6 | −19.5% |
| Bugatti Chiron Super Sport 300+ | 400 to 0 km/h, m | 466.4 | 520.0 | −10.3% |
| Bugatti Chiron Super Sport 300+ | 300 to 0 km/h, m | 278.0 | 270.0 | +3.0% |
| Bugatti Chiron Super Sport 300+ | 100 to 0 km/h, m | 34.0 | 33.0 | +3.0% |
| Bugatti Chiron Super Sport 300+ | Sideways, g | 1.3 | 1.5 | −16.0% |
| Bugatti Chiron Super Sport 300+ | Top speed, km/h | 462.4 | 490.5 | −5.7% |
| Koenigsegg Jesko Absolut | 0 to 400 km/h, s | 16.6 | 16.8 | −0.8% |
| Koenigsegg Jesko Absolut | 400 to 0 km/h, s | 8.0 | 8.4 | −5.8% |
| Koenigsegg Agera RS, 1 MW | Top speed, km/h | 462.7 | 447.2 | +3.5% |
| Rimac Nevera | 0 to 100 km/h, s | 1.8 | 1.8 | −0.9% |
| Rimac Nevera | 0 to 200 km/h, s | 4.4 | 4.4 | −0.6% |
| Rimac Nevera | 0 to 300 km/h, s | 9.1 | 9.2 | −1.6% |
| Rimac Nevera | 0 to 400 km/h, s | 17.8 | 21.3 | −16.5% |
| Rimac Nevera | 400 to 0 km/h, s | 8.1 | 8.6 | −5.5% |
| Rimac Nevera | 100 to 0 km/h, m | 31.3 | 29.1 | +7.6% |
| Rimac Nevera | 400 m, s | 8.2 | 8.3 | −0.3% |
| McLaren P1 | 0 to 100 km/h, s | 2.9 | 2.8 | +2.1% |
| McLaren P1 | 0 to 200 km/h, s | 6.7 | 6.8 | −1.8% |
| McLaren P1 | 0 to 300 km/h, s | 15.3 | 16.5 | −7.2% |
| McLaren P1 | 300 to 0 km/h, m | 217.6 | 246.0 | −11.5% |
| McLaren P1 | 300 to 0 km/h, s | 5.4 | 6.2 | −13.6% |
| McLaren P1 | 400 m, s | 9.8 | 9.8 | +0.2% |
| McLaren P1 | Lap of Austin, s | 133.8 | 137.1 | −2.4% |
| Mercedes-AMG ONE | 0 to 100 km/h, s | 2.1 | 2.9 | −26.3% |
| Mercedes-AMG ONE | 0 to 200 km/h, s | 5.9 | 7.0 | −15.8% |
| Mercedes-AMG ONE | 0 to 300 km/h, s | 14.6 | 15.6 | −6.4% |
| Mercedes-AMG ONE | Lap of Monza, s | 106.7 | 103.9 | +2.7% |
| Mercedes-AMG ONE | Lap of Hockenheim, s | 101.2 | 98.6 | +2.7% |
| Mercedes-AMG ONE | Lap of Spielberg, s | 88.6 | 86.8 | +2.0% |
| Mercedes-AMG ONE | Lap of the Nürburgring, Grand Prix track, s | 118.7 | 116.1 | +2.2% |
| Porsche 911 GT3 RS (992) | 0 to 100 km/h, s | 2.8 | 3.2 | −13.6% |
| Porsche 911 GT3 RS (992) | Top speed, km/h | 299.0 | 296.0 | +1.0% |
| McLaren F1 | Top speed, km/h | 367.5 | 386.4 | −4.9% |
| Czinger 21C | Lap of Austin, s | 122.4 | 131.3 | −6.8% |

What to take from it:

- **Top speed** comes out within 6 % either way. The scorecard of a new car gives a range for that reason.
- **Above 300 km/h the simulator is too kind to some cars**: 0 to 400 km/h took the Chiron and the Nevera 13 to 17 % longer than simulated, and stops from 400 km/h took up to a quarter longer than simulated. The Jesko Absolut, the lightest of them and driven by two wheels like most of Mirum's cars, came out within 1 % on the way up and 6 % on the way down.
- **Laps** come out within 3 % for the McLaren P1 and the Mercedes-AMG ONE, and 7 % too fast for the Czinger 21C.
- Three numbers of the tyres and the driver were set so that these cars came out as they do, all three the same for every car. `backend/tests/test_cars_road.py` holds the simulator to these results.

## The parts of the simulator, each against something else

| What | Held against | Off by |
|---|---|---|
| Twist of a closed tube, finite elements | Bredt's formula | 4.5 % |
| Bending of a sandwich strip, finite elements | Beam theory | 2 % |
| Stiffness of a tub, quick rule | Finite elements on 26 random tubs | 11 % (one spread) |
| Drag of a body, 3D solution averaged over many steps | The same on a grid with nearly three times the cells | 3 % |
| Bending of a body panel, quick rule | Timoshenko's table; finite elements | 0.5 %; 3 % |
| How far a steel crash tube folds | 12 tests on a drop tower, see [the crash](crash.md) | −4 to +14 %, +2 % on the whole |
| Weights of all parts together | GMA T.50, 986 kg | set to it |

## The learned air

A 3D solution takes minutes, and a search asks for the air a hundred thousand times. So the search uses an estimate that learned from 103 solutions in 3D, of random cars and of the leaders of earlier searches. Each solution was left out once and estimated from the others:

| What | Off by (one spread) | Share of the differences between cars that it explains |
|---|---|---|
| Drag | 0.038 m2 | 82% |
| Downforce of the body | 0.154 m2 | 75% |
| Downforce moved from one axle to the other | 0.085 m2 | 75% |

Leaders of a search are cars that such an estimate is too kind to. That is why the search is always told the worse end of the estimate, and why the finalists' own air is solved in 3D before one of them wins. Wing, flaps, fin and what the radiators take are not in the 3D
solution of the body: they are rules on top of it.

### Air that does not come to rest

The air behind these cars swings from side to side of a mean and never settles. On one car that a search found, single moments of one long solution gave between 0.58 and 0.69 m2 of drag, and between 0.2 and 0.8 m2 of downforce on the rear axle. The learned air learned from short solutions that stop after 150 steps, which made that car look 13 % too slippery.
So the finalists get 600 steps, and what counts is the mean of the last 360 of them.
