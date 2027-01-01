"""The design certificate of a Reverie 0.2 construction design, ``mirum_design_certificate_v0_1`` (Reverie R5).

Written for a compiled revision from its IR and source map, and completed after a build with the worker's
measurement record. It lists every value obligation 0.2 checks and how it was discharged, every requirement
predicate and its verdict, the assumptions (kernel, adapter and tolerance versions, materials, predicates not
evaluated), the trusted base by hash, the measurement record's hash and the reported level.

The level is reported, never a gate: the L0 to L4 ladder is defined on PR #197 (J0), which is not on ``main``,
so the certificate uses the conditions in docs/plans/2026-12-21-mel-r5.md and ``gates`` is always false.
A level counts only if the independent rechecker (``mirum_recheck``) agrees; the certificate never reads it.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .ir_v0_2 import canonical_json_v2

__all__ = ['CERTIFICATE_VERSION', 'obligations_of', 'certificate', 'measurement_record', 'trusted_base',
           'step_content_hashes', 'obligation_key']

CERTIFICATE_VERSION = 'mirum_design_certificate_v0_2'  # v0_2 (Reverie speed S3): key and source fields
MAX_STEPS = 2000
MAX_INSTANCES = 256
MAX_WORK = 1_000_000
MAX_INSTANCES_V0_10 = 1000
MAX_WORK_V0_10 = 10_000_000
RULE_TEXT = {'gt0': '> 0', 'in(0,360]': 'in (0, 360]', 'int[2,256]': 'a whole number from 2 to 256',
             'range': '0 <= low < high', 'int[2,1000]': 'a whole number from 2 to 1000',
             # Reverie 0.3 (R1) operator obligations, decided exactly at compile time
             'nonzero': 'not zero', 'nonnegative': 'not negative', 'finite': 'finite in binary64',
             # Reverie 0.3 (R2): the value is the step that moved the solid, or 'output'
             'linear': 'moved exactly once or the output',
             # Reverie 0.4 (R3): a contract comparison, decided exactly; the value is the sign of right - left
             'cmp:<': 'right - left > 0', 'cmp:<=': 'right - left >= 0', 'cmp:>': 'right - left < 0',
             'cmp:>=': 'right - left <= 0', 'cmp:==': 'right - left = 0', 'cmp:!=': 'right - left != 0',
             # Reverie 0.5 (R4): a selector's kind, computed exactly from the step that made it
             'kind:planar': 'a planar face', 'kind:corner': 'an edge between faces that meet at a corner'}
_CMP_HOLDS = {'<': (1,), '<=': (0, 1), '>': (-1,), '>=': (-1, 0), '==': (0,), '!=': (-1, 1)}
POSITIVE_FIELDS = {'extrude': ('distance',), 'fillet': ('radius',), 'chamfer': ('distance',),
                   'shell': ('thickness',), 'pipe': ('bend', 'radius')}
_ROOT = Path(__file__).resolve().parents[2]
TRUSTED_FILES = ('engineering/language/lexer.py', 'engineering/language/parser.py',
                 'engineering/language/syntax.py', 'engineering/language/diagnostics.py',
                 'engineering/program/source_map.py', 'engineering/program/adapters/_occt_construct_worker.py')


def _expression(ob: dict) -> str:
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


def _span(span: dict, source_id: str | None) -> dict:
    out = {k: span[k] for k in ('line', 'column', 'end_line', 'end_column')}
    if source_id is not None:
        out['source_id'] = source_id
    return out


def _holds(value, rule: str) -> bool:
    if rule.startswith('cmp:'):  # Reverie 0.4 (R3)
        return value in _CMP_HOLDS[rule[4:]]
    if rule == 'linear':
        return isinstance(value, str) and value != ''
    if rule.startswith('kind:'):  # Reverie 0.5 (R4)
        return value == rule[5:]
    if rule == 'nonzero':
        return value != 0
    if rule == 'nonnegative':
        return value >= 0
    if rule == 'finite':
        import math
        return math.isfinite(value)
    if rule == 'gt0':
        return value > 0
    if rule == 'in(0,360]':
        return 0 < value <= 360
    if rule == 'int[2,256]':
        return float(value).is_integer() and 2 <= value <= MAX_INSTANCES
    if rule == 'int[2,1000]':
        return float(value).is_integer() and 2 <= value <= MAX_INSTANCES_V0_10
    if rule.startswith('once:'):
        from fractions import Fraction
        return value > 0 and Fraction(value) * int(rule[5:]) <= 360 + Fraction(1, 10 ** 9)
    if rule == 'range':
        return 0 <= value[0] < value[1]
    if rule.startswith('polar:'):
        from fractions import Fraction
        return value > 0 and Fraction(value) * int(rule[6:]) <= 360
    return value <= float(rule[3:])


def _canonical(value) -> bytes:
    return canonical_json_v2(value).encode('ascii')


def step_content_hashes(ir) -> dict[str, str]:
    """Step id -> content hash (Reverie speed S3): operation, version, canonical arguments with every reference
    replaced by the referenced step's content hash and selector, and what it produces. Names, spans and
    provenance stay out, so a rename changes no hash; a step's hash changes when it or any input changes."""
    out: dict[str, str] = {}

    def subst(value):
        if isinstance(value, dict):
            if value.get('kind') == 'ref':
                step, _, sel = value['target'].partition('.')
                return {'kind': 'ref', 'step': out[step], 'selector': sel or None}
            return {k: subst(v) for k, v in value.items()}
        if isinstance(value, list):
            return [subst(v) for v in value]
        return value
    record = json.loads(canonical_json_v2(ir))
    for step in record['construction']['steps']:
        body = {'operation': step['operation'], 'operation_version': step['operation_version'],
                'args': subst(step['args']), 'produces': step['produces']}
        out[step['id']] = hashlib.sha256(_canonical(body)).hexdigest()
    return out


