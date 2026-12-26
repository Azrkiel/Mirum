"""Reverie 0.4 (U2): parts, imports and unit records (LANGUAGE-0.4.md section 13).

``compile_units`` compiles a unit and every part it imports, once per content hash, from a ``fetch`` function
(content hash -> bytes or None) that stands for the content store. It reads nothing else: no path, no URL, no
file system and no network. Each unit keeps its own caps and deadline; the import graph is acyclic, at most 64
deep (MEL-R009) and at most 10,000,000 units (MEL-R010). A refused import refuses the whole model: no partial
record. Every error is a ``UnitError``: the diagnostic and the content hash of the unit its span is in.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .diagnostics import ReverieError, make
from .lower_construct import _HASH, ImportedPart
from .syntax import ImportDecl

__all__ = ['MAX_IMPORT_DEPTH', 'MAX_UNITS', 'UNIT_RECORD_VERSION', 'UnitError', 'CompiledUnit', 'UnitGraph',
           'compile_units', 'unit_record', 'imported_part', 'check_import', 'unit_record_bytes']

MAX_IMPORT_DEPTH = 64  # proposed in the scale plan, approved with section 13
MAX_UNITS = 10_000_000  # proposed in the scale plan, approved with section 13
UNIT_RECORD_VERSION = 'mirum_unit_ir_v0_1'


class UnitError(ReverieError):
    """A ReverieError raised in one unit of a model: ``unit`` is that unit's content hash."""

    def __init__(self, diagnostic, unit: str):
        super().__init__(diagnostic)
        self.unit = unit


@dataclass(frozen=True)
class CompiledUnit:
    content_sha256: str
    compiled: object  # CompiledConstruction
    height: int  # the longest chain of imports below this unit (0 without imports)
    record: dict  # mirum_unit_ir_v0_1
    children: tuple  # content hashes of its imports, in source order


@dataclass(frozen=True)
class UnitGraph:
    root: str
    units: dict  # content hash -> CompiledUnit, in compile order (every import before its importer)


def unit_record(compiled, content_sha256: str, height: int) -> dict:
    """The unit record beside ProgramIR v0.2: kind, name, hashes, interface, exports and imports by hash."""
    return {'schema_version': UNIT_RECORD_VERSION, 'kind': compiled.unit_kind, 'name': compiled.ir.design,
            'content_sha256': content_sha256, 'ir_sha256': compiled.ir_sha256,
            'interface': compiled.interface, 'interface_sha256': compiled.interface_sha256,
            'exports': [dict(e) for e in compiled.exports], 'imports': [dict(i) for i in compiled.imports],
            'height': height}


def unit_record_bytes(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def imported_part(unit: CompiledUnit, content_sha256: str | None = None) -> ImportedPart:
    c = unit.compiled
    return ImportedPart(c.ir.design, content_sha256 or unit.content_sha256, c.interface_sha256,
                        {e['name']: e for e in c.interface['exports']}, c.unit_kind,
                        c.leaves if c.unit_kind == 'assembly' else 1)


def check_import(item: ImportDecl, kind: str, height: int, digest: str, max_depth: int = MAX_IMPORT_DEPTH) -> None:
    """An import of a compiled unit: it must be a part (MEL-C032) and keep the graph at most ``max_depth`` deep."""
    unit = item.unit
    if kind == 'design' or (kind == 'assembly' and unit == 'part'):
        raise make('MEL-C032', item.target_span, f'sha256:{digest[:12]}... is {"an assembly" if kind == "assembly" else "a design"}, '
                   'not a part; ' + ('import it with use assembly' if kind == 'assembly' else 'only a part can be '
                                     'imported'))
    if kind in ('part', 'solid') and unit == 'assembly':
        raise make('MEL-C035', item.target_span, f'sha256:{digest[:12]}... is a part, not an assembly; import it '
                   'with use part')
    if height + 1 > max_depth:
        raise make('MEL-R009', item.target_span, f'the import graph below {item.name!r} is {height + 1} deep; at '
                   f'most {max_depth}')


def compile_units(source: bytes, fetch, *, verify: bool = True, max_depth: int = MAX_IMPORT_DEPTH,
                  max_units: int = MAX_UNITS, compile_fn=None) -> UnitGraph:
    """Compile ``source`` and every unit it imports. ``verify=False`` skips the check that a store entry hashes
    to its name; it exists only so a test can build the import cycle that SHA-256 makes impossible to write."""
    if compile_fn is None:
        from .semantic import compile_construction as compile_fn
    data = bytes(source)
    root = hashlib.sha256(data).hexdigest()
    units: dict[str, CompiledUnit] = {}
    started = [1]  # units fetched so far, the root included (counted before they finish compiling)

    def one(h: str, blob: bytes, path: tuple) -> CompiledUnit:
        heights = [0]
        children: list[str] = []

        def resolve(item: ImportDecl) -> ImportedPart:
            ch = item.target[7:]
            if ch in path:
                loop = path[path.index(ch):] + (ch,)
                raise make('MEL-C030', item.target_span, 'import cycle: '
                           + ' -> '.join('sha256:' + x[:12] for x in loop))
            child = units.get(ch)
            if child is None:
                if started[0] + 1 > max_units:
                    raise make('MEL-R010', item.target_span, f'the model holds more than {max_units:,} units')
                started[0] += 1
                found = fetch(ch)
                if found is None:
                    raise make('MEL-C028', item.target_span, f'no store entry for sha256:{ch[:12]}...')
                if verify and hashlib.sha256(found).hexdigest() != ch:
                    raise make('MEL-C028', item.target_span, f'the store entry for sha256:{ch[:12]}... does not '
                               'hash to its name')
                child = one(ch, bytes(found), path + (ch,))
            check_import(item, child.compiled.unit_kind, child.height, ch, max_depth)
            heights.append(child.height + 1)
            children.append(ch)
            return imported_part(child)

        def imports(program):
            outcomes: dict[int, object] = {}
            for item in program.items:
                if not isinstance(item, ImportDecl):
                    continue
                if item.target_kind != 'hash' or not _HASH.fullmatch(item.target):
                    break  # the compiler reports MEL-C029 at this import
                try:
                    outcomes[id(item)] = resolve(item)
                except ReverieError as exc:
                    outcomes[id(item)] = exc
                    break

            def fn(item: ImportDecl) -> ImportedPart:
                found = outcomes.get(id(item))
                if isinstance(found, ReverieError):
                    raise found
                if found is None:  # pragma: no cover - every resolvable import was resolved above
                    raise make('MEL-C028', item.target_span, 'import was not resolved')
                return found
            return fn

        try:
            compiled = compile_fn(blob, imports=imports)
        except UnitError:
            raise
        except ReverieError as exc:
            raise UnitError(exc.diagnostic, h) from None
        height = max(heights)
        unit = CompiledUnit(h, compiled, height, unit_record(compiled, h, height), tuple(children))
        units[h] = unit
        return unit

    one(root, data, (root,))
    return UnitGraph(root, units)
