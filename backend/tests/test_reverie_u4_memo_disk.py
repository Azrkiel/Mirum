"""Reverie scale U4 (local half): the query memo on disk. Outputs beyond ``max_values`` are dropped from memory and
read back, hash-checked; memo tables saved by separate processes merge; a warm push engine still sees edits."""
from __future__ import annotations

from engineering.language.query.engine import Engine
from engineering.program.content_store import ContentStore


def _engine(store, **kw):
    e = Engine(store, push=True, **kw)

    @e.query('len')
    def length(ctx, key):
        return len(ctx.input(key))

    @e.query('total')
    def total(ctx, key):
        return sum(ctx.read('len', k) for k in key.split(','))
    return e


def test_values_beyond_cap_are_read_back(tmp_path):
    e = _engine(ContentStore(tmp_path / 's'), max_values=2)
    keys = [f'k{i}' for i in range(6)]
    for k in keys:
        e.set_input(k, b'x' * (len(k) + int(k[1:])))
    assert e.get('total', ','.join(keys)) == sum(len(k) + int(k[1:]) for k in keys)
    assert sum(1 for m in e.memo.values() if m.loaded) <= 2
    before = e.store.reads
    assert e.get('len', 'k0') == 2
    assert e.store.reads == before + 1 and e.counters.store_misses == 0


def test_merged_tables_and_warm_push_sees_edits(tmp_path):
    root = tmp_path / 's'
    for part, ks in (('a', ['k0', 'k1']), ('b', ['k2', 'k3'])):  # two processes, each its own part of the table
        e = _engine(ContentStore(root))
        for k in ks:
            e.set_input(k, k.encode() * 3)
            e.get('len', k)
        e.save('memo-' + part)
    w = _engine(ContentStore(root), memo_refs=('memo-a', 'memo-b'))
    for k in ('k0', 'k1', 'k2', 'k3'):
        w.set_input(k, k.encode() * 3)
    assert w.get('total', 'k0,k1,k2,k3') == 24
    assert w.counters.by_query == {'total': 1}  # every len came from the merged tables
    w.set_input('k2', b'longer than before')
    assert w.get('total', 'k0,k1,k2,k3') == 18 + 18
    assert w.counters.by_query == {'total': 2, 'len': 1}


def test_by_hash_checks_without_reading_and_a_corrupted_output_is_recomputed(tmp_path):
    root = tmp_path / 's'
    e = _engine(ContentStore(root))
    for k in ('k0', 'k1'):
        e.set_input(k, k.encode())
    assert e.get('total', 'k0,k1') == 4
    e.save()
    store = ContentStore(root)
    w = _engine(store, by_hash=True)
    for k in ('k0', 'k1'):
        w.set_input(k, k.encode())
    assert w.get('total', 'k0,k1') == 4 and store.reads == 2  # the memo table and the one output read
    victim = w.memo[('len', 'k0')].out
    p = store._path(victim)
    p.write_bytes(b'99')
    assert w.get('len', 'k0') == 2 and victim in store.corrupted and w.counters.by_query == {'len': 1}
