# How long an engine lasts

`backend/engines/life.py` estimates the hours to a rebuild on a stated use, part by part. It is an estimate for comparing engines with each other. It is not a promise about one of them.

## What the engine does all day

| `--duty` | Time at full power | The rest | Cold starts an hour |
|---|---|---|---|
| `sports` | 5 % | 10 % at 80 % speed and full load, 25 % at 60 % speed and half load, 60 % at 35 % speed and a quarter load | 1 |
| `race` | none; 60 % at 95 % speed and full load | 15 % at 80 % speed and half load, 25 % at 60 % speed and a fifth | 1 |
| `road` | 0.5 % | 2 % at 70 % speed and full load, 12.5 % at half speed and load, 85 % at 30 % speed and a quarter load | 2 |
| `aircraft` | 5 % | 70 % at 93 % speed and 85 % load, 25 % at 85 % speed and 60 % load | 0.7 |

These shares are assumptions, chosen before the comparison below.

## What is worked out

| Part | How | Numbers from |
|---|---|---|
| Oil film | Load on big end and main bearing for every second degree, then Booker's mobility method with Ocvirk's short bearing. The oil warms up by what it is sheared. A steady load repeats Ocvirk's closed answer within 6 % | Oil: SAE J300's least viscosity at 150 C for xW-40. The smallest film that real engines run on by the same sum is 1.00 thousandths of a mm, so the limit is 0.9 |
| Bearing shells | Peak load of every turn against fatigue strength | [King, engine bearing materials](https://www.minimania.com/pdfile/Engine_Bearing_Materials.pdf): 17,400 psi (120 MPa) for the best shells; [Honda R&D](https://global.honda/en/technical-review/PDF/021-2/21-2_153e.pdf) runs its own at 100 MPa for ten million cycles. How life falls with load (power of 9) is an assumption |
| Pistons | Gas and inertia bend crown and bosses, against the fatigue strength of alloy 2618 at the temperature from [heat.md](heat.md) | [University of Modena, table 7](https://iris.unimore.it/retrieve/e31e1250-9de7-987f-e053-3705fe0a095a/Manuscript_Rev2.pdf): 123 MPa at 20 C, 49 at 315 C for 100 million cycles. Above 315 C it is carried on in a straight line |
| Rods | Push and pull in the shank against titanium or steel with a rolled skin | [Altenberger and others](https://www2.lbl.gov/ritchie/Library/PDF/2012_Altenberger_IJFat_OnTheEffect.pdf): 380 to 400 MPa at one to ten million cycles, 100 more when rolled. The notch factor of 1.4 and the figures for steel are assumptions |
| Bores and rings | Archard's law from one measured rate; 0.01 mm may go | [Henein, Wayne State University](https://apps.dtic.mil/sti/tr/pdf/ADA578672.pdf): one millionth of a mm an hour after running in |
| Valve seats | Archard's law from a dynamometer benchmark; 0.6 mm may go | [Lewis, University of Sheffield](https://etheses.whiterose.ac.uk/id/eprint/10238/1/327626.pdf): 0.6 mm in 250 h, and a tenth of that with hardened seats. At which pressure and speed is an assumption |
| Head | Strain of every warming up against low-cycle fatigue | An assumption for cast A356: the open sources ([Chalmers](https://research.chalmers.se/publication/519291/file/519291_Fulltext.pdf), [PMC7345003](https://pmc.ncbi.nlm.nih.gov/articles/PMC7345003)) print the curves as pictures. It never decides the hours here |
| Crankshaft | Endless life with a reserve, as before | [IACS UR M53](sources.md) |

Damage adds up over the points of the duty (Palmgren and Miner). Equal parts under equal loads last very differently, so bearings, pistons and rods count with a tenth of their middle life: about what one in a thousand stands.

One number was set while looking at engines: 100 MPa in the worst place of a racing piston, so that the two Formula 1 engines last about as long as they did. They say nothing about the model, the others do.

## Against real engines

Worked out by `python -m engines.published` in `backend` and kept in `checked_life.json`.

| Engine | Use | Hours to a rebuild, published | Simulated | Goes first | Thinnest oil film, thousandths of a mm |
|---|---|---|---|---|---|
| Formula 1 V10, 2005: two race weekends | race | 7 | 10 | pistons | 1.2 |
| Renault RS27, 2013: eight for a season | race | 12 | 11 | pistons | 1.3 |
| Porsche 911 GT3 Cup (992) | race | 100 | 179 | pistons | 1.4 |
| Audi R8 LMS GT3 | race | 118 | 475 | pistons | 1.1 |
| Rotax 912 ULS | aircraft | 2,000 | 2,211 | bores and rings | 1.9 |
| Rotax 915 iS | aircraft | 1,200 | 1,641 | bores and rings | 1.9 |
| Lycoming IO-360, 200 hp | aircraft | 2,000 | 3,103 | bores and rings | 1.8 |
| Honda S2000 F20C | road | more than 4,827 | 7,426 | bores and rings | 1.0 |
| BMW S65 V8 | road | more than 4,827 | 8,125 | bores and rings | 1.2 |
| Toyota A25A-FKS | road | more than 4,827 | 6,379 | bores and rings | 1.1 |

Published hours: Formula 1 of 2005, [1,400 km for two race weekends](https://au.motorsport.com/f1/news/malaysian-gp-two-race-engine-renault-focus/1210586/); Renault's V8 of 2013, [up to 2,500 km](https://www.auto123.com/en/news/f1-technique-a-last-season-for-the-24-litre-v8-formula-1-engines/35525),
both at 200 km/h; Porsche, [100 h between revisions](https://porsche-carrera-cup-france.fr/wp-content/uploads/2024/06/Note_Technique_N06_2024-PCCF_Engine-revision-interval.pdf) ([data](https://download.newsroom.porsche.com/dam/jcr:584909f3-fb23-4181-b134-ab56d3ba3153/PI20201212e_TechSpecs_Porsche%20911%20GT3%20Cup.pdf));
Audi, [rebuilt every 20,000 km](https://www.audi-mediacenter.com/en/audi-r8-lms-gt3-2020-12821/audi-r8-lms-second-model-cycle-optimized-for-customers-12824), at 170 km/h; Rotax [912](https://en.wikipedia.org/wiki/Rotax_912) and [915](https://en.wikipedia.org/wiki/Rotax_915_iS)
([data](https://caa.co.uk/Documents/Download/3939/984aa08e-5352-4da9-824b-309ec7cec37d/3236)); Lycoming, [service instruction 1009BE](https://www.lycoming.com/sites/default/files/attachments/SI1009BE%2520TBO%2520Schedule.pdf) ([data](https://pilotfriend.com/aero_engines/engine_specs/Lycoming%200%20360.htm)).
Nobody plans to rebuild a family car's engine. Those rows show the 150,000 miles over which the EPA wants the exhaust to stay clean, at 50 km/h, so the simulation should come out above them, and it does.

Published hours are 0.43 to 0.99 times the simulated ones (from one tenth to nine tenths of the seven engines with a planned rebuild, the middle one 0.71). Every result carries this range. The furthest off is Audi's racing
V10, which is rebuilt after a quarter of the simulated hours. Order and size come out right from 7 hours to 2,000; two engines that are a third apart, the model cannot tell apart.

What this does not show: no maker publishes the hours of a 500 hp per litre road engine, and none of the engines above is a star with a master rod. The compression of the Porsche and of the Audi and the speed of the Audi's full power were filled in from their road cars.
The air-cooled engines are worked out as if they were water-cooled. Their two valves are worked out as four.

## Fuel

`efficiency` is the share of the heat of all the fuel that reaches the shaft. Until this change the scorecard divided by the heat that was set free instead, which leaves out what a rich mixture has no air for, and so read too high: 38.8 % for the first star of 12, whose true figure is 28 %.
Both are shown now, by name.

Part load, against [the EPA's map of Toyota's 2.5 litres](https://www.epa.gov/sites/default/files/2017-01/documents/process-gen-engine-fuel-consumption-map-toyota-tnga.pdf):

| | Simulated | Map |
|---|---|---|
| 2,000 rpm, 40 Nm | 23.1 % | 26.9 % |
| 2,000 rpm, 80 Nm | 30.1 % | 34.9 % |
| 2,000 rpm, 140 Nm | 34.6 % | 39.3 % |
| 2,500 rpm, 140 Nm | 34.9 % | 39.4 % |
| 4,000 rpm, 80 Nm | 28.7 % | 32.3 % |
| 4,000 rpm, 200 Nm | 37.2 % | 36.4 % |
| 6,000 rpm, 220 Nm | 36.9 % | 34.4 % |

That engine takes back cooled exhaust and closes its valves late, which Mirum doesn't simulate. Honda's 1.5 litre turbo reaches [38 %](https://www.epa.gov/sites/default/files/2018-10/documents/sae-paper-2018-01-0319.pdf) at best; the model gives 36 % in the middle of its map.
