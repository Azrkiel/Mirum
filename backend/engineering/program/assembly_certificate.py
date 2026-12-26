"""Reverie 0.5 (U3): the certificate of one assembly unit (LANGUAGE-0.5.md section 8).

It cites each child's certificate by hash and adds only the assembly's own obligations (seats and attaches, checked
exactly by the compiler), the measured box of every distinct part, each check's candidate pairs by pose class with
their measured distances and verdict, and the STEP re-read. Its level is never higher than its lowest child's.
"""
from __future__ import annotations

import hashlib
import json
from fractions import Fraction

from .part_units import LEVEL_ORDER, certificate_sha256, verified

ASSEMBLY_CERTIFICATE_VERSION = 'mirum_assembly_certificate_v0_1'


def _pose(key) -> dict:
    if key[0] == 'single':
        return {'single': [key[1], key[2]]}
    ha, hb, (r, v) = key
    return {'parts': [ha, hb], 'rotation': list(r), 'translation': [str(Fraction(x)) for x in v]}


def check_rows(checks: list) -> list:
    """The certificate's form of ``assembly_build.measure_checks`` results."""
    out = []
    for c in checks:
        if c['kind'] == 'moves':  # 0.7
            out.append({k: v for k, v in c.items() if k != 'seconds'})
            continue
        out.append({'id': c['id'], 'kind': c['kind'], 'text': c['text'], 'state': c['state'],
                    'candidate_pairs': c['candidate_pairs'], 'pose_classes': c['pose_classes'],
                    'failing_pairs': c['failing_pairs'],
                    'classes': [{'pose': _pose(k['key']), 'pairs': k['pairs'], 'distance': k['distance'],
                                 **({'overlap': k['overlap']} if 'overlap' in k else {}),
                                 'example': k['example'], 'holds': k['holds']} for k in c['classes']]})
    return out


def _span(sp) -> dict:
    if hasattr(sp, 'start'):
        return {'line': sp.start.line, 'column': sp.start.column, 'end_line': sp.end.line,
                'end_column': sp.end.column}
    return sp


def _level(obligations, checks, measurement) -> dict:
    if measurement is None or not measurement.get('ok'):
        return {'reported': None, 'blocked_by': 'build', 'gates': False}
    step = measurement.get('step')
    if step is not None and not step.get('matches'):
        return {'reported': 'L0', 'blocked_by': 'step_reread', 'gates': False}
    failing = [o['id'] for o in obligations if not o['holds']]
    if failing:
        return {'reported': 'L0', 'blocked_by': 'obligation:' + failing[0], 'gates': False}
    if not checks:
        return {'reported': 'L1', 'blocked_by': 'no_requirements', 'gates': False}
    for c in checks:
        if c['state'] != 'passed':
            return {'reported': 'L1', 'blocked_by': 'check:' + c['id'], 'gates': False}
    return {'reported': 'L2', 'blocked_by': None, 'gates': False}


def _timeless(value):
    """U4: a certificate holds no wall-clock times, so the same model gives the same certificate on every run."""
    if isinstance(value, dict):
        return {k: _timeless(v) for k, v in value.items() if k != 'seconds'}
    return value


def certificate(compiled, *, measurement: dict | None, children: dict, rechecked: dict | None = None) -> dict:
    """``compiled``: the ``CompiledAssembly``; ``measurement``: ``assembly_build.run``'s result for it, with
    ``boxes``; ``children``: content hash -> certificate of every unit it imports."""
    obligations = [{'id': o['id'], 'kind': o['kind'], 'holds': o['holds'], 'value': o['value'],
                    'span': _span(o['span'])} for o in compiled.obligations]
    checks = check_rows(measurement['checks']) if measurement and measurement.get('ok') else []
    cert = {
        'schema_version': ASSEMBLY_CERTIFICATE_VERSION,
        'program': {'assembly': compiled.record['assembly'], 'ir_sha256': compiled.ir_sha256,
                    'interface_sha256': compiled.interface_sha256,
                    'language_version': compiled.record['language_version'],
                    'compiler_version': compiled.record['compiler_version'], 'leaves': compiled.leaves},
        'obligations': obligations,
        'boxes': {h: list(b) for h, b in sorted((measurement or {}).get('boxes', {}).items())},
        'checks': checks,
        'build': {k: (measurement or {}).get(k) for k in ('distinct_parts', 'parts_built')},
        'step': _timeless((measurement or {}).get('step')),
    }
    cert['level'] = _level(obligations, checks, measurement)
    cited = []
    for imp in compiled.imports:
        child = children[imp['content_sha256']]
        ok = verified(child, (rechecked or {}).get(imp['content_sha256'])) if child.get('schema_version') != \
            ASSEMBLY_CERTIFICATE_VERSION else child['level']['reported'] is not None
        cited.append({'name': imp['name'], 'content_sha256': imp['content_sha256'],
                      'certificate_sha256': certificate_sha256(child), 'level': child['level']['reported'],
                      'verified': ok})
    cert['imports'] = cited
    if cited:
        lowest = min(cited, key=lambda c: LEVEL_ORDER[c['level']])
        if LEVEL_ORDER[lowest['level']] < LEVEL_ORDER[cert['level']['reported']]:
            cert['level'] = {'reported': lowest['level'], 'blocked_by': 'import:' + lowest['name'], 'gates': False}
    return cert


def certificate_text(cert: dict) -> str:
    return json.dumps(cert, sort_keys=True, indent=1, allow_nan=False)


def sha256(cert: dict) -> str:
    return hashlib.sha256(certificate_text(cert).encode('ascii')).hexdigest()
