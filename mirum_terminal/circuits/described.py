"""Circuit boards that ChatGPT wrote from a description: what it is told about them, what Mirum asks of one before it tries it, and
how a board is shown to the person before it is built.

A board that passes its checks can still do nothing, because the checks come from whoever wrote the board. So a described board has to
say what it does in numbers that the simulation can prove wrong, and what the simulation shows is told beside the checks.
"""
from __future__ import annotations

from pathlib import Path

from .. import reverie
from ..shapes import Shape, SizeError, plain, slug
from . import board as boards

EXAMPLE = Path(__file__).with_name('servo-pulse.mir')
MOST_VOLTS = 60  # above this a mistake can kill
MOST_STEPS = 100_000  # of a simulation: about a second of work for a small board, and more numbers than its page needs
MOST_LISTED = 40
MEASURED = ('voltage', 'current', 'power', *boards.MOVING)

GUIDE = '''A circuit board, in Reverie 0.6: its parts, which pins belong together, what feeds it, and what has to hold. Mirum finds the places and
the tracks, simulates the circuit and measures your checks. The items stand in this order, and lets anywhere before their use:
  let supply = 5 V;                         units: mV V, uA mA A, mohm ohm kohm Mohm, pF nF uF, nH uH mH, mW W, Hz kHz MHz,
                                            ns us ms s, mm. A unit after "/" needs brackets: supply / (2 kohm)
  outline { size = [50 mm, 35 mm]; corner = 3 mm; }      about 100 mm2 for each part, or more
  hole H1 { at = [4 mm, 4 mm]; drill = 3.2 mm; }         a screw hole, counted from the lower left corner
  part R1 = resistor { package = "0805"; value = 10 kohm; }
  part Q1 = npn { package = "SOT-23"; pins = [["1", "B"], ["2", "E"], ["3", "C"]]; model = small; }
  part U1 = chip { package = "SOIC-8"; value = "NE555"; pins = [["1", "GND", "power_in"], ["3", "OUT", "output"]]; }
  net OUT = [R1.2, Q1.C, J2.1];             every pin that is joined, each in one net only. A net has at least two pins
  source V1 = dc { plus = VCC; minus = GND; voltage = supply; }
  source V2 = sine { plus = IN; minus = GND; peak = 1 V; frequency = 1 kHz; }
  load J2 { from = J1; current = 500 mA; }  what is plugged into J2 draws this from the supply at J1
  automatic { width = 0.3 mm; widths = [[VCC, 1 mm], [GND, 1 mm]]; }
  simulate op;                              the circuit at rest
  simulate transient { step = 20 us; stop = 300 ms; }      the circuit over time
  check voltage(OUT) <= 3.4 V;              also >=, and voltage(A, B) between two nets
  check current(D1) <= 20 mA;               also >=; of a resistor, capacitor, inductor, diode or LED
  check power(R1) <= 100 mW;
  check swing(OUT) >= 3 V;                  how far a net goes up and down
  check frequency(OUT) >= 45 Hz;            how often it does; also <=
  check pulse(OUT) >= 1 ms;                 how long it stays up each time; also <=
  check rules;                              the layout is right
  check works;                              the copper stands the voltages and currents
Kinds, with the names of their pins: resistor, capacitor, inductor, fuse, crystal, button (1, 2); polarized_capacitor (plus, minus);
diode, zener, led (anode, cathode); npn, pnp (B, C, E); nmos, pmos (G, D, S); potentiometer (1, 2 is the wiper, 3); connector (1, 2, ...);
chip (as in its pins). Part names are letters and a number: R1, U2. Lets are lower case, nets upper case.
Packages: 0402 0603 0805 1206 1210 2010 2512 for two pins; SOD-123 SMA SMB DO-35 DO-41 for diodes; LED-3 LED-5; radial-5 radial-6.3
radial-8 radial-10 disc-5 for capacitors; axial-7.62 axial-10.16 for resistors with legs; SOT-23 SOT-23-5 SOT-23-6 SOT-223 TO-92 TO-220;
SOIC-n TSSOP-n DIP-n with n pins; LQFP-32 LQFP-48 LQFP-64; HC-49; button-6; trimmer; header-n header-2xn screw-n for connectors.
Models, one line of SPICE each, for every diode and transistor. These are ordinary ones; name a maker's part only if the user did:
  ".model small NPN (IS=2e-14 BF=250 VAF=80 RB=10 RC=1 CJE=8p CJC=4p TF=0.4n TR=50n)"      the same with PNP
  ".model power NMOS (VTO=2 KP=20 RD=0.02 RS=0.02)"      PMOS with VTO=-2. A logic-level one has VTO=1.5
  ".model fast D (IS=4e-9 N=1.9 RS=0.6 CJO=2p TT=5n)"      ".model schottky D (IS=1e-6 N=1.05 RS=0.05)"
  ".model z5v1 D (IS=1e-14 RS=2 BV=5.1 IBV=5m)"      ".model red D (IS=2e-18 N=2 RS=2)"      ".model white D (IS=1e-27 N=2 RS=5)"
What the simulation is like:
- A chip, potentiometer, button, fuse or crystal is NOT simulated: it is as if it were not on the board. So make what the user asked for from
  resistors, capacitors, inductors, diodes and transistors where that is reasonable, and use a chip where they ask for one or where nothing
  else will do. Say in "assumed" what then stays untested. Mirum cannot program a microcontroller. A fuse in the supply line leaves the rest without
  supply in the simulation, so leave it out and say so.
- The simulation refuses a net that nothing holds at a voltage, which is what a chip often leaves behind. If Mirum says so of a board around a
  chip, leave out source, load, simulate and every check but check rules, and say in "assumed" that the circuit is untested.
- A motor, relay, speaker or sensor is not on the board and is not simulated. It gets a connector. If that connector has both ends of the
  supply, give it a load, or Mirum cannot tell which connector is the supply and check works stays open.
- A voltage is measured from the net GND, which every board with a source has. One dc source for each supply.
- Something that swings by itself starts from rest, and two exactly equal halves can stay at rest for ever. Give the halves different values.
- swing, frequency and pulse look at the second half of simulate transient, and need at least four rounds in it. So stop after ten rounds or more. A
  step is a fiftieth of the shortest thing that matters. At most 100,000 steps.
What Mirum asks of a board, or it sends it back:
- check rules; and check works; and checks that prove the job itself, with limits on both sides where there are two: the voltage at the output, the
  current of the LED, how often and how long the pulse. A check that would also hold on a dead board proves nothing.
- A board that has to move by itself, with only dc sources, needs simulate transient and check frequency, pulse or swing on its output.
- Values are standard ones that can be bought. Every supply pin of a chip has 100 nF beside it in its net.
- At most 60 V. For mains or more than 60 V answer with the kind cannot.'''

IN_ASSEMBLY = '''A circuit board in an assembly. Put its Reverie 0.6 source into "boards" of your reply, a list like "parts", and place it by its name:
  use assembly blinker = blinker;           for board blinker { ... }
  place pcb = blinker { attach = [under_hole_1, body.post_1]; }
Its own coordinates: the lower left corner of its lower side is at the origin and it lies flat, 1.6 mm thick. It has these points: corner; hole_1,
hole_2, ... on the upper side of its screw holes, in the order you wrote them if they are equally wide; under_hole_1, ... on their lower side, where a post stands; at_j1,
at_j2, ... in the middle of each connector. Leave 12 mm above the board for its parts. A connector that has to meet an opening gets its own at
in the board. Mirum simulates the board too, and its checks count.'''


def example() -> str:
    return EXAMPLE.read_text(encoding='utf-8')


def shape(source: bytes, title: str) -> Shape:
    """A described board that is ready to be tried, or ``SizeError`` with what is missing. Pure: asks no engine."""
    found = reverie.board_shape(source, id=slug(title), title=title)
    _asked(boards.compile_source(source))
    return found


def _asked(compiled) -> None:
    it = compiled.description
    kinds = {p['name']: p['kind'] for p in it['parts']}
    if not kinds:
        raise SizeError('The board has no parts')
    volts = [abs(s['dc']) + s.get('sine', {}).get('peak', 0) for s in it['sources']]
    if volts and max(volts) > MOST_VOLTS:
        raise SizeError(f'Mirum makes boards from a description only up to {MOST_VOLTS} V, and this one has {max(volts):g} V. Answer with the kind cannot')
    if bare := [p['name'] for p in it['parts'] if p['kind'] in boards.MODELLED and 'model' not in p]:
        raise SizeError(f'{", ".join(bare)} has no model, so the simulation would leave it out. Give each diode and transistor one')
    have = {c['kind'] for c in compiled.checks}
    if not it['analyses'] and (boards.left_out(compiled) or set(kinds.values()) == {'connector'}):
        if 'rules' not in have:
            raise SizeError('The board needs check rules;')
        return  # a chip that nobody can simulate, or only connectors. ``untested`` tells the person
    if not it['analyses']:
        raise SizeError('The board has no source or no simulation, so nobody can see what it does. Give it a source, simulate op or simulate '
                        'transient, and checks')
    if missing := [f'check {k};' for k in ('rules', 'works') if k not in have]:
        raise SizeError(f'The board needs {" and ".join(missing)}')
    if not have & set(MEASURED):
        raise SizeError('No check says what the board has to do. Add checks of its output that would fail on a board that does nothing')
    over = next((a.split() for a in it['analyses'] if a.startswith('.tran')), None)
    if over and float(over[2]) / float(over[1]) > MOST_STEPS:
        raise SizeError(f'simulate transient has more than {MOST_STEPS:,} steps. Use a longer step or an earlier stop')
    if over and not any('sine' in s for s in it['sources']) and not have & set(boards.MOVING):
        raise SizeError('Every source is dc, so whatever moves has to move by itself. Say what does with check frequency, check pulse or check swing, or use '
                        'simulate op if nothing should')


