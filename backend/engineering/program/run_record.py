"""The record of one build, and the comparison of two (LANGUAGE-0.11.md section 8).

``run_record`` writes down what went into a part and what came out. ``compare`` takes two such records and says which results moved
further than is accepted, and what differs in what went in. Pure: no CAD kernel, no files.
"""
from __future__ import annotations

import json
import math

from .certificate import step_content_hashes

__all__ = ['SCHEMA', 'RunRecordError', 'run_record', 'read', 'compare']

SCHEMA = 'mirum_run_record_v0_1'
MAX_BYTES = 32 * 1024 * 1024
PARTS = {'source': dict, 'sizes': dict, 'steps': list, 'components': dict, 'limits': dict, 'answers': (dict, type(None)),
         'environment': dict, 'results': dict}


class RunRecordError(ValueError):
    """What was given is no record of a run. The message is for the person who gave it."""


# ---------------------------------------------------------------- writing one

def _plain(value: dict):
    """A value of ProgramIR without its labels: [number, unit], a text, a list, or {'ref': what it refers to}."""
    kind = value['kind']
    if kind == 'quantity':
        return [value['value'], value['unit']]
    if kind == 'list':
        return [_plain(v) for v in value['items']]
    return value['text'] if kind == 'text' else {'ref': value['target']}


def _sizes(source: bytes, asked) -> dict:
    from engineering.language.expressions import expression_text
    from engineering.language.parser import parse_construction
    from engineering.language.syntax import LetDecl, Quantity
    out = {i.name: expression_text(i.value) for i in parse_construction(source).items if isinstance(i, LetDecl) and isinstance(i.value, Quantity)}
    return {**out, **{a['name']: a['answer'] for a in asked}}


def run_record(compiled, source: bytes, *, measured: dict, predicates, step_sha256: str, environment: dict) -> dict:
    """``compiled`` is the ``CompiledConstruction`` of ``source``; the rest is what the kernel's worker reports."""
    from engineering.language.identity import definition_hashes
    from engineering.language.parser import parse_construction
    from .ir_v0_2 import canonical_json_v2
    ir, hashes = json.loads(canonical_json_v2(compiled.ir)), step_content_hashes(compiled.ir)
    box = [float(v) for v in measured['bbox']]
    return {
        'schema': SCHEMA,
        'source': {'design': ir['design'], 'language': ir['language_version'], 'compiler': ir['compiler_version'], 'sha256': compiled.source_sha256},
        'sizes': _sizes(source, compiled.asked),
        'steps': [{'name': s['id'], 'operation': s['operation'].removeprefix('construct.'), 'args': {k: _plain(v) for k, v in s['args'].items()},
                   'sha256': hashes[s['id']]} for s in ir['construction']['steps']],
        'components': definition_hashes(parse_construction(source)),
        'limits': {p['id']: {'kind': p['kind'], 'limit': _plain(p['limit']), **{k: _plain(v) for k, v in p.get('inputs', {}).items()}}
                   for p in ir['check_plan']['predicates']},
        'answers': None if not compiled.asked else dict(compiled.answers),
        'environment': dict(environment),
        'results': {'volume': float(measured['volume']), 'box': box, 'step_sha256': step_sha256,
                    'requirements': {p['id']: {'state': p['state'], **({'value': p['value']} if 'value' in p else {})} for p in predicates}},
    }


# ---------------------------------------------------------------- reading one

