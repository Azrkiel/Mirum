"""Reverie 0.9: chips. What compiles and what it means, what does not and where the message points, and that nothing older changes."""
import json

import pytest
from hypothesis import assume, given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering.language import compile_source
from engineering.language.chip import MOST_BITS, compile_chip, format_chip, worth
from engineering.language.diagnostics import ReverieError

HEAD = 'language mirum "0.9";\nchip c {\n  process = "sky130";\n'
MOVES = '  clock clk = 1 MHz;\n  input reset;\n'


def said(body, moves=False):
    return compile_chip(HEAD + (MOVES if moves else '') + body + '\n}\n').record


def value(formula, **inputs):
    """What an output of 64 bits is when it gets this formula. Every input has 8 bits."""
    record = said(''.join(f'input {n}[8];\n' for n in inputs) + f'output y[64];\ny = {formula};')
    return worth(record['outputs']['y']['is'], inputs.__getitem__)


def refused(body, code, words, moves=False, line=None):
    with pytest.raises(ReverieError) as caught:
        said(body, moves)
    d = caught.value.diagnostic
    assert d.code == code and words in d.message, d
    if line is not None:
        assert d.span.start.line == line + 3 + 2 * moves
    return d


# ------------------------------------------------------------------ what formulas are worth

@pytest.mark.parametrize('formula, is_', [
    ('a + b', (200 + 100) % 256), ('a - b', 100), ('b - a', 156), ('a * b', 20000), ('wide(a, 9) + b', 300), ('a & b', 200 & 100), ('a | b', 200 | 100), ('a ^ b', 200 ^ 100), ('~a', 55), ('-a', 56),
    ('a && b', 1), ('a && b == 1', 0), ('b == 1 || a > b', 1), ('!a', 0), ('!(a < b)', 1), ('a < b', 0), ('a <= b', 0), ('a > b', 1), ('a >= b', 1), ('a == b', 0), ('a != b', 1),
    ('a << 1', 144), ('a << 8', 0), ('a >> 3', 25), ('a >> 100', 0), ('a << b', 0), ('a >> (b & 7)', 12), ('wide(1, 12) << 11', 2048), ('a[7:4]', 12), ('a[7]', 1), ('a[0]', 0), ('a[b[2:0]]', 0), ('a[b[1:0] + 3]', 1),
    ('join(a, b)', 200 * 256 + 100), ('join(a[0], wide(3, 2), b[7:6])', 13), ('any(a)', 1), ('all(a)', 0), ('all(a | 0x37)', 1), ('odd(a)', 1), ('odd(b)', 1),
    ('a > b ? a : b', 200), ('a < b ? 1 : 77', 77), ('choose(b, 1: 10, 100: 20, else: 30)', 20), ('choose(b[1:0], 1: a, 2: b, else: 3)', 3), ('1 + 2 * 3', 7), ('(1 + 2) * 3', 9), ('a & 1 << 3', 8),
    ('a & 0xF0 == 0xC0', 0), ('0b1010_0000 | 0x0f', 175), ('a * 3 * 2', 1200), ('wide(-1, 5)', 31), ('a + -1', 199), ('a == -56', 1)])
def test_worked_out_by_hand(formula, is_):
    assert value(formula, a=200, b=100) == is_


