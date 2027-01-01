# The body in the wind

At 530 km/h the air presses with 13 kPa, and where it has to go round the car it pulls with more. `mirum car` bends every large panel of the body, the floor and the wing with that, for each car of a search and in the scorecard. It needs nothing but what Mirum installs anyway and takes a few
thousandths of a second. `panels.csv` has every panel.

## What it does

1. **One answer to what the skin is.** It was drawn 2.5 mm thick and weighed at 2.35 kg/m2, which no sheet of carbon is. Now it is two faces of 0.5 mm with a mat between them that drinks resin: that is 2.5 mm, weighs 2.35 kg/m2 and bends like a solid sheet of 2.3 mm.
2. **Every panel as a flat plate** that rests on its edges: hood, fenders, roof, doors, sides, engine cover, floor and diffuser, with the strongest suction that its place can see.
3. **What holds it.** The plain skin of a large hood would bulge by some 30 mm. So each panel gets a core of honeycomb (5 to 25 mm) and up to four lines of short stays to the tub and the frames, whichever weighs least, until it gives way by no more than 1/200 of its free width. That is 12 to 22 kg
on most cars, and the car carries it.
4. **What the car feels.** The bent floor comes nearer to the road: how much air is left, and what the learned air says of drag and top speed with the lower floor. The wing bends as a beam on its two struts.

## How far off it is

| What | Held against | Off by |
|---|---|---|
| How far a plate gives way, and how hard it is pulled | Timoshenko's table for plates that rest on their edges | 0.5 % |
| The same | Mirum's own finite elements | 3 % |
| The wing | A beam with two supports, by hand | 3 % |
| The suction on each panel | nothing | A guess: from 0.5 to 1.9 times the usual value, and the panels are made for the worst. What a panel moves follows it one to one |
| A real car | nothing | No maker publishes how far its panels move |

So the sums are good to some per cent and the air that they start from is not. Read the movement as a range: about half to twice what stands under "usual". Panels are taken as flat. Their roundness makes them stiffer, but held as closely as here it changes the movement by less than a tenth of a millimetre on the car that was tried.

## What it cannot tell

Flutter, where a panel starts to swing; hinges, glue and gaps that open; the glass; cores that get in the way of something inside, since they are not drawn. And how the air itself changes where the body bends, apart from the lower floor: that needs pressures from a 3D solution (OpenFOAM), put on the
skin, solved and put back into the air a few times. The published case for that, a flag behind a cylinder by Turek and Hron, belongs to that step and was not used here.

## Sources

Read on 1 January 2027. Plates: S. Timoshenko and S. Woinowsky-Krieger, Theory of Plates and Shells, table 8, from memory. Wing: Formula 1 allowed its front wings 10 mm under 100 kg [in 2025](https://www.formula1.com/en/latest/article/explained-everything-you-need-to-know-about-the-spanish-grand-prix-front.60dW3xB6esCkvCXbihD9FH).
Three open papers on the air round cars were read for suctions; they show them as pictures and give no numbers.
