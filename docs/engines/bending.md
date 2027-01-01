# How the heat bends the parts

Metal grows when it is hot, and the hot side of a part grows more than the cold side. So a piston that is round and straight on the bench is a cone with a domed top in the running engine. If it was made as wide as its bore, it seizes. `mirum engine` takes the temperatures from
[heat.md](heat.md) and works out how the parts change their shape.

## What you get

In `scorecard.md`, and for every height of the piston in `piston-shape.csv`:

- **How much smaller than its bore to make the piston**, above its first ring and at its skirt, for a bore of aluminium and one of iron.
- **How far the crown rises**, in the middle and at its edge, and how far the groove of the first ring hangs at its outer end.
- **What the heat does to the gap between piston and head**: piston, rod and shaft grow towards the head, the block lifts it away.
- **The stress that the heat alone puts into the piston**.
- **The head**: how far its face would bow, and how hard the metal between the exhaust valves is squeezed.

One check comes from it: the metal between the exhaust valves must not be squeezed so hard that it stays bent. That is where heads crack.

## How it is worked out

1. The piston's section round its axis has a temperature in every cell of 0.5 mm.
2. Each cell wants to grow by its own temperature. Finite elements on the same cells find the shape in which all of them fit together, and the stress that is left. Hot cells are softer than cold ones.
3. The bore grows too, most at its top. What is left between the hot piston and the hot bore has to be 0.02 mm of oil. From there the cold piston follows.
4. Rod, shaft, block and the head's face are short formulas: a bar that gets longer, and a round plate that is hotter on one side.

Code: `backend/engines/warp.py` and `section.py`. Tests: `backend/tests/test_engines_warp.py`.

## Checked with known answers

