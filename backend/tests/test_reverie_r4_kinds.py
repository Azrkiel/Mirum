"""Reverie 0.5 (R4): typed faces and edges (LANGUAGE-0.5.md section 2)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.semantic import compile_construction
from engineering.program.certificate import certificate
from engineering.program.source_map import source_map

ROOT = Path(__file__).resolve().parents[2]


def _script():
    spec = importlib.util.spec_from_file_location('mel_r4', ROOT / 'scripts/mel_r4.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SLOT = ('[["start", 0 mm, 0 mm], ["line", "u", 30 mm, "horizontal"], ["arc", "via", 5 mm, 5 mm, "u", 30 mm, "v", '
        '10 mm], ["line", "u", 0 mm, "horizontal"], ["close"]]')
EXTRUDE = f'  sketch s {{ plane = "XY"; offset = 0 mm; profile = {SLOT}; }}\n  extrude e {{ profile = s; distance = 6 mm; }}\n'


def _src(body: str, version: str = '0.5') -> bytes:
    return f'language mirum "{version}";\ndesign d {{\n{body}}}\n'.encode()


def _refusal(src: bytes):
    with pytest.raises(ReverieError) as info:
        compile_construction(src)
    return info.value.diagnostic


def test_corpus_is_frozen():
    mod = _script()
    data = mod.FROZEN.read_bytes()
    assert mod.FROZEN_CORPUS_SHA256 and hashlib.sha256(data).hexdigest() == mod.FROZEN_CORPUS_SHA256
    corpus = json.loads(data)
    assert corpus['counts']['negative'] >= 20


def test_pure_gate_passes_on_the_frozen_corpus():
    mod = _script()
    result = mod.pure_gate(mod.load_corpus())
    assert result['item1']['pass'], [p for p in result['positives'] if not p['ok']]
    assert result['item2']['pass'], [n for n in result['negatives'] if not n['ok']]


def test_kinds_are_checked_only_in_0_5():
    body = EXTRUDE + '  shell h { target = e; remove = e.side_2; thickness = 0.5 mm; }\n'
    compile_construction(_src(body, '0.4'))  # 0.4 sends it to the kernel
    d = _refusal(_src(body))
    assert d.code == 'MEL-C033' and (d.span.start.line, d.span.start.column) == (5, 34)
    assert 'cylindrical face' in d.message


def test_a_tangent_edge_cannot_be_filleted():
    d = _refusal(_src(EXTRUDE + '  fillet f { target = e; edges = e.side_edges; radius = 0.5 mm; }\n'))
    assert d.code == 'MEL-C033' and 'side_edge_2' in d.message and 'tangent' in d.message
    compile_construction(_src(EXTRUDE + '  fillet f { target = e; edges = [e.side_edge_1, e.end_edges]; '
                                        'radius = 0.5 mm; }\n'))


def test_ir_is_the_0_4_ir_and_the_certificate_lists_kind_obligations():
    body = EXTRUDE + '  fillet f { target = e; edges = [e.side_edge_1, e.end_edges]; radius = 0.5 mm; }\n'
    c5, c4 = compile_construction(_src(body)), compile_construction(_src(body, '0.4'))
    a, b = json.loads(c5.ir_bytes), json.loads(c4.ir_bytes)
    assert (a.pop('language_version'), a.pop('compiler_version')) == ('0.5', 'mirum_mel_compiler_v0_5')
    b.pop('language_version'), b.pop('compiler_version')
    a['provenance'].pop('source_sha256'), b['provenance'].pop('source_sha256')
    assert a == b
    smap = source_map(_src(body))
    cert = certificate(c5, smap)
    kinds = [(o['id'], o['value'], o['holds']) for o in cert['obligations'] if o['unit'] == 'kind']
    assert kinds == [('f.edges.0', 'corner', True), ('f.edges.1', 'corner', True)]
    assert mirum_recheck.recheck(smap, ir_bytes=c5.ir_bytes, certificate=cert, source=_src(body))['agree']
    cert4 = certificate(c4, source_map(_src(body, '0.4')))
    assert not [o for o in cert4['obligations'] if o['unit'] == 'kind']


def test_a_part_interface_records_kinds_and_exact_planes():
    src = ('language mirum "0.5";\npart p\n  export top = e.end_cap;\n  export wall = e.side_2;\n'
           '  export joints = e.side_edges;\n{\n' + EXTRUDE + '}\n').encode()
    c = compile_construction(src)
    exports = {e['name']: e['geometry'] for e in c.interface['exports']}
    assert exports['top'] == {'surface': 'planar', 'plane': {'point': ['0', '0', '6'], 'normal': ['0', '0', '1']}}
    assert exports['wall'] == {'surface': 'cylindrical'}
    assert [m['corner'] for m in exports['joints']['members']] == [True, False, False, True]
    assert mirum_recheck.derive_program(source_map(src))['unit']['interface'] == c.interface


def test_a_0_4_interface_is_unchanged():
    src = ('language mirum "0.4";\npart p\n  export top = e.end_cap;\n{\n' + EXTRUDE + '}\n').encode()
    assert 'geometry' not in compile_construction(src).interface['exports'][0]


def test_revolve_kinds():
    mod = _script()
    prof = mod.lathe(12, 8)
    base = (f'  sketch s {{ plane = "XZ"; offset = 0 mm; profile = {prof}; }}\n'
            '  revolve r { profile = s; axis = "Z"; angle = 90 deg; }\n')
    want = {1: 'planar', 2: 'cylindrical', 3: 'conical', 4: 'toroidal', 5: 'spherical', 6: 'face that sweeps no'}
    for k, kind in want.items():
        body = base + f'  shell h {{ target = r; remove = r.side_{k}; thickness = 0.5 mm; }}\n'
        if kind == 'planar':
            compile_construction(_src(body))
            continue
        d = _refusal(_src(body))
        assert d.code == 'MEL-C033' and kind in d.message, (k, d.message)
