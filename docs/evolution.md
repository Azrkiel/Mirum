# How Mirum's searches grow their designs

Cars (`mirum car`), engines (`mirum engine`) and CO2 dragsters (`mirum race`) are all found by the same search, in `backend/evolution`. Each of them only says what a design is, how it is scored and what its families are.

## The rule

Only what cannot exist is ruled out. A design that scores badly is parked, with its numbers, and can be picked up again.

| | What can't exist |
|---|---|
| Cars | no car can be worked out from the numbers; parts stick out of the skin; parts overlap by more than about 9 cm in all |
| Engines | nothing ends early: every number of an engine comes out of the same run |
| Dragsters | no body can be drawn through the sections. A broken rule is not impossible |

## The ladder

A **kind** is what cannot be changed a little: a car's plan, an engine's layout, a dragster's wheels. Each kind has its own evolution strategy (CMA-ES) for its numbers, and a **family**, such as where the engine sits and whether there is a fan.

1. Some random kinds start, as unlike each other as can be found.
2. All run for a rung of some generations. The better half (engines: third) goes on for twice as long, and so on. On the lowest rungs the best of every family goes on too, because an early score says little about what a kind can become.
3. New kinds keep coming: children of the leaders, and kinds unlike anything tried (30 % of all designs).
4. 15 % of the designs give a parked kind, drawn by lot, another rung.
5. The last 30 % go to the leaders, one from each family first, of which fewer and fewer stay.

## What makes it quicker

- **The cheapest checks first** (`early.py`). A strategy needs exact values only for the better half of a generation. Every check puts a floor under a car's score, and a car is left as soon as its floor lies above the whole better half of the cars that are scored with it. So it cannot have been one of the best of them, and the log keeps the car with the floor and the check at which it stopped.
- **A guess before the score** (`guess.py`), for cars and dragsters: a small model of this kind's own past says which half of a generation is likely the better one. That half is scored, and the rest takes the rank that the model gives it, so the strategy gets two generations for the designs of one.
- **Compiled loops** (`backend/smooth/loops`): one small WebAssembly file for every computer, run by `wasmtime`, which Mirum has anyway for circuits. The Python loops stay and take over where it is missing (`MIRUM_LOOPS=off` turns it off). `tests/test_loops.py` holds the two against each other.
- **Engines of all layouts in one run** (`cycle.Table`).
- **A slope past a big miss** (`judge.counts`): a limit missed by 6 counts more than one missed by 4, so a search feels the way back.

## A fault that was here

At first the guess drew four to six times as many candidates and handed over only the most promising. All of those point the way the model points. The strategy took that for progress and kept its steps long: five times as long, after 480 generations, as without a guess. Where few designs keep the limits, that hits almost none of them. Dragsters with the rear wheels inside stood still at 1.09 to 1.34 s, while the search before this one got the same layout to 0.88 s. No best value over all kinds showed it, only the best of each kind did. So hold a change to the search against the old one **kind by kind** and from the same starts, not only by its winner. `test_evolution.py` has a small case that the old way fails.

## The finalists of a car search

The quick air is too unsure to choose between leaders. Ten of them, of different families, get a short 3D solution and are judged twice: as designed, and on a harder day with 10 % less grip and power and worse air. Half of the places for the long 3D air go by each (`cars.search.qualify`).

## The record

`--log FOLDER` keeps every design, the losers too:

| File | What |
|---|---|
| `designs-0001.npz` ... | for each design: its kind (`island`), its numbers (0 to 1 in 65,535 steps), its value or the floor under it, the check after which it stopped, its three worst misses |
| `limits.json` | the names of the limits |
| `ladder.json` | seed, rules, budget, history, every kind with its value, generations and parent, and the trade-offs |
| `ladder.npz` | every kind's strategy, so that the search can go on |

```sh
mirum car --log runs/first                     # keep everything
mirum car --log runs/first --go-on --effort quick --engine the/same/engine.json  # 15,000 cars more, with every parked kind still there
mirum car --near runs/first my-car/            # a new search that begins near earlier cars as well as from random ones
```

```python
from evolution.log import read, unfinished
designs = read('runs/first')
designs['value'][unfinished(designs, checks=5, below=400)]  # cars that were left early though they can exist, the most promising first
```

The same brief, engines, effort and seed give the same designs on every computer with up to 15 cores (engines: 4). With more cores more designs are on their way at a time, so that none stands idle, and the search takes another turn; `--cores` brings it back. `mirum race` searches for a time instead of a number of designs, so there the seed gives the same start but not the same end.
