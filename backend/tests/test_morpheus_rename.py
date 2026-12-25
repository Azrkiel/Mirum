"""Morpheus, the kernel that was called mirum-native (renamed 2026-12-24): a new name for the same backend.

``backend = "morpheus"`` and ``backend = "mirum-native"`` must be one choice. Write c(s) for the compiled program of a
source s and r(s) for s with the name replaced. The tests check, over a finite grid of designs:

- r preserves everything that is saved: c(r(s)) and c(s) differ in the hash of the source text and nothing else;
- r preserves refusals: r(s) is refused exactly when s is, with the same code at the same place;
- the name map is a function into the known ids, fixed on every id, so no second meaning is possible.

No CAD, no native binary.
"""
from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.semantic import BACKEND_NAMES, CAPABILITY_SCHEMAS, compile_source
from engineering.program.hashing import canonical_json, execution_lock_v0_3_sha256
from engineering.program.ir import execution_lock_v0_3
from engineering.program.kernel import NativeVersion, ProbeResult, ToleranceConvention, backend_lock, make_description

FIXTURES = Path(__file__).resolve().parents[1] / 'engineering' / 'fixtures'
ID, NAME = 'mirum-native', 'morpheus'
OCCT = b'backend = "occt"'
PLATE = {p: (FIXTURES / 'editable_plate' / p).read_bytes() for p in ('edge.mir', 'datum.mir')}
BAY = (FIXTURES / 'equipment_bay' / 'nominal.mir').read_bytes()
OTHERS = {'beam': FIXTURES / 'structural' / 'cantilever.mir', 'thermal': FIXTURES / 'thermal' / 'bar.mir',
          'picogk': FIXTURES / 'picogk' / 'reference.mir'}


def _swap(source: bytes, old: bytes, new: bytes) -> bytes:
    assert source.count(old) == 1
    return source.replace(old, new)


def plates():
    for intent, width, height in itertools.product(('edge.mir', 'datum.mir'), (80, 100, 120), (40, 50, 60)):
        source = _swap(PLATE[intent], b'width = 80 mm', b'width = %d mm' % width)
        yield f'plate-{intent[:-4]}-{width}x{height}', _swap(source, b'height = 50 mm', b'height = %d mm' % height)


def bays():
    for count, angle, supplier in itertools.product((8, 10, 12), (0, 90), ('nominal', 'supplier-shifted')):
        source = _swap(BAY, b'module_count = 10', b'module_count = %d' % count)
        source = _swap(source, b'preferred_angle = 0 deg', b'preferred_angle = %d deg' % angle)
        yield f'bay-{count}-{angle}-{supplier}', _swap(source, b'"nominal"', b'"%s"' % supplier.encode())


DESIGNS = dict([*plates(), *bays()])


def named(source: bytes, name: str) -> bytes:
    return _swap(source, OCCT, b'backend = "%s"' % name.encode())


def lock(ir):
    tolerances = (ToleranceConvention(name='length', value=1e-6, unit='mm', source='rename-test'),)
    description = make_description(ID, mode='native', adapter_version='native_1', tolerances=tolerances)
    probe = ProbeResult(backend=ID, mode='native', available=True,
                        native_versions=(NativeVersion(name=ID, version='0.2.1'),))
    return execution_lock_v0_3(ir, backend_lock(description, probe))


def saved(program) -> dict:
    """Everything the revision store keeps or hashes, without the hash of the source text itself."""
    provenance = program.ir.provenance.model_copy(update={'source_sha256': '0' * 64})
    return {'ir': canonical_json(program.ir.model_copy(update={'provenance': provenance})),
            'semantic': program.semantic_sha256, 'brief': program.brief_sha256,
            'lock': execution_lock_v0_3_sha256(lock(program.ir)),
            'versions': (program.language_version, program.compiler_version)}


def refusal(source: bytes):
    with pytest.raises(ReverieError) as caught:
        compile_source(source)
    d = caught.value.diagnostic
    return d.code, d.field, d.ir_code, d.span.start.offset, d.message


@pytest.mark.parametrize('design', DESIGNS)
def test_both_names_give_the_same_saved_program(design):
    old, new = (compile_source(named(DESIGNS[design], name)) for name in (ID, NAME))
    assert saved(new) == saved(old)
    assert new.ir.execution.backend == ID
    assert new.source_sha256 != old.source_sha256  # the text differs, and the record says so
    assert NAME not in canonical_json(new.ir) + canonical_json(lock(new.ir))


def test_the_designs_are_all_different():
    """The comparison above would mean little if the grid collapsed to a few programs."""
    assert len(DESIGNS) == 18 + 12
    assert len({compile_source(named(s, NAME)).semantic_sha256 for s in DESIGNS.values()}) == len(DESIGNS)


@pytest.mark.parametrize('kind', OTHERS)
def test_a_capability_without_the_kernel_refuses_both_names_alike(kind):
    source = OTHERS[kind].read_bytes()
    other = b'backend = "picogk"' if kind == 'picogk' else OCCT
    old, new = (refusal(_swap(source, other, b'backend = "%s"' % n.encode())) for n in (ID, NAME))
    assert new[:4] == old[:4] and new[0] == 'MEL-S012'
    assert repr(ID) in old[4] and repr(NAME) in new[4]  # each message quotes what the person wrote


@pytest.mark.parametrize('name', ['Morpheus', 'MORPHEUS', 'morpheus ', 'morpheus-native', 'mirum-kernel',
                                  'mirum_native'])
def test_no_other_spelling_is_accepted(name):
    assert refusal(named(PLATE['edge.mir'], name))[0] == 'MEL-S012'


def test_the_name_map_gives_every_name_one_meaning():
    ids = {b for schema in CAPABILITY_SCHEMAS.values() for b in schema.backends}
    assert BACKEND_NAMES == {NAME: ID}
    assert set(BACKEND_NAMES.values()) <= ids and not set(BACKEND_NAMES) & ids


def test_the_formatter_keeps_the_name_the_person_wrote():
    for name in (ID, NAME):
        text = format_source(named(PLATE['edge.mir'], name))
        assert f'backend = "{name}";' in text and format_source(text) == text
