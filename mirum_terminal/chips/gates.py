"""From formulas to gates of the library.

Every formula becomes a net of two-input ANDs and inversions, equal ones only once. That net is then covered with cells: each AND knows the small cones that end in it
(cuts of up to four inputs, Pan and Lin 1998; Mishchenko and others 2007), each cone's table is looked up among the cells with all their turned and inverted inputs, and
the cheapest cover is taken, for the plain and the inverted value of each node. A few rounds with the real number of users make it smaller.
"""
from __future__ import annotations

import random

from . import library

CUTS, ROUNDS = 10, 4
ZERO = 0  # the literal of 0. A literal is twice the number of its node, plus 1 when it is turned around


class Net:
    """ANDs and inversions."""

    def __init__(self):
        self.ands = [None]  # node -> its two literals, or None for 0 and for an input
        self.names = [None]
        self.table: dict = {}
        self.inputs: dict = {}

    def input(self, name) -> int:
        if name not in self.inputs:
            self.ands.append(None)
            self.names.append(name)
            self.inputs[name] = 2 * (len(self.ands) - 1)
        return self.inputs[name]

    def both(self, a: int, b: int) -> int:
        if a > b:
            a, b = b, a
        if a == 0 or a ^ 1 == b:
            return 0
        if a == 1 or a == b:
            return b
        key = a, b
        if key not in self.table:
            for x, y in ((a, b), (b, a)):  # one level of simplification: a & (a & c), a & ~(a & c), a & ~(~a & c)
                inner = self.ands[y >> 1]
                if inner:
                    if not y & 1:
                        if x in inner:
                            return y
                        if x ^ 1 in inner:
                            return 0
                    else:
                        if x ^ 1 in inner:
                            return x
                        if x in inner:
                            return self.both(x, (inner[0] if inner[1] == x else inner[1]) ^ 1)
            self.ands.append(key)
            self.names.append(None)
            self.table[key] = 2 * (len(self.ands) - 1)
        return self.table[key]

    def either(self, a, b):
        return self.both(a ^ 1, b ^ 1) ^ 1

    def differ(self, a, b):
        if a <= 1:
            return b ^ a
        if b <= 1:
            return a ^ b
        turned = (a ^ b) & 1  # the same node for both ways round
        a, b = a & ~1, b & ~1
        return self.both(self.both(a, b) ^ 1, self.both(a ^ 1, b ^ 1) ^ 1) ^ turned

    def pick(self, on, a, b):
        if a == b:
            return a
        if on & 1:
            on, a, b = on ^ 1, b, a
        if a == b ^ 1:
            return self.differ(on, b)
        return self.either(self.both(on, a), self.both(on ^ 1, b))


def _table(chain: list):
    """(what is looked at, {its number: the value}) of ifs that only compare one value with numbers."""
    if len(chain) < 3 or any(on[0] != 'eq' or on[3][0] != 'n' or on[2] != chain[0][0][2] for on, _ in chain) or chain[0][0][2][1] > 8:
        return None
    return chain[0][0][2], {on[3][2]: way for on, way in reversed(chain)}


def _choose(net: Net, what: list, values: list) -> int:
    """One bit out of a table: halved by the highest bit first, so that equal halves become one."""
    while len(values) > 1:
        half = len(values) // 2
        k = len(what) - 1
        if values[:half] == values[half:]:
            values = values[half:]
            what = what[:k]
            continue
        return net.pick(what[k], _choose(net, what[:k], values[half:]), _choose(net, what[:k], values[:half]))
    return values[0]