def read(data: bytes) -> dict:
    if len(data) > MAX_BYTES:
        raise RunRecordError('it is larger than 32 MB')
    try:
        record = json.loads(data.decode('utf-8'), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise RunRecordError('it is not JSON') from None
    if not isinstance(record, dict) or record.get('schema') != SCHEMA:
        raise RunRecordError(f'it is not a record of the kind {SCHEMA}')
    try:
        _check(record)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise RunRecordError('something in it is missing or of the wrong kind') from None
    return record


def _no_constant(name):
    raise ValueError(name)


def _check(record: dict) -> None:
    for name, kind in PARTS.items():
        if not isinstance(record[name], kind):
            raise TypeError(name)
    results = record['results']
    if not all(_number(v) for v in (results['volume'], *results['box'])) or len(results['box']) != 6 or not isinstance(results['step_sha256'], str):
        raise TypeError('results')
    for row in results['requirements'].values():
        if not isinstance(row['state'], str) or not all(_number(v) for v in _numbers(row.get('value', []))):
            raise TypeError('requirements')
    names = [s['name'] for s in record['steps']]
    if len(set(names)) != len(names) or not all(isinstance(x, str) for s in record['steps'] for x in (s['name'], s['operation'], s['sha256'])) \
            or not all(isinstance(s['args'], dict) for s in record['steps']):
        raise TypeError('steps')


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _numbers(value) -> list:
    return value if isinstance(value, list) else [value]


# ---------------------------------------------------------------- comparing two

def compare(first: dict, second: dict, *, accept: float = 1e-6) -> dict:
    """{'moved', 'verdicts', 'changed', 'same_file', 'unexplained'}. ``accept`` is how far a number may move, as a part of what it was.

    ``moved``: (what, before, after, part) of every result past it. ``verdicts``: (requirement, before, after). ``changed``: (group, what,
    before, after) of what went in, where a change starts and not where it only arrives. ``unexplained``: a result moved, and nothing that
    went in differs."""
    if not (_number(accept) and 0 <= accept <= 1):
        raise ValueError('accept is a part of a number, from 0 to 1')
    a, b = first['results'], second['results']
    moved = [row for row in _results(a, b) if row[3] > accept * (1 + 1e-9)]
    asked, answered = a['requirements'], b['requirements']
    verdicts = [(n, asked[n]['state'], answered[n]['state']) for n in asked if n in answered and asked[n]['state'] != answered[n]['state']]
    changed = _went_in(first, second)
    same = a['step_sha256'] == b['step_sha256']
    return {'moved': moved, 'verdicts': verdicts, 'changed': changed, 'same_file': same,
            'unexplained': bool(moved or verdicts) and not changed}


def _part(a: float, b: float, size: float) -> float:
    return 0.0 if a == b else abs(a - b) / size if size else math.inf


def _results(a: dict, b: dict):
    yield 'volume', a['volume'], b['volume'], _part(a['volume'], b['volume'], abs(a['volume']))
    size = max(box[k + 3] - box[k] for box in (a['box'], b['box']) for k in range(3))  # a corner at 0 has no size of its own
    for k, axis in enumerate('xyz'):
        long = [box[k + 3] - box[k] for box in (a['box'], b['box'])]
        yield f'length along {axis.upper()}', *long, _part(*long, long[0])
        yield f'lowest {axis.upper()}', a['box'][k], b['box'][k], _part(a['box'][k], b['box'][k], size)
    for name, row in a['requirements'].items():
        other = b['requirements'].get(name, {})
        if 'value' in row and 'value' in other:
            pairs = list(zip(_numbers(row['value']), _numbers(other['value'])))
            for k, (x, y) in enumerate(pairs):
                yield name if len(pairs) == 1 else f'{name}[{k}]', x, y, _part(x, y, abs(x))


def _differ(a: dict, b: dict):
    """(name, before, after) of every entry that differs, in the order of ``a``, then what only ``b`` has."""
    for name in dict.fromkeys((*a, *b)):
        if a.get(name) != b.get(name):
            yield name, a.get(name), b.get(name)


def _went_in(first: dict, second: dict) -> list:
    out = [('size', *row) for row in _differ(first['sizes'], second['sizes'])]
    out += [('component', *row) for row in _differ(first['components'], second['components'])]
    a, b = ({s['name']: s for s in r['steps']} for r in (first, second))
    for name in dict.fromkeys((*a, *b)):
        if name not in a or name not in b:
            out.append(('step', name, a.get(name, {}).get('operation'), b.get(name, {}).get('operation')))
        elif a[name]['operation'] != b[name]['operation']:
            out.append(('step', name, a[name]['operation'], b[name]['operation']))
        else:
            out += [('step', f'{name}.{path}', x, y) for path, x, y in _args(a[name]['args'], b[name]['args'])]
    out += [('limit', f'{name}.{key}', x, y) for name, old, new in _differ(first['limits'], second['limits'])
            for key, x, y in _differ(old or {}, new or {})]
    if first['answers'] != second['answers']:
        out.append(('answers', 'table', *((r['answers'] or {}).get('name') for r in (first, second))))
    out += [('source', name, x, y) for name, x, y in _differ(first['source'], second['source']) if name in ('design', 'language', 'compiler')]
    return out + [('environment', *row) for row in _differ(first['environment'], second['environment'])]


def _args(a: dict, b: dict):
    for name, x, y in _differ(a, b):
        yield from _inside(name, x, y)


def _inside(path: str, x, y):
    """Down to the entry of a list that differs, as long as both lists are of one length. A number with its unit is one entry."""
    lists = isinstance(x, list) and isinstance(y, list) and len(x) == len(y)
    if lists and not (_quantity(x) and _quantity(y)):
        for k, (u, v) in enumerate(zip(x, y)):
            if u != v:
                yield from _inside(f'{path}[{k}]', u, v)
    else:
        yield path, x, y


def _quantity(value: list) -> bool:
    return len(value) == 2 and _number(value[0]) and isinstance(value[1], str)
