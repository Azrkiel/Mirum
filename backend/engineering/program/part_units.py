"""Reverie 0.4 (U2): models of part units on disk: the content store, ``mirum.lock`` and per-unit certificates.

A model is compiled from two things only: the content store (sources by SHA-256) and the lock file, which maps
readable unit names to content hashes for people and tools. Sources name parts only by ``sha256:``, so the lock
file is read just to find the unit to compile; nothing else on disk or on the network is read.

Each unit gets its own certificate (R5's record). An importer's certificate cites each import's certificate by
hash and its level, adds only its own obligations, and reports a level no higher than its lowest import's. It
relies on an import's ``ensures`` only when that import's certificate is verified: built, every obligation and
predicate passed, and agreed by the independent rechecker (``mirum_recheck.recheck_units``, U2.R).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from engineering.language.units import UnitGraph, compile_units

__all__ = ['LOCK_FILE', 'LOCK_VERSION', 'read_lock', 'lock_bytes', 'write_lock', 'compile_model',
           'unit_certificates', 'LEVEL_ORDER']

LOCK_FILE = 'mirum.lock'  # proposed name, approved with LANGUAGE-0.4.md section 13
LOCK_VERSION = 'mirum_lock_v0_1'
_NAME = re.compile('[a-z][a-z0-9_]{0,63}')
_HASH = re.compile('sha256:[0-9a-f]{64}')
LEVEL_ORDER = {None: -1, 'L0': 0, 'L1': 1, 'L2': 2}


def lock_bytes(units: dict[str, str]) -> bytes:
    """Canonical ``mirum.lock``: {"schema_version", "units": {name: "sha256:<hex>"}}, sorted, one trailing LF."""
    for name, h in units.items():
        if not isinstance(name, str) or not isinstance(h, str) or not _NAME.fullmatch(name) \
                or not _HASH.fullmatch(h):
            raise ValueError(f'bad lock entry {name!r}: {h!r}')
    return (json.dumps({'schema_version': LOCK_VERSION, 'units': dict(sorted(units.items()))}, sort_keys=True,
                       indent=1, ensure_ascii=True) + '\n').encode('ascii')


def read_lock(data: bytes) -> dict[str, str]:
    value = json.loads(data)
    if not isinstance(value, dict) or set(value) != {'schema_version', 'units'} \
            or value['schema_version'] != LOCK_VERSION or not isinstance(value['units'], dict):
        raise ValueError('not a mirum_lock_v0_1 file')
    lock_bytes(value['units'])  # validates every entry
    return dict(value['units'])


def write_lock(path: Path, units: dict[str, str]) -> None:
    Path(path).write_bytes(lock_bytes(units))


def compile_model(store, lock: dict[str, str], unit: str, **kwargs) -> UnitGraph:
    """Compile the unit that the lock file names ``unit``, from the store alone. ``store`` is a ContentStore;
    the compiler gets each entry's raw bytes and refuses one that does not hash to its name (MEL-C028)."""
    digest = lock[unit][7:]
    data = store.raw(digest)
    if data is None or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'the store has no valid entry for {unit!r}')
    return compile_units(data, store.raw, **kwargs)


def certificate_sha256(cert: dict) -> str:
    from engineering.program.certificate import certificate_json
    return hashlib.sha256(certificate_json(cert).encode('ascii')).hexdigest()


def verified(cert: dict, rechecked: bool | None = None) -> bool:
    """Built, every obligation and predicate passed, and the independent rechecker agreed (``rechecked`` True,
    from ``mirum_recheck.recheck_units``). Without the rechecker's verdict nothing is verified."""
    level = cert['level']  # a part with no ensures stops at L1 'no_requirements': nothing is left unproven
    return (level['reported'] is not None and level['blocked_by'] in (None, 'no_requirements') and rechecked is True
            and all(o['holds'] for o in cert['obligations'])
            and all(p['state'] == 'passed' for p in cert['predicates']))


def unit_certificates(graph: UnitGraph, sources: dict[str, bytes], *, measurements: dict | None = None,
                      environment: dict | None = None, rechecked: dict | None = None) -> dict[str, dict]:
    """content hash -> certificate, every import before its importer. ``measurements``: content hash -> the
    worker's result for that unit built on its own; ``rechecked``: content hash -> the rechecker's verdict."""
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    out: dict[str, dict] = {}
    for h, unit in graph.units.items():
        compiled = unit.compiled
        cert = certificate(compiled, source_map(sources[h]), measurement=(measurements or {}).get(h),
                           environment=environment)
        cert['unit'] = {'kind': compiled.unit_kind, 'content_sha256': h,
                        'interface_sha256': compiled.interface_sha256}
        if compiled.imports:
            cited = []
            for imp, ch in zip(compiled.imports, unit.children):
                child = out[ch]
                ok = verified(child, (rechecked or {}).get(ch))
                cited.append({'name': imp['name'], 'content_sha256': ch, 'interface_sha256': imp['interface_sha256'],
                              'certificate_sha256': certificate_sha256(child), 'level': child['level']['reported'],
                              'verified': ok, 'ensures_relied_on': ok})
            cert['imports'] = cited
            own = cert['level']
            lowest = min(cited, key=lambda c: LEVEL_ORDER[c['level']])
            if LEVEL_ORDER[lowest['level']] < LEVEL_ORDER[own['reported']]:
                cert['level'] = {'reported': lowest['level'], 'blocked_by': 'import:' + lowest['name'],
                                 'gates': False}
        out[h] = cert
    return out
