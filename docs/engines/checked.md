# How far off the engine simulator is

Thirteen real engines, one of them on two fuels, the model's number first, then the published one. The numbers come from `python -m engines.published` in `backend` (some minutes on a computer with four cores) and are kept in
`backend/engines/checked.json`.

| Engine | Power, kW | Greatest torque, Nm | Weight, kg | Filling | Peak pressure, bar | Heat through the walls, MW/m2 | Hottest place of piston and head, C |
|---|---|---|---|---|---|---|---|
| Honda RA005E (Formula 1, 2005) | 641 / 700 (-8%) |  | 96 / 89 (+8%) | 1.18 | 93 | 0.69 | 323, 214 |
| Formula 1 V8, 2006 | 514 / 563 (-9%) | 263 / 290 (-9%) | 80 / 95 (-16%) | 1.16 | 91 | 0.69 | 324, 214 |
| Ducati Panigale V4 R | 182 / 162 (+12%) | 111 / 112 (-1%) |  | 1.17 | 103 | 0.71 | 291, 206 |
| Cosworth GMA V12 | 567 / 488 (+16%) | 468 / 467 (+0%) | 161 / 178 (-9%) | 1.17 | 108 | 0.70 | 292, 205 |
| Ferrari 458 V8 | 535 / 419 (+28%) | 490 / 540 (-9%) |  | 1.23 | 106 | 0.66 | 310, 209 |
| Honda S2000 F20C | 196 / 177 (+11%) | 230 / 208 (+10%) | 117 / 148 (-21%) | 1.18 | 95 | 0.62 | 282, 200 |
| BMW S54 | 307 / 252 (+22%) | 304 / 365 (-17%) |  | 1.18 | 99 | 0.64 | 285, 202 |
| BMW S65 V8 | 436 / 309 (+41%) | 383 / 400 (-4%) | 195 / 202 (-3%) | 1.23 | 102 | 0.60 | 291, 202 |
| Bugatti Tourbillon V16 | 946 / 735 (+29%) | 1029 / 900 (+14%) | 261 / 252 (+4%) | 1.19 | 103 | 0.65 | 304, 207 |
| Koenigsegg Jesko V8, petrol | 1169 / 955 (+22%) |  | 242 / 189 (+28%) | 3.05 | 137 | 1.14 | 368, 237 |
| Koenigsegg Jesko V8, E85 | 1341 / 1177 (+14%) | 1555 / 1500 (+4%) | 262 / 189 (+39%) | 3.40 | 159 | 1.22 | 382, 244 |
| Mercedes-AMG M139 * | 464 / 310 (+50%) | 622 / 500 (+24%) | 166 / 160 (+3%) | 3.66 | 140 | 1.13 | 332, 224 |
| Toyota G16E-GTS * | 311 / 200 (+56%) | 374 / 370 (+1%) | 131 / 109 (+20%) | 3.23 | 115 | 0.97 | 314, 216 |
| Toyota A25A-FKS * | 219 / 151 (+45%) | 299 / 249 (+20%) |  | 1.23 | 112 | 0.66 | 296, 205 |

`*` Not built for power above all: quiet, clean exhaust, a warranty and regular petrol come first there. They are shown and not used for the range below.

## What was given and what was not

Given: layout, bore, stroke, compression, speed and pressure before the engine, and valve sizes and lift where they are published. Pipes and cams mostly are not, so the comparison searches the best ones
for the speed of full power. That is what the engineers of a racing engine did, and what those of a road engine did not: they also had to please at 2,000 rpm, pass exhaust tests and keep the noise down.
So the model lies 9% low to 41% high, lowest where power was everything.

## What Mirum makes of it

Real engines gave 0.78 to 1.09 times the predicted power (from one tenth to nine tenths of the 11 engines built for power; the middle one 0.86), and weighed
0.78 to 1.20 times the predicted weight (middle 0.97, 10 engines). Every result carries this range. The middle is the number to believe, not the prediction.

No constant on the side of power was fitted to these engines. On the side of weight three were set while looking at them: the width of the crank webs, the strength that nitriding adds, and the weight of what does not
carry load (covers, wires, pumps). The friction of coated valve gear was set to what Honda measured. One limit was read off them, the mean piston speed. The
limits on hot metal come from literature instead, see [heat.md](heat.md); only Koenigsegg's Jesko passes the one for pistons in this model.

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
- The crankshaft's twisting repeats all eight frequencies of a published six-cylinder shaft, and its stiffness lies within 4 % of finite elements. Valve springs ring within 12 % of ten measured ones. [vibration.md](vibration.md) has the rest.
- The heat's bending follows closed forms for discs, rings and plates within 3 %, and a forged piston's growth in an oven within 0.01 mm. [bending.md](bending.md) has the rest, and where it asks for too much.
- The oil film of a bearing of any width repeats Raimondi and Boyd's table within 1 % of the clearance. [oil.md](oil.md) has the rest.
- The turbulence in the cylinder comes within 20 % of two ports that Honda measured at 2,000 rpm. [airflow.md](airflow.md) has the rest.
- The quick burning curve repeats 107 flames in random engines within 9 % (rms).

There is no published open data here for a ring of cylinders round a wobble plate, or for a high-speed opposed-piston petrol engine, so results for those two kinds are less sure than the range says.
