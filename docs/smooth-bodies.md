# Smooth bodies

Car shells, hulls, bottles, handles and fairings that go exactly through the sections asked for, and an estimate of the air
around them. Added 2026-12-29.

## What was wrong

Mirum's smooth loft was OpenCASCADE's `ThruSections`. It makes a surface near the sections and swings past them in between.
Measured on finished solids:

| Body | Asked for | Smooth loft | `fair` |
|---|---|---|---|
| Bottle, radii 35, 38, 38, 14, 14 mm at 0, 30, 130, 180, 210 mm | 76.0 mm at its widest | 94.5 mm | 76.0 mm |
| Car shell through 5 ovals | 42 mm wide, 51 mm high at the most | 47.5 mm, 56.9 mm | 42.0 mm, 51.0 mm |
| Rectangle-to-round intake duct, 2 mm wall ([`intake-duct.mir`](../examples/shapes/intake-duct.mir)) | 120 mm wide at most, hollow | could not be hollowed | 120.2 mm |

The solids that swelled were "valid", so the checks passed and the part was simply not the one described.

## In a design

```
loft shell { profiles = [s1, s2, s3, s4]; mode = "fair"; }
```

- It goes through every outline. Between two of them no point passes its neighbours by more than about 0.2 % of the whole change.
- The surface has continuous curvature along the body, and around it where the outlines have no corners. A corner in any outline
  becomes an edge along the body.
- An end outline smaller than 12 % of its neighbour closes the body to a rounded tip.
- `ruled` and `smooth` are unchanged, so designs that use them build the same part as before. `mirum describe` now asks ChatGPT
  for `fair` for every curved body.
- SolidWorks curves its own loft, and the script says so, as it does for `smooth`.

What it does not do: outlines have to lie in parallel planes and have the same number of pieces, and nothing checks that a wall of even
thickness is left where a part is cut from a body.

## In code

`backend/smooth/`:

| Module | What it is |
|---|---|
| `law` | A body from stations (width, top, bottom, fullness) as pure numpy: any section, area, volume, in microseconds |
| `skin` | That body as a CAD solid of two mirrored surfaces, in about 0.05 s |
| `fair` | The held loft through outlines of lines and arcs, used by Reverie |
| `panels` | The air around a body over a moving track: pressure, skin friction, drag, lift. 0.1 to 0.4 s |
| `rans` | The same question to OpenFOAM, when it is installed: 3 to 4 minutes on 4 cores, wheels turning |

## How good the air estimate is

`panels` solves the flow outside the skin layer with source panels and mirror images, and the layer itself with the integral methods of
Thwaites, Michel and Head. The two take turns until they agree. Against theory: the pressure on a sphere and on an ellipsoid six times as
long as wide, and the friction of a flat plate (`backend/tests/test_smooth_body.py`).

Source panels cannot know what happens behind a flat tail or in the vortices that a lifting body leaves. Both are rules with one fitted
number each, and so is the ratio of the lift itself. They were fitted to four car bodies solved in 3D with OpenFOAM (k-omega SST, about 355,000 cells for half a body,
moving track, 20 m/s). The same four, so this shows the fit and not a prediction:

| Body, drag area in mm2 | OpenFOAM | Quick estimate |
|---|---|---|
| Closing to a small tail | 360 | 383 |
| Blunt tail, little downforce | 639 | 671 |
| Waist, wheels meant to be outside | 546 | 487 |
| Blunt tail, much downforce | 1021 | 733 |

So it ranks bodies well, is within about 15 % on calm ones, and is too kind to a body that sucks itself to the track. Use `rans` for a number that matters.

It sees outlines, not details: wheel wells, gaps and wheels are added from the 3D solutions (`docs/dragsters/race.md`). Neither method was
compared with a wind tunnel here.
