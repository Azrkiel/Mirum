"""N2e-2 step 2: the probe and binary checks live in one shared helper that the plate adapter delegates to.

The behaviour of the plate adapter is pinned by test_program_n1c2_adapter.py and test_program_adapter_native_plate.py
(the regression net); these rows only prove the delegation, so the bay adapter can share the same code.
"""
from __future__ import annotations

import asyncio
import os

import pytest

from tests.test_program_n1c2_adapter import adapter_of, kernel_enabled, make_fake  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='ProcessRunner needs posix process groups')


def test_the_plate_adapter_checks_the_file_through_the_shared_helper(tmp_path, monkeypatch, fake_occt=None):
    from engineering.program.adapters import _native_common as common
    binary, pin = make_fake(tmp_path / 'b')
    seen = []

    def refuse(path, given_pin):
        seen.append((path, given_pin))
        raise common.Refused('probe_failed')

    monkeypatch.setattr(common, 'check_file', refuse)
    probe = asyncio.run(adapter_of(binary, pin).probe())
    assert not probe.available and probe.reasons == ('probe_failed',)
    assert seen == [(str(binary), pin)]


def test_the_helper_refuses_what_the_plate_adapter_refused(tmp_path):
    from engineering.program.adapters import _native_common as common
    binary, pin = make_fake(tmp_path / 'b')
    common.check_file(str(binary), pin)  # a pinned, owned, unwritable binary passes
    with pytest.raises(common.Refused) as missing:
        common.check_file(str(tmp_path / 'b' / 'nope'), pin)
    assert missing.value.reason == 'runtime_missing'
    other = type(pin)(sha256='0' * 64, commit=pin.commit, version=pin.version)
    with pytest.raises(common.Refused) as bad:
        common.check_file(str(binary), other)
    assert bad.value.reason == 'probe_failed'
    with pytest.raises(common.Refused):
        common.check_file('relative/path', pin)


def test_handshake_matching_is_exact():
    from engineering.program.adapters import _native_common as common
    from engineering.program.adapters.native_pin import PIN
    good = {'name': PIN.name, 'version': PIN.version, 'commit': PIN.commit, 'protocol': PIN.protocol}
    assert common.handshake_matches(good, PIN)
    assert not common.handshake_matches(dict(good, protocol='mirum_native_plate_v1'), PIN)
    assert not common.handshake_matches(dict(good, extra=1), PIN)
    assert not common.handshake_matches([], PIN)


def test_the_helper_never_imports_an_occt_adapter():
    from pathlib import Path
    from engineering.program.adapters import _native_common as common
    text = Path(common.__file__).read_text()
    assert 'adapters.occt' not in text and 'import occt' not in text and 'OcctAdapter' not in text


def test_the_probe_is_one_helper_and_the_plate_adapter_delegates_to_it(tmp_path, monkeypatch):
    from engineering.program.adapters import _native_common as common
    binary, pin = make_fake(tmp_path / 'b')
    seen = []

    async def probe(path, given_pin):
        seen.append((path, given_pin))

    monkeypatch.setattr(common, 'probe_binary', probe)
    result = asyncio.run(adapter_of(binary, pin).probe())
    assert result.available and seen == [(str(binary), pin)]
    assert [v.name for v in result.native_versions] == ['mirum-native', 'mirum-native-commit', 'mirum-native-sha256']


def test_probe_binary_normalizes_refusals_to_the_two_probe_reasons(tmp_path):
    from engineering.program.adapters import _native_common as common
    binary, pin = make_fake(tmp_path / 'b')
    asyncio.run(common.probe_binary(str(binary), pin))
    with pytest.raises(common.Refused) as missing:
        asyncio.run(common.probe_binary(str(tmp_path / 'b' / 'nope'), pin))
    assert missing.value.reason == 'runtime_missing'
    bad = type(pin)(sha256='0' * 64, commit=pin.commit, version=pin.version)
    with pytest.raises(common.Refused) as mismatch:
        asyncio.run(common.probe_binary(str(binary), bad))
    assert mismatch.value.reason == 'probe_failed'
