# Reverie 0.9 specification: chips

Status: 2026-12-29, built. Design: [2026-12-29-components-wiring-chips.md](../../2026-12-29-components-wiring-chips.md), stage K1. Extension: .mir.

Reverie 0.9 adds one kind of file, the **chip**: registers that move with one clock, and formulas between them. `"0.1"` to `"0.8"` files keep their front ends,
records and diagnostics byte for byte.

## 1. Version selection

`language mirum "0.9";` selects the 0.9 front end. A 0.9 file is one `chip`, and nothing else. It has its own reader (`engineering/language/chip.py`), because its numbers are
bits and not lengths. Its words are `process`, `clock`, `input`, `output`, `register`, `signal`, `let`, `when`, `else`, `choose`, `check` and `test`.

```
language mirum "0.9";

chip blinker {
  process = "sky130";
  clock clk = 100 kHz;
  input reset;
  input fast;
  output light;

  let HALF = 50_000; // ticks
  register count[16] = 0;
  register on = 0;
  signal over = count >= (fast ? HALF >> 2 : HALF) - 1;

  count <- count + 1;
  when over {
    count <- 0;
    on <- !on;
  }
  light = on;

  test blinks {
    fast = 1;
    step HALF >> 2;
    expect light;
    step HALF >> 2;
    expect !light;
  }
  check timing;
}
```

## 2. What a chip has

| Line | Meaning |
|---|---|
| `process = "sky130";` | what it is made in. Needed |
| `clock clk = 50 MHz;` | the one clock, from 1 Hz to 1000 MHz. Every register moves when it goes up |
| `input a[8];` `output b;` | the pins: 1 to 64 bits, 1 when nothing is said |
| `register r[8] = 5;` | a value that is held, and what it is after `reset` |
| `signal s[8] = a + r;` | a name for a formula. Its size may be left out when the formula has one |
| `let N = 12;` | a number that is known beforehand |
| `b = s[0];` | what an output is, once for each |
| `r <- s;` | what a register holds after the next tick. The last line that applies wins. Without one it keeps its value |
| `when c { } else when d { } else { }` | lines for registers that apply only then |

A chip with registers has `input reset;`: while it is 1, a tick puts every register at its start. Everything on the right of `<-` is the value before the tick, so
`a <- b; b <- a;` swaps. Lines may stand in any order. Names have letters, digits and single underscores, and two names may not differ by capitals alone. An output is only read by tests: a value that is
needed inside gets a name with `signal`.

## 3. Formulas

All values are whole numbers from 0 up. From loose to tight:

| | |
|---|---|
| `c ? a : b` | a when c is not 0 |
| `\|\|` `&&` `!` | or, and, not, of whole values: 1 bit |
| `\|` `^` `&` `~` | bit by bit |
| `==` `!=` `<` `<=` `>` `>=` | 1 bit |
| `<<` `>>` | moved, with zeros coming in. The size stays |
| `+` `-` | as many bits as the wider side. What goes beyond is lost: `wide(a, 9) + b` keeps the carry of 8 bits |
| `*` | as many bits as both sides together |
| `a[3]` `a[7:4]` `a[k]` | one bit, some bits, the bit that a value names |
| `join(a, b)` | side by side, the first is the highest |
| `wide(a, 12)` | with more bits |
| `any(a)` `all(a)` `odd(a)` | 1 when one bit is 1, every bit, an odd number of bits |
| `choose(a, 0: x, 1: y, else: z)` | one of many |

Numbers are `12`, `1_000`, `0xFF` or `0b1010`, take the size that they need where they stand, and `-1` is all ones there. A narrow value gets zeros in front. A wide one is refused: say which bits you want.
Between two registers there are at most 200 operations one after the other.

## 4. Tests

`test <name> { }` starts right after a reset with every input at 0. In it, `a = 5;` sets an input, `step;` or `step 12;` lets the clock tick, `reset;` starts the registers
again, and `expect <formula>;` has to be other than 0. It may name registers, signals and outputs. A test has 100,000 steps at most.

## 5. Checks

| Check | It holds when |
|---|---|
| `behaves` | the tests hold, and the gates do the same as the formulas |
| `timing` | the slowest way fits into the clock at the slow corner, and nothing arrives too early at the fast one |
| `layout` | the finished drawing keeps the rules, and its metal joins what belongs together and nothing else |
| `area <= 5000 um2`, `power <= 1 mW` | the size of the whole chip, and an estimate with inputs that change at random |

The first three are made for every chip, whether the source asks or not.

## 6. The record

`mirum_chip_ir_v0_1`: `chip`, `process`, `clock`, `inputs`, `outputs`, `registers`, `signals`, `tests`, `checks` and `provenance`, in canonical JSON. A formula is a tree
`[operation, bits, ...]` with the operations `n` (number), `v` (value), `not and or xor add sub mul eq lt shl shr if join wide part any all odd`. Everything else is lowered to these:
`a > b` is `lt` the other way around, `choose` is a row of `if`, and `when` is one `if` for each register that it changes.

## 7. Diagnostics

**MEL-C044**: something that a chip does not have, or that has no meaning. **MEL-C045**: the text cannot be read. The others are those of the versions before: C005 names twice, C006 names nobody
defined, C010 units, C012 sizes and limits, C013 choices, C039 checks.

## 8. Gate

At least 10 right and 10 wrong sources; random formulas against plain arithmetic; formatting changes no meaning; older versions byte for byte the same (`backend/tests/test_reverie_chips.py`).
Random chips do as gates what they do as formulas, tick by tick; a gate that is swapped is found; 30 drawings with one planted fault each are found, every one (`mirum_terminal/tests/test_chips.py`). 12
frozen chips in `mirum_terminal/tests/chips`, the two examples and 80 random ones before KLayout, Magic, Netgen and Yosys (`mirum_terminal/tests/chips_outside.py`).
