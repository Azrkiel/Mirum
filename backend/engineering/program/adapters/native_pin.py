"""The pinned mirum-native kernel binary (N1c-2).

These values are code, not configuration: nothing in the environment can change what the adapter accepts.
The same SHA-256 is committed in ``native-kernel/mirum-native.sha256`` (sha256sum format) for the image
build, and a test keeps the two equal. A new kernel is a reviewed change to this file.

The values come from the mirum-kernel 0.2.1 image (kernel commit 80b849f, kernel PR #20, publish run
46486990443, artifact ``mirum-native-pin.json``). The earlier pins stay in ``VERIFIABLE_PINS`` so delivered
locks naming them still verify: the 0.2.0 image (commit 20c32cc, run 46371799869), the interim 0.2.0 image
(commit 337706f, run 46101806587) and the first plate pin (commit 3501017, CI run 45939498059). Builds and
probes accept only ``PIN``.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ['NativePin', 'PIN', 'IMAGE', 'BINARY_PATH', 'BINARY_SHA256', 'KERNEL_COMMIT', 'KERNEL_VERSION',
           'PROTOCOL', 'MAX_BINARY_BYTES', 'VERIFIABLE_PINS']

IMAGE = 'ghcr.io/azrkiel/mirum-native@sha256:141efffd924c35c0169ecb187a682ce876679c29e35e04fd65d8e195f6f995e3'
BINARY_PATH = '/opt/mirum-native/bin/mirum-native'
BINARY_SHA256 = '93f54e40e88dc9bc9eed3a541473af4d49a16c9a37a60b2cd0213d5c426486dd'
KERNEL_COMMIT = '80b849fdc67d76fc9a22e82002d101ba3a7019a5'
KERNEL_VERSION = '0.2.1'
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
    NativePin(sha256='49af18e26c87f61c5a405d0e03c0ad3032b62a88bf5f84bd15e04b3a91097cde',
              commit='20c32ccbf0f74fa3f156b54e2e84bdeef422cdd9', version='0.2.0',
              protocol='mirum_native_v2'),
    PIN,
)
