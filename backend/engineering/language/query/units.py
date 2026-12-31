"""Reverie 0.4 (U2): the query compiler across part units (LANGUAGE-0.4.md section 13.6).

A model is a set of units by name (the lock file's names). Inputs: ``text:<name>`` (the source) and
``links:<name>`` (the names its imports are bound to, in source order). Sources name imports by content hash, so an
edit to a part changes its hash and the import line of every unit above it: the content-addressed hash path. The
queries keep that path apart from the front end:

- ``split(u)``: the source with every import hash replaced by zeros, and the hashes; ``body(u)``: the zeroed
  source alone, so a rewritten import line stops there. (hash path)
- ``frontend(u)``: today's compile of the zeroed source against the interfaces of the units it imports (each read
  through ``interface``), with placeholder content hashes. It never reads an import's source, steps or hash.
- ``interface(u)``: the unit's kind, interface, interface hash and height: what an importer may see (early cutoff).
- ``content(u)``: the source's SHA-256. (hash path)
- ``link(u)``: the front end's IR with the real content hashes put back, checked against the imports' ``content``;
  the IR bytes, IR hash and unit record, equal to a one-shot ``compile_units``. (hash path)
- ``model(u)``: a hash over ``link(u)`` and the ``model`` of every import. (hash path)

So an edit inside a part that keeps its interface hash reruns no front-end query (``frontend``, ``interface``) in
any other unit; one that changes it reruns ``frontend`` in exactly the units that import it (and further only where
an importer's own interface changes). Every unit above reruns only hash-path queries.

PURE: stdlib only.
"""
from __future__ import annotations

import hashlib
import json

from .engine import Engine

__all__ = ['UnitModel', 'FRONT_END', 'HASH_PATH', 'ZERO']

ZERO = '0' * 64
FRONT_END = ('frontend', 'interface')
HASH_PATH = ('split', 'body', 'content', 'link', 'model')


def _diag(exc) -> dict:
    d = exc.diagnostic
    return {'code': d.code, 'category': d.category, 'message': d.message, 'hint': d.hint, 'field': d.field,
            'span': [d.span.start.offset, d.span.start.line, d.span.start.column, d.span.end.offset,
                     d.span.end.line, d.span.end.column]}


def split_source(text: bytes) -> tuple[bytes, list[str]]:
    """(the source with each import's hex digits replaced by zeros, the hashes in order). A source that does not
    lex is returned unchanged; the front end reports its error."""
    from engineering.language.diagnostics import ReverieError
    from engineering.language.lexer import tokenize_v0_4, tokenize_v0_5, tokenize_v0_7
    from engineering.language.parser import sniff_version
    try:
        lexer = {'0.4': tokenize_v0_4, '0.5': tokenize_v0_5, '0.10': tokenize_v0_7}.get(sniff_version(text))
        if lexer is None:
            return text, []
        tokens, _ = lexer(text)
    except ReverieError:
        return text, []
    out = bytearray(text)
    hashes = []
    for tok in tokens:
        if tok.kind == 'hash' and len(tok.text) == 71:
            start = tok.span.start.offset + 7
            hashes.append(tok.text[7:])
            out[start:start + 64] = ZERO.encode('ascii')
    return bytes(out), hashes


class UnitModel:
    def __init__(self, store=None, max_depth: int | None = None, max_values: int | None = None,
                 memo_refs=('memo',)):
        from engineering.language.units import MAX_IMPORT_DEPTH
        self.engine = Engine(store, push=True, max_values=max_values, memo_refs=memo_refs,
                             by_hash=max_values is not None)  # U4: the memo on disk is checked by hashes
        self.max_depth = max_depth or MAX_IMPORT_DEPTH
        e = self.engine

        @e.query('split')
        def split(ctx, name):
            body, hashes = split_source(ctx.input('text:' + name))
            return {'body': body.decode('utf-8', 'surrogateescape'), 'hashes': hashes}

        @e.query('body')
        def body(ctx, name):  # the zeroed source alone, so a new import hash stops here (early cutoff)
            return ctx.read('split', name)['body']

        @e.query('content')
        def content(ctx, name):
            return hashlib.sha256(ctx.input('text:' + name)).hexdigest()

        @e.query('frontend')
        def frontend(ctx, name):
            return self._frontend(ctx, name)

        @e.query('interface')
        def interface(ctx, name):
            f = ctx.read('frontend', name)
            if not f['ok']:
                return {'ok': False}
            return {'ok': True, 'kind': f['kind'], 'name': f['name'], 'interface': f['interface'],
                    'interface_sha256': f['interface_sha256'], 'height': f['height']}

        @e.query('link')
        def link(ctx, name):
            return self._link(ctx, name)

        @e.query('model')
        def model(ctx, name):
            lk = ctx.read('link', name)
            children = json.loads(ctx.input('links:' + name))
            if not lk['ok']:
                return {'ok': False, 'root': None, 'error': lk['error']}
            parts = [lk['record_sha256']]
            for child in children:
                m = ctx.read('model', child)
                if not m['ok']:
                    return {'ok': False, 'root': None, 'error': m['error']}
                parts.append(m['root'])
            return {'ok': True, 'root': hashlib.sha256('\n'.join(parts).encode('ascii')).hexdigest()}

    # ------------------------------------------------------------ queries
    def _frontend(self, ctx, name: str) -> dict:
        from engineering.language.diagnostics import ReverieError
        from engineering.language.semantic import compile_construction
        from engineering.language.syntax import ImportDecl
        from engineering.language.units import check_import
        from engineering.language.lower_construct import ImportedPart
        body = ctx.read('body', name).encode('utf-8', 'surrogateescape')
        children = json.loads(ctx.input('links:' + name))
        heights = [0]
        failed: list = []
        spans: list = []

        def imports(program):
            decls = [i for i in program.items if isinstance(i, ImportDecl)]
            spans.extend([[d.target_span.start.offset, d.target_span.start.line, d.target_span.start.column,
                           d.target_span.end.offset, d.target_span.end.line, d.target_span.end.column]
                          for d in decls])
            table = {}
            for k, item in enumerate(decls):
                if k >= len(children):
                    break
                child = children[k]
                face = ctx.read('interface', child)
                if not face['ok']:
                    failed.append(child)
                    table[id(item)] = None
                    break
                try:
                    if face['kind'] != item.unit or face['height'] + 1 > self.max_depth:
                        check_import(item, face['kind'], face['height'], ctx.read('content', child), self.max_depth)
                except ReverieError as exc:
                    table[id(item)] = exc
                    break
                heights.append(face['height'] + 1)
                table[id(item)] = ImportedPart(face['name'], ZERO, face['interface_sha256'],
                                               {x['name']: x for x in face['interface']['exports']}, face['kind'],
                                               face['interface'].get('leaves', 1) if face['kind'] == 'assembly'
                                               else 1)

            def fn(item):
                found = table.get(id(item))
                if isinstance(found, ReverieError):
                    raise found
                if found is None:
                    raise _ChildFailed()
                return found
            return fn

        try:
            c = compile_construction(body, imports=imports)
        except _ChildFailed:
            return {'ok': False, 'error': {'unit': failed[0], 'from_import': True}}
        except ReverieError as exc:
            return {'ok': False, 'error': {'unit': name, 'diagnostic': _diag(exc)}}
        return {'ok': True, 'kind': c.unit_kind, 'name': c.ir.design, 'ir': c.ir_bytes.decode('ascii'),
                'interface': c.interface, 'interface_sha256': c.interface_sha256, 'height': max(heights),
                'exports': [dict(x) for x in c.exports], 'imports': [dict(x) for x in c.imports],
                'import_spans': spans}

    def _link(self, ctx, name: str) -> dict:
        from engineering.language.units import UNIT_RECORD_VERSION, unit_record_bytes
        f = ctx.read('frontend', name)
        if not f['ok']:
            error = f['error']
            if error.get('from_import'):  # the import's own error, with that unit's name
                error = ctx.read('link', error['unit'])['error']
            return {'ok': False, 'error': error}
        hashes = ctx.read('split', name)['hashes']
        children = json.loads(ctx.input('links:' + name))
        own = ctx.read('content', name)
        contents = [ctx.read('content', child) for child in children]
        if hashes != contents:  # an import line names bytes other than the bound unit's: as a store mismatch
            from engineering.language.diagnostics import Position, Span, make
            k = next(i for i, (a, b) in enumerate(zip(hashes, contents)) if a != b)
            o, ln, col, eo, eln, ecol = f['import_spans'][k]
            exc = make('MEL-C028', Span(Position(o, ln, col), Position(eo, eln, ecol)),
                       f'the store entry for sha256:{hashes[k][:12]}... does not hash to its name')
            return {'ok': False, 'error': {'unit': name, 'diagnostic': _diag(exc)}}
        ir = json.loads(f['ir'])
        imports = []
        if f['kind'] == 'assembly':  # Reverie 0.5 (U3): the assembly record names its children by content hash
            for child, h in zip(ir['children'], contents):
                child['content_sha256'] = h
        elif f['kind'] != 'solid':  # Reverie 0.7: a solid imports nothing
            k = 0
            for step in ir['construction']['steps']:
                if step['operation'] == 'part.import':
                    step['args']['content_sha256']['text'] = contents[k]
                    k += 1
        ir['provenance']['source_sha256'] = own
        data = json.dumps(ir, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                          allow_nan=False).encode('ascii')
        for imp, h in zip(f['imports'], contents):
            imports.append({**imp, 'content_sha256': h})
        record = {'schema_version': UNIT_RECORD_VERSION, 'kind': f['kind'], 'name': f['name'],
                  'content_sha256': own, 'ir_sha256': hashlib.sha256(data).hexdigest(),
                  'interface': f['interface'], 'interface_sha256': f['interface_sha256'],
                  'exports': f['exports'], 'imports': imports, 'height': f['height']}
        return {'ok': True, 'ir': data.decode('ascii'), 'record': record,
                'record_sha256': hashlib.sha256(unit_record_bytes(record)).hexdigest()}

    # ------------------------------------------------------------ model
    def set_unit(self, name: str, text: bytes, links: list[str]) -> None:
        self.engine.set_input('text:' + name, text)
        self.engine.set_input('links:' + name, json.dumps(list(links)).encode('ascii'))

    def set_text(self, name: str, text: bytes) -> None:
        self.engine.set_input('text:' + name, text)

    def text(self, name: str) -> bytes:
        return self.engine.inputs['text:' + name][0]

    def model(self, name: str) -> dict:
        return self.engine.get('model', name)

    def link(self, name: str) -> dict:
        return self.engine.get('link', name)

    def content(self, name: str) -> str:
        return self.engine.get('content', name)


class _ChildFailed(Exception):
    pass
