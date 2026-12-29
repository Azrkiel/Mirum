"""The cells that chips are made of: the open SKY130 library ``sky130_fd_sc_hd``, packed by ``pack_sky130.py``. Lengths are whole nanometers."""
from __future__ import annotations

import hashlib
import json
import lzma
import re
from functools import lru_cache
from itertools import permutations
from pathlib import Path

FILE = Path(__file__).with_name('sky130_hd.json.xz')
SITE, ROW = 460, 2720  # nm: how wide the smallest step of a cell is, and how high every cell
PREFIX = 'sky130_fd_sc_hd__'
SUPPLIES = ('VPWR', 'VGND', 'VPB', 'VNB')
# What the mapper chooses from. The others are placed for their own work: clock, supply, filling.
LOGIC = '''inv_1 nand2_1 nand3_1 nand4_1 nor2_1 nor3_1 nor4_1 and2_1 and3_1 and4_1 or2_1 or3_1 or4_1 nand2b_1 nor2b_1 and2b_1 or2b_1 nand3b_1 nor3b_1 and3b_1 or3b_1 xor2_1 xnor2_1 mux2_1 maj3_1
a21o_1 a21oi_1 a22o_1 a22oi_1 a31o_1 a31oi_1 a211o_1 a211oi_1 a21bo_1 a21boi_0 o21a_1 o21ai_1 o22a_1 o22ai_1 o31a_1 o31ai_1 o211a_1 o211ai_1 o21ba_1 o21bai_1 a2bb2o_1 o2bb2a_1'''.split()


@lru_cache
def load() -> dict:
    return json.loads(lzma.decompress(FILE.read_bytes()))


@lru_cache
def sha256() -> str:
    return hashlib.sha256(FILE.read_bytes()).hexdigest()


def cell(name: str) -> dict:
    return load()['cells'][name]


def sites(name: str) -> int:
    return cell(name)['size'][0] // SITE


@lru_cache(None)
def inputs(name: str) -> tuple:
    return tuple(p for p, v in cell(name)['pins'].items() if v.get('dir') == 'input')


@lru_cache(None)
def outputs(name: str) -> tuple:
    return tuple(p for p, v in cell(name)['pins'].items() if v.get('dir') == 'output')


@lru_cache(None)
def formula(name: str, pin: str):
    """A function from the values of the inputs, each a whole number whose bits are many cases at once, and a mask of ones, to the output."""
    text = cell(name)['pins'][pin]['is']
    words = {p: f'v[{k}]' for k, p in enumerate(inputs(name))}
    code = re.sub(r'[A-Za-z_]\w*', lambda m: words[m.group()], text).replace('!', '~')
    if text in ('0', '1'):
        return lambda v, ones, one=text == '1': ones if one else 0
    return eval(f'lambda v, ones: ({code}) & ones')  # noqa: S307 - the text is the library's own, read from a file that ships with Mirum


def column(k: int, n: int) -> int:
    """The k-th of n inputs over all 2**n cases."""
    return sum(1 << c for c in range(1 << n) if c >> k & 1)


@lru_cache
def matches() -> dict:
    """{how many inputs: {the table of a function: [(sites, cell, which leaf goes to each input, which of these are turned around)]}}"""
    out: dict = {n: {} for n in range(1, 5)}
    for name in LOGIC:
        pins, (out_pin,) = inputs(name), outputs(name)
        n, f = len(pins), formula(name, out_pin)
        ones, seen = (1 << (1 << n)) - 1, set()
        for order in permutations(range(n)):
            for flipped in range(1 << n):  # by leaf
                table = f([column(leaf, n) ^ (ones if flipped >> leaf & 1 else 0) for leaf in order], ones)
                if (table, flipped) not in seen:
                    seen.add((table, flipped))
                    out[n].setdefault(table, []).append((sites(name), name, order, flipped))
    best = {}
    for n, tables in out.items():
        best[n] = {}
        for table, there in tables.items():
            by: dict = {}
            for m in sorted(there):
                by.setdefault(m[3], m)
            best[n][table] = sorted(by.values())
    return best
