"""Does the control unit fire at the right angle, and can it be tuned?

The control unit sees what a real one sees: edges of a toothed wheel on the shaft (60 teeth less 2), one edge a cycle from the cam, and a knock sensor. It counts teeth, finds the gap, knows from the
cam which turn it is in, and works out when to switch each coil and injector from the last tooth and the time between teeth. The shaft underneath does not turn evenly:
every firing pushes it, and the car speeds up. ``run`` compares each spark's true angle with the one that was asked for.

``Tune`` holds the maps, over speed and load: spark, mixture, cams and boost. They start from the engine's own simulation (``first_tune``), can be saved as JSON, changed by hand
and tried again: ``dyno`` runs the chamber with exactly the maps, knock and all.

Not simulated: the program of a real control unit, its operating system and buses, electrical noise beyond the stated scatter of an edge."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from .layout import Layout, turning

TEETH, GAP = 60, 2
LAST = 6  # teeth: in the first cycle the way to a spark is told from these
LEAST = 40e-6  # s: a spark that comes sooner after a tooth has to be planned from the tooth before
SCATTER = 0.06  # degrees: how far the edges of a good wheel and sensor lie off their place, rms
CLOCK = 1e-6  # s: the step of the timers that switch the outputs
SWITCH = 2e-6  # s: how much the moment varies at which the coil's current is really cut
# ms of charge for 7 A at 10, 12, 14, 16 V: Bosch Motorsport P65-T
COIL = ((10.0, 12.0, 14.0, 16.0), (5.60, 3.94, 3.07, 2.51))
COIL_LOW = ((10.0, 12.0, 14.0, 16.0), (3.10, 2.32, 1.86, 1.55))  # the same for 5 A and half of the energy


@dataclass
class Tune:
    """Maps over speed (rpm) and load (share of full filling). Degrees before the top for the spark, ``phi`` for the mixture, degrees later for the cams."""
    rpm: list
    load: list
    spark: list  # rows by load, columns by speed
    mixture: list
    intake_cam: list
    exhaust_cam: list
    boost: list  # bar before the engine at full load, by speed
    limit: float = 0.0  # rpm at which fuel is cut
    knock_step: float = 1.5  # degrees taken away at each knock
    knock_back: float = 0.05  # degrees given back every cycle
    note: str = ''
    history: list = field(default_factory=list)

    def at(self, name: str, rpm: float, load: float) -> float:
        rows = np.array([np.interp(rpm, self.rpm, row) for row in getattr(self, name)])
        return float(np.interp(load, self.load, rows))

    def changed(self, name: str, by: float, *, rpm: tuple = (0, 1e9), load: tuple = (0, 9)) -> 'Tune':
        """The same with a map moved by ``by`` inside a window, as a tuner would do it."""
        new = Tune(**json.loads(self.dumps()))
        table = getattr(new, name)
        for i, l in enumerate(self.load):
            for k, r in enumerate(self.rpm):
                if load[0] <= l <= load[1] and rpm[0] <= r <= rpm[1]:
                    table[i][k] = round(table[i][k] + by, 3)
        new.history.append(f'{name} {by:+g} from {rpm[0]:g} to {rpm[1]:g} rpm')
        return new

    def dumps(self) -> str:
        return json.dumps(self.__dict__, indent=1)

    @staticmethod
    def read(text: str) -> 'Tune':
        try:
            tune = Tune(**json.loads(text))
            shape = (len(tune.load), len(tune.rpm))
            for name in ('spark', 'mixture', 'intake_cam', 'exhaust_cam'):
                if np.array(getattr(tune, name), float).shape != shape:
                    raise ValueError(f'the map "{name}" is not {shape[0]} rows by {shape[1]} columns')
            if len(tune.boost) != shape[1] or sorted(tune.rpm) != list(tune.rpm) or sorted(tune.load) != list(tune.load):
                raise ValueError('speeds and loads have to rise, and boost needs one number for each speed')
            if not np.all((np.array(tune.mixture) >= 0.7) & (np.array(tune.mixture) <= 1.5)):
                raise ValueError('the mixture has to lie between 0.7 and 1.5')
            if not np.all((np.array(tune.spark) >= -20) & (np.array(tune.spark) <= 80)):
                raise ValueError('the spark has to lie between 20 degrees after and 80 before the top')
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f'Not a tune that Mirum saved: {exc}') from None
        return tune


def shaft(q: Layout, rpm: float, *, pulse: float, inertia: float, rise: float = 0.0, turns: int = 12, step: float = 0.25) -> tuple[np.ndarray, np.ndarray]:
    """(angle in degrees, time in s) of a shaft that every firing pushes. ``pulse``: J of work of one cylinder and cycle, ``inertia``: kg m2, ``rise``: rpm gained each second."""
    period = 360.0 if q.two_stroke else 720.0
    fires = np.array(turning(q).fires) % period
    angle = np.arange(0, turns * 360 + step, step)
    push = np.zeros(len(angle))
    for f in fires:  # each push over 140 degrees after its top, taken back evenly by the load
        since = (angle - f) % period
        push += np.where(since < 140, np.sin(np.radians(since * 180 / 140)) * np.pi / 280, 0)
    mean = len(fires) / period
    energy = np.cumsum((push - mean) * step) * pulse
    w0 = rpm * np.pi / 30
    w = np.sqrt(np.maximum(w0**2 + 2 * (energy - energy.mean()) / inertia, (0.3 * w0) ** 2))
    time = np.concatenate([[0], np.cumsum(np.radians(step) / (0.5 * (w[1:] + w[:-1])))])
    if rise:
        a = rise * np.pi / 30  # speeding up: w dw = a dangle on top
        w = np.sqrt(w**2 + 2 * a * np.radians(angle))
        time = np.concatenate([[0], np.cumsum(np.radians(step) / (0.5 * (w[1:] + w[:-1])))])
    return angle, time


def run(q: Layout, rpm: float, advance: float, *, pulse: float, inertia: float, rise: float = 0.0, volts: float = 13.5, seed: int = 0, turns: int = 14) -> dict:
    """Every spark of some turns of the engine: asked for ``advance`` degrees before the top, against where it came."""
    rng = np.random.default_rng(seed)
    period = 360 if q.two_stroke else 720
    angle, time = shaft(q, rpm, pulse=pulse, inertia=inertia, rise=rise, turns=turns)
    pitch = 360.0 / TEETH
    # the wheel stands anywhere: the control unit has to find out
    start = rng.uniform(0, 720)
    wheel = np.arange(turns * TEETH) * pitch
    there = (np.arange(turns * TEETH) % TEETH) < TEETH - GAP
    true = wheel[there]
    true = true[(true > start) & (true < angle[-1] - 1)]
    offs = rng.normal(0, SCATTER, TEETH)  # each tooth is off by its own bit, the same every turn
    edges = np.interp(true + offs[(np.round(true / pitch).astype(int)) % TEETH], angle, time)
    cam = np.interp(np.arange(0, angle[-1], 720.0) + 90.0, angle, time)  # one edge every second turn, 90 degrees after the top between the strokes... of cylinder 1
    fires = np.array(turning(q).fires) % period
    fires = np.unique(np.round(np.concatenate([(fires + s * period / q.cylinders) % period for s in range(q.shafts)]) if q.shafts > 1 and q.kind == 'crank' else fires, 4))
    # ---- the control unit: knows edges and their times, nothing else
    count, synced, turn_known, found = None, False, None, []
    dwell = float(np.interp(volts, *COIL)) * 1e-3
    room = period / (6 * rpm) - 1.0e-3  # s between two sparks of one coil, less the time that the spark lasts
    half = dwell > room
    if half:
        dwell = float(np.interp(volts, *COIL_LOW)) * 1e-3
    gaps, cam_seen, cam_since = [], 0, False
    pending = {}
    cycle = (TEETH - GAP) * period // 360
    position = None
    for k, t in enumerate(edges):
        if k == 0:
            continue
        gaps.append(t - edges[k - 1])
        if len(gaps) >= 3 and gaps[-1] > 1.8 * gaps[-2] and gaps[-2] < 1.4 * gaps[-3]:  # the missing teeth
            count, synced, cam_since = 0, True, False
            if turn_known is not None:
                turn_known += 1
        elif count is not None:
            count += 1
            if count >= TEETH - GAP:  # a tooth too many: lost, start again
                count, synced = None, False
        while cam_seen < len(cam) and cam[cam_seen] < t:
            if cam[cam_seen] > edges[k - 1] and count is not None:
                turn_known, cam_since = 0, True  # the cam's edge comes in the first turn of the cycle
            cam_seen += 1
        if synced and turn_known is None and count * pitch > 90.0 + pitch and not cam_since:
            turn_known = 1  # its place went by without an edge, so this is the second turn
        if not synced or turn_known is None or count is None:
            continue
        position = (count * pitch + 360 * (turn_known % 2)) % period
        speed = pitch * (1 if count > 0 else GAP + 1) / gaps[-1]  # degrees for each s
        reach = pitch * (GAP + 1) + 2.0 + LEAST * speed  # across the missing teeth to a spark that is too near to the first tooth after them
        # How long the shaft takes to each of the next teeth. It slows down and speeds up in the same places every cycle, so the last cycle tells it, made faster or slower by as much as the last four teeth were.
        ago = k - cycle
        if ago >= 4:
            pace = (t - edges[k - 4]) / (edges[ago] - edges[ago - 4])
            place = np.cumsum([0.0, *(pitch * (GAP + 1 if (count + n) % (TEETH - GAP) == 0 else 1) for n in range(1, 6))])
            after = (edges[ago:ago + 6] - edges[ago]) * pace
        else:  # no cycle is known yet: a parabola through the last teeth, which also has how the speed changes
            place = np.arange(0.0, reach + 1.0)
            if k >= LAST:
                back = -np.cumsum([0.0, *(pitch * (GAP + 1 if (count - n) % (TEETH - GAP) == 0 else 1) for n in range(LAST))])
                a, b, _ = np.polyfit(back, edges[k - LAST:k + 1][::-1] - t, 2)
                after = (a * place + b) * place
            else:
                after = place / speed
        for f in fires:
            want = (f - advance) % period
            ahead = (want - position) % period
            # the last tooth from which the spark can still be planned sets it
            if ahead < reach and (wait := float(np.interp(ahead, place, after))) > LEAST:
                at = t + wait
                pending[f, int((k) // (TEETH - GAP))] = (at, want)
                found.append((f, want, at, t))
    # the last plan before each spark is the one that counts
    sparks, seen = [], {}
    for f, want, at, t in found:
        turn = round((np.interp(at, time, angle) - want) / period)
        seen[f, turn] = (want + turn * period, at)
    for (f, _), (want, at) in sorted(seen.items(), key=lambda kv: kv[1][1]):
        at = np.ceil(at / CLOCK) * CLOCK + rng.normal(0, SWITCH)
        if at < time[-1]:
            sparks.append((f, want, float(np.interp(at, time, angle))))
    first = min((want for _, want, _ in sparks), default=np.inf)
    error = np.array([came - want for _, want, came in sparks])  # late is positive
    due = sum(1 for f in fires for c in range(int(angle[-1] // period) + 1) if first <= f - advance + c * period < angle[-1] - 25)
    out = {'sparks': len(sparks), 'due': due, 'mean': float(error.mean()) if len(error) else np.nan, 'worst': float(np.abs(error).max()) if len(error) else np.inf, 'rms': float(np.sqrt((error**2).mean())) if len(error) else np.inf,
           'found_after_turns': float((first - start) / 360), 'dwell_ms': dwell * 1e3, 'room_ms': room * 1e3, 'half_charge': bool(half), 'swing': float(np.ptp(np.gradient(angle, time)[40:-40]) / 6 / rpm) if rise == 0 else None, 'errors': error}
    out['checks'] = [{'name': 'Every spark that was due came', 'passed': out['sparks'] >= due and due > 0, 'says': f'{out["sparks"]} of {due}'},
                     {'name': 'Every spark lands within 1 degree', 'passed': out['worst'] <= 1.0, 'says': f'worst {out["worst"]:.2f}, usually {out["rms"]:.2f}'},
                     {'name': 'The coil has time to charge', 'passed': dwell <= room, 'says': f'{dwell * 1e3:.1f} ms of {room * 1e3:.1f}' + (', with 5 A instead of 7' if half else '')}]
    return out


def coil_deck(volts: float, dwell_ms: float, *, rpm: float, gap_kv: float = 24.0, coil=(0.62, 4.6e-3, 4500.0, 25.0, 0.99)) -> str:
    """The driver, the coil and the plug as a circuit for ``mirum circuit``: a switch charges the primary for ``dwell_ms`` and opens, the secondary jumps the gap.

    ``coil``: ohm and H of the primary, ohm and H of the secondary, how well they are linked. The primary's values fit Bosch's P65-T charging times."""
    r1, l1, r2, l2, k = coil
    period = 120.0 / rpm * 1e3
    return '\n'.join([
        '* Ignition: battery, coil, switch and spark gap, made by Mirum', f'Vbat batt 0 {volts:g}', 'Rloom batt prim 0.08', f'R1 prim p1 {r1:g}', f'L1 p1 sw {l1:g}', f'L2 0 s1 {l2:g}', f'K1 L1 L2 {k:g}', f'R2 s1 hv {r2:g}',
        'Chv hv 0 25p', f'Vcmd gate 0 PULSE(0 5 0.2m 1u 1u {dwell_ms:g}m {period:g}m)', 'S1 sw 0 gate 0 igbt', '.model igbt SW(Ron=0.12 Roff=2meg Vt=2.5 Vh=0.5)', 'Dclamp sw clamp dz', 'Vclamp clamp 0 400', '.model dz D(Is=1e-12 N=1.2)',
        '* the gap: open until its voltage is reached, then about 800 V across it, until the current dies', 'Sgap hv arc hv 0 spark',
        f'.model spark SW(Ron=2k Roff=1g Vt={gap_kv * 500 + 400:g} Vh={gap_kv * 500 - 400:g})', 'Varc arc 0 800', f'.tran 2u {0.2 + dwell_ms + 3:g}m', '.end', ''])


def check_coil(run, *, rpm: float, two_stroke: bool = False, volts: float = 13.5, gap_kv: float = 24.0) -> list[dict]:
    """Does the coil jump the gap at this speed? ``run`` is Mirum's circuit engine (``mirum_terminal.circuits.engine.Engine.run``); the charge is the one that ``run`` above picks."""
    period = (60.0 if two_stroke else 120.0) / rpm * 1e3
    dwell = float(np.interp(volts, *COIL))
    if dwell > period - 1.0:
        dwell = float(np.interp(volts, *COIL_LOW))
    report = run({'deck': coil_deck(volts, dwell, rpm=rpm, gap_kv=gap_kv), 'watch': ['V(hv)', 'I(Vbat)', 'I(Varc)'], 'measure': True})
    if 'refusal' in report:
        return [{'name': 'The ignition circuit can be simulated', 'passed': False, 'says': str(report['refusal'].get('message', ''))}]
    result = report['results'][0]
    t = np.array(result['x']['values'], float)
    high, current, arc = (np.array(s['values'], float) for s in result['signals'])
    after = t > (0.2 + dwell) * 1e-3
    jumped = after & (np.abs(arc) > 2e-3)
    energy = float(np.trapezoid(np.where(after, np.abs(arc * 800.0), 0), t))
    lasts = float(np.trapezoid(jumped.astype(float), t))
    return [{'name': 'The coil jumps the gap', 'passed': bool(jumped.any()), 'says': f'{high.max() / 1e3:.0f} kV reached, the gap needs {gap_kv:.0f}'},
            {'name': 'The spark carries at least 20 mJ', 'passed': energy > 0.020, 'says': f'{energy * 1e3:.0f} mJ over {lasts * 1e3:.1f} ms from {np.abs(current).max():.1f} A in the coil'}]
