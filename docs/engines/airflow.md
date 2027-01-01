# The air inside the cylinder

A flame is only as fast as the eddies that it burns through. Mirum used to take them as the mean speed of the piston, whatever the engine. Now `mirum engine` follows them through the cycle with two equations (`backend/engines/stir.py`), for every finalist, on any computer that runs Mirum, in a fraction of a second.

## What it does

Gas shoots past the intake valves at the speed that the pressure gives it. The port turns part of that into one large roll across the bore (tumble), and the rest becomes eddies (turbulence). The roll lives while the room is about as high as it is wide. When the piston comes up the roll is pressed
flat, spins faster, shears itself to pieces and hands its energy to the eddies, just before the spark needs them. Then they fade.

The flame of `flame.py` burns through what comes out, and the check that it crosses in time, also with 30 % less turbulence, uses it. The scorecard says how often the charge rolls over and how fast the eddies are at the spark. The quick law that the search uses is as it was.

## How far off it is

| What | Measured | Here | Off by |
|---|---|---|---|
| Honda's good port, 2,000 rpm, eddies 30 degrees before the top | 8.7 m/s | 7.2 m/s | −17 % |
| The same engine with its plain port | 3.8 m/s | 4.6 m/s | +20 % |
| How often the charge rolls over in a turn of the shaft, good and plain port | 3.96, 2.34 (on a flow bench) | 3.1, 2.0 | −22 %, −14 % |
| No tumble at all: eddies at the top over the speed of the piston | about 0.45, a rule of thumb | 0.36 | −20 % |

Four constants stand behind it, and they were set on these very points, on the usual value for how eddies fade, and on two Formula 1 engines that do burn their charge in time. So the table says how well two equations can follow them, and not how well they foretell an engine that they have not seen. Take the
eddies as known to about a third. Honda also saw three times as much energy in the eddies of one port as of another with the same tumble, which no model of this kind can know.

**Nothing measured was found above 2,500 rpm.** What an engine does at 15,000 is a stretch of the same equations, held only by the Formula 1 engines.

## What it changes

14 real engines, each with ordinary pipes and cams, full power against what the old rule gave:

| Engines | Power |
|---|---|
| Road cars with and without turbochargers (9) | 0.4 to 1.3 % less |
| Supercars that rev high (3) | 1.1 to 3.3 % less |
| Formula 1 (2) | 6 to 7 % less |

The example engine, a star of 12, gives 1,111 kW (likely) where it gave 1,136, and its flame takes 52 degrees where it took 41. It still passes every check. So the airflow moves the number for power by little, as the plan said it would. What it does settle is whether an engine with a wide, short cylinder
burns in time: there the roll is pressed flat early, and the eddies fade before the flame is through.

The limit for a flame that is torn apart was 12 and is 26. Both are read off engines whose flames hold, and eddies now have a peak that the old rule did not have.

## What it cannot tell

The flow itself: where it goes, what the port's shape does beyond one number, what differs from one cycle to the next, fuel on the walls, and knock that starts at one hot spot. That needs the flow in 3D with moving valves (OpenFOAM). An opposed-piston cylinder has ports in its wall that make a swirl, which these
equations do not know, so there the old rule stays. Michigan's open measurements of a whole cycle (TCC-III, 800 and 1,300 rpm, 31 GB) have not been used yet.

## Sources

Read on 1 January 2027.

| What | Source |
|---|---|
| Two ports in one engine: tumble, energy of the eddies, burning time | [Honda R&D Technical Review 27-2](https://global.honda/en/technical-review/PDF/027-2/027-2_67e.pdf). The eddies' speed is worked out from the energy that it gives. Lift, timing and compression of that engine are not given and were assumed |
| A rule for eddies without tumble: about half the piston's speed at the top | Textbooks (Heywood), from memory |
| How fast eddies fade | The usual constant of two-equation models, 0.16; 0.125 came out here |