def formulas(depth):
    """(text, bits, what it is worth), made up side by side from the words of LANGUAGE-0.9.md and not from the compiler."""
    leaf = st.sampled_from([('a', 8, lambda v: v['a']), ('b', 5, lambda v: v['b']), ('c', 1, lambda v: v['c'])]) | st.tuples(st.integers(1, 9), st.integers(0, 511)).map(
        lambda t: (f'wide({t[1] % (1 << t[0])}, {t[0]})', t[0], lambda v: t[1] % (1 << t[0])))
    if not depth:
        return leaf
    x = formulas(depth - 1)

    def two(t):
        op, (s, m, f), (u, n, g) = t
        w = max(m, n)
        do = {'+': lambda p, q: (p + q) % 2 ** w, '-': lambda p, q: (p - q) % 2 ** w, '&': lambda p, q: p & q, '|': lambda p, q: p | q, '^': lambda p, q: p ^ q, '*': lambda p, q: p * q,
              '==': lambda p, q: int(p == q), '!=': lambda p, q: int(p != q), '<': lambda p, q: int(p < q), '<=': lambda p, q: int(p <= q), '>': lambda p, q: int(p > q), '>=': lambda p, q: int(p >= q),
              '&&': lambda p, q: int(p > 0 and q > 0), '||': lambda p, q: int(p > 0 or q > 0), '<<': lambda p, q: p * 2 ** q % 2 ** m, '>>': lambda p, q: p // 2 ** q}[op]
        return f'({s}) {op} ({u})', m + n if op == '*' else w if op in '+-&|^' else m if op in ('<<', '>>') else 1, lambda v: do(f(v), g(v))

    def part(t):
        (s, m, f), i, j = t
        low, high = sorted((i % m, j % m))
        return f'({s})[{high}:{low}]', high - low + 1, lambda v: f(v) // 2 ** low % 2 ** (high - low + 1)

    def way(t):
        (_, m, f), (_, n, g), (_, k, h) = t
        return f'({t[0][0]}) ? ({t[1][0]}) : ({t[2][0]})', max(n, k), lambda v: g(v) if f(v) else h(v)
    ops = st.sampled_from(['+', '-', '&', '|', '^', '*', '==', '!=', '<', '<=', '>', '>=', '&&', '||', '<<', '>>'])
    return (leaf | st.tuples(ops, x, x).filter(lambda t: t[1][1] + t[2][1] <= 40 or t[0] != '*').map(two) | st.tuples(x, st.integers(0, 63), st.integers(0, 63)).map(part) | st.tuples(x, x, x).map(way)
            | x.map(lambda t: (f'~({t[0]})', t[1], lambda v: 2 ** t[1] - 1 - t[2](v))) | x.map(lambda t: (f'odd({t[0]})', 1, lambda v: bin(t[2](v)).count('1') % 2))
            | x.map(lambda t: (f'all({t[0]})', 1, lambda v: int(t[2](v) == 2 ** t[1] - 1)))
            | st.tuples(x, x).filter(lambda t: t[0][1] + t[1][1] <= 60).map(lambda t: (f'join({t[0][0]}, {t[1][0]})', t[0][1] + t[1][1], lambda v: t[0][2](v) * 2 ** t[1][1] + t[1][2](v))))


@settings(max_examples=examples(300), deadline=None)
@given(it=formulas(3), a=st.integers(0, 255), b=st.integers(0, 31), c=st.integers(0, 1))
def test_made_up_formulas_are_worth_what_arithmetic_says(it, a, b, c):
    text, bits, f = it
    source = HEAD + f'input a[8]; input b[5]; input c; output y[{MOST_BITS}]; signal s = {text}; y = s;\n}}'
    try:
        record, v = compile_chip(source).record, {'a': a, 'b': b, 'c': c}
    except ReverieError as exc:
        assume('places are possible' not in str(exc))  # a fixed shift past the language's limit is refused, as it should be
        raise
    assert record['signals']['s']['bits'] == bits
    assert worth(record['signals']['s']['is'], v.__getitem__) == f(v)
    # The usual layout says the same with as few parentheses as it needs.
    again = compile_chip(format_chip(source)).record
    assert again['signals'] == record['signals'] and format_chip(format_chip(source)) == format_chip(source)


def test_a_choice_before_an_or_keeps_its_parentheses():
    source = HEAD + 'input a[8]; input c; output y; y = (c ? a : a + 1) || c;\n}'
    assert '(c ? a : a + 1) || c' in format_chip(source)
    assert compile_chip(format_chip(source)).record['outputs'] == compile_chip(source).record['outputs']


@pytest.mark.parametrize('formula', ['(c ? a : b) || c', '(c ? a : b) || c || c', 'c || (c ? a : b)', '(~a)[0]', '(-a)[7:4]', '(!a)[0]', '(~a)[b[2:0]]', '-(a[7:4])', '(c ? a : b)[3:0]', '~~a', '-(a + b)'])
def test_the_usual_layout_keeps_the_brackets_that_matter(formula):
    source = HEAD + f'input a[8]; input b[5]; input c; output y[{MOST_BITS}]; signal s = {formula}; y = s;\n}}'
    assert compile_chip(format_chip(source)).record['signals'] == compile_chip(source).record['signals']


# ------------------------------------------------------------------ the record

COUNT = '''register n[4] = 3;
let TOP = 9;
output y[4];
y = n;
when n == TOP { n <- 0; } else { n <- n + 1; }
test wraps { step 6; expect y == 9; step; expect !y; reset; expect y == 3; }
check behaves; check timing; check layout; check area <= 5_000 um2; check power <= 0.5 mW;'''


def test_the_record_says_what_the_source_says():
    r = said(COUNT, moves=True)
    assert r['chip'] == 'c' and r['process'] == 'sky130' and r['clock'] == {'name': 'clk', 'hz': 1e6} and r['inputs'] == {'reset': 1}
    assert r['registers']['n']['start'] == 3 and [worth(r['registers']['n']['next'], {'n': k}.__getitem__) for k in range(16)] == [*range(1, 10), 0, *range(11, 16), 0]
    assert [s[:2] for s in r['tests'][0]['steps']][:1] == [['step', 6]] and [s[0] for s in r['tests'][0]['steps']] == ['step', 'expect', 'step', 'expect', 'reset', 'expect']
    assert [(c['kind'], c.get('limit')) for c in r['checks']] == [('behaves', None), ('timing', None), ('layout', None), ('area', 5000), ('power', 0.0005)]
    json.dumps(r)


def test_later_lines_win_and_every_line_sees_the_value_before_the_tick():
    r = said('register a[4] = 1; register b[4] = 2; input x; output y; y = 1; a <- b; b <- a; when x { a <- 7; }', moves=True)
    after = lambda x: {n: worth(q['next'], {'a': 1, 'b': 2, 'x': x}.__getitem__) for n, q in r['registers'].items()}
    assert after(0) == {'a': 2, 'b': 1} and after(1) == {'a': 7, 'b': 1}


def test_the_same_source_gives_the_same_bytes():
    source = HEAD + MOVES + COUNT + '}'
    assert compile_chip(source).ir_bytes == compile_chip(source.encode()).ir_bytes
    assert compile_chip(source).ir_sha256 != compile_chip(source.replace('TOP = 9', 'TOP = 8').replace('step 6', 'step 5').replace('== 9', '== 8')).ir_sha256


def test_formatting_keeps_every_comment_and_the_meaning():
    ugly = ('// one\nlanguage mirum "0.9";//two\n// three\nchip c{//four\nprocess="sky130";clock clk=1 MHz;input reset;// five\n\n\n// six\nregister r[3]=0;output y;y=r[2];\nwhen r==1{//seven\nr<-(r+1);\n// eight\n}'
            'else when r==2{r<-5;}else{//nine\nr<-r+1;}\ntest t{//ten\nstep;expect(!y);\n// eleven\n}// twelve\n}\n// thirteen\n')
    once = format_chip(ugly)
    for word in 'one two three four five six seven eight nine ten eleven twelve thirteen'.split():
        assert once.count(word) == 1, word
    strip = lambda t: {k: v for k, v in compile_chip(t).record.items() if k not in ('provenance', 'tests')}
    assert format_chip(once) == once and strip(once) == strip(ugly)


# ------------------------------------------------------------------ what is refused

@pytest.mark.parametrize('body, code, words', [
    # sizes
    ('input x[4]; output y[3]; y = x;', 'MEL-C012', 'y has 3 bits, and this has 4'), ('output y[3]; y = 8;', 'MEL-C012', 'the number does not fit'), ('output y[3]; y = -9;', 'MEL-C012', 'does not fit'),
    ('input x[0]; output y; y = 1;', 'MEL-C012', 'between 1 and 64 bits'), ('input x[65]; output y; y = 1;', 'MEL-C012', 'between 1 and 64 bits'), ('input x[4]; input z[x]; output y; y = 1;', 'MEL-C044', 'x is not a let'),
    ('input x[4]; output y; y = x[4];', 'MEL-C012', 'go from 0 to 3'), ('input x[4]; output y; y = x[-1];', 'MEL-C012', 'go from 0 to 3'), ('input x[4]; output y; y = x[1:2];', 'MEL-C012', 'the higher bit comes first'),
    ('input x[40]; output y; y = any(x * x);', 'MEL-C012', '80 bits'), ('input x[40]; output y; y = any(join(x, x));', 'MEL-C012', '80 bits'), ('input x[4]; output y; y = x == 16;', 'MEL-C012', 'does not fit'),
    ('input x[4]; output y; y = choose(x, 16: 1, else: 0);', 'MEL-C012', 'does not fit'), ('output y; y = any(5);', 'MEL-C044', 'how many bits'), ('input x; output y[9]; y = join(x, 1);', 'MEL-C044', 'how many bits'),
    ('output y[8]; y = ~5;', 'MEL-C044', 'how many bits'), ('input x; output y[8]; y = 1 << x;', 'MEL-C044', 'number of bits'), ('input x; output y[8]; y = x ? -1 : 0;', 'MEL-C044', 'below 0'),
    ('input x; output y[8]; y = x * -1;', 'MEL-C044', 'below 0'), ('input x; output y[8]; y = choose(x, 1: -1, else: 0);', 'MEL-C044', 'below 0'), ('signal s = 4; output y; y = 1;', 'MEL-C044', 'how many bits s has'),
    # numbers that would take the memory of a computer
    ('let A = 1 << 99999999999; output y; y = 1;', 'MEL-C012', 'between 0 and 128 places'), ('input x; output y; y = x >> -1;', 'MEL-C012', 'between 0 and 128 places'),
    ('let A = 0x' + 'F' * 40 + '; output y; y = 1;', 'MEL-C012', 'too large'), ('let A = 1 << 100; let B = A * A; output y; y = 1;', 'MEL-C012', 'too large'),
    # names
    ('output y; y = z;', 'MEL-C006', "'z' is not defined"), ('input y; output y; y = 1;', 'MEL-C005', 'already defined'), ('input Y; output y; y = 1;', 'MEL-C005', 'capitals'), ('output y; y = 1; y = 0;', 'MEL-C005', 'said twice'), ('output y; y = 1; z = 1;', 'MEL-C044', 'no output'),
    ('output y;', 'MEL-C044', 'nothing says what y is'), ('output y; output z; y = 1; z = y;', 'MEL-C044', 'only goes out'), ('output y; y = y;', 'MEL-C044', 'only goes out'), ('input a__b; output y; y = 1;', 'MEL-C045', 'two underscores'),
    ('input ' + 'a' * 65 + '; output y; y = 1;', 'MEL-C045', '64 letters'), ('signal a[2] = b; signal b[2] = c; signal c[2] = a; output y; y = 1;', 'MEL-C044', 'a needs b needs c needs a'),
    ('input when; output y; y = 1;', 'MEL-C045', 'a word of the language'), ('input x[2]; output y; y = choose(x, 1: 0, 1: 1, else: 0);', 'MEL-C005', 'twice'), ('output y; y = choose(1, 1: 1, else: 0);', 'MEL-C044', 'can change'),
    # words that are missing or stand in the wrong place
    ('input x[2]; output y; y = choose(x, 1: 0);', 'MEL-C045', 'else'), ('output y; y = 1.5;', 'MEL-C045', 'whole numbers'), ('output y; y = 1 / 1;', 'MEL-C045', "'/' is no part"), ('output y; y = ;', 'MEL-C045', 'a value is missing'),
    ('output y; y = 1', 'MEL-C045', "';' is missing"), ('output y y = 1;', 'MEL-C045', 'is missing before'), ('process = "sky130"; output y; y = 1;', 'MEL-C005', 'twice'), ('output y; y = 1; mirum x = 3;', 'MEL-C044', 'does not stand inside a chip'),
    ('output y; y = 1; when 1 { y = 0; }', 'MEL-C044', 'only registers change'), ('output y; y = wide(1);', 'MEL-C044', 'wide(value, bits)'), ('output y; y = 1; ~', 'MEL-C045', 'starts nothing'),
    # tests and checks without a clock
    ('output y; y = 1; test t { step; expect y; }', 'MEL-C044', 'without a clock'), ('output y; y = 1; test t { reset; expect y; }', 'MEL-C044', 'no register'), ('output y; y = 1; check timing;', 'MEL-C044', 'without a clock'),
    ('output y; y = 1; test t { }', 'MEL-C044', 'expects nothing'), ('output y; y = 1; test t { expect y; } test t { expect y; }', 'MEL-C005', 'two tests'), ('output y; y = 1; test t { x = 1; expect y; }', 'MEL-C044', 'no input'),
    ('input x[2]; output y; y = 1; test t { x = 4; expect y; }', 'MEL-C012', 'does not fit'), ('output y; y = 1; check area;', 'MEL-C039', 'check area <= 5000 um2;'), ('output y; y = 1; check area <= 1 mW;', 'MEL-C010', 'no unit of area'),
    ('output y; y = 1; check layout <= 1 um2;', 'MEL-C039', 'write check layout;'), ('output y; y = 1; check layout; check layout;', 'MEL-C005', 'twice'), ('output y; y = 1; check speed;', 'MEL-C039', 'Known checks'),
    ('clock clk = 1 MHz; output y; y = 1;', 'MEL-C044', 'the clock does nothing')])
def test_refused(body, code, words):
    refused(body, code, words)


@pytest.mark.parametrize('body, code, words', [
    ('register r = 0; output y; y = r;', 'MEL-C044', 'nothing changes r'), ('register r = 2; output y; y = r; r <- !r;', 'MEL-C012', 'does not fit'), ('register r = 0; output y; y = clk; r <- !r;', 'MEL-C044', 'the clock, which is no value'),
    ('register r = 0; output y; y = r; r = 1;', 'MEL-C044', 'r <- value;'), ('register r = 0; output y; y = r; y <- 1; r <- 1;', 'MEL-C044', 'y = value;'), ('register r[2] = 0; output y; y = 1; r <- r * r;', 'MEL-C012', 'this has 4'),
    ('register r = 0; output y; y = r; r <- !r; test t { step 0; expect y; }', 'MEL-C012', '1 to 100000 steps'), ('register r = 0; output y; y = r; r <- !r; test t { step 60_000; expect y; step 60_000; expect y; }', 'MEL-C012', 'steps'),
    ('register r = 0; output y; y = r; r <- !r; test t { reset = 1; expect y; }', 'MEL-C044', 'reset; alone'), ('clock c2 = 1 MHz; register r = 0; output y; y = r; r <- !r;', 'MEL-C005', 'one clock')])
def test_refused_with_registers(body, code, words):
    refused(body, code, words, moves=True)


def test_registers_need_a_clock_and_a_reset():
    refused('register r = 0; output y; y = r; r <- !r;', 'MEL-C044', 'registers need a clock')
    refused('clock clk = 1 MHz; register r = 0; output y; y = r; r <- !r;', 'MEL-C044', 'after power is on')
    refused('clock clk = 1 MHz; input reset[2]; register r = 0; output y; y = r; r <- !r;', 'MEL-C044', 'after power is on')
    for rate, code in (('0 Hz', 'MEL-C012'), ('2_000 MHz', 'MEL-C012'), ('3 mW', 'MEL-C010'), ('3 GHz', 'MEL-C010')):
        refused(f'clock clk = {rate}; input reset; register r = 0; output y; y = r; r <- !r;', code, '')


def test_the_message_points_to_the_line():
    refused('input x[4];\noutput y[2];\n\ny = x;', 'MEL-C012', 'y has 2 bits', line=4)
    refused('output y;\ny = 1;\ntest t {\n  expect 1;\n  expect z;\n}', 'MEL-C006', 'z', line=5)


@pytest.mark.parametrize('source, code', [('', 'MEL-C045'), ('language mirum "0.9";', 'MEL-C045'), ('language mirum "0.8"; chip c { }', 'MEL-P003'), ('language mirum "0.9"; part p { }', 'MEL-C045'),
                                          (HEAD + 'output y; y = 1; } chip d { }', 'MEL-C045'), ('language mirum "0.9"; chip c { output y; y = 1; }', 'MEL-C044'), ('language mirum "0.9"; chip c { process = "tsmc3"; }', 'MEL-C013'),
                                          (HEAD + 'output y; y = ' + '(' * 5000 + '1' + ')' * 5000 + '; }', 'MEL-C044'), (HEAD + 'output y; y = ' + '~' * 5000 + 'y; }', 'MEL-C044'),
                                          (HEAD + 'output y; y = ' + '1+' * 45_000 + '1; }', None), (HEAD + 'input a[8]; output y[8]; y = ' + 'a+' * 300 + '1; }', 'MEL-C044'), (HEAD + 'when 1 {' * 3000, None), (b'\xff\xfe', None)])
def test_no_source_breaks_the_reader(source, code):
    with pytest.raises(ReverieError) as caught:
        compile_chip(source)
    assert code in (None, caught.value.diagnostic.code), caught.value.diagnostic


@settings(max_examples=examples(300), deadline=None)
@given(st.data())
def test_a_broken_source_gives_one_message_and_never_a_crash(data):
    text = HEAD + MOVES + COUNT + '}'
    words = ['<-', '=', ';', '{', '}', '[', ']', '(', ')', ':', '?', '~', '!', '-', '1', '0', '99', 'n', 'y', 'clk', 'reset', 'when', 'else', 'step', 'expect', 'wide', 'choose', '<<', 'um2', '"', '//', '\n', '\0', 'é']
    for _ in range(data.draw(st.integers(1, 3))):
        at = data.draw(st.integers(0, len(text)))
        text = text[:at] + ' ' + data.draw(st.sampled_from(words)) + ' ' + text[at + data.draw(st.integers(0, 12)):]
    try:
        first = compile_chip(text)
    except ReverieError as exc:
        assert exc.diagnostic.message and exc.diagnostic.span.start.line >= 1
    else:
        assert {k: v for k, v in compile_chip(format_chip(text)).record.items() if k in ('registers', 'outputs')} == {k: v for k, v in first.record.items() if k in ('registers', 'outputs')}


# ------------------------------------------------------------------ the versions before

def test_a_chip_stands_in_its_own_version_only():
    for version in ('0.4', '0.5', '0.6', '0.7', '0.8'):
        with pytest.raises(ReverieError):
            compile_source(f'language mirum "{version}";\nchip c {{ process = "sky130"; output y; y = 1; }}\n')


def test_a_long_choice_is_fine_and_a_long_way_is_not():
    record = said('input x[8]; output y[8]; y = choose(x, ' + ', '.join(f'{k}: {255 - k}' for k in range(255)) + ', else: 9);')
    assert [worth(record['outputs']['y']['is'], {'x': k}.__getitem__) for k in (0, 100, 254, 255)] == [255, 155, 1, 9]
    chain = 'input x[8]; output y[8]; signal s0 = x + 1; ' + ' '.join(f'signal s{k} = s{k - 1} + 1;' for k in range(1, 240)) + ' y = s239;'
    refused(chain, 'MEL-C044', 'one after the other')
    back = 'input x[8]; output y[8]; y = s0; ' + ' '.join(f'signal s{k} = s{k + 1} + 1;' for k in range(1500)) + ' signal s1500 = x;'
    refused(back, 'MEL-C044', '')
