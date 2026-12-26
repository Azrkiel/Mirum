"""Runs the Basic that SolidWorks macros are written in, as far as Mirum's own macros use it.

SolidWorks is not on the computers that run these tests, and nothing else runs a macro. So this is a small interpreter,
strict where Visual Basic is strict: every name must be declared, objects need ``Set``, plain values must not have it,
and a call must have the right number of arguments. Anything it does not know is an error, never a guess.
"""
from __future__ import annotations

import math
import re

WORDS = re.compile(r'''\s*(?:(?P<text>"(?:[^"]|"")*")|(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\#?
    |(?P<name>[A-Za-z][A-Za-z0-9_]*)|(?P<sign><>|<=|>=|:=|[-+*/&=<>(),.\#:]))''', re.X)
KEYWORDS = {'sub', 'function', 'end', 'dim', 'redim', 'set', 'if', 'then', 'else', 'elseif', 'for', 'next', 'to', 'step', 'do',
            'while', 'loop', 'exit', 'on', 'error', 'goto', 'resume', 'as', 'byval', 'byref', 'and', 'or', 'not', 'is',
            'nothing', 'true', 'false', 'preserve', 'open', 'print', 'close', 'option', 'explicit', 'const', 'call', 'mod',
            'string', 'double', 'long', 'boolean', 'object', 'variant', 'integer', 'single', 'date', 'let', 'get', 'new',
            'private', 'public', 'static', 'select', 'case', 'with', 'like', 'type', 'enum', 'each', 'in', 'stop', 'return',
            'erase', 'input', 'write', 'line', 'seek', 'lock', 'unlock', 'put', 'property', 'event', 'optional', 'xor', 'eqv',
            'imp', 'empty', 'null', 'me', 'gosub', 'until', 'wend', 'rem', 'declare', 'implements', 'friend', 'global'}
LONGEST_LINE, LONGEST_NAME = 1023, 255


class BasicError(Exception):
    """What Visual Basic would refuse to compile, or stop at while it runs."""

    def __init__(self, message, number=0):
        super().__init__(message)
        self.number = number


class Array:
    def __init__(self, top=None, kind='variant'):
        self.kind = kind
        self.items = None if top is None else [_blank(kind) for _ in range(top + 1)]

    def copy(self):
        made = Array(None, self.kind)
        made.items = None if self.items is None else list(self.items)
        return made

    def at(self, k):
        k = _long(k)
        if self.items is None or not 0 <= k < len(self.items):
            raise BasicError('Subscript out of range', 9)
        return k


class _Empty:
    pass


EMPTY = _Empty()


class Cell:
    def __init__(self, kind, value):
        self.kind, self.value = kind, value


class _Leave(Exception):
    pass


def _blank(kind):
    return {'string': '', 'double': 0.0, 'long': 0, 'boolean': False, 'object': None, 'variant': EMPTY}[kind]


def _long(value):
    if isinstance(value, (str, Array)) or value is None or value is EMPTY:
        raise BasicError('Type mismatch', 13)
    if abs(value) >= 2**31:
        raise BasicError('Overflow', 6)
    return int(-value if value is True else round(value))


def _plain(value):
    return isinstance(value, (int, float, str, bool, Array)) or value is EMPTY


def _fit(kind, value):
    """``value`` as a variable of ``kind`` would hold it."""
    if isinstance(value, Array):
        if kind != 'variant':
            raise BasicError('Type mismatch', 13)
        return value.copy()
    if kind == 'object':
        if value is not None and _plain(value):
            raise BasicError('Object required', 424)
        return value
    if kind == 'variant':
        return value
    if not _plain(value):
        raise BasicError('Object variable or With block variable not set' if value is None else 'Type mismatch', 91)
    if kind == 'string':
        return _string(value)
    if isinstance(value, str) or value is EMPTY:
        if value is EMPTY:
            return _blank(kind)
        raise BasicError('Type mismatch', 13)
    if kind == 'boolean':
        return bool(value)
    return _long(value) if kind == 'long' else float(-value if value is True else value)