def obligation_key(ob: dict, step_hashes: dict) -> str:
    """What an obligation checks: its field (the id without the step name), value, unit, rule and its step's
    content hash. Equal keys check the same thing, so a previous result may be carried."""
    head, _, rest = ob['id'].partition('.')
    step = step_hashes.get(head) if head not in ('require', 'design') else None
    field = rest if step is not None else ob['id']
    return hashlib.sha256(_canonical({'field': field, 'value': ob['value'], 'unit': ob['unit'], 'rule': ob['rule'],
                                      'step': step})).hexdigest()


def obligations_of(ir, source_map: dict, work_units: int, operator_obligations=(),
                   linear_obligations=(), expanded_items=(), contract_obligations=(),
                   kind_obligations=()) -> list[dict]:
    """Every value obligation of a compiled 0.2 design, in source order, from its IR (values as compiled) and its
    source map (spans of the fields as written)."""
    sid = getattr(ir.provenance, 'source_id', None)
    steps = {s.id: s for s in ir.construction.steps}
    out: list[dict] = []

    def add(oid, span, value, unit, rule):
        ob = {'id': oid, 'span': _span(span, sid), 'value': value, 'unit': unit, 'rule': rule,
              'holds': _holds(value, rule), 'discharged': 'evaluated'}
        ob['expression'] = _expression(ob)
        out.append(ob)

    later = ir.language_version in ('0.10', '0.11')
    solids: dict = {}  # Reverie 0.10: how many solids a step makes
    instances = 0
    for item in expanded_items or source_map['items']:  # Reverie 0.4: the expanded design, in expansion order
        if item['item'] == 'step':
            if item['kind'] == 'copy':  # Reverie 0.3: a copy is not an IR step and has no value obligations
                continue
            step = steps[item['name']]
            fspan = {f['name']: f['span'] for f in item['fields']}
            args = step.args
            kind = item['kind']
            if kind == 'sketch' and args['form'].text == 'circle':
                r = args['segments'].items[0].items[3].value
                add(f"{step.id}.profile.radius", fspan['profile'], r, 'mm', 'gt0')
            for name in POSITIVE_FIELDS.get(kind, ()):
                add(f'{step.id}.{name}', fspan[name], args[name].value, 'mm', 'gt0')
            if kind == 'revolve':
                add(f'{step.id}.angle', fspan['angle'], args['angle'].value, 'deg', 'in(0,360]')
            if kind == 'pattern':
                n = args['count'].value
                add(f'{step.id}.count', fspan['count'], n, '1', 'int[2,1000]' if later else 'int[2,256]')
                solids[step.id] = int(n) * solids.get(args['target'].target, 1)
                instances += solids[step.id] if later else int(n)
                if args['arrangement'].text == 'linear':
                    add(f'{step.id}.spacing', fspan['spacing'], args['spacing'].value, 'mm', 'gt0')
                else:
                    add(f'{step.id}.step', fspan['step'], args['step'].value, 'deg', f"{'once' if later else 'polar'}:{int(n)}")
            if kind == 'group':
                solids[step.id] = sum(solids.get(r.target, 1) for r in args['solids'].items)
            if kind == 'move':
                solids[step.id] = solids.get(args['target'].target, 1)
            if kind == 'coil':
                add(f'{step.id}.pitch', fspan['pitch'], args['pitch'].value, 'mm', 'gt0')
                add(f'{step.id}.turns', fspan['turns'], args['turns'].value, '1', 'gt0')
            if kind == 'pipe':
                add(f'{step.id}.hole', fspan['hole'], args['hole'].value, 'mm', 'nonnegative')
        elif item['item'] == 'require':
            preds = {p.id: p for p in ir.check_plan.predicates}
            for f in item['fields']:
                name, oid = f['name'], f"require.{f['name']}.value"
                if name == 'density':
                    mass = preds['require.mass_max']
                    d = mass.inputs['density']
                    add(oid, f['span'], d.value, d.unit, 'gt0')
                    continue
                p = preds[f'require.{name}']
                if name == 'envelope':
                    for k, q in enumerate(p.limit.items):
                        add(f'{oid}.{k}', f['span'], q.value, q.unit, 'gt0')
                elif name == 'temperature':
                    add(oid, f['span'], [q.value for q in p.limit.items], 'K', 'range')
                else:
                    add(oid, f['span'], p.limit.value, p.limit.unit, 'gt0')
    for op in operator_obligations:  # Reverie 0.3: one per operator, by source position (Reverie R1)
        sp = op['span']
        add(op['id'], {'line': sp.start.line, 'column': sp.start.column, 'end_line': sp.end.line,
                       'end_column': sp.end.column}, op['value'], op['unit'], op['rule'])
    for ob in contract_obligations:  # Reverie 0.4: one per contract comparison, in expansion order (Reverie R3)
        sp = ob['span']
        add(ob['id'], {'line': sp.start.line, 'column': sp.start.column, 'end_line': sp.end.line,
                       'end_column': sp.end.column}, ob['value'], ob['unit'], ob['rule'])
    for ob in kind_obligations:  # Reverie 0.5: one per selector a kind-checked field names (Reverie R4)
        sp = ob['span']
        add(ob['id'], {'line': sp.start.line, 'column': sp.start.column, 'end_line': sp.end.line,
                       'end_column': sp.end.column}, ob['value'], ob['unit'], ob['rule'])
    for ob in linear_obligations:  # Reverie 0.3: one per solid, in source order (Reverie R2)
        sp = ob['span']
        add(ob['id'], {'line': sp.start.line, 'column': sp.start.column, 'end_line': sp.end.line,
                       'end_column': sp.end.column}, ob['value'], ob['unit'], ob['rule'])
    block = source_map['block_span']
    add('design.steps', block, len(steps), 'steps', f'le:{MAX_STEPS}')
    add('design.pattern_instances', block, instances, 'instances', f'le:{MAX_INSTANCES_V0_10 if later else MAX_INSTANCES}')
    add('design.work_units', block, work_units, 'units', f'le:{MAX_WORK_V0_10 if later else MAX_WORK}')
    return out