def build(record: dict) -> tuple[Net, dict]:
    """The net of a chip, and {what: literal}: ('out', name, bit) and ('next', register, bit). Its inputs are (name, bit)."""
    net, done, trees = Net(), {}, {}

    def adder(a, b, carry):
        out = []
        for x, y in zip(a, b):
            half = net.differ(x, y)
            out.append(net.differ(half, carry))
            carry = net.either(net.both(x, y), net.both(half, carry))
        return out, carry

    def many(literals, two):
        literals = list(literals)
        while len(literals) > 1:
            literals = [two(literals[k], literals[k + 1]) if k + 1 < len(literals) else literals[k] for k in range(0, len(literals), 2)]
        return literals[0]

    def value(name):
        if name in done:
            return done[name]
        if name in record['signals']:
            done[name] = bits(record['signals'][name]['is'])
        else:
            w = record['inputs'].get(name) or record['registers'][name]['bits']
            done[name] = [net.input((name, k)) for k in range(w)]
        return done[name]

    def bits(n) -> list:
        key = id(n)
        if key not in trees:
            trees[key] = _bits(n), n  # n is kept, so that its id stays its own
        return trees[key][0]

    def _bits(n) -> list:
        chain = []
        while n[0] == 'if' and id(n) not in trees:
            chain.append((n[2], n[3]))
            n = n[4]
        if chain:
            if table := _table(chain):
                what, ways = table
                rest = bits(n)
                return [_choose(net, bits(what), [bits(ways[k])[b] if k in ways else rest[b] for k in range(1 << what[1])]) for b in range(len(rest))]
            out = bits(n)
            for on, way in reversed(chain):
                on = bits(on)[0]
                out = [net.pick(on, x, y) for x, y in zip(bits(way), out)]
            return out
        op, w, *args = n
        if op == 'n':
            return [args[0] >> k & 1 for k in range(w)]
        if op == 'v':
            return value(args[0])
        if op == 'join':
            return [b for a in reversed(args) for b in bits(a)]
        a = bits(args[0])
        if op == 'part':
            return a[args[1]:args[1] + w]
        if op == 'wide':
            return a + [0] * (w - len(a))
        if op == 'not':
            return [x ^ 1 for x in a]
        if op == 'any':
            return [many(a, net.either)]
        if op == 'all':
            return [many(a, net.both)]
        if op == 'odd':
            return [many(a, net.differ)]
        b = bits(args[1])
        if op in ('and', 'or', 'xor'):
            return [{'and': net.both, 'or': net.either, 'xor': net.differ}[op](x, y) for x, y in zip(a, b)]
        if op == 'add':
            # a + b + one bit is one adder with the bit as its first carry
            for p, q, r in ((args[0], a, b), (args[1], b, a)):
                if p[0] == 'add' and all(x == 0 for x in r[1:]):
                    return adder(bits(p[2]), bits(p[3]), r[0])[0]
            return adder(a, b, 0)[0]
        if op == 'sub':
            return adder(a, [x ^ 1 for x in b], 1)[0]
        if op == 'lt':
            return [adder(a, [x ^ 1 for x in b], 1)[1] ^ 1]
        if op == 'eq':
            return [many([net.differ(x, y) ^ 1 for x, y in zip(a, b)], net.both)]
        if op in ('shl', 'shr'):
            for k, on in enumerate(b):
                by = 1 << k
                if by >= w:
                    a = [net.both(on ^ 1, x) for x in a]
                elif op == 'shl':
                    a = [net.pick(on, a[i - by] if i >= by else 0, a[i]) for i in range(w)]
                else:
                    a = [net.pick(on, a[i + by] if i + by < w else 0, a[i]) for i in range(w)]
            return a
        assert op == 'mul'
        rows = [[0] * k + [net.both(x, y) for x in a] + [0] * (w - len(a) - k) for k, y in enumerate(b)]
        while len(rows) > 2:  # three rows become two, without a carry running through
            x, y, z, *rest = rows
            half = [net.differ(p, q) for p, q in zip(x, y)]
            rows = [*rest, [net.differ(p, q) for p, q in zip(half, z)], [0, *(net.either(net.both(p, q), net.both(h, r)) for p, q, h, r in zip(x, y, half, z))][:w]]
        return adder(rows[0], rows[1], 0)[0] if len(rows) == 2 else rows[0]
    wanted = {}
    for name, o in record['outputs'].items():
        for k, x in enumerate(bits(o['is'])):
            wanted['out', name, k] = x
    if record['registers']:
        again = net.input(('reset', 0))
        for name, r in record['registers'].items():
            for k, x in enumerate(bits(r['next'])):
                wanted['next', name, k] = net.either(again, x) if r['start'] >> k & 1 else net.both(again ^ 1, x)
    return net, wanted


