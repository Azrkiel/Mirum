"""A demand-driven query engine with early cutoff (Reverie scale plan U1.1, U1.5, U1.6).

A query is a pure function of the inputs and queries it reads. The engine records, for each (query, key), the
hash of its output and the hash of everything it read. Asked again, it first checks what it read: if every input
and every query it read still has the same hash, the old output stands and the query does not run. If something
changed, the query runs; if its new output has the same hash as before, the queries that read it see no change
(early cutoff). Single-threaded and deterministic.

With a ``ContentStore``, outputs and the memo table persist, so a new process starts warm. Every output read
from the store is hash-checked; a missing or corrupted one makes its query run again, and is counted.

PURE: stdlib only.
"""
from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass, field

__all__ = ['Engine', 'Counters']

_INPUT = 'input'


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Counters:
    queries_run: int = 0
    queries_reused: int = 0
    cutoffs: int = 0  # reruns whose output hash did not change
    store_misses: int = 0  # outputs the memo named but the store could not give back intact
    by_query: dict = field(default_factory=dict)  # query name -> runs

    def as_dict(self) -> dict:
        return {'queries_run': self.queries_run, 'queries_reused': self.queries_reused, 'cutoffs': self.cutoffs,
                'store_misses': self.store_misses, 'by_query': dict(sorted(self.by_query.items()))}


@dataclass
class _Memo:
    out: str  # SHA-256 of the canonical output
    deps: list  # [(name, key, sha)] in read order; name 'input' for an input
    verified: int  # the revision it was last checked at
    value: object = None
    loaded: bool = False


class Context:
    """What a running query sees: ``read`` (another query), ``input`` and its own previous output."""

    def __init__(self, engine: 'Engine', previous, node=None, memo=None):
        self._engine = engine
        self.deps: list = []
        self._previous = previous
        self._lazy = (node, memo) if memo is not None else None  # by_hash: read back only if the query asks

    @property
    def previous(self):
        if self._lazy is not None:
            node, memo = self._lazy
            self._lazy = None
            value = self._engine._value(node, memo)
            self._previous = None if value is _MISSING else value
        return self._previous

    def input(self, key: str) -> bytes:
        data, sha = self._engine.inputs[key]
        self.deps.append((_INPUT, key, sha))
        return data

    def read(self, name: str, key: str):
        value, sha = self._engine._get(name, key)
        self.deps.append((name, key, sha))
        return value


