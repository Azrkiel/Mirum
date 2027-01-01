# How an engine's parts shake

First the crankshaft's twist, which breaks shafts. Then [the other parts that ring](#how-other-parts-ring): valve springs, rods and pistons.

## How the crankshaft twists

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

## How other parts ring

Every part has a speed of its own at which it shakes. If the engine pushes it in step with that, its load grows past what it was sized for. `scorecard.md` lists for each part how fast it rings, how many times the engine's turns that is, and how much the load grows at the worst speed.

| Part | How it is worked out | What is asked |
|---|---|---|
| Valve springs of steel | The coils swing between the valve and the head (surge). The spring is the one whose wire just stands its stress; its own frequency then follows from the valve's lift alone. The valve's lift over the cam's turn is taken apart into orders, and each is passed through the exact answer of an even spring | Its own frequency at least 8 times the cam's turns; the usual rule is 8 to 13. Engines with air springs skip this |
| Rods, longer and shorter | The shank as a spring, the piston and a third of the rod as the weight, pushed by gas and piston over the whole cycle | At most 5 % more load than without ringing |
| Rods, bending as they swing | The H-shaped shank as a beam between its two pins, swung up to three times a turn | The same |
| Piston's crown | Finite elements of a round piston, held at the height of its pin, pushed by the gas | The same |
| Rods, bending along the shaft | As a beam. Nothing in the model pushes it that way | Nothing, it is only told |
| Crankshaft, bending between two bearings | Finite elements of one throw in three dimensions | Nothing, it is a hint |

Two checks come from it: one for steel valve springs, one for rods and pistons.

### What it is checked with