def untested(compiled) -> list:
    """What no check on this board covers, for a person who could take a board without a fault for one that works. Parts that are left out of
    a simulation are in the notes of the board already."""
    if not compiled.description['analyses']:
        return ['The circuit was not simulated. Mirum checked only that the board is laid out right, so nobody knows yet whether it does its job.']
    busy = {*boards.feeders(compiled).values(), *(load['on'] for load in compiled.loads)}
    idle = [p['name'] for p in compiled.description['parts'] if p['kind'] == 'connector' and p['name'] not in busy]
    return [f'Nothing was plugged into {boards._and(idle)} in the simulation, so a current that something draws there is not in these results.'] if idle else []


def listing(compiled) -> list:
    """The board in lines for a person who has to say whether it is what they meant: what feeds it, how it is wired to the outside, and
    the parts that have no value to change."""
    it = compiled.description
    of = {pin: net for net, pins in it['nets'].items() for pin in pins}
    out = []
    for s in it['sources']:
        what = f'{s["dc"]:g} V' if 'sine' not in s else f'{s["sine"]["peak"]:g} V peak at {s["sine"]["hertz"]:g} Hz'
        out.append(f'{s["name"]}: {what} between {s["plus"]} and {s["minus"]}')
    for load in compiled.loads:
        out.append(f'{load["on"]}: what is plugged in there draws {boards.show(load["current"], "A")} from {load["from"]}')
    rows = []
    for p in it['parts']:
        text = f'{p["name"]}: {p["kind"].replace("_", " ")}, {p["package"]}'
        if p['kind'] in ('connector', 'chip'):
            if p.get('value'):
                text += f', {plain(p["value"], 60)}'
            numbers = {q['name']: q['number'] for q in p.get('pins', ())}
            pins = [(numbers.get(n, n), n, net) for name, _, n, net in ((*pin.partition('.'), net) for pin, net in of.items()) if name == p['name']]
            text += ''.join(f'\n    pin {n}{f" ({name})" if name != n else ""}: {net}' for n, name, net in sorted(pins, key=lambda r: (len(r[0]), r[0])))
        elif isinstance(p.get('value'), str) and p['kind'] in ('resistor', 'capacitor', 'polarized_capacitor', 'inductor'):
            continue  # its value can be changed, so it is in that list
        rows.append(text)
    more = len(rows) - MOST_LISTED
    return out + rows[:MOST_LISTED] + ([f'and {more} more parts'] if more > 0 else [])
