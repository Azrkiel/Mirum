"""N2g: the kernel pin is the 0.2.1 image; VERIFIABLE_PINS keeps the 0.1.0, interim 0.2.0 and 0.2.0 pins.

Expected values are typed from the kernel publish runs 46486990443 (current, commit 80b849f), 46371799869 (0.2.0,
commit 20c32cc), 46101806587 (interim, commit 337706f) and the N1c-2 pin (kernel commit 3501017). They never come from the pin module under test.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from engineering.program.adapters import native_pin
from engineering.program.adapters.native_pin import PIN, VERIFIABLE_PINS, NativePin

REPO = Path(__file__).resolve().parents[2]

CURRENT_IMAGE = 'ghcr.io/azrkiel/mirum-native@sha256:141efffd924c35c0169ecb187a682ce876679c29e35e04fd65d8e195f6f995e3'
CURRENT_SHA = '93f54e40e88dc9bc9eed3a541473af4d49a16c9a37a60b2cd0213d5c426486dd'
CURRENT_COMMIT = '80b849fdc67d76fc9a22e82002d101ba3a7019a5'
V020_SHA = '49af18e26c87f61c5a405d0e03c0ad3032b62a88bf5f84bd15e04b3a91097cde'
V020_COMMIT = '20c32ccbf0f74fa3f156b54e2e84bdeef422cdd9'
OLD_SHA = 'b9d4f28d26049485fb3cbe7a7996c5f550180716e8951de7c05742a839f1e9bd'
OLD_COMMIT = '3501017b40c07b77d9cd48c0e7c1dcee744fd5fb'
INTERIM_SHA = '39f640fd786825f9e2af3e66ae7816b8f844863e0bce2c706de900be06e01b75'
INTERIM_COMMIT = '337706fdd4412b589c3fbd43fc26272f5c156305'
BINARY_PATH = '/opt/mirum-native/bin/mirum-native'


def test_the_current_pin_is_the_0_2_1_image():
    assert PIN.sha256 == native_pin.BINARY_SHA256 == CURRENT_SHA
    assert PIN.commit == native_pin.KERNEL_COMMIT == CURRENT_COMMIT
    assert PIN.version == native_pin.KERNEL_VERSION == '0.2.1'
    assert PIN.protocol == native_pin.PROTOCOL == 'mirum_native_v2'
    assert PIN.name == 'mirum-native'
    assert native_pin.IMAGE == CURRENT_IMAGE
    assert native_pin.BINARY_PATH == BINARY_PATH


def test_the_sha_file_and_the_pin_module_agree():
    sha_file = (REPO / 'native-kernel' / 'mirum-native.sha256').read_text()
    assert sha_file == f'{CURRENT_SHA}  {BINARY_PATH}\n'
    # Dockerfile.verify is not in the gate image; test_picogk_dockerfiles.py checks its COPY digest equals IMAGE


def test_verifiable_pins_is_old_interim_0_2_0_then_current():
    assert len(VERIFIABLE_PINS) == 4 and isinstance(VERIFIABLE_PINS, tuple)
    old, interim, v020, new = VERIFIABLE_PINS
    assert (old.sha256, old.commit, old.version, old.protocol, old.name) == (
        OLD_SHA, OLD_COMMIT, '0.1.0', 'mirum_native_plate_v1', 'mirum-native')
    assert (interim.sha256, interim.commit, interim.version, interim.protocol, interim.name) == (
        INTERIM_SHA, INTERIM_COMMIT, '0.2.0', 'mirum_native_v2', 'mirum-native')
    assert (v020.sha256, v020.commit, v020.version, v020.protocol, v020.name) == (
        V020_SHA, V020_COMMIT, '0.2.0', 'mirum_native_v2', 'mirum-native')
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
    old, interim, v020, new = VERIFIABLE_PINS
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