class Engine:
    """``push`` (Reverie 0.4, U2): also keep reverse dependencies, and on an input change mark every query that read
    it, directly or through other queries, as dirty. A query that is not dirty is then current without checking
    what it read, so a change costs work only above it, not a walk of the whole memo table. Off by default (U1's
    engine checks every dependency on demand); results are the same either way."""

    def __init__(self, store=None, push: bool = False, max_values: int | None = None, memo_refs=('memo',),
                 by_hash: bool = False):
        """U4 (local half): with a store, ``max_values`` keeps at most that many query outputs in memory (least
        recently used dropped; a dropped output is read back from the store, hash-checked, when next needed), so a
        model larger than memory keeps its memo on disk. ``memo_refs``: the store refs whose memo tables are
        loaded and merged (separate processes may each save their own part of one model's table). ``by_hash``:
        check a query's dependencies by their memo hashes alone, reading an output back from the store only when a
        running query reads it (off by default: U1's engine reads each dependency's output as it checks it, so a
        corrupted entry is found then; with ``by_hash`` it is found, and recomputed, when it is next read)."""
        self.by_hash = by_hash
        self.store = store
        self.push = push
        self.max_values = max_values if store is not None else None
        self._loaded: OrderedDict = OrderedDict()
        self.rdeps: dict = {}  # push: node -> queries that read it ('input', key) for an input
        self.dirty: set = set()
        self.revision = 0
        self.inputs: dict[str, tuple[bytes, str]] = {}
        self.memo: dict[tuple[str, str], _Memo] = {}
        self.fns: dict = {}
        self.counters = Counters()
        self._active: set = set()
        self.trace: list | None = None  # Reverie 0.4 (U2): when a list, every (query, key) that runs is appended
        if store is not None:
            for ref in memo_refs:
                self._load(ref)

    # ------------------------------------------------------------ setup
    def query(self, name: str):
        def register(fn):
            self.fns[name] = fn
            return fn
        return register

    def set_input(self, key: str, data: bytes) -> None:
        sha = _sha(data)
        old = self.inputs.get(key)
        if old is None or old[1] != sha:
            self.revision += 1
            if self.push:
                self._mark((_INPUT, key))
        self.inputs[key] = (data, sha)

    def remove_input(self, key: str) -> None:
        if self.inputs.pop(key, None) is not None:
            self.revision += 1
            if self.push:
                self._mark((_INPUT, key))

    def _mark(self, start) -> None:
        stack = [start]
        while stack:
            for node in self.rdeps.get(stack.pop(), ()):
                if node not in self.dirty:
                    self.dirty.add(node)
                    stack.append(node)

    def get(self, name: str, key: str):
        return self._get(name, key)[0]

    # ------------------------------------------------------------ core
    def _get(self, name: str, key: str):
        if not self.by_hash:
            return self._get_reading(name, key)
        node = (name, key)
        out = self._current(node)
        if out is not None:
            value = self._value(node, self.memo[node])
            if value is not _MISSING:
                return value, out
        return self._run(node, self.memo.get(node))

    def _current(self, node) -> str | None:
        """The hash of the node's output if its memo is current, checked by hashes alone (U4: no output is read
        back from the store to check a node that depends on it); None if it must run."""
        if node in self._active:
            raise RuntimeError(f'query cycle at {node[0]}({node[1]})')
        memo = self.memo.get(node)
        if memo is None:
            return None
        if memo.verified == self.revision or (self.push and node not in self.dirty and memo.verified >= 0):
            return memo.out
        if self._deps_unchanged(memo):
            memo.verified = self.revision
            self.counters.queries_reused += 1
            self.dirty.discard(node)
            if self.push:  # a memo loaded from the store has no reverse edges yet: add them as it is verified
                for name_, key_, _ in memo.deps:
                    self.rdeps.setdefault((name_, key_), set()).add(node)
            return memo.out
        return None

    def _sha(self, node) -> str:
        out = self._current(node)
        return out if out is not None else self._run(node, self.memo.get(node))[1]

    def _deps_unchanged(self, memo: _Memo) -> bool:
        for name, key, sha in memo.deps:
            if name == _INPUT:
                now = self.inputs.get(key)
                if now is None or now[1] != sha:
                    return False
            elif (self._sha((name, key)) if self.by_hash else self._get_reading(name, key)[1]) != sha:
                return False
        return True

    def _get_reading(self, name: str, key: str):
        """U1's check: each dependency's output is read (from the store if need be) as it is checked."""
        node = (name, key)
        if node in self._active:
            raise RuntimeError(f'query cycle at {name}({key})')
        memo = self.memo.get(node)
        if memo is not None and (memo.verified == self.revision or (self.push and node not in self.dirty
                                                                    and memo.verified >= 0)):
            value = self._value(node, memo)
            if value is not _MISSING:
                return value, memo.out
        if memo is not None and self._deps_unchanged(memo):
            value = self._value(node, memo)
            if value is not _MISSING:
                memo.verified = self.revision
                self.counters.queries_reused += 1
                self.dirty.discard(node)
                if self.push:
                    for name_, key_, _ in memo.deps:
                        self.rdeps.setdefault((name_, key_), set()).add(node)
                return value, memo.out
        return self._run(node, memo)

    def _run(self, node, memo):
        name, key = node
        previous = None
        if memo is not None and self.by_hash:
            ctx = Context(self, None, node, memo)
        else:
            if memo is not None:
                value = self._value(node, memo)
                previous = None if value is _MISSING else value
            ctx = Context(self, previous)
        self._active.add(node)
        try:
            value = self.fns[name](ctx, key)
        finally:
            self._active.discard(node)
        data = _canonical(value)
        out = _sha(data)
        self.counters.queries_run += 1
        if self.trace is not None:
            self.trace.append(node)
        self.counters.by_query[name] = self.counters.by_query.get(name, 0) + 1
        if memo is not None and memo.out == out:
            self.counters.cutoffs += 1
        if self.store is not None:
            self.store.put(data)
        self.memo[node] = _Memo(out, ctx.deps, self.revision, value, True)
        self._touch(node)
        if self.push:
            self.dirty.discard(node)
            for name_, key_, _ in ctx.deps:
                self.rdeps.setdefault((name_, key_), set()).add(node)
        return value, out

    def _value(self, node, memo: _Memo):
        if memo.loaded:
            return memo.value
        data = self.store.get(memo.out) if self.store is not None else None
        if data is None:
            self.counters.store_misses += 1
            return _MISSING
        memo.value, memo.loaded = json.loads(data), True
        self._touch(node)
        return memo.value

    def _touch(self, node) -> None:
        if self.max_values is None:
            return
        self._loaded[node] = None
        self._loaded.move_to_end(node)
        while len(self._loaded) > self.max_values:
            old, _ = self._loaded.popitem(last=False)
            m = self.memo.get(old)
            if m is not None:
                m.value, m.loaded = None, False

    # ------------------------------------------------------------ persistence
    def save(self, ref: str = 'memo') -> str | None:
        """Write the memo table to the store; returns its hash (also the store's ``ref``, ``memo`` by default)."""
        if self.store is None:
            return None
        table = [[name, key, m.out, [list(d) for d in m.deps]] for (name, key), m in sorted(self.memo.items())]
        digest = self.store.put(_canonical({'schema': 'mirum_query_memo_v0_1', 'memo': table}))
        self.store.set_ref(ref, digest)
        return digest

    def _load(self, ref: str = 'memo') -> None:
        digest = self.store.ref(ref)
        table = self.store.get_json(digest) if digest else None
        if not table or table.get('schema') != 'mirum_query_memo_v0_1':
            return
        for name, key, out, deps in table['memo']:
            self.memo[(name, key)] = _Memo(out, [tuple(d) for d in deps], -1)


class _Missing:
    pass


_MISSING = _Missing()
