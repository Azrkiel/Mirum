"""Independent rechecker for Reverie 0.2 design certificates (Reverie R5, ``mirum_recheck_result_v0_1``).

It shares no module with the compiler: it imports only the Python standard library (an import test checks this).
From the source map (the parser's tree; the lexer and parser are in the certificate's trusted base) it
re-derives the IR, every value obligation and the CheckPlan, and from the measurement record (the measure worker
is trusted) every verdict and the reported level. A revision's level counts only if compiler and rechecker
agree; the result reports the lower of the two levels.
"""
from __future__ import annotations

import json

from .derive import Refusal, derive_unit, summary
from .record import (DELIVERED_KINDS, canonical, content_hashes, differences, expression, level, lower_level,
                     obligation_key, requirements_hash, sha256, verdicts)

__all__ = ['RESULT_VERSION', 'recheck', 'derive_program', 'recheck_units']

RESULT_VERSION = 'mirum_recheck_result_v0_2'  # v0_2 (Reverie speed S3): incremental recheck
CERTIFICATE_VERSION = 'mirum_design_certificate_v0_2'


def derive_program(source_map: dict, imports: dict | None = None) -> dict:
    """The rechecker's own IR record (with its fixed-requirements hash), obligations and work units, or a refusal
    ``{'refused': {...}}``. ``imports`` (Reverie 0.4, U2): content hash -> this rechecker's summary of each part the
    unit imports (``recheck_units`` builds them, imports first)."""
    try:
        ir, obligations, work, interfaces, unit = derive_unit(source_map, imports)
    except Refusal as r:
        return {'refused': {'code': r.code, 'span': r.span, 'message': r.message}}
    plan = ir['check_plan']
    plan['fixed_requirements_sha256'] = requirements_hash(plan['predicates'], plan['reads'])
    for ob in obligations:
        ob['expression'] = expression(ob)
    return {'ir': ir, 'obligations': obligations, 'work_units': work, 'interfaces': interfaces, 'unit': unit}


OBLIGATION_FIELDS = ('id', 'span', 'value', 'unit', 'rule', 'holds', 'discharged', 'expression', 'key')


def _comparable_obligation(ob: dict, with_source: bool) -> dict:
    fields = OBLIGATION_FIELDS + (('source',) if with_source else ())
    return {k: ob.get(k) for k in fields}


