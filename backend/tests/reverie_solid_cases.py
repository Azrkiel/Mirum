"""Reverie 0.7: right and wrong examples of ``solid``, written before the first scored run (LANGUAGE-0.7.md section 9).

Each is (its name, the whole text, 'ok' or the code of the refusal, what stands where the refusal points).
"""
from __future__ import annotations

FILE = 'sha256:' + '0123456789abcdef' * 4
F = f'file = {FILE};'


def solid(body: str = F, header: str = '', name: str = 'motor', version: str = '0.7') -> str:
    return f'language mirum "{version}";\nsolid {name}\n  {header}\n{{\n  {body}\n}}\n'


def cases() -> list[tuple]:
    right = [
        solid(),
        solid(header='export shaft = [0 mm, 0 mm, 48 mm];'),
        solid(F + ' maker = "Some maker"; number = "17HS4401";', 'export shaft = [0 mm, 0 mm, 48 mm]; export mount_1 = [15.5 mm, 15.5 mm, 40 mm];'),
        solid('number = "608-2RS"; ' + F),
        solid('maker = "Größe & Söhne"; ' + F),
        solid('let tall = 48 mm; ' + F, 'export top = [0 mm, 0 mm, tall];'),
        solid(F + ' let tall = 48 mm; let half = tall / 2;', 'export middle = [-half, 0 mm, half + 1 in];'),
        solid('// what the maker sent\n  ' + F + ' // as it came', '// where the shaft ends\n  export shaft = [0 mm, 0 mm, 1.5 cm];'),
        solid(F + f' maker = "{"m" * 200}";'),
        solid(name='nema_17', header='export a = [0.1 mm, -0.2 mm, 0 mm]; export b = [0.1 mm, -0.2 mm, 0 mm];'),
        solid('let at = [1 mm, 2 mm, 3 mm]; ' + F),
    ]
    wrong = [
        (solid(''), 'MEL-C042', 'motor'),
        (solid('maker = "Some maker";'), 'MEL-C042', 'motor'),
        (solid('file = "motor.step";'), 'MEL-C042', '"motor.step"'),
        (solid('file = motor;'), 'MEL-C042', 'motor;'),
        (solid('file = sha256:12ab;'), 'MEL-C042', 'sha256:12ab'),
        (solid(F.replace('abcdef', 'ABCDEF')), 'MEL-C042', 'sha256:0123456789ABCDEF'),
        (solid(F + ' ' + F), 'MEL-C005', F),
        (solid(F + ' weight = 280 g;'), 'MEL-C003', 'weight'),
        (solid(F + ' maker = 12 mm;'), 'MEL-C009', '12 mm'),
        (solid(F + f' maker = {FILE};'), 'MEL-C009', FILE),
        (solid(F + ' number = "";'), 'MEL-C012', '""'),
        (solid(F + f' number = "{"9" * 201}";'), 'MEL-C012', '"9'),
        (solid(F + ' extrude b { profile = s; distance = 4 mm; }'), 'MEL-C042', 'extrude b'),
        (solid(F + ' name top = motor.end_cap;'), 'MEL-C042', 'name top'),
        (solid(F, 'export top = motor.end_cap;'), 'MEL-C042', 'motor.end_cap'),
        (solid(F, 'export top = [0 mm, 1 mm];'), 'MEL-C042', '[0 mm'),
        (solid(F, 'export top = 4 mm;'), 'MEL-C042', '4 mm'),
        (solid(F, 'export top = [0 mm, 0 mm, 90 deg];'), 'MEL-C010', '90 deg'),
        (solid(F, 'export top = [0 mm, 0 mm, 10 mm / 3];'), 'MEL-C012', '10 mm / 3'),
        (solid(F, 'export a = [0 mm, 0 mm, 0 mm]; export a = [0 mm, 0 mm, 1 mm];'), 'MEL-C005', 'a = [0 mm, 0 mm, 1'),
        (solid(F, 'export top = [0 mm, 0 mm, tall];'), 'MEL-C006', 'tall'),
        (solid(F, 'ensures measured volume(motor) <= 4 mm;'), 'MEL-C042', 'ensures'),
        (solid(name='Motor'), 'MEL-S010', 'Motor'),
        (solid(version='0.5'), 'MEL-P004', 'solid'),
        ('language mirum "0.7";\npart motor\n{\n  ' + F + '\n}\n', 'MEL-C040', 'part'),
    ]
    return [(f'solid.right.{k}', text, 'ok', '') for k, text in enumerate(right, 1)] + \
        [(f'solid.wrong.{k}', *row) for k, row in enumerate(wrong, 1)]
