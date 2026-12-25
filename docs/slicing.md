# Slice a part

Every `view.html` that Mirum saves has a **Slice** tab. There you choose the material, the infill, the wall thickness and
which way is up, look at the layers, and see what the part weighs, how much force breaks it and where. **Save 3MF** makes
the file for Bambu Studio. It all runs in the page, offline.

Parts that you built before the tab existed keep the page they were saved with. Build the part again to get it.

## What you can set

| Material | Infill pattern | Infill density | Wall thickness | 3MF |
|---|---|---|---|---|
| Printed plastic: PLA, PETG, ABS, ASA, PC | 7 patterns | 5 to 100% | 1 to 12 lines | Shape and settings |
| Printed carbon fibre: PLA-CF, PETG-CF, PET-CF, PAHT-CF, PA6-CF | 7 patterns | 5 to 100% | 1 to 12 lines | Shape and settings |
| Printed metal: aluminium AlSi10Mg, titanium Ti64, stainless 316L | Gyroid, cubic | 15 to 100% | 0.8 to 10 mm | Shape only |
| Not printed: aluminium 6061, steel A36, acrylic, spruce, birch, foam | None | None | None | None |

A material that is not printed is solid, so its infill controls are locked. The page does not decide that. Each material in
`backend/slicing/materials.json` says how it is made, `backend/slicing/core.js` says what each way of making lets you set,
and it refuses anything else, whoever asks. Wood has a grain direction instead.

The carbon fibre materials are filaments filled with short fibres. Continuous fibre is not covered.

