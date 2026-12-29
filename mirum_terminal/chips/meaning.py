"""What a chip does, by its record alone: run tick by tick, tried by the tests of its source, and written as Verilog for other tools."""
from __future__ import annotations


class Machine:
    """The registers and inputs of a chip, and everything that follows from them."""

    def __init__(self, record: dict):
        from engineering.language.chip import worth
        self.record, self.worth = record, worth
        self.inputs = dict.fromkeys(record['inputs'], 0)
        self.registers = {n: r['start'] for n, r in record['registers'].items()}
        self.known: dict = {}

    def put(self, **values) -> None:
        self.inputs.update(values)
        self.known.clear()

    def value(self, name: str) -> int:
        if name in self.inputs:
            return self.inputs[name]
        if name in self.registers:
            return self.registers[name]
        if name not in self.known:
            said = self.record['signals'].get(name) or self.record['outputs'][name]
            self.known[name] = self.worth(said['is'], self.value)
        return self.known[name]

    def after(self) -> dict:
        """What the registers hold after the next tick."""
        if self.inputs.get('reset'):
            return {n: r['start'] for n, r in self.record['registers'].items()}
        return {n: self.worth(r['next'], self.value) for n, r in self.record['registers'].items()}

    def step(self) -> None:
        self.registers = self.after()
        self.known.clear()


def trials(record: dict) -> list:
    """{name, passed, says} of every test in the source. Each starts right after a reset with every input at 0."""
    out = []
    for test in record['tests']:
        m, ticks, wrong = Machine(record), 0, None
        for kind, *said in test['steps']:
            if kind == 'put':
                m.put(**{said[0]: said[1]})
            elif kind == 'step':
                for _ in range(said[0]):
                    m.step()
                ticks += said[0]
            elif kind == 'reset':
                m.registers = {n: r['start'] for n, r in record['registers'].items()}
                m.known.clear()
            elif not m.worth(said[0], m.value):
                wrong = f'line {said[1]} does not hold after {ticks} steps' + _seen(said[0], m)
                break
        out.append({'name': test['name'], 'passed': wrong is None, 'says': wrong or f'{ticks} steps'})
    return out


def _seen(node, m: Machine) -> str:
    names = []

    def go(n):
        if isinstance(n, list) and n:
            if n[0] == 'v' and n[2] not in names:
                names.append(n[2])
            for x in n[2:]:
                go(x)
    go(node)
    return ': ' + ', '.join(f'{n} is {m.value(n)}' for n in names[:4]) if names else ''


VERILOG = {'and': '&', 'or': '|', 'xor': '^', 'add': '+', 'sub': '-', 'mul': '*', 'eq': '==', 'lt': '<', 'shl': '<<', 'shr': '>>'}


def verilog(record: dict) -> str:
    """The source again in Verilog, with every step of a formula in a wire of its own, so that widths mean the same there."""
    lines, wires, done = [], [], {}
    size = lambda w: '' if w == 1 else f'[{w - 1}:0] '

    def term(n) -> str:
        if n[0] == 'n':
            return f"{n[1]}'d{n[2]}"
        if n[0] == 'v':
            return _escaped(n[2])
        key = repr(n)
        if key in done:
            return done[key]
        op, w, *args = n
        if op == 'join':
            text = '{' + ', '.join(term(a) for a in args) + '}'
        elif op == 'wide':
            text = "{" + f"{w - args[0][1]}'d0, {term(args[0])}" + '}'
        elif op == 'part':
            text = term(args[0]) if args[0][1] == w else f'{term(args[0])}[{args[1]}]' if w == 1 else f'{term(args[0])}[{args[1] + w - 1}:{args[1]}]'
        elif op == 'if':
            text = f'{term(args[0])} ? {term(args[1])} : {term(args[2])}'
        elif op in ('not', 'any', 'all', 'odd'):
            text = {'not': '~', 'any': '|', 'all': '&', 'odd': '^'}[op] + term(args[0])
        elif op == 'mul':
            text = f"{term(args[0])} * {term(args[1])}"
        else:
            text = f'{term(args[0])} {VERILOG[op]} {term(args[1])}'
        name = f'w_{len(done)}'
        done[key] = name
        wires.append(f'  wire {size(w)}{name} = {text};')
        return name

    ports = ([record['clock']['name']] if record['clock'] else []) + list(record['inputs']) + list(record['outputs'])
    lines.append(f'module {record["chip"]} ({", ".join(map(_escaped, ports))});')
    if record['clock']:
        lines.append(f'  input {_escaped(record["clock"]["name"])};')
    lines += [f'  input {size(w)}{_escaped(n)};' for n, w in record['inputs'].items()]
    lines += [f'  output {size(o["bits"])}{_escaped(n)};' for n, o in record['outputs'].items()]
    lines += [f'  reg {size(r["bits"])}{_escaped(n)};' for n, r in record['registers'].items()]
    order, seen = [], set()

    def visit(name):
        if name in seen or name not in record['signals']:
            return
        seen.add(name)
        names = []

        def go(n):
            if isinstance(n, list):
                if n[0] == 'v':
                    names.append(n[2])
                for x in n[2:]:
                    go(x)
        go(record['signals'][name]['is'])
        for x in names:
            visit(x)
        order.append(name)
    for name in record['signals']:
        visit(name)
    lines += [f'  wire {size(record["signals"][n]["bits"])}{_escaped(n)};' for n in order]
    rest = [f'  assign {_escaped(n)} = {term(record["signals"][n]["is"])};' for n in order]
    rest += [f'  assign {_escaped(n)} = {term(o["is"])};' for n, o in record['outputs'].items()]
    if record['registers']:
        rest.append(f'  always @(posedge {_escaped(record["clock"]["name"])}) begin')
        for n, r in record['registers'].items():
            rest.append(f"    {_escaped(n)} <= reset ? {r['bits']}'d{r['start']} : {term(r['next'])};")
        rest.append('  end')
    return '\n'.join([*lines, *wires, *rest, 'endmodule']) + '\n'


KEEP = frozenset('''always and assign begin buf bufif0 bufif1 case casex casez cmos deassign default defparam disable edge else end endcase endfunction endmodule endprimitive endspecify endtable
endtask event for force forever fork function highz0 highz1 if ifnone initial inout input integer join large macromodule medium module nand negedge nmos nor not notif0 notif1 or output parameter
pmos posedge primitive pull0 pull1 pulldown pullup rcmos real realtime reg release repeat rnmos rpmos rtran rtranif0 rtranif1 scalared small specify specparam strong0 strong1 supply0 supply1 table
task time tran tranif0 tranif1 tri tri0 tri1 triand trior trireg vectored wait wand weak0 weak1 while wire wor xnor xor'''.split())


def _escaped(name: str) -> str:
    """A name that Verilog keeps for itself, or that this file uses for its wires, is written so that it stays a name."""
    return f'\\{name} ' if name in KEEP or name.startswith('w_') else name
