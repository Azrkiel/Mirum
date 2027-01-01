# How the crankshaft twists

Every time a cylinder fires, it twists the crankshaft a little. The shaft springs back at a speed of its own, like a bell. When the firing keeps step with that, the twist grows with every push until the shaft breaks. Long, thin and fast shafts are the
first to go. `mirum engine` works out at which speeds that happens, how far the shaft twists there, whether its corners stand it, and which damper it needs.

## What you get

On the page, in `scorecard.md` and, for every speed, in `twist.csv`:

- **Its own frequencies**, in Hz.
- **The speeds that ring it**, strongest first, each with its order: how often a turn the push comes.
- **The worst speed**: the twist there, the torque, and the reserve of the corner at a crank pin. 1.15 is what classification societies ask ([IACS UR M53](https://turkloydu.org/pdf-files/iacs-karar-ve-csr-degisimleri/iacs-es-gereklilikleri/UR_M53_Rev3_TR_EN.pdf)).
- **A damper**, where the shaft does not hold without one: the lightest ring on rubber at the front end that makes it hold. Its weight counts.

Two checks come from it. The shaft has to hold at every speed from a seventh of the highest up to the highest: with a reserve of 1.15 as is likely, and with 1.0 when there is little damping and its frequency lies 13 % lower or 10 % higher than worked out.
It also has to hold when any one cylinder does not fire.

## How it is worked out

1. The shaft becomes a row of discs joined by springs: the front end, one disc for each throw with its rods and half of what its pistons weigh, and the flywheel with the clutch. This is Holzer's model, which the rules for ships still ask for.
2. Ker Wilson's formula gives the stiffness of a throw from its journals, pin and webs.
3. The pressure in the cylinder, from Mirum's own simulation of the gas, and the weight of the pistons push each disc. Both are taken apart into orders up to the 24th.
4. Every order is answered at some 490 speeds, and the answers are added up again over the cycle.
5. Torque becomes stress in the corner at the pin, with the factors and the fatigue strength of UR M53, together with the bending that sizes the shaft.

Code: `backend/engines/twist.py`. Tests: `backend/tests/test_engines_twist.py`.

## Checked with known answers

| What | Against | How near |
|---|---|---|
| Own frequencies of a whole shaft | A truck's straight six of 11 litres, [all discs, springs and frequencies published](https://www.academia.edu/64774111/Torsional_vibration_analysis_of_crankshaft_in_heavy_duty_six_cylinder_inline_engine) | All 8 the same, to the last digit printed (9,954 to 102,649 per minute). Its authors' own finite elements lie 1 and 7 % higher for the first two |
| Own frequencies of equal discs on equal springs | Closed form | The same, for 2 to 12 discs |
| Height of a resonance | Closed form for two discs | Within 1 % |
| A tuned damper | Den Hartog's two fixed points, `sqrt(1 + 2/share)` | Within 0.1 %, whatever the rubber |
| Push of the pistons' weight | Den Hartog's series | Within what that series leaves out |
| Push of the gas | The work that the simulated cycle gives | Within 2 % |
| Which orders add up | Textbook: 3, 6, 9 for a straight six, 4, 8 for a V8 with crossed throws, and so on | The same |
| Stiffness of a throw | Finite elements in three dimensions, below | Within 4 % on the finest grid |
| Where a racing engine rings | Honda's ten-cylinder Formula 1 engine, below | As Honda tells it; no figure is published to hold it against |

**Stiffness by finite elements.** `python -m engines.tools.throw` in `backend` cuts one throw out of steel boxes, turns one end against the other and measures the torque. Percentages: the formula against the elements.

| Shaft | Web | Formula, kNm/rad | Elements, 10 across the pin | Elements, 15 across the pin |
|---|---|---|---|---|
| Honda RA005E | as weighed | 242 | 254 (-4.4%) | 249 (-2.5%) |
| Honda RA005E | as drawn | 233 | 240 (-2.9%) | 234 (-0.1%) |
| Cosworth GMA V12 | as weighed | 370 | 378 (-2.0%) | 368 (+0.5%) |
| Cosworth GMA V12 | as drawn | 312 | 330 (-5.3%) | 316 (-1.3%) |
| BMW S54 | as weighed | 490 | 490 (-0.1%) | 479 (+2.3%) |
| BMW S54 | as drawn | 363 | 378 (-3.9%) | 379 (-4.0%) |
| Ferrari 458 | as weighed | 543 | 550 (-1.3%) | 538 (+0.8%) |
| Ferrari 458 | as drawn | 443 | 467 (-5.2%) | 457 (-3.0%) |
| Koenigsegg Jesko | as weighed | 1233 | 1253 (-1.6%) | 1223 (+0.8%) |
| Koenigsegg Jesko | as drawn | 1003 | 1043 (-3.8%) | 1035 (-3.0%) |
| Toyota A25A | as weighed | 641 | 644 (-0.5%) | 627 (+2.1%) |
| Toyota A25A | as drawn | 466 | 498 (-6.5%) | 485 (-4.0%) |

The elements mostly come down a little with a finer grid, so the last column is still on the stiff side by about 1 %. Webs count twice because Mirum weighs them 1.75 pins wide and draws them in the STEP file 1.24 pins wide with their counterweights. The
simulation takes the weighed ones. With the drawn ones a throw is 6 to 23 % softer by the elements, and the shaft's frequency 3 to 12 % lower. That is why the frequency is given 13 % downwards.

**Honda's V10.** In its [review of the time in Formula 1](http://f1-forecast.com/pdf/F1-Files/Honda/F1-SP2_14e.pdf) Honda says that vibration "in three engine speed orders", read here as the third order, rang the shaft at high speed when the engine was dragged round with a closed throttle, that it broke shafts twice, and that going from 94 to
90 degrees between the banks made it less. A clutch [bolted right to the shaft](https://global.honda/en/technical-review/PDF/F1-SP2/F1-SP_51e.pdf) then took the resonance under the 15,000 to 19,000 rpm in which the engine ran. Mirum's V10 of that size, which got its shaft from the loads and not from
Honda, puts the third order at 17,000 to 19,000 rpm with a light clutch, shakes more with 94 degrees than with 90, and drops below 15,000 rpm with a heavy clutch.

## Real engines

`python -m engines.twist` in `backend`. The shafts are those that Mirum sizes for these engines, not the real ones, whose webs are not published.

| Engine | Its own frequency, Hz | Without a damper: worst speed, order, twist either way, reserve | Lightest ring that holds | With it: twist, reserve |
|---|---|---|---|---|
| Honda RA005E (Formula 1, 2005) | 854 | 12,774 rpm, 4, 2.06 degrees, 0.85 | 0.13 kg at 813 Hz | 0.67 degrees, 1.83 |
| Formula 1 V8, 2006 | 1028 | 20,174 rpm, 3, 1.72 degrees, 0.81 | 0.10 kg at 979 Hz | 0.56 degrees, 1.63 |
| Ducati Panigale V4 R | 1283 | 15,417 rpm, 5, 0.47 degrees, 1.20 | 0.06 kg at 1369 Hz | 0.23 degrees, 1.60 |
| Cosworth GMA V12 | 466 | 4,670 rpm, 6, 2.41 degrees, 0.70 | 0.21 kg at 444 Hz | 0.56 degrees, 1.47 |
| Ferrari 458 V8 | 552 | 8,266 rpm, 4, 2.00 degrees, 0.58 | 0.23 kg at 526 Hz | 0.64 degrees, 1.30 |
| Honda S2000 F20C | 556 | 8,357 rpm, 4, 1.32 degrees, 0.71 | 0.26 kg at 505 Hz | 0.64 degrees, 1.18 |
| BMW S54 | 369 | 7,372 rpm, 3, 6.90 degrees, 0.22 | 0.85 kg at 384 Hz | 1.08 degrees, 1.21 |
| BMW S65 V8 | 495 | 7,412 rpm, 4, 2.05 degrees, 0.50 | 0.74 kg at 482 Hz | 0.45 degrees, 1.40 |
| Bugatti Tourbillon V16 | 315 | 2,363 rpm, 8, 1.98 degrees, 1.05 | 0.44 kg at 336 Hz | 0.53 degrees, 1.58 |
| Koenigsegg Jesko V8, petrol | 509 | 7,637 rpm, 4, 2.22 degrees, 0.43 | 0.79 kg at 463 Hz | 0.58 degrees, 1.30 |
| Koenigsegg Jesko V8, E85 | 504 | 7,546 rpm, 4, 2.12 degrees, 0.44 | 1.94 kg at 470 Hz | 0.53 degrees, 1.48 |
| Mercedes-AMG M139 | 576 | 5,769 rpm, 6, 0.68 degrees, 1.05 | 0.26 kg at 548 Hz | 0.33 degrees, 1.49 |
| Toyota G16E-GTS | 691 | 6,812 rpm, 6, 0.39 degrees, 1.32 | 0.20 kg at 593 Hz | 0.27 degrees, 1.56 |
| Toyota A25A-FKS | 488 | 4,884 rpm, 6, 0.78 degrees, 1.05 | 0.19 kg at 464 Hz | 0.51 degrees, 1.28 |

It agrees with what engines need in practice: the long straight six is by far the worst, three in a row the best, and a ring at the front puts all of them right.

## How sure it is

- **Frequencies and the speeds that ring: from 13 % lower to 10 % higher** for an engine from Mirum. For a shaft whose drawing is known, such a model is usually nearer: the published six above lies within 7 % of finite elements, and a [compressor that was measured](https://rotorlab.tamu.edu/me459/NOTES%209%20TPS%20lectures%20on%20torsional%20vibrations/2009%20Turbo%2038%20Torsion%20in%20Recips%20-%20Feese.pdf)
  lay within 1.5 % for the first and 3.5 % for the second frequency, which its authors call typical.
- **How far it twists: no better than a factor of two at a resonance.** Half the damping gives twice the twist, and nobody can work that out from a drawing. Away from a resonance it hardly matters.
- **Reserve:** a comparison between shafts more than a promise.

## What is assumed

| What | Value | Why |
|---|---|---|
| Damping of shaft, oil and pistons | Loss factor 0.035 likely, 0.02 as the worst | [A model that was adjusted to measured diesels](https://aas-consultoria-cae.com.br/wp-content/uploads/2022/04/IFTOMM07_Mathematical_Model.pdf) takes 0.035 for six cylinders and 0.055 for four; a [maker of van engines](https://webthesis.biblio.polito.it/28755/1/tesi.pdf) takes 0.04. The 0.02 is a guess on the careful side |
| Flywheel and clutch | 0.5 (racing), 3 (supercar), 6 and 8 (road) times the inertia of all throws | Not designed yet. Between 3 and a wheel without end the first frequency changes by 11 or 12 %; for a racing engine's light clutch it matters much more, see Honda |
| Front end | A steel wheel 1.6 main journals across and 20 mm thick | Cams, pumps and generator behind it are left out |
| Damper | Rubber with a loss factor of 0.20, a ring as large as the counterweights | 0.15 to 0.25 is used, same source as the damping. Whether the rubber stays cool enough is not checked |
| Pressure | That of full power at every speed | Too much at low speed, so on the careful side |

## Not simulated

The shaft bending or moving along its axis while it shakes; gears, belts, gearbox and wheels behind the clutch; how the inertia of a throw swings within a turn; the master rod of a star moving unlike the others; a wobble plate, which has no throws; other parts that
shake (rods, valve springs, block); a viscous or pendulum damper.