def _string(value):
    if value is EMPTY:
        return ''
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value == int(value) and abs(value) < 1e15 else f'{value:.15g}'
    if isinstance(value, (int, str)):
        return str(value)
    raise BasicError('Type mismatch', 13)


def _given(value):
    """What a method of the pretend program gave back, as Basic sees it."""
    if isinstance(value, (list, tuple)):
        made = Array()
        made.items = [_given(v) for v in value]
        return made
    return value.item() if hasattr(value, 'item') else value  # a numpy number


def _handed(value):
    if isinstance(value, Array):
        return [_handed(v) for v in value.items]
    return None if value is EMPTY else value


class Procedure:
    def __init__(self, name, params, kind, line):
        self.name, self.params, self.kind, self.line, self.body, self.labels = name, params, kind, line, [], {}


class Program:
    """``Program(text).run(application)``. ``said`` holds the message boxes and ``files`` what was written."""

    def __init__(self, text: str):
        self.procedures: dict = {}
        self.fixed: dict = {}
        self.said: list = []
        self.files: dict = {}
        self._read(text)

    # ---------------------------------------------------------- reading

    @staticmethod
    def _tokens(line, at):
        out, k = [], 0
        while k < len(line):
            if not line[k:].strip() or line[k:].lstrip().startswith("'"):
                break
            m = WORDS.match(line, k)
            if not m:
                raise BasicError(f'line {at}: cannot read {line[k:]!r}')
            if m['text'] is not None:
                out.append(('text', m['text'][1:-1].replace('""', '"')))
            elif m['number'] is not None:
                value = float(m['number'])
                out.append(('number', int(value) if m['number'].isdecimal() and value < 2**31 else value))
            elif m['name'] is not None:
                spaced = m.end() < len(line) and line[m.end()] == ' '
                out.append(('name', m['name'], spaced))
            else:
                out.append(('sign', m['sign']))
            k = m.end()
        return out

    def _read(self, text):
        now, explicit = None, False
        for at, line in enumerate(text.splitlines(), 1):
            if len(line) > LONGEST_LINE:
                raise BasicError(f'line {at} is too long')
            if not line.isascii():
                raise BasicError(f'line {at} is not plain text')
            t = _Tokens(self._tokens(line, at), at)
            if not t.items:
                continue
            word = t.word()
            if word == 'option':
                explicit = t.words(2) == ['option', 'explicit']
            elif word in ('sub', 'function'):
                if now is not None:
                    raise BasicError(f'line {at}: {word} inside another')
                t.take()
                name = t.name()
                params = self._params(t)
                kind = None
                if word == 'function':
                    t.expect('as')
                    kind = t.take()[1].lower()
                if name.lower() in self.procedures or name.lower() in self.fixed:
                    raise BasicError(f'line {at}: ambiguous name {name}')
                now = self.procedures[name.lower()] = Procedure(name, params, kind, at)
            elif word == 'end' and t.words(2)[1:] in (['sub'], ['function']):
                if (now.kind is None) != (t.words(2)[1] == 'sub'):
                    raise BasicError(f'line {at}: the wrong End')
                now.body = _blocks(now.body)
                now = None
            elif now is None:
                if word != 'dim':
                    raise BasicError(f'line {at}: outside of a Sub')
                name, kind, top, dynamic = self._dim(t)
                if name in self.fixed:
                    raise BasicError(f'line {at}: {name} is declared twice')
                self.fixed[name] = Cell(kind, Array(top, kind) if dynamic or top is not None else _blank(kind))
            else:
                now.body.append(t)
            if word in ('option', 'sub', 'function', 'dim', 'end'):
                pass
        if not explicit or now is not None:
            raise BasicError('no Option Explicit, or a Sub that does not end')
        for p in self.procedures.values():
            if p.name.lower() in self.fixed:
                raise BasicError(f'ambiguous name {p.name}')

    @staticmethod
    def _params(t):
        params = []
        t.expect('(')
        while t.peek() != ')':
            how = t.take()[1].lower()
            if how not in ('byval', 'byref'):
                raise BasicError(f'line {t.at}: say ByVal or ByRef')
            name, array = t.name(), False
            if t.peek() == '(':
                t.take()
                t.expect(')')
                array = True
            t.expect('as')
            params.append((name.lower(), how, t.take()[1].lower(), array))
            if t.peek() == ',':
                t.take()
        t.take()
        return params

    @staticmethod
    def _dim(t):
        t.expect('dim')
        name, top, dynamic = t.name().lower(), None, False
        if t.peek() == '(':
            t.take()
            if t.peek() == ')':
                dynamic = True
            else:
                top = t.take()[1]
            t.expect(')')
        t.expect('as')
        kind = t.take()[1].lower()
        if kind not in ('string', 'double', 'long', 'boolean', 'object', 'variant') or t.items[t.k:]:
            raise BasicError(f'line {t.at}: cannot declare that')
        return name, kind, top, dynamic

    # ---------------------------------------------------------- running

    def run(self, application):
        """Runs the last Sub that takes nothing, which is what SolidWorks does."""
        self.application = application
        plain = [p for p in self.procedures.values() if p.kind is None and not p.params]
        if [p.name for p in plain] != ['main'] or list(self.procedures.values())[-1] is not plain[0]:
            raise BasicError('main has to be the only Sub without arguments, and the last one')
        self.call(plain[0], [])

    def call(self, p, args):
        if len(args) != len(p.params):
            raise BasicError(f'{p.name}: wrong number of arguments', 450)
        here = {}
        for (name, how, kind, array), arg in zip(p.params, args):
            if how == 'byref':
                if not isinstance(arg, Cell) or arg.kind != kind or isinstance(arg.value, Array) != array:
                    raise BasicError(f'{p.name}: ByRef argument type mismatch')
                here[name] = arg
            else:
                here[name] = Cell(kind, _fit(kind, arg.value if isinstance(arg, Cell) else arg))
        if p.kind:
            here[p.name.lower()] = Cell(p.kind, _blank(p.kind))
        frame = _Frame(self, p, here)
        frame.go()
        return here[p.name.lower()].value if p.kind else None


