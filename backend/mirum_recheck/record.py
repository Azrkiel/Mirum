"""Canonical bytes, hashes, verdicts and levels for the rechecker (standard library only).

The canonical JSON rule is LANGUAGE-0.2.md section 13 / ProgramIR v0.2: sorted keys, no spaces, ASCII, floats
as the shortest repr that round-trips binary64, -0.0 written 0.0.
"""
from __future__ import annotations

import hashlib
import json
import math

RULE_TEXT = {'gt0': '> 0', 'in(0,360]': 'in (0, 360]', 'int[2,256]': 'a whole number from 2 to 256',
             'range': '0 <= low < high', 'int[2,1000]': 'a whole number from 2 to 1000',
             'nonzero': 'not zero', 'nonnegative': 'not negative', 'finite': 'finite in binary64',  # Reverie 0.3
             'linear': 'moved exactly once or the output',
             # Reverie 0.4 (R3): a contract comparison, decided exactly; the value is the sign of right - left
             'cmp:<': 'right - left > 0', 'cmp:<=': 'right - left >= 0', 'cmp:>': 'right - left < 0',
             'cmp:>=': 'right - left <= 0', 'cmp:==': 'right - left = 0', 'cmp:!=': 'right - left != 0',
             # Reverie 0.5 (R4): a selector's kind
             'kind:planar': 'a planar face', 'kind:corner': 'an edge between faces that meet at a corner'}


def _plain(v):
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError('non-finite number')
        return 0.0 if v == 0 else v
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def canonical(v) -> bytes:
    return json.dumps(_plain(v), sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False).encode('ascii')


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def requirements_hash(predicates: list[dict], reads: list[dict]) -> str:
    payload = {'schema': 'mirum_check_plan_v0_2',
               'predicates': [{k: v for k, v in p.items() if k != 'span'} for p in predicates
                              if p['id'].startswith('require.')], 'reads': reads}  # R3: ensures are not requirements
    return sha256(canonical(payload))


def expression(ob: dict) -> str:
    rule = ob['rule']
    if rule.startswith('le:'):
        text = '<= ' + rule[3:]
    elif rule.startswith('polar:'):
        text = f'> 0 and {rule[6:]} x step <= 360'
    elif rule.startswith('once:'):  # Reverie 0.10
        text = f'> 0 and {rule[5:]} x step <= 360, to 1e-9'
    else:
        text = RULE_TEXT[rule]
    return f"{ob['id']} = {ob['value']!r} {ob['unit']}: {text}"


VERDICT_CACHE_VERSION = 'mirum_verdict_cache_v0_1'
DELIVERED_KINDS = ('mass_le', 'envelope_le')  # measured on the delivered output: never from a cache (S3.4)


def content_hashes(ir: dict) -> dict:
    """Step id -> content hash: operation, version, arguments with each reference replaced by the referenced
    step's hash and selector, and what it produces (names, spans and provenance left out)."""
    hashes: dict = {}

    def swap(v):
        if isinstance(v, dict):
            if v.get('kind') == 'ref':
                name, _, sel = v['target'].partition('.')
                return {'kind': 'ref', 'step': hashes[name], 'selector': sel or None}
            return {k: swap(x) for k, x in v.items()}
        if isinstance(v, list):
            return [swap(x) for x in v]
        return v
    for st in ir['construction']['steps']:
        hashes[st['id']] = sha256(canonical({'operation': st['operation'], 'operation_version':
                                             st['operation_version'], 'args': swap(st['args']),
                                             'produces': st['produces']}))
    return hashes


def obligation_key(ob: dict, hashes: dict) -> str:
    head, _, rest = ob['id'].partition('.')
    step = hashes.get(head) if head not in ('require', 'design') else None
    return sha256(canonical({'field': rest if step is not None else ob['id'], 'value': ob['value'],
                             'unit': ob['unit'], 'rule': ob['rule'], 'step': step}))


VERDICT_KEY_FIELDS = ('id', 'kind', 'limit', 'inputs', 'comparison', 'evaluation')  # names and spans stay out


def verdict_key(predicate: dict, geometry: list, version: str) -> str:
    return sha256(canonical({'version': VERDICT_CACHE_VERSION,
                             'predicate': {k: predicate.get(k) for k in VERDICT_KEY_FIELDS},
                             'geometry': geometry, 'measure': version}))


