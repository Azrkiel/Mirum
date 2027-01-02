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
KEYWORDS = {'sub', 'base', 'function', 'end', 'dim', 'redim', 'set', 'if', 'then', 'else', 'elseif', 'for', 'next', 'to', 'step', 'do',
            'while', 'loop', 'exit', 'on', 'error', 'goto', 'resume', 'as', 'byval', 'byref', 'and', 'or', 'not', 'is',
            'nothing', 'true', 'false', 'preserve', 'open', 'print', 'close', 'option', 'explicit', 'const', 'call', 'mod',
            'string', 'double', 'long', 'boolean', 'object', 'variant', 'integer', 'single', 'date', 'let', 'get', 'new',
            'private', 'public', 'static', 'select', 'case', 'with', 'like', 'type', 'enum', 'each', 'in', 'stop', 'return',
            'erase', 'input', 'write', 'line', 'seek', 'lock', 'unlock', 'put', 'property', 'event', 'optional', 'xor', 'eqv',
            'imp', 'empty', 'null', 'me', 'gosub', 'until', 'wend', 'rem', 'declare', 'implements', 'friend', 'global'}
LONGEST_LINE, LONGEST_NAME, LONGEST_SUB, MOST_PARAMS = 1023, 255, 64_000, 60
# What is there without being declared, and how many arguments it takes. None is for what takes none or is a word of a statement.
BUILT_IN = {'abs': 1, 'sqr': 1, 'atn': 1, 'sin': 1, 'cos': 1, 'int': 1, 'len': 1, 'lcase': 1, 'left': 2, 'right': 2, 'instr': 2,
            'instrrev': 2, 'isarray': 1, 'ubound': 1, 'lbound': 1, 'clng': 1, 'cstr': 1, 'split': 2, 'val': 1, 'createobject': 1,
            'eof': 1, 'dir': 1, 'replace': 3, 'timer': None, 'application': None, 'vbcrlf': None, 'vbtab': None, 'vbcr': None, 'vblf': None, 'err': None,
            'msgbox': None, 'doevents': None, 'mkdir': None, 'rmdir': None, 'kill': None, 'str': 1, 'append': None, 'output': None}
