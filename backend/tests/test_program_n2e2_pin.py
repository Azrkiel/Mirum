"""N2e-2 step 1: the kernel pin moves to the 0.2.0 interim image, and VERIFIABLE_PINS keeps the old pin.

Expected values are typed from the kernel publish run 46101806587 (artifact mirum-native-pin.json, downloaded
and compared on 2026-11-28) and from the N1c-2 pin (kernel commit 3501017). They never come from the pin module
under test.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from engineering.program.adapters import native_pin
from engineering.program.adapters.native_pin import PIN, VERIFIABLE_PINS, NativePin

REPO = Path(__file__).resolve().parents[2]

NEW_IMAGE = 'ghcr.io/azrkiel/mirum-native@sha256:9fb406aa01a32258085de2b7a6ddb7578e4cf6230d5152ae0b4a407be5bb8dce'
NEW_SHA = '39f640fd786825f9e2af3e66ae7816b8f844863e0bce2c706de900be06e01b75'
NEW_COMMIT = '337706fdd4412b589c3fbd43fc26272f5c156305'
OLD_SHA = 'b9d4f28d26049485fb3cbe7a7996c5f550180716e8951de7c05742a839f1e9bd'
OLD_COMMIT = '3501017b40c07b77d9cd48c0e7c1dcee744fd5fb'
BINARY_PATH = '/opt/mirum-native/bin/mirum-native'


def test_the_current_pin_is_the_0_2_0_interim_image():
    assert PIN.sha256 == native_pin.BINARY_SHA256 == NEW_SHA
    assert PIN.commit == native_pin.KERNEL_COMMIT == NEW_COMMIT
    assert PIN.version == native_pin.KERNEL_VERSION == '0.2.0'
    assert PIN.protocol == native_pin.PROTOCOL == 'mirum_native_v2'
    assert PIN.name == 'mirum-native'
    assert native_pin.IMAGE == NEW_IMAGE
    assert native_pin.BINARY_PATH == BINARY_PATH


def test_the_three_pin_places_agree():
    sha_file = (REPO / 'native-kernel' / 'mirum-native.sha256').read_text()
    assert sha_file == f'{NEW_SHA}  {BINARY_PATH}\n'
    copies = [line for line in (REPO / 'Dockerfile.verify').read_text().splitlines()
              if re.match(r'COPY\s+--from=ghcr\.io/azrkiel/mirum-native', line)]
    assert len(copies) == 1
    assert copies[0] == f'COPY --from={NEW_IMAGE} {BINARY_PATH} {BINARY_PATH}'
    assert '98e503588daab23582eb6ca531b69b341e8422a3072c86524f398cbfe4afe09d' not in (
        REPO / 'Dockerfile.verify').read_text()


def test_verifiable_pins_is_the_old_pin_then_the_current_pin():
    assert len(VERIFIABLE_PINS) == 2 and isinstance(VERIFIABLE_PINS, tuple)
    old, new = VERIFIABLE_PINS
    assert (old.sha256, old.commit, old.version, old.protocol, old.name) == (
        OLD_SHA, OLD_COMMIT, '0.1.0', 'mirum_native_plate_v1', 'mirum-native')
    assert new == PIN


def _versions(pin_like):
    from engineering.program.kernel import NativeVersion
    return (NativeVersion(name='mirum-native', version=pin_like.version),
            NativeVersion(name='mirum-native-commit', version=pin_like.commit),
            NativeVersion(name='mirum-native-sha256', version=pin_like.sha256))


def test_the_verifier_accepts_a_lock_naming_either_pin_in_the_tuple():
    from engineering.program.delivered import _native_versions_match_pin
    for pin in VERIFIABLE_PINS:
        assert _native_versions_match_pin(_versions(pin))
    assert _native_versions_match_pin(_versions(NativePin(sha256=OLD_SHA, commit=OLD_COMMIT, version='0.1.0')))


def test_the_verifier_refuses_an_unknown_pin_and_a_mix_of_two_known_pins():
    from engineering.program.delivered import _native_versions_match_pin
    from engineering.program.kernel import NativeVersion
    unknown = NativePin(sha256='0' * 64, commit='1' * 40, version='0.3.0')
    assert not _native_versions_match_pin(_versions(unknown))
    old, new = VERIFIABLE_PINS
    mixed = (NativeVersion(name='mirum-native', version=old.version),
             NativeVersion(name='mirum-native-commit', version=new.commit),
             NativeVersion(name='mirum-native-sha256', version=new.sha256))
    assert not _native_versions_match_pin(mixed)
    assert not _native_versions_match_pin(())
    assert not _native_versions_match_pin(_versions(new) + (NativeVersion(name='extra', version='1'),))


def test_builds_and_probes_accept_only_the_current_pin():
    from engineering.program.adapters import native
    from engineering.program.adapters.native import NativePlateAdapter
    assert NativePlateAdapter()._pin == PIN
    assert 'VERIFIABLE_PINS' not in Path(native.__file__).read_text()


def test_an_old_3501017_native_plate_lock_still_verifies_and_an_unknown_pin_is_refused():
    from tests.test_program_n1c3_delivered import World, NATIVE
    old_world = World(NATIVE, b'OLD-LOCK-STEP', versions=_versions(VERIFIABLE_PINS[0]))
    record = old_world.verify()
    assert record.verdict == 'verified', (record.verdict, record.reasons)
    assert [v.version for v in record.native_versions] == ['0.1.0', OLD_COMMIT, OLD_SHA]
    unknown = NativePin(sha256='0' * 64, commit='1' * 40, version='0.3.0')
    refused = World(NATIVE, b'S', versions=_versions(unknown)).verify()
    assert refused.verdict == 'unavailable' and 'lock_mismatch' in refused.reasons


def test_the_method_version_still_covers_the_pin_file():
    from engineering.program import delivered
    assert 'native_pin.py' in [p.name for p in delivered.METHOD_SOURCES]