def measurement_record(result: dict) -> dict:
    """The part of a worker result that the certificate cites: no timing and no cache report."""
    return {k: result[k] for k in ('ok', 'measured', 'reread', 'predicates', 'step_sha256', 'step_bytes', 'error',
                                   'measurement_source') if k in result}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def trusted_base() -> dict:
    return {'files': {name: _sha((_ROOT / name).read_bytes()) for name in TRUSTED_FILES}}


DELIVERED_KINDS = ('mass_le', 'envelope_le')  # measured on the delivered output: always fresh (S3.4)


def _level(obligations: list[dict], predicates: list[dict], measurement: dict | None) -> dict:
    built = measurement is not None and measurement.get('ok') is True
    if not built:
        return {'reported': None, 'blocked_by': 'build', 'gates': False}
    if measurement.get('measurement_source', 'fresh') != 'fresh' or any(
            p['kind'] in DELIVERED_KINDS and p.get('source', 'fresh') != 'fresh' for p in predicates):
        return {'reported': None, 'blocked_by': 'cached_delivered_evidence', 'gates': False}
    m, r = measurement.get('measured', {}), measurement.get('reread', {})
    if not (m.get('valid') is True and m.get('solids') == 1 and r.get('ok') is True and r.get('valid') is True
            and r.get('solids') == 1):
        return {'reported': 'L0', 'blocked_by': 'valid_solid', 'gates': False}
    failing = [o['id'] for o in obligations if not o['holds']]
    if failing:
        return {'reported': 'L0', 'blocked_by': 'obligation:' + failing[0], 'gates': False}
    if not predicates:
        return {'reported': 'L1', 'blocked_by': 'no_requirements', 'gates': False}
    for p in predicates:
        if p['state'] != 'passed':
            return {'reported': 'L1', 'blocked_by': 'requirement:' + p['id'], 'gates': False}
    return {'reported': 'L2', 'blocked_by': None, 'gates': False}


