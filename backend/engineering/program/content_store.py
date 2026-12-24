"""Content-addressed blobs on one machine's disk (Reverie scale plan, phase U1.5).

A blob is stored under its own SHA-256 and checked on every read: a blob whose bytes no longer hash to its name is
reported, removed and treated as missing, so a caller recomputes it and never uses it. Writes go to a temporary
file first and are renamed into place, so a reader never sees half a blob. Nothing here certifies anything: the
store only saves work.

PURE: stdlib only.
"""
from __future__ import annotations

import hashlib
import json
import os
import zlib
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ['ContentStore', 'sha256_hex']


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class ContentStore:
    """``root`` holds ``ab/cdef…`` blobs and ``refs/<name>`` pointers (a pointer is itself a blob's hash)."""

    root: Path
    compress: bool = False  # U4: new blobs written zlib-compressed as ``<digest>.z`` (still named and checked by
    # the SHA-256 of their content); a store reads both forms whatever this says
    reads: int = 0
    writes: int = 0
    corrupted: list = field(default_factory=list)  # hashes whose bytes did not match, in the order found

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        (self.root / 'refs').mkdir(parents=True, exist_ok=True)

    def _path(self, digest: str) -> Path:
        if len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('not a SHA-256 hex digest')
        return self.root / digest[:2] / digest[2:]

    def put(self, data: bytes) -> str:
        digest = sha256_hex(data)
        path = self._path(digest)
        packed = path.with_name(path.name + '.z')
        if not path.exists() and not packed.exists():
            target, body = (packed, zlib.compress(data, 6)) if self.compress else (path, data)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
            tmp.write_bytes(body)
            os.replace(tmp, target)
            self.writes += 1
        return digest

    def get(self, digest: str) -> bytes | None:
        """The blob, or None when it is missing or its bytes do not hash to ``digest`` (then it is removed)."""
        path = self._path(digest)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            path = path.with_name(path.name + '.z')
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                return None
            try:
                data = zlib.decompress(data)
            except zlib.error:
                data = b''  # unreadable: reported and removed below, as any blob that does not match its name
        self.reads += 1
        if sha256_hex(data) != digest:
            self.corrupted.append(digest)
            path.unlink(missing_ok=True)
            return None
        return data

    def raw(self, digest: str) -> bytes | None:
        """Reverie 0.4 (U2): the stored bytes unchecked and untouched, or None; the compiler checks them itself so a
        mismatch is reported as one (MEL-C028) rather than as a missing entry."""
        try:
            data = self._path(digest).read_bytes()
        except FileNotFoundError:
            packed = self._path(digest)
            try:
                data = zlib.decompress(packed.with_name(packed.name + '.z').read_bytes())
            except (FileNotFoundError, zlib.error):
                return None
        self.reads += 1
        return data

    def put_json(self, value) -> str:
        return self.put(canonical(value))

    def get_json(self, digest: str):
        data = self.get(digest)
        return None if data is None else json.loads(data)

    def set_ref(self, name: str, digest: str) -> None:
        path = self.root / 'refs' / name
        tmp = path.with_name(f'.{name}.{os.getpid()}.tmp')
        tmp.write_text(digest, encoding='ascii')
        os.replace(tmp, path)

    def ref(self, name: str) -> str | None:
        try:
            return (self.root / 'refs' / name).read_text(encoding='ascii').strip()
        except FileNotFoundError:
            return None


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()
