# Sources of the car designer

What was read, all of it open, on 29 December 2026, and what each figure was used for. Figures were used as numbers only. No text, drawing or shape was taken over, and no car here is a start or a shape for the search.

## The fastest cars, and what is measured

| Car | Speed | Measured or claimed | Source |
|---|---|---|---|
| Yangwang U9 Xtreme | 503.17 km/h | Measured one way, 1 November 2026, recognised by the FIA | [FIA](https://www.fia.com/news/yangwang-u9-xtreme-surpasses-500-kmh-speed-achievement-recognised-fia), [Wikipedia](https://en.wikipedia.org/wiki/Yangwang_U9) |
| Bugatti Chiron Super Sport 300+, prototype | 490.48 km/h | Measured one way, 2019. The car that was sold is limited to 440 | [Wikipedia, record list](https://en.wikipedia.org/wiki/Production_car_speed_record) |
| SSC Tuatara | 455.3 km/h | Measured, mean of two ways, 2021 | the same list |
| Koenigsegg Agera RS | 447.19 km/h | Measured, mean of two ways, 2017 | the same list, [Koenigsegg](https://www.koenigsegg.com/technical-specifications-agera-rs) |
| Koenigsegg Jesko Absolut | 532 km/h | Claimed from the maker's simulation, never driven | [Koenigsegg](https://www.koenigsegg.com/model/jesko-absolut), [Motor1](https://www.motor1.com/news/816377/koenigsegg-still-chasing-330-mph/) |
| Bugatti Bolide | over 500 km/h | Claimed from the maker's simulation | [Bugatti](https://newsroom.bugatti.com) |
| Nilu27 | none published | | [Wikipedia](https://en.wikipedia.org/wiki/Nilu27) |

Tyres: the U9 Xtreme's are reported as rated for 530 km/h ([Wikipedia](https://en.wikipedia.org/wiki/Yangwang_U9)), and Michelin said in 2019 that it had run the Chiron's beyond 500 km/h on a test machine ([Motor1](https://www.motor1.com/news/370799/)). Nothing that could be found
says that any tyre for road cars was run faster than that.

## Real cars, only to compare the simulator with

| Car | Source | Used for |
|---|---|---|
| Bugatti Chiron Super Sport 300+ | Bugatti's technical data sheet, through its newsroom | Weight, power, torque, drag, times to 400 km/h and back |
| Koenigsegg Jesko and Jesko Absolut | [Attack](https://www.koenigsegg.com/technical-specifications-jesko-attack), [Absolut](https://www.koenigsegg.com/technical-specifications-jesko-absolut), [the run to 400 km/h and back](https://news.cision.com/koenigsegg) | Weight, power, drag, downforce, 16.77 s up and 8.44 s down |
| Rimac Nevera | [Rimac, 23 records](https://www.rimac-newsroom.com) | Times and distances up to 400 km/h |
| McLaren F1, McLaren P1 | [F1](https://en.wikipedia.org/wiki/McLaren_F1), [P1](https://en.wikipedia.org/wiki/McLaren_P1) | Weight, drag, times |
| Mercedes-AMG ONE | [Wikipedia](https://en.wikipedia.org/wiki/Mercedes-AMG_One), Motor1 ([laps](https://www.motor1.com/news/661012/), [more laps](https://www.motor1.com/news/624646/)) | Laps of four tracks |
| Czinger 21C | [Motor1](https://www.motor1.com/news/541913/) | Lap of Austin |
| Porsche 911 GT3 RS | [Porsche newsroom](https://newsroom.porsche.com) | Downforce, times |
| McMurtry Speirling | [Wikipedia](https://en.wikipedia.org/wiki/McMurtry_Sp%C3%A9irling) | How much a fan can press a car down |
| Brabham BT46B | [Wikipedia](https://en.wikipedia.org/wiki/Brabham_BT46) | Formula 1 has not allowed cars with a fan since 1978 |
| GMA T.50 | [technical specification](https://gordonmurray-production.s3-eu-west-2.amazonaws.com/media/documents/GMA_T.50_Technical_Specification.pdf) | Weights of parts: the sum of this program's weights was set to its 986 kg |

The lines round real tracks for that comparison came from [TUM's racetrack database](https://github.com/TUMFTM/racetrack-database) (LGPL). They are not part of Mirum; its own test track is drawn in `backend/cars/road.py`.

## Motors, batteries and generators

Read on 30 December 2026. A machine that is sold sets the rule; faster ones from a laboratory or a race team are named beside it and not used.

| What | Rule | Source |
|---|---|---|
| Motor | 15.3 kW per kg at its peak, which it holds over a factor of 2 in speed | [Koenigsegg Dark Matter](https://www.koenigsegg.com/dark-matter): 800 hp, 1250 Nm, 39 kg, 8500 rpm. A prototype of [YASA](https://electrek.co/2025/10/22/yasa-record-power-density-axial-flux-motor/) gave 59 kW per kg on a test bench |
| For good | 55 % of the peak, as the mean of squares | YASA's own estimate for that prototype: 350 to 400 of 750 kW |
| Inverter | 50 kW per kg | [Koenigsegg David](https://www.koenigsegg.com/inverters): 750 kW, 15 kg, 10 litres |
| Battery for power | 6.7 kW per kg for ten seconds, 2.7 while charging, 60 Wh per kg, whole and with its liquid | [Koenigsegg's 800 V pack](https://www.koenigsegg.com/800v-battery-pack): 500 kW, 200 kW, 4.5 kWh, 75 kg. The [Formula 1 rules for 2026](https://www.fia.com/sites/default/files/fia_2026_formula_1_technical_regulations_pu_-_issue_6_-_2024-03-29.pdf) allow 35 kg for 350 kW both ways |
| Battery for energy | 1.5 kW per kg, 152 Wh per kg | [Molicel P50B](https://www.fsaeonline.com/content/Molicel-TDS--INR-21700-P50B-80122.pdf) cells as 60 % of a pack: 18 Wh, 71 g, 60 A, 12.8 mOhm |
| Heat in the cells | 21 % of the power at its peak, less in proportion below | the same sheet, and the [voltages of Koenigsegg's pack](https://www.batterydesign.net/koenigsegg-regera/); inferred |
| Generator on the turbocharger | 22 kW per kg, with inverter and housing 12.5 | [Motor Sport](https://www.motorsportmagazine.com/articles/racing-tech/the-best-engine-that-will-ever-exist-ultimate-efficiency-of-f1s-hybrid) on Formula 1: 90 to 100 kW from 4 kg. In the [Mercedes-AMG ONE](https://www.mercedes-amg.com/en/technical-briefing-hybrid-system) it gives over 50 kW |
| What it costs the engine | the higher pressure before the turbine, in Mirum's own engine simulator. 9 to 11 % of the shaft's power can come back at full load in a [study of turbogenerators](https://saemobilus.sae.org/papers/using-turbogenerators-energy-recovery-turbocharged-hybrid-powertrains-2025-24-0100) | |

Gears and housings of the motors, cables, the mass of the cooling loop and the lag of a turbocharger with a motor (0.12 s instead of 0.35) are estimates.

## Faster tyres, more carbon, open pipes and a rocket

Read on 30 and 31 December 2026.

| What | Rule | Source |
|---|---|---|
| Tyres of record cars | 475 mph and more at 6.2 bar for 26.5 x 9.0-18, no longer made | Table of the [Dry Lakes Racers Australia](https://www.dlra.org.au/technical-tyres.htm). The Speed Demon ran 470 mph both ways on such tyres |
| Their grip | that of a sports tyre for the road, less by the usual rule for a narrow patch | An assumption: nobody has published it |
| A car tyre for 600 km/h | nobody makes one | An assumption, to see what it would be worth |
| Carbon in place of steel tubes | 60 % lighter in Lamborghini's engine frame, beside parts of 116 C, with resin that holds to 149 to 177 C | [CompositesWorld](https://compositesworld.com/articles/focus-on-design-composite-engine-subframe-a-popular-option-on-open-cockpit-supercar). `carbon.py` sizes each tube for the strength of the steel one |
| Carbon round a gearbox | raced in Formula 1 since 2004 | [Crash.net](https://www.crash.net/f1/news/50532/1/bar-receive-award-for-gearbox), without figures; the weight is for the same stiffness as aluminium |
| Engine blocks of plastic | raced in 1984 and 1985 with metal round every flame, 76 kg, about half of the metal one | [Polimotor](https://en.wikipedia.org/wiki/Plastic_automotive_engine). Not used here |
| Pressure behind the turbine with an open pipe | 1.05 bar in place of 1.20 | Sums in `motor.py`, for one 110 mm pipe to each turbocharger |
| Cold gas rocket | nitrogen at 700 bar, 65 s of specific impulse, 85 % of it usable, tanks of 0.72 kg for a litre | Textbook figures for cold nitrogen, tanks as those of hydrogen cars; the numbers are given to `road.Runner` by who asks |

## A stronger fan and racing slicks

Read on 31 December 2026. "Shown" means that a car has done it, not that a maker rates it for that.

| What | Rule | Source |
|---|---|---|
| Pressure under the floor | up to 13.1 kPa, in place of 9 that had no source | The maker of the McMurtry Speirling gives 2,000 kg at a standstill ([Wikipedia](https://en.wikipedia.org/wiki/McMurtry_Sp%C3%A9irling)), on about 1.5 m2 ([an estimate by A. Streeter](https://aricstreeter.substack.com/p/mcmurtry-speirling-back-calculating)) |
| What a fan takes | 36 % of its electric power arrives in the air, in place of 58 | The same estimate: 50 to 60 kW for some 1.5 m3/s |
| The floor that it pulls at | carbon on 20 mm of honeycomb, held at its edges and along its middle, 1/200 of its span at the most | Sums in `air.panel` |
| Springs | the fan may push the car down by 50 mm at the most, what a wheel hangs out on its wishbones when the fan stops | Sums in `judge.py` |
| Load on a tyre in a bend | 1.6 times its load index stays. For the hybrid's tyres that is some 61 kPa over width and diameter | Formula 1's front left at Copse: 1,300 kg down and 1,400 kg sideways at 290 km/h, about 62 kPa ([Pirelli's M. Isola](https://www.racefans.net/?p=434902)). Bugatti's Bolide on slicks: close to 3 t of downforce and 2.5 g ([Bugatti](https://newsroom.bugatti.com/press-releases/bugatti-bolide-undertakes-extreme-track-testing-to-perfect-high-performance-aerodynamics)), about 64 kPa by our sums |
| Width of the tyres | up to 340 mm in front and 400 mm behind | Michelin's for the [Bolide](https://www.carsales.com.au/editorial/details/bonkers-track-only-1361kw-bugatti-bolide-makes-debut-127039) |
| Grip of slicks | 1.12 times that of a track tyre for the road | One car on one day: 98.02 s on road tyres, 94.81 on track tyres, 92.33 and 91.79 on slicks ([Motor1 on the test of Tyre Reviews](https://www.motor1.com/news/540774/slick-versus-track-tire-test/)). Here that needs 1.10 to 1.15 times the grip, and its first step 1.12 to 1.14, where `tyres.py` had 1.13 before |
| Speed of slicks | no faster than 413 km/h on the track | Shown by an Indy car at Michigan in 1996 ([list of speeds](https://www.mat.uc.pt/~rps/f1/top_speed.html)). Slicks that are sold are rated for 320 to 330 km/h ([Michelin's guide for circuits](https://www.horag.com/de/documents/reifen/michelin-guidepro-motorsport-circuit-en.pdf)), and the Bolide is held to 380. Slicks of dragsters go beyond 540 km/h, but only straight on |
| Air to the brakes | up to 0.10 m2 for four discs, in place of 0.06 | A choice: four pipes of 178 mm. How much it cools is an estimate in `judge.brakes_heat` |

Not known: how fast slicks lose grip at the loads of a car with a fan. In Mirum they lose it like every other tyre. In TU Munich's open Formula 1 model they lose it about twice as fast.

## Physics

Sources of the crash stand with [the crash](crash.md).

| What | Source |
|---|---|
| Flat shells: the discrete Kirchhoff triangle | Batoz, Bathe and Ho, A study of three-node triangular plate bending elements, 1980 |
| Twist of closed thin tubes | Bredt's formula, as in any textbook |
| Friction and turbulence of the 3D air | Menter's k-omega SST model as [OpenFOAM](https://www.openfoam.com) has it, through `backend/smooth/rans.py` |
| How well that kind of 3D solution meets a wind tunnel for cars | [SimScale, DrivAer fastback](https://www.simscale.com) (0.254 against 0.243), [DrivAerML](https://arxiv.org/abs/2408.11969) |
| Rolling of tyres over speed | Wong, Theory of ground vehicles |
| Wires, their sizes and what they carry | ISO 6722 sizes; a bundle at 60 C |
| Crash from behind | 50 km/h, as in UN Regulation 153 |
| Search | Hansen, [The CMA evolution strategy: a tutorial](https://arxiv.org/abs/1604.00772) |

## The quickest real cars

Marks that `backend/cars/rivals.py` compares with, as read on 1 January 2027.

| Test | Car | Mark | Conditions |
|---|---|---|---|
| Spa | Formula 1 (McLaren, Piastri, 2025 sprint qualifying), race car | [100.501 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| Spa | Porsche 919 Hybrid Evo (Jani, 2018), race car freed of its rules | [101.77 s](https://newsroom.porsche.com/en/motorsports/919-hybrid-evo-spa-francorchamps-track-record-drive-neel-jani-15184.html) | 359 km/h at the most, 849 kg dry, 1,160 PS |
| Monza | Formula 1 (Red Bull, Verstappen, 2025), race car | [78.792 s](https://www.beinsports.com/en-us/motorsports/motorsports-formula-1/articles/the-impossible-lap-max-verstappen-breaks-the-all-time-speed-record-in-f1-2025-09-07) | dry, qualifying; 264.7 km/h on average |
| Suzuka | Formula 1 (Red Bull, Verstappen, 2025), race car | [86.983 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| Austin | Formula 1 (Mercedes, Bottas, 2019), race car | [92.029 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| SaoPaulo | Formula 1 (Mercedes, Hamilton, 2018), race car | [67.281 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| Budapest | Formula 1 (Mercedes, Hamilton, 2020), race car | [73.447 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| Spielberg | Formula 1 (Mercedes, Bottas, 2020), race car | [62.939 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| Hockenheim | Formula 1 (Ferrari, Vettel, 2018), race car | [71.212 s](https://www.lightsoutblog.com/f1-lap-records) | dry, qualifying |
| Hockenheim | McMurtry Speirling (2024), fan car | [84.43 s](https://mcmurtry.com/record-breaking/) | 75 % of its power and of its downforce |
| 1/4 mile | Top Fuel dragster, over 1,000 ft (Force, 2019), dragster | [3.623 s](https://competitionplus.com/nhra-national-records-fastest-drag-cars/) | 1,000 ft in place of 1,320; rolls 1 ft before the clock starts; glued track |
| 1/4 mile | Pro Mod (King, 2026), drag car | [5.596 s](https://competitionplus.com/nhra-national-records-fastest-drag-cars/) | rolls 1 ft; glued track |
| 1/4 mile | Ford Mustang of Brett LaSala (TX2K 2026), tuned car | [5.879 s](https://www.inkl.com/news/tx2k26-delivers-records-rivalries-and-a-new-benchmark-for-modern-street-cars) | rolls 1 ft; glued track; 242 mph |
| 1/4 mile | Dodge Viper of Ned Dunphy (Drag Week 2026), tuned car that drives on roads between tracks | [5.974 s](https://www.sickthemagazine.com/news/the-top-ten-single-runs-of-all-time-from-2005-to-2026) | rolls 1 ft; glued track; 249 mph |
| 1/4 mile | McMurtry Speirling, fan car | [7.97 s](https://mcmurtry.com/record-breaking/) | no rollout; limited to 249 km/h |
| 0-97 km/h | McMurtry Speirling, fan car | [1.55 s](https://en.wikipedia.org/wiki/McMurtry_Sp%C3%A9irling) | no rollout |
| 0-400-0 | Koenigsegg Jesko Absolut (2025), hypercar | [25.21 s](https://carbuzz.com/koenigsegg-jesko-absolut-0-400-0-record-broken/) | damp airfield |
| 1/2 mile | Lamborghini Huracan of Underground Racing, tuned car | [418 km/h](https://autos.yahoo.com/underground-racing-lamborghini-broke-own-half-mile-speed-190000317.html) | 259.7 mph, airfield |
| 1 mile | Ford GT of M2K Motorsports (2019), tuned car | [483.4 km/h](https://www.thedrive.com/news/27135/ford-gt-with-2500-hp-hits-300-4-mph-at-the-texas-mile-sets-new-standing-mile-record) | 300.4 mph, runway |
| top | Yangwang U9 Xtreme (2026), hypercar | [503.17 km/h](https://www.fia.com/news/yangwang-u9-xtreme-surpasses-500-kmh-speed-achievement-recognised-fia) | one way |
| Nordschleife | Porsche 919 Hybrid Evo (2018), race car freed of its rules | [319.546 s](https://nurburginfo.com/en/nurburgring-lap-times-2/nurburgring-lap-records/) | no open race line in Mirum |
| Pikes Peak | Volkswagen ID.R (2018), hill climb car | [477.148 s](https://cargaadi.com/fords-super-mustang-mach-e-just-ran-the-third-fastest-pikes-peak-ever-and-beat-every-gas-car-to-the-summit/) | road with turns and height not in Mirum |
| Goodwood hill | McMurtry Speirling (2022), fan car | [39.08 s](https://mcmurtry.com/record-breaking/) | road not in Mirum |
| Top Gear track | McMurtry Speirling (2025), fan car | [55.9 s](https://mcmurtry.com/record-breaking/) | no open race line in Mirum |

## Turbochargers that take their time (`backend/cars/turbo.py`)

| What | Number | From |
|---|---|---|
| Inertia of a shaft with two 112 mm wheels | 1.063e-3 kg m2 | the solids of a drawn engine, built by Reverie |
| Motor on the shaft | 90 to 100 kW from 4 kg | [Motor Sport](https://www.motorsportmagazine.com/articles/racing-tech/the-best-engine-that-will-ever-exist-ultimate-efficiency-of-f1s-hybrid) on Formula 1; some 80 kW at up to 100,000 rpm in the [Mercedes-AMG ONE](https://www.mercedes-amg.com/en/technical-briefing-combustion-engine) |
| What such a motor does for a road engine | 1 s to full torque in place of 4.5 s at 1,500 rpm | [Design News](https://www.designnews.com/automotive-engineering/how-garrett-motion-s-e-turbos-leapt-from-the-race-track-to-the-showroom) on Garrett |
| Lag of race engines without one | one to three seconds in 1985 | [Nigel Mansell](https://www.autosport.com/f1/news/melted-pistons-and-massive-turbo-lag-how-mansell-tamed-1980s-f1-monsters/10812757/). The model gives 0.7 to 2.4 s for an engine of that size with turbines 20 to 40 % smaller than they could be |
| Efficiencies | 0.75, 0.72 and 0.97 at their best | those of `engines/cycle.py`; how they fall away from there is a usual parabola |

Estimates: how much air a compressor moves with the throttle shut, the volume between compressors and cylinders (35 litres), the weight of the flaps and pipes of a second pair.