def verdicts(predicates: list[dict], measurement: dict | None) -> list[dict]:
    """Each predicate's state from the measurement record: passed, failed or not_evaluated, with the source
    the worker reports (fresh, or a verdict cache key that this function recomputes)."""
    out = []
    worker = {p['id']: p for p in (measurement or {}).get('predicates', [])}
    for p in predicates:
        row = {'id': p['id'], 'kind': p['kind']}
        built = measurement is not None and measurement.get('ok') is True
        found = worker.get(p['id'], {}) if built else {}
        row['source'] = found.get('source', 'fresh')
        if 'key' in found or row['source'] != 'fresh':
            geometry, version = found.get('geometry_sha256'), found.get('measure_version')
            mine = verdict_key(p, geometry, version) if isinstance(geometry, list) and isinstance(version, str) \
                else None
            row['key'] = mine
            row['key_ok'] = mine is not None and found.get('key') == mine and row['source'] in ('fresh', 'cache:' + mine)
        if p['evaluation'] != 'measured' or not built:
            row['state'] = 'not_evaluated'
        elif p['kind'] == 'mass_le':
            mass = measurement['measured']['volume'] * p['inputs']['density']['value']
            row.update(value=mass, state='passed' if mass <= p['limit']['value'] else 'failed')
        elif p['kind'] == 'envelope_le':
            b = measurement['measured']['bbox']
            ext = [b[3] - b[0], b[4] - b[1], b[5] - b[2]]
            lim = [q['value'] for q in p['limit']['items']]
            row.update(value=ext, state='passed' if all(e <= q for e, q in zip(ext, lim)) else 'failed')
        else:  # clearance_ge, and R3's volume and extent kinds: a measurement (trusted measure worker)
            d = worker.get(p['id'], {}).get('value')
            if not isinstance(d, (int, float)):
                row['state'] = 'not_evaluated'
            else:
                ok = d <= p['limit']['value'] if p['comparison'] == 'le' else d >= p['limit']['value']
                row.update(value=d, state='passed' if ok else 'failed')
        out.append(row)
    return out


LEVELS = ('L0', 'L1', 'L2')


def level(obligations: list[dict], states: list[dict], measurement: dict | None) -> dict:
    """The reported level (never a gate in R5 for 0.2): L0 the build produced geometry; L1 one valid solid that
    reads back valid, with every value obligation holding; L2 every requirement measured and passed (at least
    one requirement, none not evaluated)."""
    built = measurement is not None and measurement.get('ok') is True
    if not built:
        return {'reported': None, 'blocked_by': 'build', 'gates': False}
    if measurement.get('measurement_source', 'fresh') != 'fresh' or any(
            s['kind'] in DELIVERED_KINDS and s.get('source', 'fresh') != 'fresh' for s in states):
        return {'reported': None, 'blocked_by': 'cached_delivered_evidence', 'gates': False}
    m, r = measurement.get('measured', {}), measurement.get('reread', {})
    if not (m.get('valid') is True and m.get('solids') == 1 and r.get('ok') is True and r.get('valid') is True
            and r.get('solids') == 1):
        return {'reported': 'L0', 'blocked_by': 'valid_solid', 'gates': False}
    failing = [o['id'] for o in obligations if not o['holds']]
    if failing:
        return {'reported': 'L0', 'blocked_by': 'obligation:' + failing[0], 'gates': False}
    if not states:
        return {'reported': 'L1', 'blocked_by': 'no_requirements', 'gates': False}
    for s in states:
        if s['state'] != 'passed':
            return {'reported': 'L1', 'blocked_by': 'requirement:' + s['id'], 'gates': False}
    return {'reported': 'L2', 'blocked_by': None, 'gates': False}


def lower_level(a: str | None, b: str | None) -> str | None:
    if a is None or b is None:
        return None
    return a if LEVELS.index(a) <= LEVELS.index(b) else b


def differences(mine, theirs, path: str = '') -> list[dict]:
    """Every path where two JSON values differ (the first 50)."""
    out: list[dict] = []

    def walk(x, y, p):
        if len(out) >= 50:
            return
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y)):
                if k not in x or k not in y:
                    out.append({'path': f'{p}.{k}', 'rechecker': x.get(k, '<missing>'),
                                'compiler': y.get(k, '<missing>')})
                else:
                    walk(x[k], y[k], f'{p}.{k}')
        elif isinstance(x, list) and isinstance(y, list):
            if len(x) != len(y):
                out.append({'path': f'{p}[len]', 'rechecker': len(x), 'compiler': len(y)})
            for i, (a, b) in enumerate(zip(x, y)):
                walk(a, b, f'{p}[{i}]')
        elif canonical(x) != canonical(y):
            out.append({'path': p, 'rechecker': x, 'compiler': y})
    walk(_plain(mine), _plain(theirs), path)
    return out
