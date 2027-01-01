# The race car

`mirum race` designs a complete CO2 dragster to race: it searches for the fastest car that the rules allow, builds every part of it,
and says how fast it should be and how sure that is.

```bash
mirum make race-car                       # the best car found so far, for the 2025 rules
mirum make race-car --set season=2027     # another season
mirum race --season 2025 --minutes 60     # a new search from random cars, on all cores
mirum race my-car.json --beat 0.95        # score and build a car you changed, against a time
```

You get `race-car.step` (every part, named), `race-car-body.step` (to machine or print), a drawing, a 3D view, `scorecard.md` and
`race-car.json`, which holds the design as numbers.

## The rules

From the Technology Student Association's High School guide for the 2025 and 2026 national conferences, Dragster Design, pages 164 and
165, restated as numbers in `backend/dragsters/race/rules.py`. Seasons differ in length and least mass:

| Season | Length | Least mass without cartridge | |
|---|---|---|---|
| 2025 | 280 to 290 mm | 35 g | |
| 2026 | 250 to 260 mm | 50 g | |
| 2027 | 250 to 260 mm | 50 g | One axle's wheels inside the body, the other's outside (TSA's posted theme). Length and mass are the 2026 numbers: the 2027 guide is for members only and was not read |

Every car is judged on all of them as numbers in the search. Then the sizes are measured once more on the finished solids, and a car that
misses one is not saved.

## How it searches

No car is given to it, not as a start and not as a limit. A car is 62 open numbers: six free sections between a rounded nose and a flat
tail (place, width, height, belly, where it is widest, how full), length, both axles, every wheel size, the height and depth of the cartridge and the
screw eyes. Each layout of the wheels (inside or outside, front and rear) is searched on its own from random numbers with CMA-ES,
an evolution strategy. `mirum race` draws random cars, moves the least impossible one to the nearest smooth car that keeps to the rules (least
squares), and lets the evolution go on from there, on [the ladder that all of Mirum's searches use](../evolution.md): every layout is begun from several lots of random cars, and the promising ones get more time. `--log FOLDER` keeps every car, the losers too. The time over 20 m is the only aim, as long as all wheels stay on the track. The wood is the lightest balsa sold (0.12 g/cm3) or as much heavier as the least mass asks.

The three cars that ship were found before the least squares step was there: their searches began at random numbers and took 10,000 to 20,000 cars to
become legal. With it, two trials on four cores went from random cars to 0.908 s in 12 minutes and 0.897 s in 20 (quick estimate). The shipped car's 0.85 s took hours. Each time the air estimate or a limit below was corrected, the search went on from its own best cars so far.

A search exploits any weakness of what scores it. The first one here did: after 56,000 cars it led with wavy bodies whose
estimated drag was below zero. The estimate had booked suction that is missing where air has let go of the skin as a push. Now
air that has let go never pays, no body drags less than its friction wake, and a car may have at most 6 % of its skin without attached air.

## What it tried, and why this car won

![The 2025 car](race-car-2025.png)

About 330,000 cars in all, 56,000 of them before that fix. For 2025, each layout of the wheels from its own random starts:

| Wheels, front and rear | Cars tried | Best time, quick estimate | Best time, 3D air | |
|---|---|---|---|---|
| **Outside, inside** | 103,000 | 0.849 s | **0.852 s** | The winner |
| Inside, inside | 92,000 | 0.847 s | 0.852 s | Its front wheels leave the track at top speed (-0.008 N) in the 3D solution; with more load there it was 7 ms slower when the time was up |
| Inside, outside | 20,000 | 0.902 s | | Two wide rear wheels in the open cost more drag than the whole body |
| Outside, outside | 26,000 | 0.99 s, not finished | | The same |

The 2025 car (`backend/dragsters/race/cars/2025.json`): 285 mm long, 35.3 g, 723 mm2 of drag area without its screw eyes, 0.17 N at 20 m/s.

- **Front wheels outside, 1.55 mm wide and 30.5 mm across**, almost the least the rules allow. In front of a slim nose they cost 94 mm2 and leave the
  body behind them free of wells.
- **Rear wheels inside.** They have to be 12 mm wide. Outside they cost about 1,000 mm2, inside 294 mm2.
- **The belly comes down to 3 mm above the track just ahead of the rear wheels**, so that less of them meets the air.
- **A hump at the back** holds the cartridge, 26 mm or more above the track by the rules, and then narrows from 41 to 30 mm, just enough wood around the
  cartridge. Closing faster looked better in the quick estimate, but in 3D the air let go: 913 instead of 656 mm2. That car was thrown out.
- **As light as allowed**, and heavy enough in front. The cartridge weighs almost as much as the car and sits behind the rear axle. An earlier winner sat on
  its tail at the start. Now 5 % of the weight is on the front wheels there, and in the race never less than 0.10 N in front and 0.14 N behind.

The body alone against the three bodies that Mirum had before, all with a cartridge and solved in 3D the same way:

| | Drag area | Length |
|---|---|---|
| Wedge | 548 mm2 | 200 mm |
| Teardrop | 514 mm2 | 220 mm |
| Narrow waist | 555 mm2 | 230 mm |
| 2025 race car, body | 365 mm2 | 285 mm |

The other seasons ask for 50 g, which costs about 0.15 s: 1.006 s for 2026 and 1.005 s for 2027 in 3D air, both with the front wheels outside.

## How far the quick estimate is off

Every finalist was solved in 3D (OpenFOAM, k-omega SST, half a car with about 350,000 cells, moving track, turning wheels, 20 m/s), after the estimate was last
corrected. Drag area in mm2 without screw eyes:

| | 2025 winner | f1 | f2 | f3 | h1 | h2 | 2026 | 2027 |
|---|---|---|---|---|---|---|---|---|
| Quick | 686 | 694 | 726 | 656 | 694 | 675 | 642 | 644 |
| 3D | 723 | 695 | 757 | 913 | 711 | 742 | 742 | 725 |

It is too kind by 0 to 15 %, and by 39 % once. So a car from your own `mirum race`, which uses the quick estimate, may be a few
milliseconds slower than it says. The three cars that ship carry their 3D numbers, and the scorecard uses those. One mesh size was used, so its own error is not known.


## What the time is made of

`backend/dragsters/race/run.py` follows the car down the track in steps of 0.2 ms.

| | Where it comes from |
|---|---|
| Push | 9.2 N, falling by a factor e every 0.25 s, for 0.5 s: a published fit to measured Pitsco 8 g cartridges ([AeroTune](https://github.com/JP7000/aerotune), MIT licence) |
| Cartridge | 20.5 g shell and 8 g gas that leaves on the way (makers' data sheets) |
| Mass | Every solid's volume and density. Turning wheels count twice: once as mass, once for their spin |
| Air | `smooth.panels` for the body, plus what wheels, wells, eyes and cartridge add in the 3D solutions |
| Track | Rolling 0.6 to 1.8 % of the load, ball bearings, 0.005 to 0.04 N of guide line |
| Balance | Load on both axles all the way, from weight, push above the balance point, and lift. In the search the front may not fall below 0.16 N and the rear 0.04 N, and 5 % of the weight stands on the front wheels at the start |

At 35 g, 1 g costs about 10 ms, and so does 1 g more of rolling mass. 100 mm2 of drag area cost 5.4 ms.

As a check on a car that has nothing to do with this one: F1 in Schools cars of about 50 g ran 20 m in 1.003 s at best before
launch systems came (2015, constructorsf1.com). The model gives 1.007 s for such a car.

## What is calculated, what is checked, what only a track shows

| | |
|---|---|
| Exact, from the finished solids | Sizes, rules, volumes, balance point, that no parts overlap, that wheels turn free |
| Calculated and checked a second way | Drag and lift: the quick estimate, then OpenFOAM in 3D with a moving track and turning wheels |
| Calculated from published measurements | The push of the cartridge |
| Assumed, within a wide range | Rolling friction, bearings, the guide line, the weight of glue, sealer and paint (1.5 g) |
| Not known without a wind tunnel or a track | The true drag to better than about 10 %, how much of the skin stays laminar, your cartridge batch, how straight the car runs on its line, how strong this wood is |

`spread.py` races each car 4,000 times with all of these drawn at random within stated ranges, and reports the band. A predicted time is not a
race won.

For the 2025 car: 0.851 s, likely (90 %) between 0.804 and 0.933 s. The widest unknown is the push of the cartridge: it alone spreads the time from 0.81 to 0.93 s.