def recheck(source_map: dict, *, ir_bytes: bytes | None = None, compiler_code: str | None = None,
            certificate: dict | None = None, measurement: dict | None = None,
            source: bytes | None = None, previous: dict | None = None, imports: dict | None = None) -> dict:
    """Recheck one revision. ``ir_bytes`` is the compiler's canonical IR, or None with ``compiler_code`` when the
    compiler refused the source. ``certificate`` and ``measurement`` are optional; with them the obligations,
    verdicts and level are compared too. ``previous`` (Reverie speed S3) is the previous revision's certificate: an
    obligation with the same key, and a verdict with the same cache key and state, is carried forward instead of
    rechecked, and the result's ``recheck`` block counts both. Without it every entry is rechecked and the
    certificate's ``source`` fields are not compared (a full fresh recheck)."""
    if source_map.get('unit_kind') == 'assembly':  # Reverie 0.5 (U3)
        return recheck_assembly(source_map, ir_bytes=ir_bytes, compiler_code=compiler_code, source=source,
                                imports=imports)
    if source_map.get('unit_kind') == 'solid':  # Reverie 0.7
        return recheck_solid(source_map, ir_bytes=ir_bytes, compiler_code=compiler_code, source=source,
                             certificate=certificate, measurement=measurement)
    problems: list[dict] = []
    if source is not None and sha256(source) != source_map.get('source_sha256'):
        problems.append({'path': 'source_sha256', 'rechecker': sha256(source),
                         'compiler': source_map.get('source_sha256')})
    mine = derive_program(source_map, imports)
    compiler_accepts = ir_bytes is not None
    result: dict = {'schema_version': RESULT_VERSION, 'design': source_map.get('design'),
                    'decision': {'compiler': 'accepted' if compiler_accepts else 'refused',
                                 'rechecker': 'refused' if 'refused' in mine else 'accepted'}}
    if 'unit' in mine:
        result['unit_full'] = mine['unit']  # Reverie 0.4 (U2): what recheck_units tells this unit's importers
    if 'refused' in mine:
        result['decision']['rechecker_code'] = mine['refused']['code']
        result['decision']['rechecker_span'] = mine['refused']['span']
    if not compiler_accepts:
        result['decision']['compiler_code'] = compiler_code
    if result['decision']['compiler'] != result['decision']['rechecker']:
        problems.append({'path': 'decision', 'rechecker': result['decision']['rechecker'],
                         'compiler': result['decision']['compiler']})
    if 'refused' in mine or not compiler_accepts:
        result.update(agree=not problems, differences=problems, level={'reported': None, 'gates': False})
        return result
    own_bytes = canonical(mine['ir'])
    result['ir_sha256'] = sha256(own_bytes)
    if own_bytes != ir_bytes:
        problems += differences(mine['ir'], json.loads(ir_bytes.decode('ascii')), 'ir')
        if not problems:  # same values, different bytes (a canonical-form fault)
            problems.append({'path': 'ir.<bytes>', 'rechecker': result['ir_sha256'], 'compiler': sha256(ir_bytes)})
    hashes = content_hashes(mine['ir'])
    prev_keys = {o['key'] for o in (previous or {}).get('obligations', []) if o.get('holds') and o.get('key')}
    prev_verdicts = {p['key']: p.get('state') for p in (previous or {}).get('predicates', []) if p.get('key')}
    counts = {'obligations_rechecked': [], 'obligations_carried': [], 'predicates_rechecked': [],
              'predicates_carried': [], 'predicates_not_evaluated': []}
    for ob in mine['obligations']:
        ob['key'] = obligation_key(ob, hashes)
        carry = previous is not None and ob['key'] in prev_keys and not ob['id'].startswith('design.')
        ob['source'] = 'cache:' + ob['key'] if carry else 'fresh'
        counts['obligations_carried' if carry else 'obligations_rechecked'].append(ob['id'])
    own_obligations = [_comparable_obligation(o, previous is not None) for o in mine['obligations']]
    states = verdicts(mine['ir']['check_plan']['predicates'], measurement)
    for s in states:
        if s['source'] != 'fresh' and s['kind'] in DELIVERED_KINDS:
            problems.append({'path': f'verdicts.{s["id"]}.source', 'rechecker': 'fresh', 'compiler': s['source']})
        if 'key_ok' in s and not s.pop('key_ok'):
            problems.append({'path': f'verdicts.{s["id"]}.key', 'rechecker': s.get('key'), 'compiler': 'worker key'})
        if s['state'] == 'not_evaluated':
            counts['predicates_not_evaluated'].append(s['id'])
            continue
        # carried: the previous certificate holds the same key with the same state, so this state is not
        # recomputed. A worker verdict from its cache whose key the previous certificate lacks is rechecked
        # from its value like a fresh one (the worker's cache may hold older revisions than the previous one).
        carried = previous is not None and s.get('key') is not None and s.get('key') in prev_verdicts \
            and prev_verdicts[s['key']] == s['state']
        counts['predicates_carried' if carried else 'predicates_rechecked'].append(s['id'])
    own_level = level(own_obligations, states, measurement)
    unit = mine['unit']
    if unit['imports']:  # Reverie 0.4 (U2): never above the lowest import's level
        order = {None: -1, 'L0': 0, 'L1': 1, 'L2': 2}
        lowest = min(((imports or {})[i['content_sha256']]['level'] for i in unit['imports']), key=lambda x: order[x])
        if order[lowest] < order[own_level['reported']]:
            own_level = {**own_level, 'reported': lowest}
    result['unit'] = {k: unit[k] for k in ('kind', 'interface_sha256', 'imports', 'height')}
    result.update(obligations=own_obligations, verdicts=states, recheck=counts)
    if measurement is not None and measurement.get('ok') is True:
        worker = {p['id']: p.get('state') for p in measurement.get('predicates', [])}
        mine_states = {s['id']: s['state'] for s in states}
        if worker != mine_states:
            problems.append({'path': 'measurement.predicates', 'rechecker': mine_states, 'compiler': worker})
    reported = own_level['reported']
    if certificate is not None:
        if certificate.get('schema_version') != CERTIFICATE_VERSION:
            problems.append({'path': 'certificate.schema_version', 'rechecker': CERTIFICATE_VERSION,
                             'compiler': certificate.get('schema_version')})
        prog = certificate.get('program', {})
        for key, value in (('ir_sha256', result['ir_sha256']),
                           ('fixed_requirements_sha256', mine['ir']['check_plan']['fixed_requirements_sha256']),
                           ('work_units', mine['work_units']),
                           ('source_sha256', source_map.get('source_sha256'))):
            if prog.get(key) != value:
                problems.append({'path': f'certificate.program.{key}', 'rechecker': value,
                                 'compiler': prog.get(key)})
        cert_obligations = [_comparable_obligation(o, previous is not None) for o in certificate.get('obligations', [])]
        problems += differences(own_obligations, cert_obligations, 'certificate.obligations')
        fields = ('id', 'state', 'source') if previous is not None else ('id', 'state')
        cert_states = [{k: p.get(k) for k in fields} for p in certificate.get('predicates', [])]
        problems += differences([{k: s.get(k) for k in fields} for s in states], cert_states,
                                'certificate.predicates')
        if prog.get('interfaces', {}) != mine['interfaces']:  # Reverie 0.4 (R3)
            problems.append({'path': 'certificate.program.interfaces', 'rechecker': mine['interfaces'],
                             'compiler': prog.get('interfaces')})
        cert_unit = certificate.get('unit')
        if cert_unit is not None and (cert_unit.get('kind'), cert_unit.get('interface_sha256')) != \
                (unit['kind'], unit['interface_sha256']):
            problems.append({'path': 'certificate.unit', 'rechecker': [unit['kind'], unit['interface_sha256']],
                             'compiler': [cert_unit.get('kind'), cert_unit.get('interface_sha256')]})
        cited = [{k: c.get(k) for k in ('name', 'content_sha256', 'interface_sha256')}
                 for c in certificate.get('imports', [])]
        if cited != unit['imports']:
            problems.append({'path': 'certificate.imports', 'rechecker': unit['imports'], 'compiler': cited})
        if prog.get('steps') != hashes:
            problems.append({'path': 'certificate.program.steps', 'rechecker': hashes, 'compiler': prog.get('steps')})
        not_evaluated = sorted(s['id'] for s in states if s['state'] == 'not_evaluated')
        listed = sorted(certificate.get('assumptions', {}).get('not_evaluated', []))
        if listed != not_evaluated:
            problems.append({'path': 'certificate.assumptions.not_evaluated', 'rechecker': not_evaluated,
                             'compiler': listed})
        if certificate.get('assumptions', {}).get('answers') != unit.get('answers'):  # Reverie 0.11
            problems.append({'path': 'certificate.assumptions.answers', 'rechecker': unit.get('answers'),
                             'compiler': certificate.get('assumptions', {}).get('answers')})
        if measurement is not None:
            m_hash = sha256(canonical(measurement_record(measurement)))
            if certificate.get('measurement', {}).get('sha256') != m_hash:
                problems.append({'path': 'certificate.measurement.sha256', 'rechecker': m_hash,
                                 'compiler': certificate.get('measurement', {}).get('sha256')})
        cert_level = certificate.get('level', {}).get('reported')
        if cert_level != reported:
            problems.append({'path': 'certificate.level.reported', 'rechecker': reported, 'compiler': cert_level})
        reported = lower_level(reported, cert_level)
    if problems:
        reported = None  # a level counts only if compiler and rechecker agree
    result.update(agree=not problems, differences=problems,
                  level={'reported': reported, 'rechecker': own_level, 'gates': False})
    return result


def recheck_solid(source_map: dict, *, ir_bytes: bytes | None = None, compiler_code: str | None = None,
                  source: bytes | None = None, certificate: dict | None = None, measurement: dict | None = None) -> dict:
    """Reverie 0.7: recheck one solid from its source map: the record, the interface and its hash, and the certificate against
    what the worker measured in the file. Its level is L1 at most, because nothing states what the shape should be."""
    from .solid import certificate_differences, derive_solid, solid_level
    problems: list[dict] = []
    if source is not None and sha256(source) != source_map.get('source_sha256'):
        problems.append({'path': 'source_sha256', 'rechecker': sha256(source), 'compiler': source_map.get('source_sha256')})
    refused = record = unit = None
    try:
        record, work, unit = derive_solid(source_map)
    except Refusal as r:
        refused = r
    accepts = ir_bytes is not None
    result: dict = {'schema_version': RESULT_VERSION, 'design': source_map.get('design'), 'kind': 'solid',
                    'decision': {'compiler': 'accepted' if accepts else 'refused', 'rechecker': 'refused' if refused else 'accepted'}}
    if refused:
        result['decision'].update(rechecker_code=refused.code, rechecker_span=refused.span)
    else:
        result['unit_full'] = unit
    if not accepts:
        result['decision']['compiler_code'] = compiler_code
    if bool(refused) == accepts:
        problems.append({'path': 'decision', 'rechecker': result['decision']['rechecker'], 'compiler': result['decision']['compiler']})
    if refused or not accepts:
        result.update(agree=not problems, differences=problems, level={'reported': None, 'gates': False})
        return result
    own = canonical(record)
    if own != ir_bytes:
        problems += differences(record, json.loads(ir_bytes.decode('ascii')), 'record') or \
            [{'path': 'record.<bytes>', 'rechecker': sha256(own), 'compiler': sha256(ir_bytes)}]
    if certificate is not None:
        problems += certificate_differences(record, sha256(own), certificate, measurement)
    result['unit'] = {k: unit[k] for k in ('kind', 'interface_sha256', 'imports', 'height')}
    result.update(record=record, record_sha256=sha256(own), obligations=[], work_units=work, agree=not problems, differences=problems,
                  level={'reported': None if problems else solid_level(measurement), 'gates': False})
    return result


