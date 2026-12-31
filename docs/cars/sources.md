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

## Physics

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
