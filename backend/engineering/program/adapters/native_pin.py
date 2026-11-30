"""The pinned mirum-native kernel binary (N1c-2).

These values are code, not configuration: nothing in the environment can change what the adapter accepts.
The same SHA-256 is committed in ``native-kernel/mirum-native.sha256`` (sha256sum format) for the image
build, and a test keeps the two equal. A new kernel is a reviewed change to this file.

The values come from the final mirum-kernel 0.2.0 image (kernel commit 20c32cc, publish run 46371799869,
artifact ``mirum-native-pin.json``). N2d-2 moved the pin from the interim 0.2.0 image (commit 337706f, run
46101806587); that pin and the first plate pin (commit 3501017, CI run 45939498059) stay in
``VERIFIABLE_PINS`` so delivered locks naming them still verify. Builds and probes accept only ``PIN``.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ['NativePin', 'PIN', 'IMAGE', 'BINARY_PATH', 'BINARY_SHA256', 'KERNEL_COMMIT', 'KERNEL_VERSION',
           'PROTOCOL', 'MAX_BINARY_BYTES', 'VERIFIABLE_PINS']

IMAGE = 'ghcr.io/azrkiel/mirum-native@sha256:953bdfc133f2ed74ddb82408759a77f845629cef94072c8206273ecd9e57c5e8'
BINARY_PATH = '/opt/mirum-native/bin/mirum-native'
BINARY_SHA256 = '49af18e26c87f61c5a405d0e03c0ad3032b62a88bf5f84bd15e04b3a91097cde'
KERNEL_COMMIT = '20c32ccbf0f74fa3f156b54e2e84bdeef422cdd9'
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


# Reviewed, in code (never configuration): the pins a delivered lock may name, oldest first (index 0 is the
# first plate pin, 0.1.0). The verifier always measures with OCCT and never runs an old binary. Builds and probes use PIN only.
VERIFIABLE_PINS = (
    NativePin(sha256='b9d4f28d26049485fb3cbe7a7996c5f550180716e8951de7c05742a839f1e9bd',
              commit='3501017b40c07b77d9cd48c0e7c1dcee744fd5fb', version='0.1.0',
              protocol='mirum_native_plate_v1'),
    NativePin(sha256='39f640fd786825f9e2af3e66ae7816b8f844863e0bce2c706de900be06e01b75',
              commit='337706fdd4412b589c3fbd43fc26272f5c156305', version='0.2.0',
              protocol='mirum_native_v2'),
    PIN,
)
