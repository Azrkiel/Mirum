"""N2d-2: the interim and final 0.2.0 pins share version and protocol, so only commit and SHA tell them apart.

Expected values are typed literals (final: publish run 46371799869; interim: run 46101806587), never read from
the pin module. A lock mixing one pin's commit with the other's SHA must be refused.
"""
from __future__ import annotations

from engineering.program.adapters.native_pin import PIN, VERIFIABLE_PINS
from engineering.program.delivered import _native_versions_match_pin
from engineering.program.kernel import NativeVersion

FINAL_SHA = '49af18e26c87f61c5a405d0e03c0ad3032b62a88bf5f84bd15e04b3a91097cde'
FINAL_COMMIT = '20c32ccbf0f74fa3f156b54e2e84bdeef422cdd9'
INTERIM_SHA = '39f640fd786825f9e2af3e66ae7816b8f844863e0bce2c706de900be06e01b75'
INTERIM_COMMIT = '337706fdd4412b589c3fbd43fc26272f5c156305'


def _lock(commit, sha, version='0.2.0'):
    return (NativeVersion(name='mirum-native', version=version),
            NativeVersion(name='mirum-native-commit', version=commit),
            NativeVersion(name='mirum-native-sha256', version=sha))


def test_the_pin_module_holds_the_literals_above():
    assert (PIN.commit, PIN.sha256) == (FINAL_COMMIT, FINAL_SHA)
    assert (VERIFIABLE_PINS[1].commit, VERIFIABLE_PINS[1].sha256) == (INTERIM_COMMIT, INTERIM_SHA)


def test_a_lock_naming_the_final_pin_verifies():
    assert _native_versions_match_pin(_lock(FINAL_COMMIT, FINAL_SHA))


def test_a_lock_naming_the_interim_0_2_0_pin_still_verifies():
    assert _native_versions_match_pin(_lock(INTERIM_COMMIT, INTERIM_SHA))


def test_the_interim_commit_with_the_final_sha_is_refused():
    assert not _native_versions_match_pin(_lock(INTERIM_COMMIT, FINAL_SHA))


def test_the_final_commit_with_the_interim_sha_is_refused():
    assert not _native_versions_match_pin(_lock(FINAL_COMMIT, INTERIM_SHA))


def test_the_full_delivered_verifier_path_agrees():
    from tests.test_program_n1c3_delivered import World, NATIVE
    for commit, sha in ((FINAL_COMMIT, FINAL_SHA), (INTERIM_COMMIT, INTERIM_SHA)):
        record = World(NATIVE, b'S', versions=_lock(commit, sha)).verify()
        assert record.verdict == 'verified', (record.verdict, record.reasons)
    for commit, sha in ((INTERIM_COMMIT, FINAL_SHA), (FINAL_COMMIT, INTERIM_SHA)):
        record = World(NATIVE, b'S', versions=_lock(commit, sha)).verify()
        assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons
