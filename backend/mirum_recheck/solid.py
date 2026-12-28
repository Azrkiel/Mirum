"""Reverie 0.7 solids, derived again from the source map (LANGUAGE-0.7.md section 6), standard library only.

What stands in the STEP file is the worker's to measure; this module says what the source says of it.
"""
from __future__ import annotations

import re

from .derive import Derivation, _decimal, _json_sha, _no

LENGTH = (1, 0, 0, 0, 0)
MAX_TEXT = 200


def _texts(smap: dict, values: Derivation) -> dict:
    said: dict = {}
    for it in smap['items']:
        if it['item'] == 'let':
            values.let(it)
            continue
        if it['item'] != 'field':
            raise _no('MEL-C042', it['span'], 'a solid has no steps')
        name, v = it['name'], it['value']
        if name not in ('file', 'maker', 'number'):
            raise _no('MEL-C003', it['name_span'], 'unknown field')
        if name in said:
            raise _no('MEL-C005', it['name_span'], 'set twice')
        if name == 'file':
            if v['kind'] != 'hash' or not re.fullmatch('sha256:[0-9a-f]{64}', v['value']):
                raise _no('MEL-C042', v['span'], 'not a content hash')
            said[name] = v['value'].partition(':')[2]
        elif v['kind'] != 'string':
            raise _no('MEL-C009', v['span'], 'not a text')
        elif not v['value'] or len(v['value']) > MAX_TEXT:
            raise _no('MEL-C012', v['span'], 'too short or too long')
        else:
            said[name] = v['value']
    if 'file' not in said:
        raise _no('MEL-C042', smap['design_span'], 'no file')
    return said


def derive_solid(smap: dict):
    """(record, work units, unit) of a solid's source map."""
    values = Derivation(smap, None)
    if not re.fullmatch('[a-z][a-z0-9_]{0,63}', smap['design']):
        raise _no('MEL-S010', smap['design_span'], 'solid name')
    if smap.get('components'):
        raise _no('MEL-C042', smap['components'][0]['span'], 'components in a solid')
    said = _texts(smap, values)
    points: list = []
    for h in smap.get('header', []):
        if h['kind'] != 'export':
            raise _no('MEL-C042', h['span'], 'a solid states no measures')
        values.plain(h['name'], h['name_span'])
        if any(p['name'] == h['name'] for p in points):
            raise _no('MEL-C005', h['name_span'], 'export declared twice')
        values.charge(1, h['span'])
        v = h['value']
        if v['kind'] != 'list' or len(v['items']) != 3:
            raise _no('MEL-C042', v['span'], 'an export that is no point')
        point = []
        for node in v['items']:
            dims, lo, hi, _ = values.compute(node)
            if tuple(dims) != LENGTH:
                raise _no('MEL-C010', node['span'], 'a point is three lengths')
            point.append(_decimal(lo, hi, node['span']))
        points.append({'name': h['name'], 'point': point})
    interface = {'part': smap['design'], 'exports': [dict(p, kind='point') for p in points], 'clauses': []}
    face = _json_sha(interface)
    record = {'schema_version': 'mirum_solid_ir_v0_1', 'language_version': smap['version'], 'compiler_version': 'mirum_mel_compiler_v0_7',
              'solid': smap['design'], 'file_sha256': said['file'], 'points': points, 'maker': said.get('maker'), 'number': said.get('number'),
              'interface_sha256': face,
              'provenance': {'kind': 'language', 'source_sha256': smap['source_sha256'],
                             **({'source_id': smap['source_id']} if 'source_id' in smap else {})}}
    unit = {'kind': 'solid', 'name': smap['design'], 'interface': interface, 'interface_sha256': face, 'exports': points, 'imports': [], 'height': 0}
    return record, values.work, unit


def _sound(measurement: dict) -> bool:
    return measurement.get('ok') is True and measurement.get('valid') is True and measurement.get('closed') is True and \
        isinstance(measurement.get('bodies'), int) and measurement['bodies'] > 0


def solid_level(measurement: dict | None) -> str | None:
    if measurement is None or measurement.get('ok') is not True:
        return None
    return 'L1' if _sound(measurement) else 'L0'


def certificate_differences(record: dict, record_sha256: str, certificate: dict, measurement: dict | None) -> list[dict]:
    """Where the certificate of a solid says something else than its record and what was measured in its file."""
    mine = {'schema_version': 'mirum_solid_certificate_v0_1',
            'program': {'solid': record['solid'], 'ir_sha256': record_sha256, 'interface_sha256': record['interface_sha256'],
                        'language_version': record['language_version'], 'compiler_version': record['compiler_version']},
            'file_sha256': record['file_sha256'], 'obligations': [], 'predicates': []}
    if measurement is not None:
        mine['measured'] = {k: measurement.get(k) for k in ('bodies', 'bbox', 'volume', 'closed', 'valid')} if measurement.get('ok') is True else None
        mine['level'] = {'reported': solid_level(measurement), 'gates': False,
                         'blocked_by': 'build' if measurement.get('ok') is not True else 'no_requirements' if _sound(measurement) else 'valid_solid'}
        if measurement.get('ok') is True and measurement.get('file_sha256') != record['file_sha256']:
            return [{'path': 'measurement.file_sha256', 'rechecker': record['file_sha256'], 'compiler': measurement.get('file_sha256')}]
    return [{'path': f'certificate.{k}', 'rechecker': v, 'compiler': certificate.get(k)} for k, v in mine.items() if certificate.get(k) != v]