def _spread(table: int, own: tuple, wide: tuple) -> int:
    """The table of a function of the leaves ``own`` as one of the leaves ``wide``."""
    if own == wide:
        return table
    at = [wide.index(x) for x in own]
    out = 0
    for case in range(1 << len(wide)):
        if table >> sum((case >> p & 1) << k for k, p in enumerate(at)) & 1:
            out |= 1 << case
    return out


def _cuts(net: Net, used: list) -> list:
    """For each node its cones: (leaves, table)."""
    out: list = [[((), 0)]]
    cache: dict = {}

    def spread(table, own, wide):
        key = table, tuple(wide.index(x) for x in own), len(wide)
        if key not in cache:
            cache[key] = _spread(table, own, wide)
        return cache[key]
    for n in range(1, len(net.ands)):
        if net.ands[n] is None:
            out.append([((n,), 0b10)])
            continue
        if not used[n]:
            out.append([])
            continue
        a, b = net.ands[n]
        found: dict = {}
        for la, ta in out[a >> 1]:
            for lb, tb in out[b >> 1]:
                leaves = tuple(sorted({*la, *lb}))
                if len(leaves) > 4 or leaves in found:
                    continue
                ones = (1 << (1 << len(leaves))) - 1
                x, y = spread(ta, la, leaves), spread(tb, lb, leaves)
                found[leaves] = (x ^ ones if a & 1 else x) & (y ^ ones if b & 1 else y)
        # A cone inside another one with the same end makes that one needless.
        kept: list = []
        for leaves in sorted(found, key=lambda s: (len(s), -sum(s))):
            if len(kept) < CUTS and not any(set(k) <= set(leaves) for k, _ in kept):
                kept.append((leaves, found[leaves]))
        out.append([*kept, ((n,), 0b10)])
    return out


def cover(net: Net, wanted: dict) -> tuple[list, dict]:
    """(cells, {what: signal}): the cells as (cell, [the signal on each input], the signal that comes out). A signal is a literal; 0 and 1 are the numbers."""
    size, match = len(net.ands), library.matches()
    used = [False] * size
    stack = [x >> 1 for x in wanted.values()]
    while stack:
        n = stack.pop()
        if not used[n]:
            used[n] = True
            if net.ands[n]:
                stack += [x >> 1 for x in net.ands[n]]
    cuts = _cuts(net, used)
    ways: list = [None] * size
    for n in range(1, size):  # what every node could be, for both of its values
        if not used[n] or net.ands[n] is None:
            continue
        ways[n] = [], []
        for leaves, table in cuts[n][:-1]:
            k = len(leaves)
            if not k:
                continue
            ones = (1 << (1 << k)) - 1
            for phase in (0, 1):
                for cost, cell, order, flipped in match[k].get(table ^ (ones if phase else 0), ()):
                    ways[n][phase].append((cost, cell, tuple(2 * leaves[p] + (flipped >> p & 1) for p in order)))
    turn = library.sites('inv_1')
    users = [0] * (2 * size)
    for n in range(1, size):
        if used[n] and net.ands[n]:
            for x in net.ands[n]:
                users[x] += 1
    for x in wanted.values():
        users[x] += 1
    chosen: dict = {}
    for _ in range(ROUNDS):
        cost, choice = [0.0] * (2 * size), [None] * (2 * size)
        for n in range(1, size):
            if not used[n]:
                continue
            if net.ands[n] is None:
                cost[2 * n], cost[2 * n + 1], choice[2 * n + 1] = 0.0, turn / max(1, users[2 * n + 1]), 'turn'
                continue
            total = [1e18, 1e18]
            for phase in (0, 1):
                for sites, cell, on in ways[n][phase]:
                    c = sites + 0.01 * len(on)
                    for x in on:
                        c += cost[x]
                    if c < total[phase]:
                        total[phase], choice[2 * n + phase] = c, (cell, on)
            for phase in (0, 1):  # or the other value and an inverter
                if total[1 - phase] + turn < total[phase]:
                    total[phase], choice[2 * n + phase] = total[1 - phase] + turn, 'turn'
            cost[2 * n], cost[2 * n + 1] = (total[p] / max(1, users[2 * n + p]) for p in (0, 1))
        now, count, stack = {}, [0] * (2 * size), [x for x in wanted.values() if x > 1]
        for x in stack:
            count[x] += 1
        while stack:
            x = stack.pop()
            if x in now or choice[x] is None:
                continue
            now[x] = ('inv_1', (x ^ 1,)) if choice[x] == 'turn' else choice[x]
            for y in now[x][1]:
                count[y] += 1
                stack.append(y)
        users = [(a + 2 * b) / 3 for a, b in zip(users, count)]
        area = sum(library.sites(c) for c, _ in now.values())
        if not chosen or area < chosen['area']:
            chosen = {'area': area, 'cells': now}
    return [(cell, list(on), x) for x, (cell, on) in chosen['cells'].items()], dict(wanted)