| What | Against | How near |
|---|---|---|
| Even heat in a free part | It grows and has no stress | The same |
| A disc and a ring that are hot inside | Timoshenko's closed form, stress and growth | Within 2 and 0.1 % |
| A plate that is hot on one side, free | Closed form: a cap without stress | 2 % with 8 cells through it, 0.5 % with 16 |
| The same plate, held at its edge | Closed form | Within 3 % |
| A free part with any heat | Its stresses add up to nothing in every direction | Within 2 % |
| How much aluminium grows | The handbook of the ASM for [2618](https://materialsdata.nist.gov/bitstream/handle/11115/179/Properties%20of%20Wrought%20Aluminum.pdf?sequence=3) | The same at 100, 200 and 300 C |
| Forged pistons for a bore of 77 mm [in an oven](https://www.accessnorton.com/NortonCommando/lightweight-forged-piston-clearances-measured-hot.18245), from 24 C | Measured by their maker, to about 0.01 mm: 0.18 mm larger at 121 C, 0.20 mm at 143 C | 0.17 and 0.21 mm |

## Checked with real pistons

**Above the first ring it agrees.** A [patent for tight pistons](https://data.epo.org/publication-server/rest/v1.2/publication-dates/20220518/patents/EP2894321NWB1/document.html) calls an aluminium piston tight there when it is less than 0.53 % of the bore smaller, or 0.46 % in an engine that runs lean. It doesn't say what
the bore is made of. Mirum gives 0.32 to 0.61 % in aluminium and 0.46 to 0.77 % in iron.

**At the skirt it asks for too much.**

| Piston of 2618, about 87 mm | Maker leaves, mm | Mirum, mm |
|---|---|---|
| Honda's F22C, aluminium block, [MAHLE](https://www.mahle.com/media/usa/motorsports/honda-acura-f22-webpage.pdf) | 0.041 to 0.061 | 0.112 |
| BMW S54, iron block, [MAHLE](https://www.mahle.com/media/usa/motorsports/bmw-s54-b32-webpage.pdf) | 0.051 to 0.069 | 0.198 |
| The same size, any block, [JE](https://images.carid.com/srp/items/pdf/information.pdf) | 0.076 to 0.089, and 0.025 to 0.076 more with a turbo or for long races | 0.112 to 0.199 |

MAHLE's pages give no unit; the numbers are read as inches. The order is right, iron asks for more. The size is not, for two reasons. Mirum's skirt is a closed pipe as warm as the belt above lets it be; a real one is two thin panels that hang on the pin's bosses. And a real skirt is allowed to touch: it gives way. In
[one engine that was measured and modelled](https://eprints.whiterose.ac.uk/id/eprint/94605/1/Littlefair_et_al%20piston%20skirt%20lub%20model%20and%20experiments%20IMechEJ%202014%20AFC.pdf) it gave up to 0.05 mm on a side. So take the skirt's number as the most that it can be, and the maker's for a real piston.

**A diesel's crown.** Others found with finite elements that the crown of a [105 mm piston](https://pp.bme.hu/tr/article/download/12466/8534) grows by up to 0.45 mm outwards, with 270 C at its edge and 320 C at its hottest place. Growth alone, as Mirum has it, gives 0.31 mm at 270 C and 0.38 mm at 320 C.
Theirs also has the gas pushing and a bowl that lies to one side, which makes the crown oval. Mirum's piston has neither.

**The gap under the head.** Only the heat's share is here, and it is small, because the block grows as well. It is not the gap to build. Racing motorcycles showed [marks of touching at 0.46 mm, and bigger ones needed 0.64 mm](https://cycleworld.com/2015/08/07/tech-essay-kevin-cameron-how-close-can-a-motorcycle-piston-come-to-the-cylinder-head), because
rods stretch, bearings have play and pistons rock. JE asks for at least 1.0 mm with steel rods.

## Real engines

`python -m engines.warp` in `backend`, at full power, with the parts that Mirum sizes for these engines.

| Engine | Top of the piston smaller than an aluminium bore, mm | than an iron bore, mm | Foot of the skirt at most, aluminium and iron, thousandths of a mm | Crown rises, middle and edge, mm | First groove hangs, degrees | Gap under the head closes by, mm | Between the exhaust valves: squeezed, of what it takes, MPa |
|---|---|---|---|---|---|---|---|
| Honda RA005E (Formula 1, 2005) | 0.41 (0.42%) | 0.55 (0.57%) | 152 and 246 | 0.27 and 0.15 | 0.27 | +0.10 | 68 of 154 |
| Formula 1 V8, 2006 | 0.41 (0.42%) | 0.56 (0.57%) | 151 and 246 | 0.28 and 0.15 | 0.28 | +0.11 | 68 of 154 |
| Ducati Panigale V4 R | 0.28 (0.34%) | 0.40 (0.49%) | 125 and 203 | 0.19 and 0.11 | 0.22 | +0.03 | 59 of 159 |
| Cosworth GMA V12 | 0.28 (0.35%) | 0.40 (0.49%) | 136 and 215 | 0.20 and 0.12 | 0.21 | +0.01 | 59 of 159 |
| Ferrari 458 V8 | 0.36 (0.38%) | 0.50 (0.53%) | 141 and 232 | 0.25 and 0.14 | 0.25 | +0.02 | 63 of 158 |
| Honda S2000 F20C | 0.27 (0.32%) | 0.40 (0.46%) | 112 and 199 | 0.20 and 0.12 | 0.20 | +0.01 | 55 of 163 |
| BMW S54 | 0.28 (0.32%) | 0.41 (0.47%) | 109 and 198 | 0.20 and 0.12 | 0.21 | +0.02 | 56 of 162 |
| BMW S65 V8 | 0.31 (0.34%) | 0.44 (0.48%) | 132 and 222 | 0.22 and 0.13 | 0.21 | +0.04 | 57 of 162 |
| Bugatti Tourbillon V16 | 0.34 (0.36%) | 0.47 (0.51%) | 138 and 228 | 0.23 and 0.13 | 0.24 | +0.01 | 61 of 159 |
| Koenigsegg Jesko V8, petrol | 0.52 (0.56%) | 0.67 (0.72%) | 188 and 283 | 0.33 and 0.17 | 0.37 | +0.14 | 90 of 134 |
| Koenigsegg Jesko V8, E85 | 0.56 (0.61%) | 0.71 (0.77%) | 198 and 293 | 0.35 and 0.18 | 0.40 | +0.16 | 97 of 128 |
| Mercedes-AMG M139 | 0.40 (0.48%) | 0.53 (0.64%) | 155 and 244 | 0.26 and 0.15 | 0.30 | +0.08 | 80 of 142 |
| Toyota G16E-GTS | 0.38 (0.43%) | 0.51 (0.58%) | 145 and 234 | 0.25 and 0.14 | 0.28 | +0.07 | 72 of 149 |
| Toyota A25A-FKS | 0.30 (0.35%) | 0.43 (0.49%) | 106 and 200 | 0.21 and 0.12 | 0.23 | +0.02 | 59 of 160 |

The heat alone puts at most 20 MPa into any of these pistons, because nothing holds them and the gas heats the crown evenly here. What loads a hot piston is the gas pushing on it while the metal is weak from the heat. That is why its temperature has a limit.

## How sure it is

- **Growth for a given temperature:** some 5 %.
- **The temperatures:** good to some 50 K, see [heat.md](heat.md). That moves the top of the piston by 0.1 mm, and it is by far the largest doubt.
- **The skirt:** an upper bound, see above.
- **The head:** a comparison between engines more than a promise. The heat between the exhaust valves is taken as one and a half times the mean.

## What is assumed

| What | Value | Why |
|---|---|---|
| Piston and bore of aluminium | Grow like 2618, 21.4 + 0.009 C millionths for each K | A bore's casting alloy or a liner in it can differ by some 10 % |
| Iron bore | 11 millionths for each K | Usual for grey iron |
| Stiffness when hot | 74 GPa cold, 59 GPa at 280 C, 49 GPa at 350 C | As in the study of the diesel's piston above |
| What a head takes | 211 MPa cold, 122 MPa at 250 C, 73 MPa at 300 C | [A356 with copper, measured](https://pmc.ncbi.nlm.nih.gov/articles/PMC7085052/) |
| Oil left when hot | 0.02 mm, both sides together | A guess |
| Bore | As hot as worked out at its top, 105 C from half a stroke down | Coolant behind it |
| Rod and shaft | 120 C | A guess; 20 K change the gap by some 0.03 mm |
| The metal between the exhaust valves | Held still by all the metal round it | The worst case |

## Not simulated

The gas pressing on the hot piston; bosses, pin and ribs, so no oval piston; a skirt that bends where it touches; how block, bores and gasket go out of round when bolts and heat pull at them; valves, seats and guides; a cold start, when the piston is hot before its bore is; metal that creeps or tires.