def certificate(compiled, source_map: dict, *, measurement: dict | None = None,
                environment: dict | None = None, previous: dict | None = None) -> dict:
    """The certificate of one compiled revision (``CompiledConstruction``), completed with the worker's result
    when ``measurement`` is given. ``environment`` is the build environment of Reverie speed S2 (adapter version,
    OCP wheel hash, tolerance policy, C library)."""
    ir = compiled.ir
    obligations = obligations_of(ir, source_map, compiled.work_units,
                                 getattr(compiled, 'operator_obligations', ()),
                                 getattr(compiled, 'linear_obligations', ()),
                                 getattr(compiled, 'expanded_items', ()),
                                 getattr(compiled, 'contract_obligations', ()),
                                 getattr(compiled, 'kind_obligations', ()))
    hashes = step_content_hashes(ir)
    carried = {o['key'] for o in (previous or {}).get('obligations', []) if o.get('holds') and 'key' in o}
    for ob in obligations:
        ob['key'] = obligation_key(ob, hashes)
        ob['source'] = 'cache:' + ob['key'] if ob['key'] in carried and not ob['id'].startswith('design.') \
            else 'fresh'  # the design-wide caps are always rechecked
    worker = {p['id']: p for p in (measurement or {}).get('predicates', [])}
    built = measurement is not None and measurement.get('ok') is True
    predicates = []
    for p in ir.check_plan.predicates:
        state = worker.get(p.id, {}).get('state') if built and p.evaluation == 'measured' else 'not_evaluated'
        row = {'id': p.id, 'kind': p.kind, 'evaluation': p.evaluation, 'state': state or 'not_evaluated',
               'span': p.span.model_dump(mode='json', exclude_none=True) if p.span is not None else None}
        if built and p.id in worker and 'value' in worker[p.id]:
            row['value'] = worker[p.id]['value']
        found = worker.get(p.id, {}) if built else {}
        row['source'] = found.get('source', 'fresh')
        for extra in ('key', 'geometry_sha256', 'measure_version'):
            if extra in found:
                row[extra] = found[extra]
        predicates.append(row)
    for row in predicates:
        if row['state'] in ('passed', 'failed'):
            row['discharged'] = 'measured'
        elif row['evaluation'] == 'registered_analysis':
            row['discharged'] = 'not_evaluated'  # registered analyses are not evaluated in 0.2
        else:
            row['discharged'] = 'not_evaluated'
    record = measurement_record(measurement) if measurement is not None else None
    materials = [{'id': 'require.density', 'value': p.inputs['density'].value, 'unit': p.inputs['density'].unit}
                 for p in ir.check_plan.predicates if p.kind == 'mass_le']
    return {
        'schema_version': CERTIFICATE_VERSION,
        'program': {'design': ir.design, 'ir_sha256': compiled.ir_sha256, 'steps': hashes,
                    'source_sha256': compiled.source_sha256,
                    'fixed_requirements_sha256': compiled.fixed_requirements_sha256,
                    'compiler_version': compiled.compiler_version, 'language_version': compiled.language_version,
                    'work_units': compiled.work_units,
                    # Reverie 0.4 (R3): each declared component's interface hash (parameters, refinements, clauses)
                    **({'interfaces': dict(compiled.interfaces)} if getattr(compiled, 'interfaces', None) else {})},
        'obligations': obligations,
        'predicates': predicates,
        'assumptions': {'environment': environment, 'materials': materials,
                        'not_evaluated': sorted(p['id'] for p in predicates if p['state'] == 'not_evaluated'),
                        # Reverie 0.11: what the design asked for, what it was told, and by which table
                        **({'answers': {'table': compiled.answers, 'asked': list(compiled.asked)}}
                           if getattr(compiled, 'asked', ()) else {})},
        'trusted_base': trusted_base(),
        'measurement': ({'sha256': _sha(canonical_json_v2(record).encode('ascii')), 'ok': record.get('ok')}
                        if record is not None else None),
        'level': _level(obligations, predicates, measurement),
        'rechecked_by': None,
    }


def certificate_json(cert: dict) -> str:
    return json.dumps(cert, sort_keys=True, indent=1, allow_nan=False, default=_finite)


def _finite(v):  # pragma: no cover - json default hook
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError('non-finite number in a certificate')
    raise TypeError(type(v).__name__)
