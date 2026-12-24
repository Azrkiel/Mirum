"""Build store keyed by the kernel binary (Reverie scale plan, U4.2, local half).

An entry records one unit's build under a key that is the SHA-256 of the unit's content hash and the build
environment (S2's ``BuildEnvironment``: adapter version, OCP wheel hash, tolerance policy, C library), so an entry
made by another kernel binary or C library is never found, and one that claims another environment is rejected.
Every blob is hash-checked on read (U1's ``ContentStore``).

The store is untrusted (R5's threat model). Nothing here certifies anything: ``check`` compares a stored entry with
a fresh build's outputs and reports any difference as a forged or stale entry; it never hands a stored certificate
or measurement to a caller as its own. Whether a stored build may stand in for rebuilding a part is Kevin's
decision (U4 plan, options A and B); until then the store holds entries for checking only.

PURE: stdlib only.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from engineering.program.content_store import ContentStore, canonical, sha256_hex

__all__ = ['BUILD_STORE_VERSION', 'BuildStore', 'entry_key']

BUILD_STORE_VERSION = 'mirum_build_store_v0_1'


def entry_key(unit_sha256: str, environment: dict) -> str:
    return sha256_hex(canonical({'version': BUILD_STORE_VERSION, 'unit': unit_sha256, 'environment': environment}))


@dataclass
class BuildStore:
    """``refs/build-<key>`` -> manifest {version, unit, environment, step_sha256, report_sha256,
    certificate_sha256}; the STEP bytes, the worker report and the certificate are blobs of their own."""

    store: ContentStore
    rejected: list = field(default_factory=list)  # {'unit', 'reason'} per entry found and refused, in order
    put_count: int = 0

    def put(self, unit: str, environment: dict, *, step: bytes, report: dict, certificate: dict) -> str:
        manifest = {'version': BUILD_STORE_VERSION, 'unit': unit, 'environment': dict(environment),
                    'step_sha256': self.store.put(step), 'report_sha256': self.store.put_json(report),
                    'certificate_sha256': self.store.put_json(certificate)}
        key = entry_key(unit, environment)
        self.store.set_ref('build-' + key, self.store.put_json(manifest))
        self.put_count += 1
        return key

    def _reject(self, unit: str, reason: str) -> None:
        self.rejected.append({'unit': unit, 'reason': reason})

    def get(self, unit: str, environment: dict) -> dict | None:
        """The entry's manifest and blobs ({'manifest', 'step', 'report', 'certificate'}), or None when there is
        none or it fails a check (the reason is recorded in ``rejected``; the entry is never used)."""
        key = entry_key(unit, environment)
        digest = self.store.ref('build-' + key)
        if digest is None:
            return None
        try:
            raw = self.store.get(digest)
            if raw is None:
                self._reject(unit, 'manifest_hash')
                return None
            manifest = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            self._reject(unit, 'manifest_unreadable')
            return None
        if not isinstance(manifest, dict) or manifest.get('version') != BUILD_STORE_VERSION:
            self._reject(unit, 'version')
            return None
        if manifest.get('unit') != unit:
            self._reject(unit, 'unit')
            return None
        env = manifest.get('environment')
        if not isinstance(env, dict) or env != dict(environment):
            reason = 'environment'
            if isinstance(env, dict):
                for name in ('ocp_wheel_sha256', 'c_library', 'adapter_version', 'tolerance_policy'):
                    if env.get(name) != environment.get(name):
                        reason = name
                        break
            self._reject(unit, reason)
            return None
        out = {'manifest': manifest}
        for name, field_name in (('step', 'step_sha256'), ('report', 'report_sha256'),
                                 ('certificate', 'certificate_sha256')):
            value = manifest.get(field_name)
            data = self.store.get(value) if isinstance(value, str) and len(value) == 64 else None
            if data is None:
                self._reject(unit, field_name)
                return None
            out[name] = data if name == 'step' else json.loads(data)
        return out

    def check(self, unit: str, environment: dict, *, step: bytes, report: dict, certificate: dict) -> str:
        """Compare a fresh build with the stored entry: 'missing', 'rejected', 'equal', or the first field that
        differs ('step', 'report', 'certificate', recorded as a rejection). The fresh build is always the result."""
        before = len(self.rejected)
        entry = self.get(unit, environment)
        if entry is None:
            return 'rejected' if len(self.rejected) > before else 'missing'
        for name, fresh in (('step', step), ('report', canonical(report)), ('certificate', canonical(certificate))):
            stored = entry[name] if name == 'step' else canonical(entry[name])
            if stored != fresh:
                self._reject(unit, name)
                return name
        return 'equal'