def recheck_assembly(source_map: dict, *, ir_bytes: bytes | None = None, compiler_code: str | None = None,
                     source: bytes | None = None, imports: dict | None = None) -> dict:
    """Reverie 0.5 (U3): recheck one assembly unit from its source map and this rechecker's summaries of its children:
    the record (placements, arrays, exports, checks), the interface and its hash, and every seat and attach."""
    from .assembly import derive_assembly, record_bytes
    problems: list[dict] = []
    if source is not None and sha256(source) != source_map.get('source_sha256'):
        problems.append({'path': 'source_sha256', 'rechecker': sha256(source),
                         'compiler': source_map.get('source_sha256')})
    result: dict = {'schema_version': RESULT_VERSION, 'design': source_map.get('design'), 'kind': 'assembly'}
    try:
        record, obligations, work, unit = derive_assembly(source_map, imports)
        mine = {'accepted': True}
    except Refusal as r:
        mine = {'accepted': False, 'code': r.code, 'span': r.span}
    compiler_accepts = ir_bytes is not None
    result['decision'] = {'compiler': 'accepted' if compiler_accepts else 'refused',
                          'rechecker': 'accepted' if mine['accepted'] else 'refused'}
    if not mine['accepted']:
        result['decision'].update(rechecker_code=mine['code'], rechecker_span=mine['span'])
    if not compiler_accepts:
        result['decision']['compiler_code'] = compiler_code
    if mine['accepted'] != compiler_accepts:
        problems.append({'path': 'decision', 'rechecker': result['decision']['rechecker'],
                         'compiler': result['decision']['compiler']})
    if not mine['accepted'] or not compiler_accepts:
        result.update(agree=not problems, differences=problems, level={'reported': None, 'gates': False})
        return result
    own = record_bytes(record)
    if own != ir_bytes:
        problems += differences(record, json.loads(ir_bytes.decode('ascii')), 'record')
        if not problems:
            problems.append({'path': 'record.<bytes>', 'rechecker': sha256(own), 'compiler': sha256(ir_bytes)})
    order = {None: -1, 'L0': 0, 'L1': 1, 'L2': 2}
    levels = [(imports or {})[i['content_sha256']]['level'] for i in unit['imports']]
    lowest = min(levels, key=lambda x: order[x]) if levels else None
    result['unit_full'] = unit
    result['unit'] = {k: unit[k] for k in ('kind', 'interface_sha256', 'imports', 'height')}
    result['record'] = record
    result.update(record_sha256=sha256(own), obligations=obligations, work_units=work, agree=not problems,
                  differences=problems, level={'reported': lowest, 'children_lowest': lowest, 'gates': False})
    return result


def _timeless(value):
    """A measurement without its wall-clock seconds: the same build measured twice keys the memo the same."""
    if isinstance(value, dict):
        return {k: _timeless(v) for k, v in value.items() if k != 'seconds'}
    if isinstance(value, list):
        return [_timeless(v) for v in value]
    return value


