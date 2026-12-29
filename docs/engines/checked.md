# How far off the engine simulator is

Thirteen real engines, one of them on two fuels, the model's number first, then the published one. The numbers come from `python -m engines.published` in `backend` (some minutes on a computer with four cores) and are kept in
`backend/engines/checked.json`.

| Engine | Power, kW | Greatest torque, Nm | Weight, kg | Filling | Peak pressure, bar | Heat through the piston, MW/m2 |
|---|---|---|---|---|---|---|
| Honda RA005E (Formula 1, 2005) | 647 / 700 (-7%) |  | 97 / 89 (+8%) | 1.19 | 94 | 0.73 |
| Formula 1 V8, 2006 | 513 / 563 (-9%) | 271 / 290 (-6%) | 80 / 95 (-16%) | 1.16 | 91 | 0.71 |
| Ducati Panigale V4 R | 181 / 162 (+12%) | 111 / 112 (-1%) |  | 1.17 | 104 | 0.74 |
| Cosworth GMA V12 | 575 / 488 (+18%) | 478 / 467 (+2%) | 161 / 178 (-9%) | 1.17 | 108 | 0.70 |
| Ferrari 458 V8 | 526 / 419 (+26%) | 517 / 540 (-4%) |  | 1.21 | 104 | 0.66 |
| Honda S2000 F20C | 201 / 177 (+14%) | 228 / 208 (+10%) | 117 / 148 (-21%) | 1.19 | 96 | 0.63 |
| BMW S54 | 305 / 252 (+21%) | 290 / 365 (-21%) |  | 1.14 | 96 | 0.62 |
| BMW S65 V8 | 432 / 309 (+40%) | 387 / 400 (-3%) | 194 / 202 (-4%) | 1.22 | 101 | 0.61 |
| Bugatti Tourbillon V16 | 945 / 735 (+29%) | 996 / 900 (+11%) | 259 / 252 (+3%) | 1.16 | 100 | 0.64 |
| Koenigsegg Jesko V8, petrol | 1182 / 955 (+24%) |  | 244 / 189 (+29%) | 3.06 | 140 | 1.22 |
| Koenigsegg Jesko V8, E85 | 1348 / 1177 (+15%) | 1485 / 1500 (-1%) | 263 / 189 (+39%) | 3.40 | 165 | 1.32 |
| Mercedes-AMG M139 * | 470 / 310 (+52%) | 625 / 500 (+25%) | 170 / 160 (+6%) | 3.69 | 147 | 1.23 |
| Toyota G16E-GTS * | 318 / 200 (+59%) | 393 / 370 (+6%) | 132 / 109 (+21%) | 3.12 | 121 | 0.97 |
| Toyota A25A-FKS * | 219 / 151 (+45%) | 265 / 249 (+7%) |  | 1.22 | 111 | 0.66 |

`*` Not built for power above all: quiet, clean exhaust, a warranty and regular petrol come first there. They are shown and not used for the range below.

## What was given and what was not

Given: layout, bore, stroke, compression, speed and pressure before the engine, and valve sizes and lift where they are published. Pipes and cams mostly are not, so the comparison searches the best ones
for the speed of full power. That is what the engineers of a racing engine did, and what those of a road engine did not: they also had to please at 2,000 rpm, pass exhaust tests and keep the noise down.
So the model lies 9% low to 40% high, lowest where power was everything.

## What Mirum makes of it

Real engines gave 0.78 to 1.08 times the predicted power (from one tenth to nine tenths of the 11 engines built for power; the middle one 0.85), and weighed
0.77 to 1.20 times the predicted weight (middle 0.96, 10 engines). Every result carries this range. The middle is the number to believe, not the prediction.

No constant on the side of power was fitted to these engines. On the side of weight three were set while looking at them: the width of the crank webs, the strength that nitriding adds, and the weight of what does not
carry load (covers, wires, pumps). The friction of coated valve gear was set to what Honda measured. Two limits were read off them: the mean piston speed, and the heat through the piston, where the highest here
are Koenigsegg's Jesko and Mercedes-AMG's M139.

## Parts

Sizes that follow from the loads, against the real ones:

- Honda RA005E (Formula 1, 2005): crank pin 41.72 / 34 mm, main bearing 52.15 / 46 mm, piston pin 18.93 / 17 mm, crankshaft 10.05 / 10.3 kg, length 596.9 / 581.5 mm
- Formula 1 V8, 2006: piston 0.333 / 0.295 kg, rod 0.308 / 0.285 kg, crank pin 40.34 / 34 mm, piston pin 18.77 / 18 mm
- Cosworth GMA V12: crankshaft 16.55 / 13 kg
- BMW S54: crank pin 50.89 / 49 mm, main bearing 63.62 / 60 mm, piston pin 17.1 / 21 mm
- Bugatti Tourbillon V16: length 878.3 / 1000 mm
- Koenigsegg Jesko V8, petrol: piston 0.489 / 0.296 kg, rod 0.631 / 0.54 kg, crankshaft 29.44 / 14.9 kg

The Jesko's crankshaft and pistons are lighter than the model dares: its maker knows more about its steel than a rule for ships' crankshafts (IACS UR M53) allows.

## Other checks

- An ideal cycle, burned at once and without losses, gives 0.471 of the fuel's heat as work at a compression of 11; Cantera gives 0.471. Within 1 % at two more compressions and mixtures.
- Halving the step of the shaft changes the result by less than 2 %. Cells of 12 mm instead of 30 mm in the pipes change the filling by less than 0.3 %.
- The balance of layouts agrees with the textbooks: a straight four shakes twice a turn, a straight six, a V8 with crossed throws and a V12 do not.
- The quick burning curve repeats 107 flames in random engines within 9 % (rms).

There is no published open data here for a ring of cylinders round a wobble plate, or for a high-speed opposed-piston petrol engine, so results for those two kinds are less sure than the range says.