def netlist(record: dict) -> dict:
    """{cells: {name: {cell, pins: {pin: net}}}, ports: {name: input or output}}. Nets are named: a port or a register by its own name, the others n1, n2, ..."""
    net, wanted = build(record)
    covered, ends = cover(net, wanted)
    bit = lambda name, k, w: name if w == 1 else f'{name}[{k}]'
    width = {**record['inputs'], **{n: r['bits'] for n, r in record['registers'].items()}, **{n: o['bits'] for n, o in record['outputs'].items()}}
    ports = {bit(n, k, w): 'input' for n, w in record['inputs'].items() for k in range(w)}
    ports.update({bit(n, k, o['bits']): 'output' for n, o in record['outputs'].items() for k in range(o['bits'])})
    if record['clock']:
        ports = {record['clock']['name']: 'input', **ports}
    called: dict = {}  # literal -> net
    for (name, k), x in net.inputs.items():
        called[x] = bit(name, k, width[name]) if name in record['inputs'] else f'{bit(name, k, width[name])}.q' if bit(name, k, width[name]) in ports else bit(name, k, width[name])
    cells: dict = {}

    def add(kind, cell, pins):
        name = f'{kind}{sum(1 for c in cells if c.startswith(kind)) + 1}'
        cells[name] = {'cell': cell, 'pins': pins}
    direct = {}
    for what, x in ends.items():  # an output that a gate drives gives that net its name
        if what[0] == 'out' and x > 1 and x not in called and x not in direct:
            direct[x] = bit(what[1], what[2], width[what[1]])
    made = {x: direct.get(x) or f'n{k}' for k, (_, _, x) in enumerate(covered, 1)}
    called.update(made)
    constant: dict = {}

    def signal(x):
        if x > 1:
            return called[x]
        if x not in constant:
            constant[x] = 'one' if x else 'zero'
            if not any(c['cell'] == 'conb_1' for c in cells.values()):
                add('t', 'conb_1', {})
            next(c for c in cells.values() if c['cell'] == 'conb_1')['pins']['HI' if x else 'LO'] = constant[x]
        return constant[x]
    gates = [(cell, dict(zip(library.inputs(cell), (called[y] for y in on))) | {library.outputs(cell)[0]: called[x]}) for cell, on, x in covered]
    for k, (cell, pins) in enumerate(gates, 1):
        cells[f'g{k}'] = {'cell': cell, 'pins': pins}
    for (kind, name, k), x in ends.items():
        if kind == 'next':
            w = width[name]
            q = called.get(net.inputs.get((name, k)))
            if q is None:  # a register that nobody reads is still there for whoever looks into the chip
                q = f'{bit(name, k, w)}.q' if bit(name, k, w) in ports else bit(name, k, w)
            cells[f'r_{name}_{k}'] = {'cell': 'dfxtp_1', 'pins': {'CLK': record['clock']['name'], 'D': signal(x), 'Q': q}}
    for (kind, name, k), x in ends.items():
        out = bit(name, k, width[name])
        if kind == 'out' and direct.get(x) != out:
            add('b', 'buf_1', {'A': signal(x), 'X': out})
    # Registers that nothing depends on are left out, and what only they needed.
    while True:
        read = {n for c in cells.values() for p, n in c['pins'].items() if p in library.inputs(c['cell'])} | {p for p, d in ports.items() if d == 'output'}
        idle = [n for n, c in cells.items() if not any(c['pins'].get(p) in read for p in library.outputs(c['cell']))]
        if not idle:
            break
        for n in idle:
            del cells[n]
    return {'cells': cells, 'ports': ports}