Metal starts at 100% infill because that is how printing services build parts, solid unless you ask for something else
([Protolabs](https://www.protolabs.com/resources/design-tips/using-lattice-structures-in-3d-printing-for-strength-and-lightweighting/)). A lattice also needs holes to let the powder out, 2 to 5 mm wide
([Xometry](https://xometry.pro/en-eu/articles/dmls-design-tips/)). Mirum does not add them.

## Say how the part is loaded

A part has no single strength: it depends on where it is held and where it is pushed. Mirum starts with one end of the
longest side held, and a push on the other end, across the part's thinner side. The view shows both. To use your own load,
press **Pick** and click the face that is held, then the spot that is pushed, and choose the size of that spot and the direction.

## Open it in Bambu Studio

1. Press **Save 3MF** and open the file in Bambu Studio on an empty plate.
2. Bambu Studio may say that the file is not from Bambu Lab. The part still comes with its settings: layer height, walls,
   top and bottom layers, infill pattern and density. If you are asked, open it as a project, not as geometry only.
3. Choose your printer and filament, check the settings on the part, and slice.

The file has no printer, filament or G-code in it, because those depend on your printer. Bambu Studio makes the G-code.

This is from reading Bambu Studio's source (version 02.09, `bbs_3mf.cpp` and `Plater.cpp`). **Nobody has opened a file in
Bambu Studio itself or printed one yet.** What was tried: PrusaSlicer 2.7.2 opened and sliced the files, and the 3MF
Consortium's `lib3mf` reads them in strict mode with no warnings. PrusaSlicer does not read the per-part settings.

At 100% the pattern in the file is Bambu Studio's `zig-zag`, because the others cannot be solid.

## How far to trust the numbers

**Weight** is within about 5% of what PrusaSlicer used for a box, and 3 to 9% below it for four Mirum parts (gyroid at
80% is 7% above). Supports, brims and purge are not counted.

**Breaking force** is an estimate for choosing between settings. Never use it to decide that something is safe to stand
under, drive or fly. The page shows a range beside it: 0.65 to 1.6 times the number for plastic, 0.6 to 1.4 for printed metal,
0.7 to 1.3 for solid materials and 0.5 to 1.4 for wood.

The range for plastic comes from 20 published tests of printed bars. The bars broke at 0.73 to 1.42 times Mirum's number,
1.10 times on average:

| Test | Measured / Mirum | Source |
|---|---|---|
| PLA bent: honeycomb 50, 70, 90% | 1.12, 1.17, 1.18 | [Polymers 18(13) 1619](https://doi.org/10.3390/polym18131619) |
| PLA bent: gyroid 70, 90%; solid | 1.13, 1.11; 1.12 | same |
| PLA+ bent on a Bambu Lab P1S: 20, 60, 100% | 1.04, 1.00, 0.85 | [Preprints 202512.1115](https://www.preprints.org/manuscript/202512.1115) |
| PLA+ pulled on a Bambu Lab P1S: 20, 60, 100% | 1.42, 1.34, 1.12 | same |
| ABS pulled: rectilinear 20, 50, 100% | 1.26, 1.28, 1.12 | [Fernandez-Vicente and others 2016](https://riunet.upv.es/handle/10251/103502) |
| ABS pulled: honeycomb 20, 50% | 1.35, 1.23 | same |
| PLA pulled across its layers, 60%: grid, honeycomb, rectilinear | 0.90, 0.73, 0.76 | [PMC12788003](https://pmc.ncbi.nlm.nih.gov/articles/PMC12788003/) |

What to know about that table:

- The way bending is counted was chosen with these tests in view, so they are not a fully independent check.
- Some papers do not give the number of walls or solid layers. Two walls and four or five layers were assumed.
- These are plain bars. No published test of a whole part with holes and corners was found to compare with.
- No test of a printed metal lattice was compared. The range for metal and for solid materials is a judgement.
- The data are for new, dry parts at room temperature, pushed once and slowly. Heat, sun, damp, knocks, bad layer bonding and
  repeated loads all make a part weaker.

Solid bars are held to the beam formula and to strength times area, within 9% and 6%.

The force is for the first spot to reach its limit. It does not count thin walls that buckle, screws that pull out, or
stress that is so local that the model's bricks smooth over it. With five times more bricks, the force fell by 4% on
a part with a smooth outline, and by a quarter to a half on one whose weakest point is at a small bolt hole. The page says
how small a detail it can see.

## How it works

**The surface.** If a surface has holes, faces turned the wrong way, or a wall inside where two halves meet, those are put right
first, as slicers do. The glider's wing, tail and body need it. The page says when it did so, and the 3MF gets the mended surface.

**Slices.** The part is cut into layers and each layer is turned into distances from its outline. What is within the wall
thickness of the outline is wall. What has open air within the top or bottom thickness above or below it is solid. The rest is
infill. Walls overlap the way Bambu Studio's do, so 3 lines of 0.45 mm are 1.26 mm at 0.2 mm layers.

**Weight.** Wall and solid volume, plus infill volume times its density, times the material's density. Slicers print two of
a honeycomb's six walls twice, so a honeycomb set to 20% holds 26%. Mirum counts that.

**Strength.** The part becomes up to 18,000 bricks, each part solid and part infill, for a linear finite element model
(8-node bricks with incompatible modes, solved by conjugate gradients). The force that breaks the part is the one that
brings the first spot to the material's published strength:

- along the layers, the tensile strength on the sheet
- across the layers, the lower strength between them, together with the shear there
- in bending, the measured bending strength, as far as the section is solid
- wood: along the grain, across it and in shear, each on its own
- for metals the page also says when the part starts to bend for good

Right next to the held face and the loaded spot, the model's stress says more about its bricks than about the part, so
those bricks do not count.

<a id="infill"></a>**Infill.** At density *r* an infill keeps this share of the solid material's stiffness and strength, where
*k* is how much of the plastic lies along the pull: *k r* + (1 − *k*) *r*³ along the layers.

| Pattern | *k* along the layers | Across the layers |
|---|---|---|
| Grid | 1/4 | *r* |
| Gyroid, cubic | 1/3 | same as along |
| Triangles, tri-hexagon | 1/3 | *r* |
| Honeycomb | 1/10 | *r* |
| Rectilinear | 1/10 | *r*² |

The two ends of that formula are the usual ones for cellular solids: walls that are stretched give *r*, walls that are bent give
*r*³ (Gibson and Ashby, *Cellular Solids*). Grid is weak along its diagonals and stronger along its lines; 1/4 is between them.

## Where the material numbers come from

Printed plastics use the maker's data sheet, tested on printed bars, along and across the layers. Each material's source is
in `backend/slicing/materials.json` with its address, and the page names it under **Material**.

| Material | Density g/cm³ | Strength MPa, along / across the layers | Bending strength MPa | Source |
|---|---|---|---|---|
| PLA | 1.24 | 39 / 35 | 76 / 68 | [Bambu Lab technical data sheet, PLA Basic V2.0](https://cdn.shopify.com/s/files/1/0380/5149/files/Bambu_PLA_Basic_Technical_Data_Sheet.pdf) |
| PETG | 1.28 | 34 / 23 | 64 / 48 | [Bambu Lab technical data sheet, PETG HF V1.0](https://botland.com.pl/img/art/inne/25540_karta_produktu.pdf) |
| ABS | 1.05 | 33 / 28 | 62 / 39 | [Alzament ABS technical data sheet](https://dwn.alza.cz/manual/161246) |
| ASA | 1.05 | 37 / 31 | 65 / 40 | [Bambu Lab technical data sheet, ASA V3.0](https://polyalkemi.no/wp-content/uploads/2024/01/Bambu_ASA_Technical_Data_Sheet.pdf) |
| Polycarbonate (PC) | 1.19 | 69.1 / 52.8 | 106.1 / 52.8 | [Polymaker PolyLite PC technical data sheet V5.4](https://polymaker.com/wp-content/uploads/lana-downloads/PolyLite-PC_TDS_EN_V5.4.pdf) |
| PLA-CF (carbon fibre) | 1.22 | 38 / 26 | 89 / 49 | [Bambu Lab technical data sheet, PLA-CF V3](https://cdn.shopify.com/s/files/1/0584/7236/6216/files/Bambu_PLA-CF_Technical_Data_Sheet_V3.pdf) |
| PETG-CF (carbon fibre) | 1.25 | 35 / 29 | 70 / 48 | [Bambu Lab technical data sheet, PETG-CF V2](https://polyalkemi.no/wp-content/uploads/2023/08/Bambu_PETG-CF_Technical_Data_Sheet_V2.pdf) |
| PET-CF (carbon fibre) | 1.29 | 74 / 35 | 131 / 49 | [Bambu Lab technical data sheet, PET-CF V2](https://polyalkemi.no/wp-content/uploads/2023/11/Bambu_PET-CF_Technical_Data_Sheet_V2.pdf) |
| PAHT-CF (carbon fibre nylon) | 1.06 | 92 / 47 | 125 / 61 | [Bambu Lab technical data sheet, PAHT-CF V2](https://uwaterloo.ca/rapid-prototyping-centre/sites/default/files/uploads/documents/bambu_paht-cf_technical_data_sheet_v2.pdf) |
| PA6-CF (carbon fibre nylon) | 1.09 | 102 / 48 | 151 / 80 | [Bambu Lab technical data sheet, PA6-CF V2](https://polyalkemi.no/wp-content/uploads/2024/01/Bambu_PA6-CF_Technical_Data_Sheet-v2.pdf) |
| Aluminium AlSi10Mg (laser powder bed) | 2.67 | 280 / 285 | 280 / 285 | [Nikon SLM Solutions AlSi10Mg data sheet, SLM500 30 um, stress relieved. Stiffness: MakeItFrom EN AC-43000](https://nikon-slm-solutions.com/wp-content/uploads/2025/11/mds5123.pdf) |
| Titanium Ti-6Al-4V (laser powder bed) | 4.41 | 1100 | 1100 | [EOS Titanium Ti64 400W data sheet 07.2022, heat treated](https://EOS.info/05-datasheet-images/Assets_MDS_Metal/EOS_Titanium_Ti64/Material_DataSheet_EOS_Titanium_Ti64_EOSM290_EOSM300-4_EOSM400_EOSM400-4_en.pdf) |
| Stainless steel 316L (laser powder bed) | 7.97 | 630 / 580 | 630 / 580 | [EOS StainlessSteel 316L data sheet, M 290 40 um, as built. Stiffness: MakeItFrom 316L](https://www.eos.info/05-datasheet-images/Assets_MDS_Metal/EOS_StainlessSteel_316l/material_datasheet_eos_stainlesssteel_316l_en_web.pdf) |
| Aluminium 6061-T6 (machined) | 2.7 | 310 | 310 | [MakeItFrom 6061-T6](https://www.makeitfrom.com/material-properties/6061-T6-Aluminum) |
| Steel A36 | 7.9 | 480 | 480 | [MakeItFrom ASTM A36](https://www.makeitfrom.com/material-properties/ASTM-A36-SS400-S275-Structural-Carbon-Steel) |
| Acrylic (PMMA) | 1.2 | 71 | 110 | [MakeItFrom PMMA](https://www.makeitfrom.com/material-properties/Polymethylmethacrylate-PMMA-Acrylic) |
| Wood, Sitka spruce | 0.448 | 70 / 2.6 | 70 / 2.6 | [USDA Wood Handbook, chapter 5, clear wood at 12% moisture](https://www.cedengineering.com/userfiles/S04-019%20-%20Wood%20as%20An%20Engineering%20Material%20-%20Mechanical%20Properties%20of%20Wood%20-%20US.pdf) |
| Wood, yellow birch | 0.694 | 114 / 6.3 | 114 / 6.3 | [USDA Wood Handbook, chapter 5, clear wood at 12% moisture](https://www.cedengineering.com/userfiles/S04-019%20-%20Wood%20as%20An%20Engineering%20Material%20-%20Mechanical%20Properties%20of%20Wood%20-%20US.pdf) |
| Foam, XPS (extruded polystyrene) | 0.023 | 0.207 | 0.379 | [DuPont Styrofoam Panel Core 30; density: ASTM C578 type IV minimum, Owens Corning](https://www.dupont.com/products/styrofoam-brand-panel-core-30.html) |

Wood is given along / across the grain.

Your own spool, printer and settings can differ from these by more than the materials differ from each other.

## Tests

```bash
python -m pytest mirum_terminal/tests/test_slicing.py
```

runs the page's own code in Node: the infill lock, weights, the 3MF, the formulas and the published tests above. CI also opens
each part in Chrome, uses the tab and saves a 3MF (`mirum_terminal/tests/slice_in_browser.py`).
