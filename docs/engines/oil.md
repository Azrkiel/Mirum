# The oil film at every speed

Oil keeps the crankshaft off its bearings by a few thousandths of a millimetre or less. The search asks how thin that film gets at the four speeds of the engine's duty ([life.md](life.md)). `mirum engine` now asks its finalist again at twelve speeds from idling to 5 % over full speed: pulling with full load, rolling
along with hardly any, and pulling in a long corner. It takes some ten seconds on an ordinary computer and needs nothing but what Mirum installs. `oil.csv` has every speed, the scorecard a table and a verdict.

## What it adds to the quick question

- **Bearings of their true width.** The quick question takes them as so narrow that oil only leaves sideways. At thin films a real one carries about half of that. Raimondi and Boyd's table says how much less for each width and film.
- **The groove** that feeds the main bearings, over their upper half. When the load points up there, two narrow lands carry it.
- **A corner.** The oil in the sump moves away from the pump and 40 % of its pressure is left, an assumption. Less oil goes through, gets hotter and thinner. It costs some 2 % of the film.

Full load counts from a fifth of full speed up, since nobody asks an engine for everything at idle.

## How far off it is

| What | Held against | Off by |
|---|---|---|
| Steady load, widths of a quarter, half and all of the diameter | Raimondi and Boyd's table | under 1 % of the clearance |
| Widths between them | Reynolds' equation solved on a grid, written for the test alone | within 10 % in load |
| The load that goes round | The quick question's own checks: Ocvirk's answer, and a load at half the shaft's speed that finds no film | see [life.md](life.md) |
| A running engine | Nothing measured was used | The film itself cannot be promised |

Real bearings and rods give way under the load, and published comparisons find measured films thinner than calculated ones. So the numbers are good for comparing engines by the same sum and not as a true thickness. The limit comes from that: ten real engines that last, each with the sizes that Mirum gives it, have

| Engine | Thinnest film, thousandths of a mm | Where |
|---|---|---|
| Rotax 912 ULS | 0.43 | main bearing, 1,281 rpm |
| Honda S2000 F20C | 0.49 | big end, 8,715 rpm |
| Rotax 915 iS | 0.51 | main bearing, 1,281 rpm |
| Formula 1 V10, 2005 | 0.55 | big end, 19,635 rpm |
| Toyota A25A-FKS | 0.55 | big end, 6,930 rpm |
| Lycoming IO-360 | 0.55 | main bearing, 800 rpm |
| BMW S65 V8 | 0.56 | big end, 8,715 rpm |
| Audi R8 LMS GT3 | 0.60 | big end, 8,400 rpm |
| Renault RS27, 2013 | 0.60 | big end, 18,900 rpm |
| Porsche 911 GT3 Cup | 0.69 | big end, 8,820 rpm |

and an engine from here may have a tenth less than the thinnest of them, 0.38. All of them are thinnest in a corner at full load, either at the top, where pistons and rods pull hardest, or at the bottom, where the shaft turns too slowly to draw oil in.

## What it cannot tell

Bearings and rods that give way; a crankshaft that bends or twists in them; dirt, a cold start, worn or badly fitted bearings; the few degrees in which the oil hole of the pin passes under the load; the sump and pump themselves. A ring of cylinders round a wobble plate has no such bearings and gets no answer.

## Sources

| What | Source |
|---|---|
| Load that bearings of any width carry | Raimondi and Boyd, A solution for the finite journal bearing, 1958, as textbooks print it; from memory, and held against the grid |
| The load that goes round | Booker's mobility method, as in [life.md](life.md) |
| Measured films are thinner | SAE 930694, [abstract](https://saemobilus.sae.org/papers/oil-film-thickness-engine-connecting-rod-bearing-comparison-calculation-experiment-930694) |