class _Tokens:
    def __init__(self, items, at):
        self.items, self.at, self.k = items, at, 0

    def word(self):
        return self.items[self.k][1].lower() if self.k < len(self.items) and self.items[self.k][0] == 'name' else None

    def words(self, n):
        return [str(i[1]).lower() for i in self.items[:n]]

    def peek(self):
        if self.k >= len(self.items):
            return None
        kind, value = self.items[self.k][:2]
        return value.lower() if kind == 'name' else value if kind == 'sign' else (kind,)

    def take(self):
        if self.k >= len(self.items):
            raise BasicError(f'line {self.at}: something is missing')
        self.k += 1
        return self.items[self.k - 1]

    def expect(self, what):
        if self.peek() != what:
            raise BasicError(f'line {self.at}: expected {what}, found {self.peek()}')
        self.k += 1

    def name(self):
        kind, value = self.take()[:2]
        if kind != 'name' or value.lower() in KEYWORDS or len(value) > LONGEST_NAME:
            raise BasicError(f'line {self.at}: {value!r} cannot be a name')
        return value

    def fresh(self):
        return _Tokens(self.items, self.at)


def _blocks(lines):
    """Nested ('if', [(test, body)]), ('for', ...), ('do', ...) and ('line', tokens)."""
    out, stack = [], []
    top = out
    for t in lines:
        w = t.words(2)
        last = str(t.items[-1][1]).lower() if t.items[-1][0] == 'name' else None
        if w[0] == 'if' and last == 'then':
            arms = [(_Tokens(t.items[1:-1], t.at), [])]
            top.append(('if', arms))
            stack.append((top, 'if', arms))
            top = arms[-1][1]
        elif w[0] == 'elseif' or w == ['else']:
            if not stack or stack[-1][1] != 'if':
                raise BasicError(f'line {t.at}: Else without If')
            arms = stack[-1][2]
            arms.append((_Tokens(t.items[1:-1], t.at) if w[0] == 'elseif' else None, []))
            top = arms[-1][1]
        elif w[0] in ('for', 'do'):
            body = []
            top.append((w[0], t, body))
            stack.append((top, w[0], t))
            top = body
        elif w[0] in ('next', 'loop') or w == ['end', 'if']:
            want = {'next': 'for', 'loop': 'do', 'end': 'if'}[w[0]]
            if not stack or stack[-1][1] != want or (want == 'for' and w[1] != stack[-1][2].words(2)[1]):
                raise BasicError(f'line {t.at}: {w} closes nothing')
            top = stack.pop()[0]
        else:
            top.append(('line', t))
    if stack:
        raise BasicError(f'a {stack[-1][1]} is not closed')
    return out