def recheck_units(units: dict, root: str, *, ir_bytes: dict | None = None, certificates: dict | None = None,
                  measurements: dict | None = None, sources: dict | None = None, memo: dict | None = None,
                  counts: dict | None = None) -> dict:
    """Reverie 0.4 (U2): recheck a model of units, every import before its importer. ``units``: content hash -> source
    map. Each part is rechecked once; an importer is checked against this rechecker's own summaries of its
    imports (interface, height and the level it agreed on), never the compiler's. Returns content hash -> result;
    a unit whose import is missing, refused or in a cycle is refused (MEL-C028, its own code, MEL-C030).
    U4.4 (composed recheck): with ``memo`` (kept by the caller between calls), a unit whose source, IR,
    certificate, measurement and import summaries all hash as they did when this rechecker last verified it is
    carried from the memo; every other unit is rechecked, and since a certificate cites its children's
    certificates by hash, an edit reaches exactly the edited unit and its ancestors. ``counts`` gets 'rechecked'
    and 'carried' (content hashes, in order)."""
    out: dict = {}
    active: list = []
    keys: dict = {}
    carried: set = set()

    def one(h: str) -> dict:
        if h in out:
            return out[h]
        if h in active:
            return {'refused_import': 'MEL-C030'}
        smap = units.get(h)
        if smap is None or smap.get('source_sha256') != h:  # missing, or bytes that do not hash to the name
            return {'refused_import': 'MEL-C028'}
        active.append(h)
        summaries = {}
        for it in smap.get('items', []):
            if it.get('item') != 'import' or it.get('target_kind') != 'hash' or not it['target'].startswith('sha256:'):
                continue
            child = one(it['target'][7:])
            if 'unit_full' in child:  # accepted by this rechecker; its level counts only where it agreed
                summaries[it['target'][7:]] = summary(child['unit_full'],
                                                      child['level']['reported'] if child.get('agree') else None)
        active.pop()
        if memo is not None:
            irb = (ir_bytes or {}).get(h)
            keys[h] = sha256(canonical({
                'unit': h, 'source_map': sha256(canonical(smap)),
                'ir': sha256(irb if isinstance(irb, bytes) else canonical(irb)),
                'certificate': sha256(canonical((certificates or {}).get(h))),
                'measurement': sha256(canonical(_timeless((measurements or {}).get(h)))),
                'source': sha256((sources or {}).get(h) or b''), 'imports': sha256(canonical(summaries))}))
            if keys[h] in memo:
                out[h] = memo[keys[h]]
                carried.add(h)
                if counts is not None:
                    counts.setdefault('carried', []).append(h)
                return out[h]
        r = recheck(smap, ir_bytes=(ir_bytes or {}).get(h), compiler_code=None if (ir_bytes or {}).get(h) else 'refused',
                    certificate=(certificates or {}).get(h), measurement=(measurements or {}).get(h),
                    source=(sources or {}).get(h), imports=summaries)
        if counts is not None:
            counts.setdefault('rechecked', []).append(h)
        out[h] = r
        return r
    one(root)
    # Reverie 0.5 (U3): each assembly certificate's checks against this rechecker's own sweep and verdicts
    records = {h: r['record'] for h, r in out.items() if r.get('kind') == 'assembly' and 'record' in r}
    for h in records:
        if h in carried:  # its checks were rechecked with it, before it went into the memo
            continue
        cert = (certificates or {}).get(h)
        if cert is None or not cert.get('checks') and not records[h]['checks']:
            continue
        from .sweep import recheck_checks
        c = recheck_checks(records, h, cert)
        out[h]['checks'] = c
        if not c['agree']:
            out[h]['agree'] = False
            out[h]['differences'] = out[h]['differences'] + c['differences']
    if memo is not None:
        for h, k in keys.items():
            if h not in carried and h in out:
                memo[k] = out[h]
    return out


def measurement_record(measurement: dict) -> dict:
    """The part of a worker result that the certificate cites: no timing and no cache report."""
    return {k: measurement[k] for k in ('ok', 'measured', 'reread', 'predicates', 'step_sha256', 'step_bytes',
                                        'error', 'measurement_source') if k in measurement}