| What | Against | How near |
|---|---|---|
| A valve spring's own frequency | [Ten springs measured on a bench](https://ntrs.nasa.gov/api/citations/19930094598/downloads/19930094598.pdf) (Marti, NACA TM 818, 1937), 87 to 318 Hz | From 12 % lower to 6 % higher, 3 % lower on average |
| The same | [A racing spring](https://blog.vibrationdata.com/?p=151029) worked out elsewhere at 583 Hz | Within 2 % |
| Surge at one order | Closed form, z / sin z | Within 0.1 % |
| One weight on one spring | Textbook | Within 0.2 % |
| The piston's finite elements | Leissa's round plates, clamped and supported | Within 3 and 2 % |
| The throw's finite elements, bent | A round bar on two bearings, with shear | Within 5 %, its moving weight within 3 % |

No measured rod or piston of an engine in the list below was found in open sources. A [diesel's rod](https://dergipark.org.tr/en/download/article-file/2176680) that others put through finite elements rings at 1,367, 1,582 and 2,399 Hz; it is longer and heavier than these, and its ends were not held the same way, so it shows the size of the answer and no more.

### Real engines

`python -m engines.shake` in `backend`, with the parts that Mirum sizes for these engines. Springs: turns of the cam at 5 % over the highest speed, and in brackets how many times larger the force swings with surge. Rods and crown: Hz, and how much more load.

| Engine | Springs, if of steel: inlet and exhaust | Rod, longer and shorter | Rod, bending as it swings | Crown | Gas of a knock, Hz |
|---|---|---|---|---|---|
| Honda RA005E (Formula 1, 2005) | 4.2 (10.5) and 4.3 (10.6) | 5,746, 0.4 % | 7,374, 1.8 % | 5,444, 4.1 % | 5,751 |
| Formula 1 V8, 2006 | 4.2 (10.9) and 4.6 (11.2) | 5,751, 0.6 % | 7,447, 1.9 % | 5,559, 4.3 % | 5,692 |
| Ducati Panigale V4 R | 6.3 (8.1) and 7.0 (8.2) | 5,905, 2.1 % | 5,926, 1.9 % | 7,225, 1.5 % | 6,887 |
| Cosworth GMA V12 | 8.4 (3.4) and 9.3 (3.4) | 5,067, 2.2 % | 4,517, 1.8 % | 7,385, 1.0 % | 6,845 |
| Ferrari 458 V8 | 9.3 (3.4) and 10.3 (1.8) | 4,204, 2.2 % | 3,517, 1.8 % | 6,030, 1.0 % | 5,935 |
| Honda S2000 F20C | 11.0 (1.9) and 11.4 (1.9) | 4,423, 1.6 % | 2,980, 2.2 % | 6,751, 0.7 % | 6,412 |
| BMW S54 | 11.1 (1.9) and 11.4 (1.8) | 4,624, 1.6 % | 3,610, 1.3 % | 6,751, 0.7 % | 6,412 |
| BMW S65 V8 | 10.3 (1.9) and 11.4 (1.9) | 4,613, 1.1 % | 3,867, 1.3 % | 5,909, 0.9 % | 6,064 |
| Bugatti Tourbillon V16 | 9.5 (3.4) and 10.5 (1.9) | 4,252, 2.2 % | 3,635, 1.7 % | 5,909, 1.0 % | 6,064 |
| Koenigsegg Jesko V8, petrol | 10.9 (1.9) and 12.2 (1.9) | 4,857, 0.4 % | 3,002, 1.9 % | 6,963, 0.3 % | 6,064 |
| Koenigsegg Jesko V8, E85 | 10.9 (1.9) and 12.2 (1.9) | 4,718, 0.5 % | 3,002, 1.9 % | 6,963, 0.3 % | 6,064 |
| Mercedes-AMG M139 | 14.0 (1.3) and 15.6 (1.3) | 4,193, 0.0 % | 3,154, 1.3 % | 7,772, 0.2 % | 6,721 |
| Toyota G16E-GTS | 13.8 (1.3) and 15.3 (1.3) | 4,255, 0.3 % | 3,190, 1.2 % | 7,125, 0.3 % | 6,376 |
| Toyota A25A-FKS | 13.6 (1.3) and 15.1 (1.3) | 4,162, 1.8 % | 2,854, 1.5 % | 6,549, 0.5 % | 6,376 |

- **Valve springs** are the part that rings. At 4 to 7 turns of the cam the force of a steel spring would swing 8 to 11 times as far as it should, at 8 to 10 up to 3.4 times, above 10 less than twice. The engines under 8 in this list are the ones that did without plain steel springs: the Formula 1 engines had air springs and Ducati's V4 R shuts its valves by cam.
- **Rods and crowns** do not ring with their load in any of them, the racing ones come closest.
- **Knock** is another matter: its gas rings within a sixth of the crown's own frequency in all of them, and within a tenth in ten. Such a blow could ring the crown. How hard is not worked out; the chamber is checked not to knock.

### What is assumed

| What | Value | Why |
|---|---|---|
| Swing of a spring's stress between closed and open | 650 MPa | Spring makers give [600 to 950 MPa](https://www.kobelco.co.jp:443/english/ktr/pdf/ktr_26/021-025.pdf) as what good wire stands for long. 10 % more gives a frequency 10 % higher |
| Loss of a spring | Loss factor 0.01 | Marti measured about 0.007 for a bare one. Real ones have a damper coil or wind closer at one end, which helps and is left out |
| Loss of rods, pistons and shaft | Loss factor 0.03 | A guess. It hardly matters this far from ringing |
| The piston | Round all over, aluminium at 72 GPa | Without the bosses and ribs that hold the pin, so the real crown rings higher; hot aluminium is softer, so it rings lower |
| The shaft between two bearings | Free to lean in both, every throw in step with its neighbours | The lowest that it can be: held stiffly by its bearings it rings at 9,000 to 12,000 Hz, and the truth lies between. That is why it is only a hint |

## Not simulated

The shaft bending as a whole from end to end, or moving along its axis; gears, belts, gearbox and wheels behind the clutch; how the inertia of a throw swings within a turn; the master rod of a star moving unlike the others; a wobble plate, which has no throws; block, heads, covers, cams, rockers and valves; valves that bounce or float; a viscous or pendulum damper.