# ------------------------------------------------------------------ do the gates do the same?

def order(cells: dict) -> list:
    """The cells between registers in the order in which their values follow from each other."""
    drives = {c['pins'][p]: n for n, c in cells.items() if not registers(c) for p in library.outputs(c['cell']) if p in c['pins']}
    out, state = [], {}
    for first in cells:
        stack = [(first, False)]
        while stack:
            n, back = stack.pop()
            if registers(cells[n]) or state.get(n) == 2:
                continue
            if back:
                state[n] = 2
                out.append(n)
                continue
            if state.get(n) == 1:
                raise ValueError(f'the gates go in a circle at {n}')
            state[n] = 1
            stack.append((n, True))
            for p in library.inputs(cells[n]['cell']):
                before = drives.get(cells[n]['pins'][p])
                if before and state.get(before) != 2:
                    stack.append((before, False))
    return out


def registers(cell: dict) -> bool:
    return cell['cell'].startswith('dfxtp')


def run(cells: dict, known: dict, ones: int, turns: list) -> dict:
    """The value of every net from those of the inputs and registers, many cases at once."""
    values = dict(known)
    for n in turns:
        c = cells[n]
        on = [values[c['pins'][p]] for p in library.inputs(c['cell'])]
        for p in library.outputs(c['cell']):
            if p in c['pins']:
                values[c['pins'][p]] = library.formula(c['cell'], p)(on, ones)
    return values


def same(record: dict, made: dict, cases: int = 512, seed: int = 1) -> dict:
    """Whether the gates give the same outputs and the same next registers as the formulas, for random values and the corners. {passed, says}"""
    from .meaning import Machine
    wander, m, cells = random.Random(seed), Machine(record), made['cells']
    states = {n: r['bits'] for n, r in record['registers'].items()}
    inputs = dict(record['inputs'])
    held = {n[2:].rpartition('_')[::2]: c['pins']['Q'] for n, c in cells.items() if registers(c)}
    known: dict = {}
    wants: list = []
    for case in range(cases):
        choose = (lambda w: 0) if case == 0 else (lambda w: (1 << w) - 1) if case == 1 else (lambda w: wander.choice((0, 1, (1 << w) - 1, 1 << wander.randrange(w)))) if case % 4 == 2 else (
            lambda w: wander.getrandbits(w))
        now, put = {n: choose(w) for n, w in states.items()}, {n: choose(w) for n, w in inputs.items()}
        if 'reset' in put and states:
            put['reset'] = int(case % 16 == 5)
        m.registers = now
        m.put(**put)
        wants.append(({n: m.value(n) for n in record['outputs']}, m.after() if states else {}))
        for n, v in {**put, **now}.items():
            for k in range((inputs.get(n) or states[n])):
                net = (n if inputs[n] == 1 else f'{n}[{k}]') if n in inputs else held.get((n, str(k)))
                if net is not None:
                    known[net] = known.get(net, 0) | (v >> k & 1) << case
    ones = (1 << cases) - 1
    if record['clock']:
        known[record['clock']['name']] = 0
    values = run(cells, known, ones, order(cells))
    for n, o in record['outputs'].items():
        for k in range(o['bits']):
            got = values[n if o['bits'] == 1 else f'{n}[{k}]']
            for case, (want, _) in enumerate(wants):
                if got >> case & 1 != want[n] >> k & 1:
                    return {'passed': False, 'says': f'bit {k} of {n} differs in case {case}'}
    for (n, k) in held:
        got = values[cells[f'r_{n}_{k}']['pins']['D']]
        for case, (_, want) in enumerate(wants):
            if got >> case & 1 != want[n] >> int(k) & 1:
                return {'passed': False, 'says': f'bit {k} of the register {n} differs in case {case}'}
    return {'passed': True, 'says': f'{cases} cases'}
