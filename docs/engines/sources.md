# Sources of the engine simulator

What was read, all of it open, and what each figure was used for. Figures were used as numbers only; no text or drawing was taken over, and no engine here is a start or a shape for the search.

## Real engines, only to compare with

| Engine | Source | Used for |
|---|---|---|
| Honda RA005E and its successors | [Grand Prix Engines, note 121](https://www.grandprixengines.co.uk/Note_121.pdf); [Honda R&D Technical Review, F1 special](https://global.honda/en/technical-review/review/f1-sp2-en/) | Size, power, weight, valves, bearings, crankshaft; how friction of the valve gear fell with hard coatings; cooling and injector figures |
| Formula 1 V8, 2006 | [EPI, NASCAR and Formula 1 engines compared](https://www.epi-eng.com/piston_engine_technology/comparison_of_cup_to_f1.htm) | Size, power, torque, piston and rod |
| Ducati Panigale V4 R | [Motorcycle specs](https://www.motorcyclespecs.co.za/model/ducati/Ducati_Panigale_V4R_19.html), [Ducati](https://www.ducati.com/au/en/bikes/panigale/panigale-v4-r-2024/engine) | Size, valves, power, torque |
| Cosworth GMA V12 | [Wikipedia](https://en.wikipedia.org/wiki/Cosworth_GMA), [GMA T.50 technical specification](https://gordonmurray-production.s3-eu-west-2.amazonaws.com/media/documents/GMA_T.50_Technical_Specification.pdf) | Size, power, weight, crankshaft; the T.50's gearbox weight, clutch, oil, tank, wheelbase and shaft height for the car |
| Ferrari 458 V8 | [Wikipedia, Ferrari F136](https://en.wikipedia.org/wiki/Ferrari_F136_engine) | Size, power, torque |
| Honda S2000 F20C | [Honda news](https://hondanews.com/en-US/releases/release-5cf69ff7f30a01d81cc648004c34c870-honda-s2000-powertrain), [Wikipedia](https://en.wikipedia.org/wiki/Honda_F20C_engine) | Size, power, torque, weight, valves |
| BMW S54 | [BMW training, M engines](https://archive.org/download/BMWTechnicalTrainingDocuments/ST609%20Motorsport%20Technology%20Workbook%20%28Archive%201%29/03_M%2520Engines.pdf) and the E46 M3 course in the same archive | Size, valves, lift, bearings, rod |
| BMW S65 | [BMW training, S65B40](https://archive.org/download/BMWTechnicalTrainingDocuments/ST709%204th%20Generation%20M3%20Complete%20Vehicle/03_S65B40%2520Engine.pdf), [Wikipedia](https://en.wikipedia.org/wiki/BMW_S65) | Size, power, torque, weight, bearings |
| Bugatti Tourbillon V16 | [PMW magazine](https://www.pmw-magazine.com/features/tech-insider-bugatti-cosworth-v16.html), [Bugatti](https://newsroom.bugatti.com/press-releases/silence-to-symphony) | Size, power, weight, length |
| Koenigsegg Jesko V8 | [Koenigsegg, engines](https://www.koenigsegg.com/engines), [Jesko Attack](https://www.koenigsegg.com/technical-specifications-jesko-attack) | Size, power on two fuels, weight, piston, rod, crankshaft |
| Mercedes-AMG M139 | [Wikipedia](https://en.wikipedia.org/wiki/Mercedes-Benz_M139_engine), [EngineLabs](https://www.enginelabs.com/news/inside-the-most-powerful-production-four-cylinder-in-the-world/) | Size, power, torque, weight, boost |
| Toyota G16E-GTS | [Wikipedia](https://en.wikipedia.org/wiki/Toyota_G16E_engine) | Size, power, torque, weight |
| Toyota A25A-FKS | [EPA, SAE 2019-01-0249](https://www.epa.gov/sites/default/files/2020-08/documents/sae-2019-01-0249.pdf) | Size, power, best efficiency |
| Achates opposed-piston petrol engine | [Journal of Energy Resources Technology 21-1831](https://achatespower.com/wp-content/uploads/2022/02/JERT-21-1831.pdf) | Port heights and timing that work; not compared, since it burns without a spark |

## Physics

| What | Source |
|---|---|
| Burned gas, energies and dissociation | [Cantera](https://cantera.org) with GRI-Mech 3.0 thermodynamics; `backend/engines/tools/burned_gas.py` makes the table |
| Calm flame of petrol, thinned by old gas | Metghalchi and Keck 1982 ([record](https://scilit.com/publications/3d4c6b2fee842589178ebbe45b807d04)); Rhodes and Keck, [SAE 850047](https://saemobilus.sae.org/content/850047/) |
| Calm flame of ethanol | Guelder, Symposium (International) on Combustion 19, 1982 |
| Roll and eddies in the cylinder | Honda R&D Technical Review 27-2, see [airflow.md](airflow.md) |
| Flame that swallows eddies | Blizard and Keck, SAE 740191; Tabaczynski, Ferguson and Radhakrishnan, [SAE 770647](https://saemobilus.sae.org/content/770647) |
| Heat to the walls | Woschni, SAE 670931 |
| How hot the metal gets | [heat.md](heat.md), beside SimScale's and OpenFOAM's documentation; Jens and Lottes 1951 for boiling, Stevens and Webb 1991 for the oil's jets |
| What the heat bends | [bending.md](bending.md): the ASM's handbook for 2618, MAHLE, JE and a patent for how much room pistons get; Timoshenko for discs and plates, as textbooks quote him |
| Knock | Douaud and Eyzat, SAE 780080 |
| Friction | Patton, Nitschke and Heywood, [SAE 890836](https://doi.org/10.4271/890836); Sandoval, [MIT thesis](https://dspace.mit.edu/handle/1721.1/80657) |
| Fatigue at a crankshaft's fillets | [IACS UR M53](https://turkloydu.org/pdf-files/iacs-karar-ve-csr-degisimleri/iacs-es-gereklilikleri/UR_M53_Rev3_TR_EN.pdf) |
| A crankshaft's twisting | [vibration.md](vibration.md): a published six-cylinder shaft ([Mitianiec and Buczek](https://www.academia.edu/64774111/Torsional_vibration_analysis_of_crankshaft_in_heavy_duty_six_cylinder_inline_engine)), [Feese and Hill](https://rotorlab.tamu.edu/me459/NOTES%209%20TPS%20lectures%20on%20torsional%20vibrations/2009%20Turbo%2038%20Torsion%20in%20Recips%20-%20Feese.pdf) on models and how near they come, Honda's review; Holzer, Ker Wilson and Den Hartog as textbooks quote them |
| Parts that ring | [vibration.md](vibration.md): Marti's measured springs ([NACA TM 818](https://ntrs.nasa.gov/api/citations/19930094598/downloads/19930094598.pdf)), [Irvine](https://blog.vibrationdata.com/?p=151029) on a racing spring and the 8 to 13 rule, [Kobe Steel](https://www.kobelco.co.jp:443/english/ktr/pdf/ktr_26/021-025.pdf) on what spring wire stands; Leissa for plates and Draper for the tone of a knock, as textbooks quote them |
| Oil film in bearings | Booker 1965 and 1971, mobility method; Ocvirk, short bearing |
| How long parts last, and the fuel map | [life.md](life.md) names every source at its place |
| Search | Hansen, [The CMA evolution strategy: a tutorial](https://arxiv.org/abs/1604.00772) |

Formulas from papers behind a paywall were taken as open theses and textbooks quote them; no paywall was passed.

## Parts that can be bought, for fuel and spark

| Part | Source | Used for |
|---|---|---|
| Injectors | [Bosch HDEV 5.2](https://www.bosch-motorsport.com/content/downloads/Raceparts/en-GB/49510539208591115.html), [HDEV 6](https://www.bosch-motorsport.com/media/catalog_content/downloads_catalog/pdf_catalog/datasheet_420215179_hp_injection_valve_hdev_6.pdf) | Greatest flow, pressure |
| High-pressure pump | [Bosch HDP 5](https://www.bosch-motorsport.com/media/catalog_content/downloads_catalog/pdf_catalog/data_sheet_67925899_hp_fuel_pump_hdp_5.pdf) | Volume of a stroke |
| Ignition coil | [Bosch P65-T](https://www.bosch-motorsport.de/content/downloads/Raceparts/Resources/pdf/Data%20Sheet_68257803_Ignition_Coil_P65-T.pdf) | Charging time over battery voltage |
