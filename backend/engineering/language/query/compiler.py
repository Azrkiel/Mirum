"""The compiler as queries over a model of Reverie files (Reverie scale plan U1.2, U1.4, U1.6).

Queries, each keyed by a file name (``model_root`` by ``''``):

* ``compile(f)``: today's one-shot compile of the file's source, as data: the IR bytes, or the one diagnostic with
  its code, category, message, hint, span and field. Byte-identical to calling the compiler directly.
* ``leaves(f)``: each step's content hash (the certificate's ``step_content_hashes``: operation, version,
  arguments with every reference replaced by the referenced step's hash, and what it produces; no names, spans or
  provenance). Incremental: a step's hash is recomputed only when its own record or a step it reads changed.
* ``file_tree(f)``: a balanced Merkle tree over the file's leaves, in step order; only the paths of changed leaves
  are recomputed.
* ``model_root()``: a balanced Merkle tree over the files' roots, in name order (the multi-file stand-ins of the
  scale plan, joined here until U2 gives real units).

``hash nodes`` are the leaf hashes and Merkle nodes these queries compute; ``counters()`` reports them with the
engine's own counters. Comment, spacing and rename edits change no leaf, so ``file_tree`` stops early.
"""
from __future__ import annotations

import hashlib
import json

from .engine import Engine

__all__ = ['ModelCompiler', 'one_shot', 'merkle_parent', 'EMPTY_LEAF']

EMPTY_LEAF = hashlib.sha256(b'mirum_merkle_empty_v0_1').hexdigest()


def merkle_parent(left: str, right: str) -> str:
    return hashlib.sha256(b'mirum_merkle_node_v0_1:' + left.encode('ascii') + b':' + right.encode('ascii')).hexdigest()


