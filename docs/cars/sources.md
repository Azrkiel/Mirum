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
