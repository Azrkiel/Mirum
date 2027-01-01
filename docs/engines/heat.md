# How heat is simulated, beside SimScale and OpenFOAM

A thermal simulation in SimScale or OpenFOAM has the same few pieces. This page says for each how Mirum has it, what it simplifies, and what the comparison gave.

| Piece | SimScale and OpenFOAM | Mirum | Why |
|---|---|---|---|
| Solid | Conduction in every solid region: SimScale's [heat transfer analysis](https://www.simscale.com/docs/analysis-types/heat-transfer/) (Code_Aster), OpenFOAM's solid regions | The same equation. Quick: a crown that conducts outwards, in closed form, for every engine of a search. Slow: the piston's section round its axis in 0.5 mm cells | A search needs thousands of pistons, a finalist one good one |
| Solid to fluid, solved together | [Conjugate heat transfer](https://www.simscale.com/docs/analysis-types/conjugate-heat-transfer-analysis/): regions that share faces, the flow solved on the other side; OpenFOAM's [chtMultiRegionFoam](https://www.openfoam.com/documentation/guides/latest/api/chtMultiRegionFoam_8C_source.html) and its [coupled temperature](https://doc.cfd.direct/openfoam/user-guide-v14/thermal-boundary-conditions) | Coupled too, but the flow is a formula: after every cycle the walls take the temperature at which they pass on what the gas gives them, and the next cycle feels those walls | The flow in a cylinder and in a water jacket takes hours for one engine |
| Films | A coefficient and a temperature on a face: SimScale's convective heat flux, OpenFOAM's [externalWallHeatFluxTemperature](https://doc.openfoam.com/2306/tools/processing/boundary-conditions/rtm/derived/thermal/externalWallHeatFluxTemperature/) with `mode coefficient` | The same | |
| Gas on the piston | SimScale's [engine piston tutorial](https://www.simscale.com/docs/tutorials/heat-transfer-engine-piston/) puts one steady film on the crown, 450 W/m2K at 741 C | One steady film too, but worked out: Woschni's coefficient at every degree of the shaft, its mean, and the gas temperature that belongs to that mean | The metal is too slow to follow a single firing; its skin swings by some 10 to 20 K, which is left out |
| Rings, lands, skirt | The same tutorial: 1000 and 400 W/m2K in the grooves, 150 on the lands, 650 on skirt and inside, at 120 to 180 C | Those values, but for the inside | |
| Oil under the crown | In the tutorial, part of the 650 | Jets after [Stevens and Webb, as used for pistons](https://researchgate.net/profile/Avinash_Agarwal4/publication/257925523_Numerical_and_Experimental_Investigation_of_Oil_Jet_Cooled_Piston/links/0deec5284ea1277eca000000.pdf): two jets of 2.2 mm at 30 m/s | Fast engines have them |
| Coolant | The flow is solved, or a coefficient | Dittus and Boelter, and boiling at the wall after Jens and Lottes | A head at full power lives on [boiling at the wall](https://research.chalmers.se/publication/532843/file/532843_Fulltext.pdf) |
| Combustion | OpenFOAM's [XiFoam](https://doc.openfoam.com/2606/tools/processing/solvers/rtm/combustion/XiFoam) family burns a premixed charge with a flame's wrinkling, on a moving mesh, with [wall heat flux](https://doc.openfoam.com/2606/tools/post-processing/function-objects/field/wallHeatFlux) from wall functions | A flame that grows as a ball in the real chamber, two zones of gas, heat to the walls after Woschni | See above |
| Radiation | An option in both. SimScale checks it on a [hollow sphere](https://www.simscale.com/docs/validation-cases/hollow-sphere-convection-radiation/) | Left out. Woschni's coefficient was measured with whatever radiation there was, and a petrol flame has little soot; in a diesel it would matter | |
| Contacts | Perfect contact unless said otherwise, or a thin layer that resists | Rings touch one flank of their groove, which the tutorial's coefficients contain | |

## Checked with OpenFOAM

OpenFOAM v1912, `python -m engines.tools.openfoam FOLDER` in `backend`.

**First its own setup, on a published case.** SimScale's [sphere that warms up in moving air](https://www.simscale.com/docs/validation-cases/heat-transfer-of-a-sphere-under-convection/): 0.2 m of steel at 20 K in gas of 1000 K with 232.5 W/m2K.

| After, s | Middle: OpenFOAM, exact, published, K | Surface: OpenFOAM, exact, published, K |
|---|---|---|
| 400 | 342.0, 341.9, 334 | 475.5, 475.5, 461 |
| 800 | 611.5, 611.5, 618 | 690.4, 690.4, 696 |
| 1200 | 770.7, 770.6, 774 | 817.2, 817.2, 828 |
| 1600 | 864.6, 864.6, 872 | 892.1, 892.1, 902 |
| 2000 | 920.1, 920.1, 923 | 936.3, 936.3, 942 |
| 2400 | 952.8, 952.8, 956 | 962.4, 962.4, 962 |

OpenFOAM follows the exact series (Carslaw and Jaeger) within 0.1 K. The published reference (VPCS) lies up to 15 K from that series, and SimScale says it stays within 3 % of the reference.

**Then the piston.** The same section, cells and films, solved by `chtMultiRegionSimpleFoam`:

| Piston | Cells | Hottest cell: Mirum, OpenFOAM, C | Largest difference anywhere, K | Middle of the crown, whole section and quick formula, C |
|---|---|---|---|---|
| 86 mm, a mild film (450 W/m2K, 741 C, as in SimScale's tutorial) | 1481 | 188.6, 188.6 | 0.01 | 184.7, 182.7 |
| 100 mm, a strong film (1300 W/m2K, 977 C) | 2368 | 389.2, 389.2 | 0.06 | 390.5, 387.5 |

So Mirum solves the conduction as OpenFOAM does. This does not test the coefficients of the films, which both were given.

**Then the heat of the gas.** OpenFOAM's own burning engine is the tutorial `combustion/XiEngineFoam/kivaTest`: 92 by 84 mm, 1500 rpm, valves shut, petrol. It ran from the bottom of the stroke to 60 degrees after the top, and its heat to the
walls was set beside Woschni's formula for the same pressure, volume and mean temperature (`python -m engines.tools.openfoam --burned CASE`).

| Degrees | Pressure, bar | Mean gas, K | OpenFOAM's wall functions, kW | Woschni, kW |
|---|---|---|---|---|
| -60 | 3.6 | 508 | 0.38 | 0.32 |
| -30 | 8.9 | 627 | 1.39 | 0.90 |
| 5 | 17.0 | 730 | 2.94 | 1.78 |
| 30 | 11.3 | 788 | 2.69 | 1.97 |
| 60 | 7.7 | 1064 | 3.52 | 3.06 |
| Heat in all | | | 30.7 J | 21.5 J |

OpenFOAM sends 1.4 times as much heat into the walls, 1.7 times near the top and 1.15 times at the end. Neither is the truth, and the gap shows how unsure this side is: Woschni's formula is
a fit to other engines, and standard wall functions are known to miss the peak in a [measured engine](https://re.public.polimi.it/bitstream/11311/1050089/1/2017-24-0032.pdf) by a good deal, there on the low side. The tutorial is also a weak
test: its gas is so calm that half of the charge is still unburned at 60 degrees, so it says nothing about a fast flame at 9,000 rpm.

What it means for an engine from Mirum: with 1.4 times the heat, three real engines in the model lose 1 to 4 % of their power, and their pistons get 48 to 50 K hotter, their heads 20 to 26 K. **So a temperature from here is
good to some 50 K, and power hardly depends on it.** The size of a radiator does.

## What is too hot

The piston may have 350 C at its hottest place. For aluminium pistons in petrol engines a guideline says [around 300 C](https://www.mdpi.com/2673-4591/100/1/38), and a maker of diesel engines allows itself [400 C](https://webthesis.biblio.polito.it/15663/1/tesi.pdf). Aluminium
has lost [up to 80 % of its fatigue strength](https://dieselnet.com/tech/combustion_piston-cool.php) by then. The head may have 250 C between its exhaust valves, where one and a half times the mean heat is assumed.
Real engines come out at 282 to 382 C and 200 to 244 C in this model, see [checked.md](checked.md); only Koenigsegg's Jesko, at 368 and 382 C, passes the limit for pistons, so the limit is on the careful side.

What the heat does to the shape of the parts is in [bending.md](bending.md).

## Not simulated

The flow of gas, water and oil; the exhaust valves and their seats; the swing of the metal's skin within a cycle; deposits on the crown.
