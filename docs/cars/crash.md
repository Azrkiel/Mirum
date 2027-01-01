# The crash

`mirum car` crashes each finished car twice, in steps of 0.02 ms: head on into a rigid wall at 56 km/h, and hit from behind at 50 km/h by the steel block of UN R153 (1,100 kg, flat, wider than the car). It needs nothing but what Mirum installs anyway, runs the same on Windows and takes a fraction of
a second. The scorecard tells the result, and `crash.csv` has speed, crushed length and pull for every millisecond.

## What it does

1. **Walls from the crash.** The car is weighed, and its tubes get the wall that lets the likely carbon use up just the free length. Before, every car was drawn with 3 mm whatever it weighed. A side that is too thin for its width goes into waves before its edge crumbles, so there is a least wall, and a tube that is too long and
slim to stay straight counts as a broken limit in the search.
2. **The crash in time**, three times: with the weakest, the likely and the strongest carbon. It tells how much of the length is used, or how fast the car still is when the length has run out.
3. **The people.** Euro NCAP's occupant load criterion: somebody flies on for 65 mm and is then slowed evenly over the next 235 mm. Its scale begins at 25 g and ends at 40.

## How far off it is

| What | Held against | Off by |
|---|---|---|
| How far a steel tube of 50 by 1.6 mm folds under 340 kg at 21 to 32 km/h | 12 tests on a drop tower in Cape Town, tubes of 300 to 500 mm | −4 to +14 % each, +2 % on the whole |
| The same with tubes of 550 mm and more | 15 more tests of the same series | Not reproduced. Those tubes took some 30 to 90 % more force than the shorter ones, and the thesis gives no reason |
| A steady force, two bodies, the belts | Sums on paper | under 1 % |
| Force of a carbon tube | Measured energy for each shape: 31.6 to 42.7 kJ/kg with flat walls, 36.9 for a square tube | −14 to +16 %. That is the range on the scorecard, not a promise |
| Nose, cooler, wheels and floor | nothing | A guess: 10 to 30 % of the energy in front |
| Pull on the people | no measured car | Cannot be given. It moves by some 3 g either way with the carbon alone |

So metal gets a number, good to about 15 %, and carbon a range. With the weakest carbon most cars run out of length with some 20 km/h left. One crushed tube would settle which carbon it is, and nobody should rely on these tubes before that. The FAA's study of the same shapes says that even a full crash
program "cannot be considered to be truly predictive" for carbon.

## What it cannot tell

A hit at an angle (5 degrees alone cost a metal tube half of its energy in one study), from the side, with half the width or against a pole; glue and joints; what the holes for the steering rack and the half shafts take from the front tubes; the tub behind the tubes, and what happens once the length has run
out; the cabin, airbags and injuries. It is no crash test and no approval.

## Sources

Read on 1 January 2027.

| What | Source |
|---|---|
| Steel tubes on a drop tower, tables 4.3 to 4.5, 328 MPa, and the strain rule with 844 per second and 2.207 | [Thesis, University of Cape Town](https://open.uct.ac.za/bitstreams/db57e715-9ef0-4be8-9ce4-c81700fe8b37/download) |
| Force of a folding square tube | Abramowicz and Jones 1984, as that thesis prints it |
| Energy of crumbling carbon by shape | [FAA report](https://rosap.ntl.bts.gov/view/dot/57631/dot_57631_DS1.pdf), tables 3 to 5 |
| Square aluminium tubes of 1.9 and 2.46 mm, 21.3 and 32.8 kN, and what 5 degrees do | [LS-DYNA conference 2001](https://www.dynalook.com/conferences/european-conf-2001/an-experimental-and-numerical-study-on-the-energy.pdf). Both forces are that paper's own sums with the same formula, not measurements, so only their ratio is used here |
| Aluminium 6060-T6: yields at 167 MPa, breaks at 209 | [Langseth and others 1994](https://www.witpress.com/Secure/elibrary/papers/SU94/SU94044FU.pdf), which found the formula within 5 % for it. The table of that scan is hard to read, so both strengths are as well as it could be made out |
| The block from behind | [UN Regulation 153, annex on the rear impact](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:42021X0386) |
| Occupant load criterion, and its scale | Euro NCAP [TB 021](https://www.euroncap.com/media/79880/tb-021-data-acquisition-and-injury-calculation-v41.pdf) and [TB 027](https://cdn.euroncap.com/media/58240/tb-027-compatiblity-assessment-v111.pdf) |
