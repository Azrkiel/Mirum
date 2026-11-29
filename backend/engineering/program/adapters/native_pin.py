"""The pinned mirum-native kernel binary (N1c-2).

These values are code, not configuration: nothing in the environment can change what the adapter accepts.
The same SHA-256 is committed in ``native-kernel/mirum-native.sha256`` (sha256sum format) for the image
build, and a test keeps the two equal. A new kernel is a reviewed change to this file.

The values come from the mirum-kernel 0.2.0 interim image (kernel commit 337706f, publish run 46101806587,
artifact ``mirum-native-pin.json``). N2e-2 moved the pin from commit 3501017 (CI run 45939498059); that pin
stays in ``VERIFIABLE_PINS`` so old native plate locks still verify. Builds and probes accept only ``PIN``.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ['NativePin', 'PIN', 'IMAGE', 'BINARY_PATH', 'BINARY_SHA256', 'KERNEL_COMMIT', 'KERNEL_VERSION',
           'PROTOCOL', 'MAX_BINARY_BYTES', 'VERIFIABLE_PINS']

IMAGE = 'ghcr.io/azrkiel/mirum-native@sha256:9fb406aa01a32258085de2b7a6ddb7578e4cf6230d5152ae0b4a407be5bb8dce'
BINARY_PATH = '/opt/mirum-native/bin/mirum-native'
BINARY_SHA256 = '39f640fd786825f9e2af3e66ae7816b8f844863e0bce2c706de900be06e01b75'
KERNEL_COMMIT = '337706fdd4412b589c3fbd43fc26272f5c156305'
KERNEL_VERSION = '0.2.0'
PROTOCOL = 'mirum_native_v2'
MAX_BINARY_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class NativePin:
    sha256: str
    commit: str
    version: str
    protocol: str = PROTOCOL
    name: str = 'mirum-native'


PIN = NativePin(sha256=BINARY_SHA256, commit=KERNEL_COMMIT, version=KERNEL_VERSION)


# Reviewed, in code (never configuration): the pins a delivered lock may name. The verifier always measures with
# OCCT and never runs the old binary. Builds and probes use PIN only.
VERIFIABLE_PINS = (
    NativePin(sha256='b9d4f28d26049485fb3cbe7a7996c5f550180716e8951de7c05742a839f1e9bd',
              commit='3501017b40c07b77d9cd48c0e7c1dcee744fd5fb', version='0.1.0',
              protocol='mirum_native_plate_v1'),
    PIN,
)
