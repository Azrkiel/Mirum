"""Independent rechecker for MEL 0.2 design certificates (MEL R5, ``mirum_recheck_result_v0_1``).

It shares no module with the compiler: it imports only the Python standard library (an import test checks this).
From the source map (the parser's tree; the lexer and parser are in the certificate's trusted base) it
re-derives the IR, every value obligation and the CheckPlan, and from the measurement record (the measure worker
is trusted) every verdict and the reported level. A revision's level counts only if compiler and rechecker
agree; the result reports the lower of the two levels.
"""
from __future__ import annotations

import json

from .derive import Refusal, derive
from .record import (canonical, differences, expression, level, lower_level, requirements_hash, sha256,
                     verdicts)

__all__ = ['RESULT_VERSION', 'recheck', 'derive_program']

RESULT_VERSION = 'mirum_recheck_result_v0_1'
CERTIFICATE_VERSION = 'mirum_design_certificate_v0_1'


def derive_program(source_map: dict) -> dict:
    """The rechecker's own IR record (with its fixed-requirements hash), obligations and work units, or a refusal
    ``{'refused': {...}}``."""
    try:
        ir, obligations, work = derive(source_map)
    except Refusal as r:
        return {'refused': {'code': r.code, 'span': r.span, 'message': r.message}}
    plan = ir['check_plan']
    plan['fixed_requirements_sha256'] = requirements_hash(plan['predicates'], plan['reads'])
    for ob in obligations:
        ob['expression'] = expression(ob)
    return {'ir': ir, 'obligations': obligations, 'work_units': work}


def _comparable_obligation(ob: dict) -> dict:
    return {k: ob[k] for k in ('id', 'span', 'value', 'unit', 'rule', 'holds', 'discharged', 'expression')}


def recheck(source_map: dict, *, ir_bytes: bytes | None = None, compiler_code: str | None = None,
            certificate: dict | None = None, measurement: dict | None = None,
            source: bytes | None = None) -> dict:
    """Recheck one revision. ``ir_bytes`` is the compiler's canonical IR, or None with ``compiler_code`` when the
    compiler refused the source. ``certificate`` and ``measurement`` are optional; with them the obligations,
    verdicts and level are compared too."""
    problems: list[dict] = []
    if source is not None and sha256(source) != source_map.get('source_sha256'):
        problems.append({'path': 'source_sha256', 'rechecker': sha256(source),
                         'compiler': source_map.get('source_sha256')})
    mine = derive_program(source_map)
    compiler_accepts = ir_bytes is not None
    result: dict = {'schema_version': RESULT_VERSION, 'design': source_map.get('design'),
                    'decision': {'compiler': 'accepted' if compiler_accepts else 'refused',
                                 'rechecker': 'refused' if 'refused' in mine else 'accepted'}}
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
    own_obligations = [_comparable_obligation(o) for o in mine['obligations']]
    states = verdicts(mine['ir']['check_plan']['predicates'], measurement)
    own_level = level(own_obligations, states, measurement)
    result.update(obligations=own_obligations, verdicts=states)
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
        problems += differences(own_obligations, certificate.get('obligations'), 'certificate.obligations')
        cert_states = [{k: p[k] for k in ('id', 'state')} for p in certificate.get('predicates', [])]
        problems += differences([{'id': s['id'], 'state': s['state']} for s in states], cert_states,
                                'certificate.predicates')
        not_evaluated = sorted(s['id'] for s in states if s['state'] == 'not_evaluated')
        listed = sorted(certificate.get('assumptions', {}).get('not_evaluated', []))
        if listed != not_evaluated:
            problems.append({'path': 'certificate.assumptions.not_evaluated', 'rechecker': not_evaluated,
                             'compiler': listed})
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


def measurement_record(measurement: dict) -> dict:
    """The part of a worker result that the certificate cites: no timing and no cache report."""
    return {k: measurement[k] for k in ('ok', 'measured', 'reread', 'predicates', 'step_sha256', 'step_bytes',
                                        'error') if k in measurement}