class _Frame:
    def __init__(self, program, procedure, here):
        self.program, self.procedure, self.here = program, procedure, here
        self.resume, self.catch = False, None

    def go(self):
        body = self.procedure.body
        k = 0
        while k < len(body):
            try:
                self.block(body[k:k + 1], top=True)
                k += 1
            except _Leave as leave:
                if leave.args[0] in ('sub', 'function'):
                    return
                raise BasicError('Exit outside of a loop') from None
            except BasicError as error:
                if self.catch is None:
                    raise
                label, self.catch = self.catch, None
                self.program.error = str(error)
                k = next(i for i, b in enumerate(body) if b[0] == 'line' and b[1].words(2) == [label, ':']) + 1

    def block(self, body, top=False):
        for b in body:
            if not self.resume:
                self.one(b)
                continue
            try:
                self.one(b)
            except BasicError:
                pass

    def one(self, b):
        try:
            if b[0] == 'line':
                self.line(b[1].fresh())
            elif b[0] == 'if':
                for test, inner in b[1]:
                    if test is None or self.test(test.fresh()):
                        self.block(inner)
                        break
            elif b[0] == 'for':
                self.loop(b)
            else:
                t = b[1]
                if t.words(2) != ['do', 'while']:
                    raise BasicError('only Do While')
                while self.test(_Tokens(t.items[2:], t.at)):
                    try:
                        self.block(b[2])
                    except _Leave as leave:
                        if leave.args[0] != 'do':
                            raise
                        break
        except BasicError as error:
            if not getattr(error, 'placed', False) and b[0] == 'line':
                error.placed = True
                error.args = (f'{error.args[0]} (line {b[1].at} in {self.procedure.name})',)
            raise

    def loop(self, b):
        t = b[1].fresh()
        t.take()
        cell = self.cell(t.name(), t)
        t.expect('=')
        start = self.value(t)
        t.expect('to')
        end, step = self.value(t), 1
        if t.peek() == 'step':
            t.take()
            step = self.value(t)
        self.finished(t)
        cell.value = _fit(cell.kind, start)
        while cell.value <= end if step > 0 else cell.value >= end:
            try:
                self.block(b[2])
            except _Leave as leave:
                if leave.args[0] != 'for':
                    raise
                break
            cell.value += step

    @staticmethod
    def finished(t):
        if t.k < len(t.items):
            raise BasicError(f'line {t.at}: did not expect {t.items[t.k:]}')

    def test(self, t):
        value = self.value(t)
        self.finished(t)
        return _fit('boolean', value)

    def cell(self, name, t=None):
        name = name.lower()
        found = self.here.get(name) or self.program.fixed.get(name)
        if found is None:
            raise BasicError(f'Variable not defined: {name}', 500)
        return found

    def line(self, t):
        w = t.words(4)
        if w[0] == 'dim':
            name, kind, top, dynamic = Program._dim(t)
            if name in self.here:
                raise BasicError(f'{name} is declared twice')
            self.here[name] = Cell(kind, Array(top, kind) if dynamic or top is not None else _blank(kind))
        elif w[0] == 'redim':
            t.take()
            keep = t.peek() == 'preserve'
            if keep:
                t.take()
            array = self.cell(t.name()).value
            t.expect('(')
            top = _long(self.value(t))
            t.expect(')')
            self.finished(t)
            if not isinstance(array, Array):
                raise BasicError('Type mismatch', 13)
            fresh = [_blank(array.kind) for _ in range(top + 1)]
            if keep and array.items:
                fresh[:min(len(array.items), top + 1)] = array.items[:top + 1]
            array.items = fresh
        elif w[0] == 'exit':
            raise _Leave(w[1])
        elif w[0] == 'on':
            if w == ['on', 'error', 'resume', 'next']:
                self.resume, self.catch = True, None
            elif w[:3] == ['on', 'error', 'goto']:
                self.resume, self.catch = False, None if w[3] == '0' else w[3]
            else:
                raise BasicError('cannot read On Error')
        elif w[0] == 'if':
            t.take()
            test = _fit('boolean', self.value(t))
            t.expect('then')
            if test:
                self.line(_Tokens(t.items[t.k:], t.at))
        elif w[0] == 'set':
            t.take()
            self.assign(t, objects=True)
        elif w[0] == 'msgbox':
            t.take()
            self.program.said.append(_string(self.value(t)))
            self.finished(t)
        elif w[0] in ('open', 'print', 'close'):
            self.file(t, w[0])
        elif len(t.items) == 2 and w[1] == ':':
            pass
        else:
            depth, equals = 0, False
            for k, item in enumerate(t.items):
                if item[0] == 'sign' and item[1] in '()':
                    depth += 1 if item[1] == '(' else -1
                elif depth == 0 and item[:2] == ('sign', '='):
                    equals = True
                    break
                elif depth == 0 and k and item[0] in ('name', 'text', 'number') and t.items[k - 1][:2] != ('sign', '.'):
                    break  # "Call argument ...", where a later = compares
            if equals:
                self.assign(t, objects=False)
            else:
                self.statement(t)

    def file(self, t, word):
        t.take()
        files = self.program.files
        if word == 'open':
            path = self.value(t)
            for part in ('for', 'output', 'as'):
                t.expect(part)
            files[path] = []
            self.program.open = path
        t.expect('#')
        if t.take()[1] != 1:
            raise BasicError('file 1 only')
        if word == 'print':
            t.expect(',')
            files[self.program.open].append(_string(self.value(t)))
        self.finished(t)

    def assign(self, t, objects):
        """``place = value``."""
        name = t.name()
        cell = self.cell(name)
        reads = [('cell', cell)]
        while t.peek() in ('(', '.'):
            if t.take()[1] == '(':
                k = self.value(t)
                t.expect(')')
                held = self._get(reads[-1])
                if not isinstance(held, Array):
                    raise BasicError('Expected array', 13)
                reads.append(('item', held, held.at(k)))
            else:
                member = t.take()[1]
                if t.peek() == '(':
                    args = self.arguments(t, True)
                    reads.append(('value', _member(self._get(reads[-1]), member, args)))
                else:
                    reads.append(('member', self._get(reads[-1]), member))
        t.expect('=')
        value = self.value(t)
        self.finished(t)
        if objects:
            if value is not None and _plain(value):
                raise BasicError('Object required', 424)
        elif not _plain(value):
            raise BasicError('Object variable or With block variable not set' if value is None else
                             'This object needs Set', 91)
        where = reads[-1]
        if where[0] == 'cell':
            if isinstance(where[1].value, Array) and where[1].kind != 'variant':
                raise BasicError('Cannot assign to array')
            if objects and where[1].kind not in ('object', 'variant'):
                raise BasicError('Object required', 424)
            where[1].value = value if objects else _fit(where[1].kind, value)
        elif where[0] == 'item':
            if objects and where[1].kind not in ('object', 'variant'):
                raise BasicError('Object required', 424)
            where[1].items[where[2]] = value if objects else _fit(where[1].kind, value)
        elif where[0] == 'member' and where[1] is not None:
            try:
                if where[2] not in where[1].writable:
                    raise AttributeError
                setattr(where[1], where[2], _handed(value))
            except AttributeError:
                raise BasicError(f"Object doesn't support this property: {where[2]}", 438) from None
        else:
            raise BasicError('Object variable or With block variable not set', 91)

    @staticmethod
    def _get(read):
        if read[0] == 'cell':
            return read[1].value
        if read[0] == 'item':
            return read[1].items[read[2]]
        return read[1] if read[0] == 'value' else _member(read[1], read[2], [])

    def statement(self, t):
        """A call on a line of its own: ``Name a, b`` or ``Thing.Member a, b``."""
        name = t.name()
        if t.peek() == '.':
            held = self.reach(self.cell(name).value, t, until_call=True)
            if held is None:
                return
            thing, member = held
            _member(thing, member, [a.value if isinstance(a, Cell) else a for a in self.arguments(t, False)], call=True)
            return
        found = self.program.procedures.get(name.lower())
        if found is None:
            raise BasicError(f'Sub or Function not defined: {name}', 35)
        self.program.call(found, self.arguments(t, False, found))

    def reach(self, held, t, until_call):
        """Follows ``.a.b(1)``. On a line of its own the last member is a call without brackets."""
        while t.peek() in ('.', '('):
            if t.take()[1] == '(':
                k = self.value(t)
                t.expect(')')
                if not isinstance(held, Array):
                    raise BasicError('Type mismatch', 13)
                held = held.items[held.at(k)]
                continue
            member = t.take()[1]
            if t.peek() == '(' and not (until_call and t.items[t.k - 1][2]):
                held = _member(held, member, [a.value if isinstance(a, Cell) else a for a in self.arguments(t, True)], call=True)
            elif until_call and t.peek() != '.':
                return held, member
            else:
                held = _member(held, member, [])
        return None if until_call else held

    def arguments(self, t, brackets, procedure=None):
        out = []
        if brackets:
            t.expect('(')
            if t.peek() == ')':
                t.take()
                return out
        elif t.k >= len(t.items):
            return out
        while True:
            byref = procedure is not None and len(out) < len(procedure.params) and procedure.params[len(out)][1] == 'byref'
            if byref:
                out.append(self.cell(t.name()))
            else:
                out.append(self.value(t))
            if t.peek() == ',':
                t.take()
                continue
            if brackets:
                t.expect(')')
            else:
                self.finished(t)
            return out

    # ---------------------------------------------------------- values, loosest first

    def value(self, t):
        left = self.both(t)
        while t.peek() == 'or':
            t.take()
            right = self.both(t)
            left = bool(_fit('boolean', left)) | bool(_fit('boolean', right))
        return left

    def both(self, t):
        left = self.negated(t)
        while t.peek() == 'and':
            t.take()
            right = self.negated(t)  # Basic works out both sides
            left = bool(_fit('boolean', left)) & bool(_fit('boolean', right))
        return left

    def negated(self, t):
        if t.peek() == 'not':
            t.take()
            return not _fit('boolean', self.negated(t))
        return self.compared(t)

    def compared(self, t):
        left = self.joined(t)
        while t.peek() in ('=', '<>', '<', '>', '<=', '>=', 'is'):
            sign = t.take()[1].lower()
            right = self.joined(t)
            if sign == 'is':
                if (left is not None and _plain(left)) or (right is not None and _plain(right)):
                    raise BasicError('Object required', 424)
                left = left is right
                continue
            if not _plain(left) or not _plain(right) or isinstance(left, str) != isinstance(right, str):
                raise BasicError('Type mismatch', 13)
            left = {'=': left == right, '<>': left != right, '<': left < right, '>': left > right, '<=': left <= right,
                    '>=': left >= right}[sign]
        return left

    def joined(self, t):
        left = self.summed(t)
        while t.peek() == '&':
            t.take()
            left = _string(left) + _string(self.summed(t))
        return left

    def summed(self, t):
        left = self.multiplied(t)
        while t.peek() in ('+', '-'):
            sign, right = t.take()[1], None
            right = self.multiplied(t)
            left, right = _number(left), _number(right)
            left = left + right if sign == '+' else left - right
        return left

    def multiplied(self, t):
        left = self.signed(t)
        while t.peek() in ('*', '/'):
            sign = t.take()[1]
            left, right = _number(left), _number(self.signed(t))
            if sign == '/' and right == 0:
                raise BasicError('Division by zero', 11)
            left = left * right if sign == '*' else left / right
        return left

    def signed(self, t):
        if t.peek() == '-':
            t.take()
            return -_number(self.signed(t))
        return self.single(t)

    def single(self, t):
        kind, value = t.take()[:2]
        if kind in ('text', 'number'):
            return value
        if value == '(':
            inner = self.value(t)
            t.expect(')')
            return inner
        if kind != 'name':
            raise BasicError(f'line {t.at}: did not expect {value}')
        word = value.lower()
        if word in ('true', 'false'):
            return word == 'true'
        if word == 'nothing':
            return None
        if word in KEYWORDS:
            raise BasicError(f'line {t.at}: did not expect {value}')
        if word in self.here and self.here[word] is self.here.get(self.procedure.name.lower()) and t.peek() == '(':
            return self.call(word, t)  # inside its own Function, a name with brackets calls it again
        if word in self.here or word in self.program.fixed:
            return self.reach(self.cell(word).value, t, until_call=False)
        if word == 'application':
            return self.reach(self.program.application, t, until_call=False)
        if word == 'vbcrlf':
            return '\r\n'
        if word == 'err':
            t.expect('.')
            t.expect('description')
            return self.program.error
        return self.reach(self.call(word, t), t, until_call=False)

    def call(self, word, t):
        found = self.program.procedures.get(word)
        if found is not None:
            if found.kind is None:
                raise BasicError(f'{found.name} gives nothing back')
            return self.program.call(found, self.arguments(t, True, found) if t.peek() == '(' else [])
        made = {'abs': (1, lambda x: abs(_number(x))), 'sqr': (1, lambda x: math.sqrt(_number(x))),
                'atn': (1, lambda x: math.atan(_number(x))), 'len': (1, lambda s: len(_string(s))),
                'lcase': (1, lambda s: _string(s).lower()), 'left': (2, lambda s, n: _string(s)[:_long(n)]),
                'right': (2, lambda s, n: _string(s)[-_long(n):] if n else ''),
                'instr': (2, lambda s, x: _string(s).find(_string(x)) + 1), 'isarray': (1, lambda v: isinstance(v, Array)),
                'ubound': (1, lambda a: len(a.items) - 1 if a.at(0) == 0 else 0), 'lbound': (1, lambda a: a.at(0))}.get(word)
        if made is None:
            raise BasicError(f'Sub or Function not defined: {word}', 35)
        args = self.arguments(t, True)
        if len(args) != made[0]:
            raise BasicError(f'{word}: wrong number of arguments', 450)
        try:
            return made[1](*args)
        except (ValueError, AttributeError):
            raise BasicError('Invalid procedure call or argument', 5) from None


def _number(value):
    if isinstance(value, bool):
        return -int(value)
    if isinstance(value, (int, float)):
        return value
    if value is EMPTY:
        return 0
    raise BasicError('Type mismatch', 13)


def _member(thing, name, args, call=False):
    if thing is None:
        raise BasicError('Object variable or With block variable not set', 91)
    if _plain(thing):
        raise BasicError('Object required', 424)
    try:
        found = getattr(thing, name)
    except AttributeError:
        raise BasicError(f"Object doesn't support this property or method: {type(thing).__name__}.{name}", 438) from None
    if not callable(found):
        if args or call:
            raise BasicError(f'{name} is not a method', 450)
        return _given(found)
    want = found.__code__.co_argcount - 1
    if len(args) != want:
        raise BasicError(f'{type(thing).__name__}.{name} takes {want} arguments, not {len(args)}', 450)
    made = _given(found(*[_handed(a) for a in args]))
    return EMPTY if made is None and getattr(found, 'gives_nothing', False) else made