# What a macro may declare of Windows: the library, its arguments, and what it gives.
WINDOWS = {'getcurrentprocess': ('kernel32', [], 'longptr'), 'getguiresources': ('user32', ['longptr', 'long'], 'long')}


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
        self.handed: list = []  # the arrays of which an element is handed on in the call that is being read
        self.locked: list = []  # and those of the calls that are running
        self.outside: dict = {}  # the functions of Windows that it declares
        self.said: list = []
        self.answer = 6  # what is pressed when it asks
        self.files: dict = {}  # path: its lines. What is in here before the run is there to read.
        self.folders: set = set()
        self.handles: dict = {}
        self.clock = 0.0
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
        now, explicit, lines = None, False, {}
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
                lines[name] = []
            elif word == 'end' and t.words(2)[1:] in (['sub'], ['function']):
                if (now.kind is None) != (t.words(2)[1] == 'sub'):
                    raise BasicError(f'line {at}: the wrong End')
                now.body = _blocks(now.body)
                now = None
            elif now is None and word == 'private':
                if self.procedures:
                    raise BasicError(f'line {at}: Only comments may appear after End Sub, End Function, or End Property')
                self._declares(t)
            elif now is None:
                if word != 'dim':
                    raise BasicError(f'line {at}: outside of a Sub')
                if self.procedures:
                    raise BasicError(f'line {at}: Only comments may appear after End Sub, End Function, or End Property')
                name, kind, top, dynamic = self._dim(t)
                if name in self.fixed:
                    raise BasicError(f'line {at}: {name} is declared twice')
                self.fixed[name] = Cell(kind, Array(top, kind) if dynamic or top is not None else _blank(kind))
            else:
                now.body.append(t)
                lines[now.name].append(t)
            if word in ('option', 'sub', 'function', 'dim', 'end'):
                pass
        if not explicit or now is not None:
            raise BasicError('no Option Explicit, or a Sub that does not end')
        for p in self.procedures.values():
            if p.name.lower() in self.fixed:
                raise BasicError(f'ambiguous name {p.name}')
            self._compiles(p, lines)

    def _declares(self, t):
        """Reads Private Declare PtrSafe Function ... of 64-bit Visual Basic."""
        for word in ('private', 'declare', 'ptrsafe', 'function'):
            t.expect(word)
        name = t.name()
        t.expect('lib')
        library, params = t.take()[1], self._params(t)
        t.expect('as')
        if WINDOWS.get(name.lower()) != (library, [kind for _, _, kind, _ in params], t.take()[1].lower()) or t.items[t.k:]:
            raise BasicError(f'line {t.at}: Windows has no such {name}')
        if any(how != 'byval' for _, how, _, _ in params):
            raise BasicError(f'line {t.at}: {name} takes its arguments ByVal')
        self.outside[name.lower()] = len(params)

    def _compiles(self, p, lines):
        """What Basic checks in every Sub before anything runs, also in those that never do."""
        known = {name: (kind, array) for name, _, kind, array in p.params}
        if len(known) != len(p.params) or len(p.params) > MOST_PARAMS or sum(len(t.items) * 6 for t in lines[p.name]) > LONGEST_SUB:
            raise BasicError(f'{p.name}: too much, or the same argument twice')
        if p.kind:
            known[p.name.lower()] = p.kind, False
        labels = {t.items[0][1].lower() for t in lines[p.name] if len(t.items) == 2 and t.items[1][:2] == ('sign', ':')}
        fixed, loops = set(), []

        def no(t, why):
            raise BasicError(f'line {t.at}: {why} (in {p.name})')
        for t in lines[p.name]:
            w = t.words(4)
            if w[0] == 'dim':
                name, kind, top, dynamic = self._dim(t.fresh())
                if name in known:
                    no(t, f'Duplicate declaration in current scope: {name}')
                known[name] = kind, dynamic or top is not None
                fixed |= {name} if top is not None else set()
                continue
            if w[0] == 'redim':
                name = w[2] if w[1] == 'preserve' else w[1]
                if name in fixed or (name not in known and not self._open(name)):
                    no(t, f'Array already dimensioned: {name}')
            if w[0] == 'for':
                if w[1] in [name for _, name in loops]:
                    no(t, f'For control variable already in use: {w[1]}')
                loops.append(('for', w[1]))
            elif w[0] == 'do':
                loops.append(('do', None))
            elif w[0] in ('next', 'loop'):
                loops.pop()
            for k, item in enumerate(t.items):
                if item[0] == 'name' and item[1].lower() == 'exit':
                    what = t.items[k + 1][1].lower()
                    if what in ('for', 'do') and what not in [kind for kind, _ in loops]:
                        no(t, f'Exit {what} not within {what}')
                    if what in ('sub', 'function') and (what == 'function') != bool(p.kind):
                        no(t, f'Exit {what} not allowed here')
            if w[:3] == ['on', 'error', 'goto']:
                if w[3] != '0' and w[3] not in labels:
                    no(t, f'Label not defined: {w[3]}')
                continue
            self._names(p, t, known, labels, no)

    def _open(self, name):
        cell = self.fixed.get(name)
        return cell is not None and isinstance(cell.value, Array) and cell.value.items is None

    def _names(self, p, t, known, labels, no):
        for k, item in enumerate(t.items):
            name = item[1].lower() if item[0] == 'name' else None
            if name is None or name in KEYWORDS or (k and t.items[k - 1][:2] == ('sign', '.')) or (name in labels and len(t.items) == 2):
                continue
            after = t.items[k + 1][:2] if k + 1 < len(t.items) else None
            own = p.kind and name == p.name.lower() and after != ('sign', '(')
            if name in known and not (p.kind and name == p.name.lower()) or own or name in self.fixed:
                continue
            called = self.procedures.get(name)
            if called is None and name not in BUILT_IN and name not in self.outside:
                no(t, f'Variable not defined: {item[1]}')
            want = len(called.params) if called else self.outside.get(name, BUILT_IN.get(name))
            if want is None:
                continue
            starts = k == 0 or (t.items[k - 1][0] == 'name' and t.items[k - 1][1].lower() in ('then', 'else'))
            if starts:
                args = _commas(t.items[k + 1:])
            elif after == ('sign', '('):
                args = _commas(t.items[k + 2:], closes=True)
            else:
                no(t, f'Argument not optional: {item[1]}')
            if called and starts == bool(called.kind):
                no(t, f'{item[1]} is a Sub where a value is needed, or the other way round')
            if len(args) != want:
                no(t, f'Wrong number of arguments or invalid property assignment: {item[1]}')
            for given, param in zip(args, called.params if called else ()):
                if param[1] == 'byref':
                    one = given[0][1].lower() if len(given) == 1 and given[0][0] == 'name' else None
                    cell = self.fixed.get(one)
                    has = known.get(one) or (cell and (cell.kind, isinstance(cell.value, Array)))
                    if has != (param[2], param[3]):
                        no(t, f'ByRef argument type mismatch: {param[0]}')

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
        locks, self.handed = self.handed, []
        self.locked += locks
        try:
            _Frame(self, p, here).go()
        finally:
            del self.locked[len(self.locked) - len(locks):]
        return here[p.name.lower()].value if p.kind else None


