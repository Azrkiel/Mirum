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
an evolution strategy. A car is first made legal and buildable, then smooth enough for the air to follow it, then fast. The time over
20 m is the only aim. The wood is the lightest balsa sold (0.12 g/cm3) or as much heavier as the least mass asks.

A search exploits any weakness of what scores it. The first one here did: after 56,000 cars it led with wavy bodies whose
estimated drag was below zero. The estimate had booked suction that is missing where air has let go of the skin as a push. Now
air that has let go never pays, no body drags less than its friction wake, and a car may have at most 6 % of its skin without attached air.

@@RESULTS@@

## What the time is made of

`backend/dragsters/race/run.py` follows the car down the track in steps of 0.2 ms.

| | Where it comes from |
|---|---|
| Push | 9.2 N, falling by a factor e every 0.25 s, for 0.5 s: a published fit to measured Pitsco 8 g cartridges ([AeroTune](https://github.com/JP7000/aerotune), MIT licence) |
| Cartridge | 20.5 g shell and 8 g gas that leaves on the way (makers' data sheets) |
| Mass | Every solid's volume and density. Turning wheels count twice: once as mass, once for their spin |
| Air | `smooth.panels` for the body, plus what wheels, wells, eyes and cartridge add in the 3D solutions |
| Track | Rolling 0.6 to 1.8 % of the load, ball bearings, 0.005 to 0.04 N of guide line |
| Balance | Load on both axles all the way, from weight, push above the balance point, and lift. Neither may fall below 0.04 N |

At 35 g, 1 g costs about 10 ms, and so does 1 g more of rolling mass. 100 mm2 of drag area cost 5.4 ms.

As a check on a car that has nothing to do with this one: F1 in Schools cars of about 50 g ran 20 m in 1.003 s at best before
launch systems came (2015, constructorsf1.com). The model gives 1.007 s for such a car.

## What is calculated, what is checked, what only a track shows

| | |
|---|---|
| Exact, from the finished solids | Sizes, rules, volumes, balance point, that no parts overlap, that wheels turn free |
| Calculated and checked a second way | Drag and lift: the quick estimate, then OpenFOAM in 3D with a moving track and turning wheels |
| Calculated from published measurements | The push of the cartridge, friction in bearings and on the track |
| Not known without a wind tunnel or a track | The true drag to better than about 10 %, how much of the skin stays laminar, your cartridge batch, how straight the car runs on its line, how strong this wood is |

`spread.py` races each car 4,000 times with all of these drawn at random within stated ranges, and reports the band. A predicted time is not a
race won.