def one_shot(source: bytes) -> dict:
    """Today's compile of one file, as data (the reference every query result is compared with)."""
    from engineering.language.diagnostics import ReverieError
    from engineering.language.parser import sniff_version
    from engineering.language.semantic import compile_construction, compile_source
    try:
        version = sniff_version(source)
    except ReverieError:
        version = None
    try:
        if version in ('0.2', '0.3', '0.4', '0.5', '0.10', '0.11'):
            c = compile_construction(source)
            return {'ok': True, 'ir': c.ir_bytes.decode('ascii'), 'ir_sha256': c.ir_sha256,
                    'work_units': c.work_units}
        c = compile_source(source)  # Reverie 0.1 capability designs
        ir = json.dumps(c.ir.model_dump(mode='json'), sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        return {'ok': True, 'ir': ir, 'semantic_sha256': c.semantic_sha256, 'brief_sha256': c.brief_sha256,
                'source_sha256': c.source_sha256}
    except ReverieError as exc:
        d = exc.diagnostic
        return {'ok': False, 'diagnostic': {
            'code': d.code, 'category': d.category, 'message': d.message, 'hint': d.hint, 'field': d.field,
            'span': [d.span.start.offset, d.span.start.line, d.span.start.column, d.span.end.offset,
                     d.span.end.line, d.span.end.column]}}


def _records(ir_text: str) -> list:
    """(step id, record text, ids it reads) in step order: everything a content hash covers, refs by step id."""
    from engineering.program.certificate import _canonical
    ir = json.loads(ir_text)
    steps = (ir.get('construction') or {}).get('steps') or []
    out = []
    for step in steps:
        reads: list = []

        def scan(v):
            if isinstance(v, dict):
                if v.get('kind') == 'ref':
                    reads.append(v['target'].partition('.')[0])
                for x in v.values():
                    scan(x)
            elif isinstance(v, list):
                for x in v:
                    scan(x)
        scan(step['args'])
        body = {'operation': step['operation'], 'operation_version': step['operation_version'],
                'args': step['args'], 'produces': step['produces']}
        out.append([step['id'], _canonical(body).decode('ascii'), sorted(set(reads))])
    return out


def _leaf_hash(record_text: str, hashes: dict) -> str:
    from engineering.program.certificate import _canonical

    def subst(value):
        if isinstance(value, dict):
            if value.get('kind') == 'ref':
                step, _, sel = value['target'].partition('.')
                return {'kind': 'ref', 'step': hashes[step], 'selector': sel or None}
            return {k: subst(v) for k, v in value.items()}
        if isinstance(value, list):
            return [subst(v) for v in value]
        return value
    body = json.loads(record_text)
    body['args'] = subst(body['args'])
    return hashlib.sha256(_canonical(body)).hexdigest()


def _tree(leaves: list, previous: list | None, count) -> list:
    """Levels of a balanced Merkle tree (level 0 = leaves); an odd node is carried up unchanged. With the previous
    levels of a tree of the same width, only nodes above a changed child are recomputed."""
    levels = [list(leaves) if leaves else [EMPTY_LEAF]]
    same_shape = previous is not None and len(previous[0]) == len(levels[0])
    changed = {i for i, (a, b) in enumerate(zip(levels[0], previous[0])) if a != b} if same_shape else None
    depth = 0
    while len(levels[-1]) > 1:
        below = levels[-1]
        up = []
        next_changed = set()
        for i in range(0, len(below), 2):
            if i + 1 == len(below):
                up.append(below[i])
                if changed is not None and i in changed:
                    next_changed.add(i // 2)
                continue
            if changed is not None and i not in changed and i + 1 not in changed:
                up.append(previous[depth + 1][i // 2])
                continue
            up.append(merkle_parent(below[i], below[i + 1]))
            count(1)
            next_changed.add(i // 2)
        levels.append(up)
        changed = next_changed if changed is not None else None
        depth += 1
    return levels


class ModelCompiler:
    """A model: files by name. ``set_file`` / ``remove_file`` change inputs; queries run on demand."""

    def __init__(self, store=None):
        self.engine = Engine(store)
        self.hash_nodes = 0  # leaf hashes and Merkle nodes computed (U1.6)
        self.leaf_hashes = 0
        self.merkle_nodes = 0
        e = self.engine

        @e.query('unit_compile')
        def compile_(ctx, name):
            return one_shot(ctx.input('src:' + name))

        @e.query('leaves')
        def leaves(ctx, name):
            result = ctx.read('unit_compile', name)
            if not result['ok'] or '"construction"' not in result['ir']:
                return {'steps': []}
            before = {sid: (text, h) for sid, text, h in (ctx.previous or {}).get('steps', [])}
            hashes: dict = {}
            changed: set = set()
            rows = []
            for sid, text, reads in _records(result['ir']):
                old = before.get(sid)
                if old is not None and old[0] == text and not (changed & set(reads)):
                    h = old[1]
                else:
                    h = _leaf_hash(text, hashes)
                    self._count_leaf()
                    if old is None or old[1] != h:
                        changed.add(sid)
                hashes[sid] = h
                rows.append([sid, text, h])
            return {'steps': rows}

        @e.query('file_tree')
        def file_tree(ctx, name):
            steps = ctx.read('leaves', name)['steps']
            previous = (ctx.previous or {}).get('levels')
            levels = _tree([h for _, _, h in steps], previous, self._count_node)
            return {'root': levels[-1][0], 'levels': levels}

        @e.query('model_root')
        def model_root(ctx, _key):
            names = json.loads(ctx.input('files'))
            roots = [ctx.read('file_tree', n)['root'] for n in names]
            previous = (ctx.previous or {}).get('levels')
            levels = _tree(roots, previous, self._count_node)
            return {'root': levels[-1][0], 'levels': levels, 'files': len(names)}

    def _count_leaf(self, k: int = 1) -> None:
        self.leaf_hashes += k
        self.hash_nodes += k

    def _count_node(self, k: int = 1) -> None:
        self.merkle_nodes += k
        self.hash_nodes += k

    # ------------------------------------------------------------ model
    def set_files(self, files: dict) -> None:
        for name, data in files.items():
            self.engine.set_input('src:' + name, data)
        self.engine.set_input('files', json.dumps(sorted(files)).encode())

    def set_file(self, name: str, data: bytes) -> None:
        self.engine.set_input('src:' + name, data)

    def root(self) -> str:
        return self.engine.get('model_root', '')['root']

    def compile(self, name: str) -> dict:
        return self.engine.get('unit_compile', name)

    def leaves(self, name: str) -> list:
        return [h for _, _, h in self.engine.get('leaves', name)['steps']]

    def counters(self) -> dict:
        return {**self.engine.counters.as_dict(), 'hash_nodes': self.hash_nodes, 'leaf_hashes': self.leaf_hashes,
                'merkle_nodes': self.merkle_nodes}