def _commas(items, closes=False):
    """The arguments in a row of tokens, up to the bracket that closes them."""
    args, depth = [[]], 0
    for item in items:
        sign = item[1] if item[0] == 'sign' else None
        if sign == ')' and depth == 0 and closes:
            break
        depth += {'(': 1, ')': -1}.get(sign, 0)
        if sign == ',' and depth == 0:
            args.append([])
        else:
            args[-1].append(item)
    return args if args != [[]] else []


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
            if any(array is held for held in self.program.locked):
                raise BasicError('This array is fixed or temporarily locked', 10)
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
        elif w[0] in ('open', 'print', 'close', 'line', 'mkdir', 'rmdir', 'kill'):
            self.file(t, w[0])
        elif w == ['doevents']:
            pass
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
        files, handles = self.program.files, self.program.handles
        if word == 'mkdir':
            self.program.folders.add(self.value(t))
            return self.finished(t)
        if word == 'rmdir':
            path = self.value(t)
            if path not in self.program.folders or any(p.startswith(path + '\\') for p in files):
                raise BasicError('Path/File access error', 75)
            self.program.folders.discard(path)
            return self.finished(t)
        if word == 'kill':
            path = self.value(t)
            if path not in files:
                raise BasicError('File not found', 53)
            del files[path]
            return self.finished(t)
        if word == 'line':
            t.expect('input')
        if word == 'open':
            path = self.value(t)
            t.expect('for')
            how = t.take()[1].lower()
            t.expect('as')
            if how not in ('input', 'output', 'append') or (how == 'input' and path not in files):
                raise BasicError('File not found', 53)
            if how == 'output' or path not in files:
                files[path] = []
        t.expect('#')
        number = t.take()[1]
        if word == 'open':
            if number in handles:
                raise BasicError('File already open', 55)
            handles[number] = [path, how, 0]
        elif word == 'close':
            handles.pop(number, None)
        else:
            if number not in handles:
                raise BasicError('Bad file name or number', 52)
            path, how, at = handles[number]
            t.expect(',')
            if word == 'print' and how != 'input':
                files[path].append(_string(self.value(t)))
            elif word == 'line' and how == 'input':
                if at >= len(files[path]):
                    raise BasicError('Input past end of file', 62)
                cell = self.cell(t.name())
                cell.value = _fit(cell.kind, files[path][at])
                handles[number][2] += 1
            else:
                raise BasicError('Bad file mode', 54)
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
            self.invoke(*held, t, False)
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
                held = self.invoke(held, member, t, True)
            elif until_call and t.peek() != '.':
                return held, member
            else:
                held = _member(held, member, [])
        return None if until_call else held

    def invoke(self, thing, member, t, brackets):
        """A method of an object. ``outs`` of the method names the arguments that it writes to, and then it gives back what
        it gives back and what it writes."""
        outs = getattr(getattr(type(thing), member, None), 'outs', ())
        args = self.arguments(t, brackets, outs=outs)
        made = _member(thing, member, [a.value if isinstance(a, Cell) else a for a in args], call=True, outs=bool(outs))
        if not outs:
            return made
        made, written = made
        for k, value in zip(outs, written):
            args[k].value = _fit(args[k].kind, _given(value))
        return _given(made)

    def holds(self, given):
        """Basic locks an array while an element of it is handed to a routine. Making it longer there is error 10."""
        if len(given) > 3 and given[0][0] == 'name' and given[1][:2] == ('sign', '('):
            cell = self.here.get(given[0][1].lower()) or self.program.fixed.get(given[0][1].lower())
            depth = [1 if i[:2] == ('sign', '(') else -1 if i[:2] == ('sign', ')') else 0 for i in given]
            closes = next(k for k in range(1, len(given)) if sum(depth[:k + 1]) == 0)
            if cell is not None and isinstance(cell.value, Array) and closes == len(given) - 1:
                self.program.handed.append(cell.value)

    def arguments(self, t, brackets, procedure=None, outs=()):
        out = []
        if brackets:
            t.expect('(')
            if t.peek() == ')':
                t.take()
                return out
        elif t.k >= len(t.items):
            return out
        while True:
            byref = len(out) in outs or (
                procedure is not None and len(out) < len(procedure.params) and procedure.params[len(out)][1] == 'byref')
            if byref:
                out.append(self.cell(t.name()))
            else:
                start = t.k
                out.append(self.value(t))
                if procedure is not None:
                    self.holds(t.items[start:t.k])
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
        left = self.scaled(t)
        while t.peek() == 'mod':
            t.take()
            left, right = _long(left), _long(self.scaled(t))
            left = int(math.fmod(left, right))
        return left

    def scaled(self, t):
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
        if word in ('vbcrlf', 'vbtab', 'vbcr', 'vblf'):
            return {'vbcrlf': '\r\n', 'vbtab': '\t', 'vbcr': '\r', 'vblf': '\n'}[word]
        if word == 'timer':
            self.program.clock += 0.25
            return self.program.clock
        if word == 'msgbox':  # as a question, with 4 for Yes and No: 6 is Yes, and 7 is No
            t.expect('(')
            self.program.said.append(_string(self.value(t)))
            t.expect(',')
            if self.value(t) != 4:
                raise BasicError('a question with other buttons than Yes and No')
            t.expect(')')
            return self.program.answer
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
        if word in self.program.outside:
            args = self.arguments(t, True)
            return -1 if word == 'getcurrentprocess' else self.program.application.handles(*args[1:])
        files = self.program.files
        made = {'cos': (1, lambda x: math.cos(_number(x))), 'sin': (1, lambda x: math.sin(_number(x))),
                'int': (1, lambda x: math.floor(_number(x))), 'clng': (1, lambda x: _long(float(x) if isinstance(x, str) else x)),
                'cstr': (1, _string), 'str': (1, lambda x: f' {_number(x):.15g}'.replace(' -', '-')), 'split': (2, lambda s, by: _given(_string(s).split(by))), 'val': (1, _val),
                'createobject': (1, _object), 'eof': (1, lambda n: self.program.handles[n][2] >= len(files[self.program.handles[n][0]])),
                'dir': (1, lambda p: p.rsplit('\\', 1)[-1] if p in files else ''), 'replace': (3, lambda s, a, b: s.replace(a, b)),
                'instrrev': (2, lambda s, x: _string(s).rfind(_string(x)) + 1), 'abs': (1, lambda x: abs(_number(x))), 'sqr': (1, lambda x: math.sqrt(_number(x))),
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


def _val(text):
    """Val reads what it can of a number, always with a point."""
    m = re.match(r'\s*[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?', text)
    return float(m[0]) if m else 0.0


class Dictionary:
    """The list with names that comes with Windows."""
    writable = ()

    def __init__(self):
        self.held = {}

    def Exists(self, key):
        return key in self.held

    def Add(self, key, item):
        if key in self.held:
            raise BasicError('This key is already associated with an element of this collection', 457)
        self.held[key] = item

    def Remove(self, key):
        if key not in self.held:
            raise BasicError('Element not found', 32811)
        del self.held[key]

    def Item(self, key):
        return self.held[key]

    @property
    def Count(self):
        return len(self.held)

    def Keys(self):
        return list(self.held)

    def Count(self):
        return len(self.held)

    Add.gives_nothing = Remove.gives_nothing = True


def _object(name):
    if name != 'Scripting.Dictionary':
        raise BasicError("ActiveX component can't create object", 429)
    return Dictionary()


def _number(value):
    if isinstance(value, bool):
        return -int(value)
    if isinstance(value, (int, float)):
        return value
    if value is EMPTY:
        return 0
    raise BasicError('Type mismatch', 13)


def _member(thing, name, args, call=False, outs=False):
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
    made = found(*[_handed(a) for a in args])
    if outs:
        return made
    made = _given(made)
    return EMPTY if made is None and getattr(found, 'gives_nothing', False) else made
