"""N2d-2 / N2g: four reviewed pins; a lock must name exactly one pin's version, commit and SHA together.

The 0.2.0 pins (interim, 20c32cc) and the 0.2.1 pin share protocol, and the two 0.2.0 pins share version, so a
mix of one pin's value with another's is the case to refuse. Expected values are typed literals (current: publish
run 46486990443; 0.2.0: run 46371799869; interim: run 46101806587; first plate pin: kernel commit 3501017), never
read from the pin module. The delivered-path test builds locks without a protocol field: the lock carries only
name, version, commit and SHA, so the protocol is not part of what is matched.
"""
from __future__ import annotations

import itertools

import pytest

from engineering.program.adapters.native_pin import PIN, VERIFIABLE_PINS
from engineering.program.delivered import _native_versions_match_pin
from engineering.program.kernel import NativeVersion

# name -> (version, commit, sha)
PINS = {
    'plate-0.1.0': ('0.1.0', '3501017b40c07b77d9cd48c0e7c1dcee744fd5fb',
                    'b9d4f28d26049485fb3cbe7a7996c5f550180716e8951de7c05742a839f1e9bd'),
    'interim-0.2.0': ('0.2.0', '337706fdd4412b589c3fbd43fc26272f5c156305',
                      '39f640fd786825f9e2af3e66ae7816b8f844863e0bce2c706de900be06e01b75'),
    'v0.2.0': ('0.2.0', '20c32ccbf0f74fa3f156b54e2e84bdeef422cdd9',
               '49af18e26c87f61c5a405d0e03c0ad3032b62a88bf5f84bd15e04b3a91097cde'),
    'current-0.2.1': ('0.2.1', '80b849fdc67d76fc9a22e82002d101ba3a7019a5',
                      '93f54e40e88dc9bc9eed3a541473af4d49a16c9a37a60b2cd0213d5c426486dd'),
}
CURRENT, V020 = PINS['current-0.2.1'], PINS['v0.2.0']


def _lock(version, commit, sha):
    return (NativeVersion(name='mirum-native', version=version),
            NativeVersion(name='mirum-native-commit', version=commit),
            NativeVersion(name='mirum-native-sha256', version=sha))


# Locks built from fields of two different pins: for each ordered pair (a, b), a.commit+a.sha with b.version,
# a.commit with b.sha+b.version, and a.sha with b.commit+b.version. Locks equal to a real pin are dropped.
def _mixes():
    real = set(PINS.values())
    out = {}
    for (an, a), (bn, b) in itertools.permutations(PINS.items(), 2):
        out[f'{an}.commit+sha/{bn}.version'] = (b[0], a[1], a[2])
        out[f'{an}.commit/{bn}.sha+version'] = (b[0], a[1], b[2])
        out[f'{an}.sha/{bn}.commit+version'] = (b[0], b[1], a[2])
    return {k: v for k, v in out.items() if v not in real}


MIXES = _mixes()


def test_the_pin_module_holds_the_literals_above():
    assert [(p.version, p.commit, p.sha256) for p in VERIFIABLE_PINS] == list(PINS.values())
    assert VERIFIABLE_PINS[-1] == PIN


@pytest.mark.parametrize('name', list(PINS))
def test_a_lock_naming_each_reviewed_pin_verifies(name):
    assert _native_versions_match_pin(_lock(*PINS[name]))


def test_the_mix_set_covers_the_cases_that_matter():
    assert len(MIXES) >= 20
    # version-only mismatches between the two pins that share commit and sha with a real pin
    assert (CURRENT[0],) + V020[1:] in MIXES.values()   # 20c32cc commit+sha, version 0.2.1
    assert (V020[0],) + CURRENT[1:] in MIXES.values()   # 80b849f commit+sha, version 0.2.0


@pytest.mark.parametrize('name', list(MIXES))
def test_a_mix_of_fields_from_two_pins_is_refused(name):
    assert not _native_versions_match_pin(_lock(*MIXES[name]))


def test_the_version_only_mismatches_are_refused_by_name():
    assert not _native_versions_match_pin(_lock('0.2.1', V020[1], V020[2]))
    assert not _native_versions_match_pin(_lock('0.2.0', CURRENT[1], CURRENT[2]))


# representative set through the full delivered verifier
VERIFIED = ['plate-0.1.0', 'interim-0.2.0', 'v0.2.0', 'current-0.2.1']
DELIVERED_REFUSED = [
    ('0.2.1', V020[1], V020[2]),                         # version only: 20c32cc commit+sha with 0.2.1
    ('0.2.0', CURRENT[1], CURRENT[2]),                   # version only: new commit+sha with 0.2.0
    ('0.2.0', V020[1], CURRENT[2]),                      # 20c32cc commit with the new sha
    ('0.2.1', CURRENT[1], V020[2]),                      # new commit with the 20c32cc sha
    ('0.2.0', PINS['interim-0.2.0'][1], V020[2]),        # interim commit with the 20c32cc sha
    ('0.2.0', V020[1], PINS['interim-0.2.0'][2]),        # 20c32cc commit with the interim sha
    ('0.2.1', PINS['interim-0.2.0'][1], PINS['interim-0.2.0'][2]),  # interim commit+sha with 0.2.1
    ('0.1.0', V020[1], V020[2]),                         # 20c32cc commit+sha with the 0.1.0 version
]


@pytest.mark.parametrize('name', VERIFIED)
def test_the_full_delivered_path_verifies_each_reviewed_pin(name):
    from tests.test_program_n1c3_delivered import World, NATIVE
    record = World(NATIVE, b'S', versions=_lock(*PINS[name])).verify()
    assert record.verdict == 'verified', (record.verdict, record.reasons)


@pytest.mark.parametrize('fields', DELIVERED_REFUSED)
def test_the_full_delivered_path_refuses_a_mix(fields):
    from tests.test_program_n1c3_delivered import World, NATIVE
    record = World(NATIVE, b'S', versions=_lock(*fields)).verify()
    assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons
