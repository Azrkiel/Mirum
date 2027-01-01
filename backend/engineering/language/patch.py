"""Structured patches, ``mel_patch_v0_1`` (Reverie roadmap M4; docs/plans/2026-12-22-mel-m4-patches.md).

A patch names what it changes (``set`` a field or a let, ``insert`` an item after a named one, ``remove`` an item,
``rename`` an item and its references) instead of sending a whole file. It is applied to the source text by the
byte spans of the version's own syntax tree, then the version's canonical formatter runs (it keeps comments from
0.2 on), and the result must format to itself. Nothing here evaluates or compiles: the patched source goes through
the same compile, review and lock path as any other source.

A patch never changes protected text: the language header, the ``require`` block, a ``let`` the requirements read
(directly or through other lets), ``backend``, ``exports`` and the other top-level fields of a construction design,
and import lines (content hashes change only through the content store).

Edit codes (MEL-E): E001 malformed patch, E002 base source hash is not the head's, E003 target not found, E004
protected text, E005 the patched source does not format to itself, E008 a numbered face or edge that the patch makes another one
(LANGUAGE-0.11.md section 6; E006 and E007 are those of view edits).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re

from .diagnostics import Diagnostic, ReverieError, Span
from .references import follow, stale_references

__all__ = ['PATCH_VERSION', 'EDIT_CODES', 'PatchError', 'parse_patch', 'apply_patch', 'apply_patch_strict', 'derive_patch', 'reach']

PATCH_VERSION = 'mel_patch_v0_1'
EDIT_CODES = {
    'MEL-E001': 'Malformed patch',
    'MEL-E002': 'The patch was made for another source',
    'MEL-E003': 'Patch target not found',
    'MEL-E004': 'The patch changes protected text',
    'MEL-E005': 'The patched source does not format to itself',
    'MEL-E008': 'A numbered face or edge would be another one',
}
EDIT_HINTS = {
    'MEL-E001': 'Send {"schema": "mel_patch_v0_1", "base_source_sha256": ..., "ops": [...]} with set, insert, remove '
                'or rename operations.',
    'MEL-E002': 'Make the patch against the current head and send its source hash as base_source_sha256.',
    'MEL-E003': 'Name an existing step, let, name or instance, and a field it has.',
    'MEL-E004': 'Requirements, the header, backend, exports, lock fields and import lines are not edited by patches.',
    'MEL-E005': 'Report this defect; the patch layer produced a source that does not format to itself.',
    'MEL-E008': 'Set that field in the same patch: the new number keeps the line, the same number takes the line that has it now. Take a name '
                'out and put it in again. In Reverie 0.11 a line with a name keeps it: plate.side.back.',
}
_NAME = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_PATH = re.compile(r'^([a-z][a-z0-9_]{0,63})(?:\.([a-z][a-z0-9_]{0,63}))?(?:\[(\d{1,3})\])?$')
# top-level fields of a construction design that only a person changes (backend, exports, lock-related fields)
PROTECTED_FIELDS = frozenset({'backend', 'exports', 'capability', 'capability_version', 'lock', 'compiler_version'})


class PatchError(ValueError):
    def __init__(self, code: str, message: str, op: int | None = None):
        super().__init__(f'{code}: {message}')
        self.code, self.message, self.op = code, message, op
        self.stale: list = []  # of MEL-E008: references.Stale

    def as_dict(self) -> dict:
        return {'code': self.code, 'message': self.message, 'hint': EDIT_HINTS[self.code], 'op': self.op,
                **({'stale': [s.as_dict() for s in self.stale]} if self.stale else {})}


def _attr(node, name: str, default=None):
    """A syntax node's attribute by a fixed name, read from the node's own fields (the language package never
    calls getattr)."""
    data = node.__dict__ if hasattr(node, '__dict__') else {}
    return data.get(name, default)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- the record

def parse_patch(record) -> dict:
    """A validated patch dict, or PatchError(MEL-E001)."""
    if isinstance(record, (bytes, str)):
        try:
            record = json.loads(record)
        except ValueError:
            raise PatchError('MEL-E001', 'the patch is not JSON') from None
    if not isinstance(record, dict) or record.get('schema') != PATCH_VERSION:
        raise PatchError('MEL-E001', f'schema must be {PATCH_VERSION!r}')
    if set(record) - {'schema', 'base_source_sha256', 'ops'}:
        raise PatchError('MEL-E001', 'unknown top-level key')
    base = record.get('base_source_sha256')
    if not isinstance(base, str) or not re.fullmatch(r'[0-9a-f]{64}', base):
        raise PatchError('MEL-E001', 'base_source_sha256 must be 64 lower-case hex digits')
    ops = record.get('ops')
    if not isinstance(ops, list) or not 1 <= len(ops) <= 256:
        raise PatchError('MEL-E001', 'ops must be a list of 1 to 256 operations')
    want = {'set': {'path', 'value'}, 'insert': {'after', 'text'}, 'remove': {'name'}, 'rename': {'from', 'to'}}
    for i, op in enumerate(ops):
        if not isinstance(op, dict) or op.get('op') not in want or set(op) != want[op['op']] | {'op'}:
            raise PatchError('MEL-E001', 'each op is {"op": set|insert|remove|rename, ...} with exactly its fields', i)
        for k in want[op['op']]:
            if not isinstance(op[k], str) or len(op[k]) > 16384:
                raise PatchError('MEL-E001', f'{k} must be a string of at most 16384 characters', i)
        if op['op'] == 'set' and not _PATH.match(op['path']):
            raise PatchError('MEL-E001', 'path is name, name.field or name.field[i]', i)
        for k in ('name', 'from', 'to'):
            if k in op and not _NAME.match(op[k]):
                raise PatchError('MEL-E001', f'{k} must be a Reverie name', i)
        if op['op'] == 'insert' and op['after'] != '^' and not _NAME.match(op['after']):
            raise PatchError('MEL-E001', 'after must be a Reverie name or "^"', i)
    return {'schema': PATCH_VERSION, 'base_source_sha256': base, 'ops': [dict(op) for op in ops]}


# ---------------------------------------------------------------- reading a source

def _parse(source: bytes):
    from .parser import CONSTRUCTION_VERSIONS, parse, parse_construction, sniff_version
    version = sniff_version(source)
    if version in CONSTRUCTION_VERSIONS:
        return version, parse_construction(source)
    return version, parse(source)


def _refs(node, out: list) -> list:
    """Every Ref under a syntax node, in source order."""
    from .syntax import Ref
    if isinstance(node, Ref):
        out.append(node)
    elif isinstance(node, (list, tuple)):
        for x in node:
            _refs(x, out)
    elif dataclasses.is_dataclass(node) and not isinstance(node, Span):
        for f in dataclasses.fields(node):
            if f.name in ('span', 'notes', 'close_notes', 'name_span', 'kind_span', 'op_span', 'target_span',
                          'child_span', 'check_span', 'component_span', 'item_notes', 'closing', 'type_span', 'label_span'):
                continue
            _refs(node.__dict__[f.name], out)
    return out


class _Source:
    """A parsed source with the facts a patch needs: its items by name and its protected spans."""

    def __init__(self, source: bytes):
        from .syntax import (AskDecl, Field, ImportDecl, JointDecl, LetDecl, NameDecl, PlaceDecl, Program, RequireDecl,
                             StepDecl, UseDecl)
        self.source = source
        self.version, self.tree = _parse(source)
        self.v01 = isinstance(self.tree, Program)
        self.items = list(self.tree.assignments if self.v01 else self.tree.items)
        self.named = {}
        for it in self.items:
            if isinstance(it, (StepDecl, LetDecl, AskDecl, NameDecl, UseDecl, PlaceDecl, JointDecl)):
                self.named[it.name] = it
            elif isinstance(it, Field) or (self.v01 and hasattr(it, 'name')):
                self.named.setdefault(it.name, it)
        self.protected: set[str] = set()  # names whose item a patch may not touch
        self.protected_items = []
        if self.v01:  # a capability design: the fields only a person changes (requirements: see apply_patch_strict)
            for it in self.items:
                if _attr(it, 'name', None) in PROTECTED_FIELDS:
                    self.protected_items.append(it)
                    self.protected.add(it.name)
            return
        lets = {it.name: it for it in self.items if isinstance(it, (LetDecl, AskDecl))}  # a question (0.11) is read like a let
        frontier = []
        for it in self.items:
            if isinstance(it, RequireDecl):
                self.protected_items.append(it)
                frontier += [r.parts[0] for r in _refs(it.fields, [])]
            elif isinstance(it, ImportDecl):
                self.protected_items.append(it)
                self.protected.add(it.name)
            elif isinstance(it, Field) and it.name in PROTECTED_FIELDS:
                self.protected_items.append(it)
                self.protected.add(it.name)
        while frontier:  # the lets the requirements read, and the lets those read
            n = frontier.pop()
            if n in lets and n not in self.protected:
                self.protected.add(n)
                self.protected_items.append(lets[n])
                frontier += [r.parts[0] for r in _refs(lets[n].value, [])]

    def text(self, span: Span) -> str:
        return self.source[span.start.offset:span.end.offset + 1].decode('utf-8')


def _line_bounds(source: bytes, start: int, end: int) -> tuple[int, int]:
    """Widen [start, end] (end inclusive) to whole lines when nothing else shares them."""
    a = source.rfind(b'\n', 0, start) + 1
    b = source.find(b'\n', end + 1)
    b = len(source) if b < 0 else b + 1
    if source[a:start].strip() == b'' and source[end + 1:b].strip() == b'':
        return a, b
    return start, end + 1


# ---------------------------------------------------------------- applying

def _check_protected(src: _Source, name: str, i: int) -> None:
    if name in src.protected:
        raise PatchError('MEL-E004', f'{name!r} is protected (a requirement reads it, or it is an import or a '
                                     'design field)', i)


def _target_span(src: _Source, path: str, i: int) -> Span:
    from .syntax import AskDecl, Field, LetDecl, ListV2, ListValue
    m = _PATH.match(path)
    head, field, index = m.group(1), m.group(2), m.group(3)
    _check_protected(src, head, i)
    item = src.named.get(head)
    if item is None:
        raise PatchError('MEL-E003', f'no item named {head!r}', i)
    if field is None:
        if isinstance(item, (LetDecl, AskDecl, Field)) or (src.v01 and hasattr(item, 'value')):  # 0.1: an Assignment
            node = item.value
        else:
            raise PatchError('MEL-E003', f'{head!r} has fields; name one ({head}.<field>)', i)
    else:
        fields = _attr(item, 'fields', None) or _attr(item, 'args', None)
        f = next((x for x in (fields or ()) if x.name == field), None)
        if f is None:
            raise PatchError('MEL-E003', f'{head!r} has no field {field!r}', i)
        node = f.value
    if index is not None:
        if not isinstance(node, (ListV2, ListValue)) or int(index) >= len(node.items):
            raise PatchError('MEL-E003', f'{path!r}: no such list element', i)
        node = node.items[int(index)]
    return node.span


def _apply_one(source: bytes, op: dict, i: int) -> bytes:
    src = _Source(source)
    kind = op['op']
    if src.v01 and kind != 'set':
        raise PatchError('MEL-E003', 'a 0.1 capability design takes set only', i)
    if kind == 'set':
        span = _target_span(src, op['path'], i)
        new = source[:span.start.offset] + op['value'].encode('utf-8') + source[span.end.offset + 1:]
        after = _Source(new)  # a ReverieError here is reported against this op
        if _shape(after) != _shape(src):
            raise PatchError('MEL-E001', 'a value is one Reverie value; it may not add, remove or rename items or '
                                         'fields', i)
        return new
    if kind == 'remove':
        _check_protected(src, op['name'], i)
        item = src.named.get(op['name'])
        if item is None:
            raise PatchError('MEL-E003', f'no item named {op["name"]!r}', i)
        a, b = _line_bounds(source, item.span.start.offset, item.span.end.offset)
        return source[:a] + source[b:]
    if kind == 'insert':
        if src.v01:
            raise PatchError('MEL-E003', 'a 0.1 capability design takes set only', i)
        text = op['text'].strip('\n').encode('utf-8')
        if op['after'] == '^':  # the top of the design body, after its import lines (imports come first)
            from .syntax import ImportDecl
            imports = [x for x in src.items if isinstance(x, ImportDecl)]
            if imports:
                _, at = _line_bounds(source, imports[-1].span.start.offset, imports[-1].span.end.offset)
            else:
                at = source.find(b'{', src.tree.block_span.start.offset) + 1
                at = source.find(b'\n', at) + 1 or len(source)
        else:
            item = src.named.get(op['after'])
            if item is None:
                raise PatchError('MEL-E003', f'no item named {op["after"]!r}', i)
            _, at = _line_bounds(source, item.span.start.offset, item.span.end.offset)
        new = source[:at] + b'  ' + text + b'\n' + source[at:]
        _refuse_new_protected(src, _Source(new), i)
        return new
    # rename
    if src.v01:
        raise PatchError('MEL-E003', 'a 0.1 capability design takes set only', i)
    old, to = op['from'], op['to']
    _check_protected(src, old, i)
    item = src.named.get(old)
    if item is None:
        raise PatchError('MEL-E003', f'no item named {old!r}', i)
    if to in src.named:
        raise PatchError('MEL-E003', f'{to!r} is already a name in this unit', i)
    # references in the body and in a part's header (its exports and measured ensures name the part's own steps)
    spans = [item.name_span] + [r.span for it in src.items + _header(src) for r in _refs(it, []) if r.parts[0] == old]
    out, last = [], 0
    for s in sorted(spans, key=lambda s: s.start.offset):
        a = s.start.offset
        if source[a:a + len(old)].decode('utf-8') != old:
            raise PatchError('MEL-E003', f'could not place the rename of {old!r}', i)
        out.append(source[last:a])
        out.append(to.encode('utf-8'))
        last = a + len(old)
    out.append(source[last:])
    return b''.join(out)


def _shape(src: _Source) -> list:
    """Each item's kind, name and field names, in order: what a set may not change."""
    out = []
    for it in src.items:
        fields = _attr(it, 'fields', None) or _attr(it, 'args', None) or ()
        out.append((type(it).__name__, _attr(it, 'name', None), tuple(f.name for f in fields)))
    return out


def _refuse_new_protected(before: _Source, after: _Source, i: int) -> None:
    """An insert may not add protected text: a require block, an import, a design field, or a let that a
    requirement reads."""
    from .syntax import Field, ImportDecl, RequireDecl
    count = lambda s, t: sum(1 for x in s.items if isinstance(x, t))  # noqa: E731
    for t in (RequireDecl, ImportDecl):
        if count(after, t) != count(before, t):
            raise PatchError('MEL-E004', 'an insert may not add a require block or an import line', i)
    fields = lambda s: sorted(x.name for x in s.items if isinstance(x, Field))  # noqa: E731
    if fields(after) != fields(before):
        raise PatchError('MEL-E004', 'an insert may not add a design field such as backend or exports', i)
    if after.protected - before.protected:
        raise PatchError('MEL-E004', 'an insert may not add a let that a requirement reads', i)


def apply_patch_strict(source: bytes | str, record, *, lines: dict | None = None) -> tuple[bytes, list]:
    """(formatted patched bytes, [reach per op]); raises PatchError, or ReverieError with ``patch_op`` set to the
    index of the op that introduced the failure. ``lines``: {sketch: {old number: new number or None}} from a caller that knows which
    line is which, such as an editor. The numbers that name these lines then move along."""
    from .formatter import format_source
    raw = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    patch = parse_patch(record)
    if patch['base_source_sha256'] != sha256(raw):
        raise PatchError('MEL-E002', 'base_source_sha256 is not the hash of this source')
    current = raw
    reaches, versions = [], []
    for i, op in enumerate(patch['ops']):
        reaches.append(reach(current, op))
        try:
            current = _apply_one(current, op, i)
            _Source(current)  # the source must still parse after each op
        except ReverieError as exc:
            exc.patch_op = i
            raise
        versions.append(current)
    for sketch, numbers in (lines or {}).items():
        current, lost = follow(raw, current, sketch, numbers)
        if lost:
            raise _stale(lost, None)
    try:
        out = format_source(current).encode('utf-8')
        if format_source(out).encode('utf-8') != out:
            raise PatchError('MEL-E005', 'formatting the patched source twice gives two results')
    except ReverieError as exc:
        exc.patch_op = len(patch['ops']) - 1
        raise
    if _Source(raw).v01:  # a 0.1 capability design names its requirements as plain fields: compare their hash
        before = _fixed_requirements(raw)
        if before is not None and _fixed_requirements(out) not in (None, before):
            raise PatchError('MEL-E004', 'the patch changes the fixed requirements of this capability design')
    if not lines:
        _refuse_stale(raw, out, patch['ops'], versions)
    return out, reaches


def _refuse_stale(raw: bytes, out: bytes, ops: list, versions: list) -> None:
    """MEL-E008 when the patch leaves a number as written that names another line now. What it sets or inserts itself is meant."""
    restated, renames = set(), {}
    for op in ops:
        if op['op'] == 'set':
            restated.add(op['path'].partition('[')[0])
        elif op['op'] == 'insert':
            restated |= set(_inserted_names(op['text']))
        elif op['op'] == 'rename':
            for old, new in renames.items():
                if new == op['from']:
                    renames[old] = op['to']
                    break
            else:
                renames[op['from']] = op['to']
            restated = {op['to'] + r[len(op['from']):] if r.partition('.')[0] == op['from'] else r for r in restated}
    found = stale_references(raw, out, restated=restated, renames=renames)
    if found:
        paths = {s.path for s in found}
        at = next((i for i, v in enumerate(versions) if len(ops) == 1 or paths & {s.path for s in stale_references(raw, v)}), None)
        raise _stale(found, at)


def _inserted_names(text: str) -> list:
    return re.findall(r'^\s*[a-z_]+\s+([a-z][a-z0-9_]{0,63})\s*[{=:]', text)


def _stale(found: list, op: int | None) -> PatchError:
    error = PatchError('MEL-E008', '; '.join(s.message() for s in found[:3]) + (f'; and {len(found) - 3} more' if len(found) > 3 else ''), op)
    error.stale = found
    return error


def _fixed_requirements(source: bytes) -> str | None:
    from .semantic import compile_source
    try:
        return compile_source(source).brief_content.fixed_requirements_sha256
    except Exception:  # noqa: BLE001 - a source that does not compile has no requirements to protect
        return None


def apply_patch(source: bytes | str, record, *, lines: dict | None = None) -> dict:
    """{'ok': True, 'source': formatted bytes, 'source_sha256', 'ops': [reach per op]} or
    {'ok': False, 'error': PatchError.as_dict() | {'code', 'message', 'hint', 'op', 'span'} for a Reverie error}. ``lines``: see apply_patch_strict."""
    try:
        out, reaches = apply_patch_strict(source, record, lines=lines)
    except PatchError as exc:
        return {'ok': False, 'error': exc.as_dict()}
    except ReverieError as exc:
        return {'ok': False, 'error': _reverie_error(exc, exc.patch_op)}
    return {'ok': True, 'source': out, 'source_sha256': sha256(out), 'ops': reaches}


def _reverie_error(exc: ReverieError, op: int) -> dict:
    d: Diagnostic = exc.diagnostic
    return {'code': d.code, 'message': d.message, 'hint': d.hint, 'op': op,
            'span': {'line': d.span.start.line, 'column': d.span.start.column,
                     'end_line': d.span.end.line, 'end_column': d.span.end.column}}


# ---------------------------------------------------------------- reach (review shows what each op touches)

def reach(source: bytes, op: dict) -> dict:
    """The fields an op changes: for a set on a let, every field that reads the let, directly or through other
    lets; for a set on a field, that field; for remove and rename, the item and every field that refers to it."""
    try:
        src = _Source(source)
    except ReverieError:
        return {'op': op.get('op'), 'fields': []}
    kind = op.get('op')
    if kind == 'set':
        m = _PATH.match(op.get('path', '')) or None
        if m is None:
            return {'op': kind, 'fields': []}
        head, field = m.group(1), m.group(2)
        if field is not None:
            return {'op': kind, 'fields': [f'{head}.{field}']}
        from .syntax import LetDecl
        if head in src.named and not isinstance(src.named[head], LetDecl):  # a top-level field: itself
            return {'op': kind, 'fields': sorted({head} | _readers(src, head))}
        return {'op': kind, 'fields': sorted(_readers(src, head))}
    name = op.get('name') or op.get('from') or op.get('after')
    if kind == 'insert':
        return {'op': kind, 'fields': []}
    return {'op': kind, 'fields': sorted(_readers(src, name))}


def _header(src: _Source) -> list:
    """A part's header clauses (exports and measured ensures), which may refer to its steps."""
    return list(_attr(src.tree, 'header', None) or ())


def _readers(src: _Source, name: str) -> set[str]:
    from .syntax import LetDecl
    names, frontier, out = {name}, [name], set()
    for k, h in enumerate(_header(src)):
        if any(r.parts[0] == name for r in _refs(h, [])):
            out.add(f'header.{_attr(h, "name", None) or _attr(h, "kind", None) or k}')
    while frontier:
        n = frontier.pop()
        for it in src.items:
            if isinstance(it, LetDecl):
                if any(r.parts[0] == n for r in _refs(it.value, [])) and it.name not in names:
                    names.add(it.name)
                    frontier.append(it.name)
                continue
            for f in (_attr(it, 'fields', None) or _attr(it, 'args', None) or ()):
                if any(r.parts[0] in names for r in _refs(f.value, [])):
                    out.add(f'{_attr(it, "name", "require")}.{f.name}')
    return out


# ---------------------------------------------------------------- deriving a patch from two sources

def derive_patch(head: bytes | str, new: bytes | str) -> dict | None:
    """The mel_patch_v0_1 that turns ``head`` into ``new`` (both compared after formatting), or None when the
    change is not expressible as set, insert, remove and rename on named items, or touches protected text. A
    rename is tried for each pair of a name that went and a name that came, items of the same kind."""
    h = head.encode('utf-8') if isinstance(head, str) else bytes(head)
    n = new.encode('utf-8') if isinstance(new, str) else bytes(new)
    plain = _derive(h, n)
    if plain is not None:
        return plain
    try:
        a, b = _Source(h), _Source(n)
    except ReverieError:
        return None
    if a.v01:
        return None
    gone = [x for x in a.named if x not in b.named and x not in a.protected]
    came = [y for y in b.named if y not in a.named]
    for x in gone[:16]:
        for y in came[:16]:
            if type(a.named[x]) is not type(b.named[y]):
                continue
            op = {'op': 'rename', 'from': x, 'to': y}
            renamed = apply_patch(h, {'schema': PATCH_VERSION, 'base_source_sha256': sha256(h), 'ops': [op]})
            if not renamed['ok']:
                continue
            rest = _derive(renamed['source'], n) if renamed['source'] != _formatted(n) else {'ops': []}
            if rest is None:
                continue
            patch = {'schema': PATCH_VERSION, 'base_source_sha256': sha256(h), 'ops': [op] + rest['ops']}
            got = apply_patch(h, patch)
            if got['ok'] and got['source'] == _formatted(n):
                return patch
    return None


def _formatted(source: bytes) -> bytes | None:
    from .formatter import format_source
    try:
        return format_source(source).encode('utf-8')
    except ReverieError:
        return None


def _derive(h: bytes, n: bytes) -> dict | None:
    from .formatter import format_source
    try:
        hf, nf = format_source(h).encode('utf-8'), format_source(n).encode('utf-8')
        a, b = _Source(hf), _Source(nf)
    except ReverieError:
        return None
    if a.version != b.version:
        return None
    ops: list = []
    if a.v01:
        if [x.name for x in a.items] != [x.name for x in b.items]:
            return None
        for x, y in zip(a.items, b.items):
            if a.text(x.value.span) != b.text(y.value.span):
                ops.append({'op': 'set', 'path': x.name, 'value': b.text(y.value.span)})
    else:
        unnamed = lambda s: [s.text(x.span) for x in s.items if _attr(x, 'name', None) not in s.named  # noqa: E731
                             or x is not s.named.get(x.name)]
        if unnamed(a) != unnamed(b):
            return None
        a_names = [x.name for x in a.items if x is a.named.get(_attr(x, 'name', None))]
        b_names = [x.name for x in b.items if x is b.named.get(_attr(x, 'name', None))]
        kept = [x for x in a_names if x in b.named]
        if kept != [x for x in b_names if x in a.named]:
            return None  # reordered items are not a patch
        for x in a_names:
            if x not in b.named:
                ops.append({'op': 'remove', 'name': x})
        prev = '^'
        for x in b_names:
            if x not in a.named:
                ops.append({'op': 'insert', 'after': prev, 'text': b.text(b.named[x].span)})
            else:
                ops += _item_ops(a, b, x)
            prev = x
    if not ops:
        return None
    patch = {'schema': PATCH_VERSION, 'base_source_sha256': sha256(h), 'ops': ops}
    try:
        got, _ = apply_patch_strict(h, patch)
    except PatchError as exc:
        if exc.code != 'MEL-E008' or any(s.where != 'field' for s in exc.stale):
            return None
        for path in dict.fromkeys(s.path for s in exc.stale):  # said again, so that whoever reviews the patch sees it
            step, _, name = path.partition('.')
            held = next(f for f in _attr(b.named[step], 'fields', None) or _attr(b.named[step], 'args', None) if f.name == name)
            ops.append({'op': 'set', 'path': path, 'value': b.text(held.value.span)})
        done = apply_patch(h, patch)
        return patch if done['ok'] and done['source'] == nf else None
    except ReverieError:
        return None
    return patch if got == nf else None


def _item_ops(a: _Source, b: _Source, name: str) -> list:
    x, y = a.named[name], b.named[name]
    if a.text(x.span) == b.text(y.span):
        return []
    if type(x) is not type(y):
        return [{'op': 'remove', 'name': name}, {'op': 'insert', 'after': '^', 'text': b.text(y.span)}]
    if hasattr(x, 'value') and not hasattr(x, 'fields'):
        return [{'op': 'set', 'path': name, 'value': b.text(y.value.span)}]
    fx = _attr(x, 'fields', None) or _attr(x, 'args', None) or ()
    fy = _attr(y, 'fields', None) or _attr(y, 'args', None) or ()
    if [f.name for f in fx] != [f.name for f in fy] or _attr(x, 'kind', None) != _attr(y, 'kind', None):
        return []  # a different field set: not a set; derive_patch's final check refuses the result
    return [{'op': 'set', 'path': f'{name}.{f.name}', 'value': b.text(g.value.span)}
            for f, g in zip(fx, fy) if a.text(f.value.span) != b.text(g.value.span)]
