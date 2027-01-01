"""Derive a Reverie 0.2 construction design's IR, obligations and CheckPlan from its source map.

Written from LANGUAGE-0.2.md sections 5 to 9, for the independent rechecker. It reads the parser's tree (the
source map) and redoes everything after parsing. It shares no code with the compiler: standard library only.
A refusal raises ``Refusal`` with the diagnostic code and the span of the offending text.
"""
from __future__ import annotations

import re
import unicodedata
from fractions import Fraction

from .kinds import check as kind_check
from .kinds import export_form
from .kinds import kinds as kinds_of
from .arith import EXPRESSION_KINDS, Arith, Problem, as_literal, text_of, unit_text
from .exact import (CANONICAL_UNIT, SystemIssue, circle_centre, closed_segments_meet, exact_quantity, orient,
                    solve_system, to_float)

MAX_STEPS = 2000
MAX_INSTANCES = 256
MAX_ALIAS = 8
MAX_WORK = 1_000_000

KIND_FIELDS = {
    'sketch': ('plane', 'offset', 'profile'),
    'extrude': ('profile', 'distance'),
    'revolve': ('profile', 'axis', 'angle'),
    'boolean': ('operation', 'target', 'tool'),
    'fillet': ('target', 'edges', 'radius'),
    'chamfer': ('target', 'edges', 'distance'),
    'shell': ('target', 'remove', 'thickness'),
    'pattern/linear': ('target', 'arrangement', 'count', 'direction', 'spacing'),
    'pattern/polar': ('target', 'arrangement', 'count', 'axis', 'step'),
    'sweep': ('profile', 'path'),
    'loft': ('profiles', 'mode'),
    'copy': ('source',),  # Reverie 0.3 only
}
STEP_KINDS = ('sketch', 'extrude', 'revolve', 'boolean', 'fillet', 'chamfer', 'shell', 'pattern', 'sweep', 'loft')
# Reverie 0.4 components (LANGUAGE-0.4.md): parameter types and their dimension vectors (length, mass, time,
# temperature, angle); a solid parameter names a body instead.
PARAM_DIMS = {'length': (1, 0, 0, 0, 0), 'angle': (0, 0, 0, 0, 1), 'mass': (0, 1, 0, 0, 0),
              'density': (-3, 1, 0, 0, 0), 'temperature': (0, 0, 0, 1, 0), 'number': (0, 0, 0, 0, 0),
              'count': (0, 0, 0, 0, 0), 'solid': None}
MAX_CALLS = 8
# Reverie 0.3 linear solids (LANGUAGE-0.3.md): the fields that take a solid away; any other read leaves it in place.
MOVES = {('boolean', 'target'), ('boolean', 'tool'), ('fillet', 'target'), ('chamfer', 'target'),
         ('shell', 'target'), ('pattern', 'target')}
CHOICE_SETS = {
    'plane': ('XY', 'YZ', 'XZ'), 'axis': ('X', 'Y', 'Z'), 'operation': ('union', 'subtract', 'intersect'),
    'arrangement': ('linear', 'polar'), 'mode': ('ruled', 'smooth', 'fair'),
}
# Section 7.1: plane -> (u axis, v axis, normal).
FRAMES = {'XY': ((1, 0, 0), (0, 1, 0), (0, 0, 1)), 'YZ': ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
          'XZ': ((1, 0, 0), (0, 0, 1), (0, -1, 0))}
AXIS_DIR = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}
REQUIREMENTS = ('mass_max', 'density', 'envelope', 'clearance', 'min_wall', 'safety_factor', 'temperature')


class Refusal(Exception):
    def __init__(self, code: str, span: dict | None, message: str):
        super().__init__(f'{code}: {message}')
        self.code = code
        self.span = span
        self.message = message


def _no(code, span, message):
    return Refusal(code, span, message)


def quantity_ir(dimension: str, value: float) -> dict:
    return {'kind': 'quantity', 'dimension': dimension, 'value': 0.0 if value == 0 else value,
            'unit': CANONICAL_UNIT[dimension]}


def text_ir(text: str) -> dict:
    return {'kind': 'text', 'text': text}


def ref_ir(target: str) -> dict:
    return {'kind': 'ref', 'target': target}


class Sketch:
    def __init__(self, plane, offset, form, points, segments, radius=None):
        self.plane, self.offset, self.form = plane, offset, form
        self.points, self.segments, self.radius = points, segments, radius

    @property
    def count(self) -> int:
        return 1 if self.form == 'circle' else len(self.segments)


class Entity:
    """A declared name: a let, an alias or a step."""

    def __init__(self, what, **kw):
        self.what = what  # 'let' | 'alias' | 'step'
        self.literal = kw.get('literal')
        self.kind = kw.get('kind')
        self.makes = kw.get('makes')
        self.sketch = kw.get('sketch')
        self.selectors = kw.get('selectors', {})
        self.alias_of = kw.get('alias_of')
        self.depth = kw.get('depth', 0)
        self.computed = kw.get('computed')  # Reverie 0.3: (dims, lo, hi, f) of a let written as an expression
        self.copy_of = kw.get('copy_of')  # Reverie 0.3: a copy step stands for this step in the IR
        self.names_body = kw.get('names_body')  # Reverie 0.3: an alias of a whole solid names this body
        self.exports = kw.get('exports')  # Reverie 0.4 instance: body name -> expanded name
        self.part = kw.get('part')  # Reverie 0.4 (U2): an imported part's rechecked summary
        self.kinds = kw.get('kinds')  # Reverie 0.5 (R4): selector -> kind, in the interface form
        self.bodies = kw.get('bodies', 1)  # Reverie 0.10: how many solids it is


def selectors(kind: str, sketch: Sketch | None, full_turn: bool = True) -> dict:
    """Section 7.3."""
    sel: dict = {}
    if kind == 'extrude':
        n = sketch.count
        sel['start_cap'] = sel['end_cap'] = 'face'
        sel['start_edges'] = sel['end_edges'] = 'edges'
        for k in range(1, n + 1):
            sel[f'side_{k}'] = 'face'
            sel[f'start_edge_{k}'] = sel[f'end_edge_{k}'] = 'edge'
        if sketch.form not in ('circle', 'loop'):
            sel['side_edges'] = 'edges'
            for k in range(1, n + 1):
                sel[f'side_edge_{k}'] = 'edge'
    elif kind == 'revolve':
        for k in range(1, sketch.count + 1):
            sel[f'side_{k}'] = 'face'
        if not full_turn:
            sel['start_cap'] = sel['end_cap'] = 'face'
    elif kind in ('sweep', 'loft'):
        sel['start_cap'] = sel['end_cap'] = 'face'
    return sel


class Derivation:
    """One pass in source order, as section 5 requires (names are defined above their uses)."""

    def __init__(self, smap: dict, imports: dict | None = None):
        self.smap = smap
        # Reverie 0.4 (U2): content hash -> the rechecker's own summary of each part this unit may import
        self.imports = imports
        self.imported: list = []  # (import item, summary, content hash) in source order
        self.is_part = smap.get('unit_kind') == 'part'
        self.unit: dict = {}
        self.source_id = smap.get('source_id')
        self.env: dict[str, Entity] = {}
        self.steps: list[dict] = []
        self.aliases: list[dict] = []
        self.work = 0
        self.instances = 0
        self.require_seen = False
        self.require_values: dict = {}
        self.predicates: list[dict] = []
        self.let_reads: dict[str, dict] = {}
        self.reading: set | None = None
        self.obligations: list[dict] = []
        # Reverie 0.3 (LANGUAGE-0.3.md): arithmetic, its operator obligations and each expression's folded literal
        self.v10 = smap.get('version') in ('0.10', '0.11')
        self.v5 = smap.get('version') in ('0.5', '0.7') or self.v10
        self.v4 = smap.get('version') == '0.4' or self.v5
        self.v3 = smap.get('version') == '0.3' or self.v4
        self.comps: dict = {}
        self.expanded: list[dict] = []
        self.scope, self.visible, self.depth = '', 0, 0
        self.arith = Arith(self.read_value, self.charge)
        self.folded: dict[int, dict] = {}
        self.taken: dict[str, str] = {}  # Reverie 0.3: body -> the step that took it
        self.at: str | None = None
        self.contracts: list[tuple] = []  # Reverie 0.4 (R3): contract comparisons, in expansion order
        self.interfaces: dict[str, str] = {}  # Reverie 0.4 (R3): component -> interface hash
        self.kinds_found: list[tuple] = []  # Reverie 0.5 (R4): kind obligations, in source order

    # ------------------------------------------------------------ small helpers
    def span(self, s: dict) -> dict:
        out = {k: s[k] for k in ('line', 'column', 'end_line', 'end_column')}
        if self.source_id is not None:
            out['source_id'] = self.source_id
        return out

    most_work = MAX_WORK

    @staticmethod
    def solver_work(rows, n) -> int:
        return 10 + (2 * n) ** 3

    def charge(self, units: int, span: dict) -> None:
        self.work += units
        if self.work > self.most_work:
            raise _no('MEL-R005', span, 'work units over the cap')

    def oblige(self, oid: str, span: dict, value, unit: str, rule: str, holds: bool = True) -> None:
        self.obligations.append({'id': oid, 'span': self.span(span), 'value': value, 'unit': unit, 'rule': rule,
                                 'holds': holds, 'discharged': 'evaluated'})

    # ------------------------------------------------------------ Reverie 0.3 arithmetic
    def read_value(self, ref: dict):
        """(dims, lo, hi, f) of a name inside an expression: a let or a require value."""
        head = ref['parts'][0]
        if head == 'require':
            fname = ref['parts'][1]
            if not self.require_seen or fname not in self.require_values:
                raise _no('MEL-C006', ref['span'], 'require field not defined above')
            lit = self.require_values[fname]
            if lit['kind'] != 'quantity':
                raise _no('MEL-C009', ref['span'], 'not a single quantity')
            return self.arith.value(lit)
        ent = self.env.get(head)
        if ent is None:
            raise _no('MEL-C006', ref['span'], 'undefined name')
        if ent.what != 'let':
            raise _no('MEL-C009', ref['span'], 'an expression reads quantities only')
        if len(ref['parts']) != 1:
            raise _no('MEL-C008', ref['span'], 'a let has no selectors')
        if self.reading is not None:
            self.reading.add(head)
        if ent.computed is not None:
            return ent.computed
        if ent.literal['kind'] != 'quantity':
            raise _no('MEL-C009', ref['span'], 'not a single quantity')
        return self.arith.value(ent.literal)

    def compute(self, v: dict):
        try:
            return self.arith.value(v)
        except Problem as p:
            raise _no(p.code, p.span, p.message) from None

    def fold(self, v: dict) -> dict:
        held = self.folded.get(id(v))
        if held is None or held[0] is not v:  # the cache keeps each node alive, so an id is never reused
            d, _, _, f = self.compute(v)
            held = self.folded[id(v)] = (v, as_literal(d, f, v['span']))
        return held[1]

    def substitute(self, v: dict) -> dict:
        """Replace let constants and require reads; step references stay references."""
        if self.v3:
            if v['kind'] in EXPRESSION_KINDS:
                return self.fold(v)
            if v['kind'] == 'ref' and v['parts'][0] != 'require':
                ent = self.env.get(v['parts'][0])
                if ent is not None and ent.what == 'let' and ent.computed is not None:
                    if len(v['parts']) != 1:
                        raise _no('MEL-C008', v['span'], 'a let has no selectors')
                    if self.reading is not None:
                        self.reading.add(v['parts'][0])
                    return ent.literal
        if v['kind'] == 'ref':
            head = v['parts'][0]
            if head == 'require':
                fname = v['parts'][1]
                if not self.require_seen or fname not in self.require_values:
                    raise _no('MEL-C006', v['span'], 'require field not defined above')
                return self.require_values[fname]
            ent = self.env.get(head)
            if ent is not None and ent.what == 'let':
                if len(v['parts']) != 1:
                    raise _no('MEL-C008', v['span'], 'a let has no selectors')
                if self.reading is not None:
                    self.reading.add(head)
                return ent.literal
            return v
        if v['kind'] == 'list':
            return {**v, 'items': [self.substitute(i) for i in v['items']]}
        return v

    def target(self, v: dict) -> tuple[str, str | None, dict]:
        parts, sp = v['parts'], v['span']
        if parts[0] == 'require':
            raise _no('MEL-C007', sp, 'a requirement is not a step')
        ent = self.env.get(parts[0])
        if ent is None:
            raise _no('MEL-C006', sp, 'undefined name')
        if len(parts) > 2 and ent.part is not None:
            raise _no('MEL-C031', sp, 'a step inside an imported part')
        if len(parts) > 2:
            raise _no('MEL-C008', sp, 'more than one selector')
        if ent.what == 'alias':
            step, sel = ent.alias_of
            if len(parts) == 2:
                if sel is not None:
                    raise _no('MEL-C008', sp, 'alias already names a selector')
                return self.selector_of(step, parts[1], sp)
            return step, sel, sp
        if ent.what != 'step':
            raise _no('MEL-C007', sp, 'not a step')
        own = ent.copy_of if ent.copy_of is not None else parts[0]
        if len(parts) == 1:
            return own, None, sp
        return self.selector_of(own, parts[1], sp)

    def body_named(self, v: dict) -> str:
        ent = self.env[v['parts'][0]]
        if ent.what == 'alias' and ent.names_body is not None:
            return ent.names_body
        return v['parts'][0]

    def selector_of(self, step: str, sel: str, sp: dict):
        ent = self.env[step]
        if ent.part is not None and sel not in ent.selectors:
            raise _no('MEL-C031', sp, 'not a selector the imported part exports')
        if sel not in ent.selectors:
            raise _no('MEL-C008', sp, 'unknown selector')
        return step, sel, sp

    def text(self, v: dict) -> str:
        if v['kind'] != 'string':
            raise _no('MEL-C009', v['span'], 'expected a string')
        for ch in v['value']:
            if unicodedata.category(ch) in ('Cc', 'Cf', 'Zl', 'Zp'):
                raise _no('MEL-C021', v['span'], 'control or format character')
        return v['value']

    def choice(self, v: dict, which: str) -> str:
        t = self.text(v)
        if t not in CHOICE_SETS[which]:
            raise _no('MEL-C013', v['span'], 'not an allowed choice')
        return t

    def measure_literal(self, v: dict, dimension: str) -> float:
        if v['kind'] == 'value':
            raise _no('MEL-C010', v['span'], f"needs a {dimension} unit, not {v['unit_text']}")
        if v['kind'] != 'quantity':
            raise _no('MEL-C009', v['span'], f'expected a {dimension} quantity')
        try:
            dim, exact = exact_quantity(v['number'], v['unit'])
        except LookupError:
            raise _no('MEL-C011', v['span'], 'unknown unit') from None
        if dim != dimension:
            raise _no('MEL-C010', v['span'], 'wrong dimension')
        value = float(exact)
        if value != value or value in (float('inf'), float('-inf')):
            raise _no('MEL-C012', v['span'], 'not finite')
        return 0.0 if value == 0 else value

    def positive(self, v: dict, dimension: str, oid: str, field_span: dict) -> float:
        value = self.measure_literal(v, dimension)
        if not value > 0:
            raise _no('MEL-C012', v['span'], 'must be greater than zero')
        self.oblige(oid, field_span, value, CANONICAL_UNIT[dimension], 'gt0')
        return value

    def exact_coordinate(self, v: dict) -> Fraction:
        self.measure_literal(v, 'length')
        return exact_quantity(v['number'], v['unit'])[1]

    # ------------------------------------------------------------ program
    def run(self) -> dict:
        sm = self.smap
        if not re.fullmatch('[a-z][a-z0-9_]{0,63}', sm['design']):
            raise _no('MEL-S010', sm['design_span'], 'design name')
        items = sm['items']
        if items and all(i['item'] == 'field' for i in items):
            raise _no('MEL-C001', items[0]['span'], 'capability design')
        step_items = [i for i in items if i['item'] == 'step']
        if self.v4:
            self.check_components()
            self.visible = len(sm.get('components', []))
            for item in items:
                self.item(item)
            step_items = self.expanded
        if not step_items:
            raise _no('MEL-C020', sm['design_span'], 'no steps')
        for item in (() if self.v4 else items):
            handler = {'field': self.capability_field, 'let': self.let, 'name': self.alias,
                       'require': self.require, 'step': self.step}[item['item']]
            handler(item)
        last = step_items[-1]
        if self.env[last['name']].makes != 'solid':
            raise _no('MEL-C032' if self.is_part else 'MEL-C020', last['span'], 'the last step is not one solid')
        uses = self.linear(step_items) if self.v3 else []
        import_uses = []
        for it, _, _ in self.imported:
            if it['name'] not in self.taken:
                raise _no('MEL-C023', it['name_span'], 'an imported part is never used')
            import_uses.append((it, self.taken[it['name']]))
        uses = import_uses + uses
        if self.is_part:
            self.part_header()
        out_ent = self.env[last['name']]
        for op in sorted(self.arith.found.values(), key=lambda o: (int(o['id'].split('.')[1]),
                                                                    int(o['id'].split('.')[2]), o['id'].split('.')[3],
                                                                    o['id'].split('.')[4:])):
            self.oblige(op['id'], op['span'], op['value'], op['unit'], op['rule'])
        for oid, sp, sign, unit, rule in self.contracts:
            self.oblige(oid, sp, sign, unit, rule, holds=True)
        for oid, sp, value, rule in self.kinds_found:  # Reverie 0.5 (R4)
            self.oblige(oid, sp, value, 'kind', rule)
        for item, by in uses:
            self.oblige('design.linear.' + item['name'], item['name_span'], by, 'step', 'linear')
        self.oblige('design.steps', sm['block_span'], len(self.steps), 'steps', f'le:{MAX_STEPS}')
        self.oblige('design.pattern_instances', sm['block_span'], self.instances, 'instances',
                    f'le:{self.most_instances}')
        self.oblige('design.work_units', sm['block_span'], self.work, 'units', f'le:{self.most_work}')
        reads = [{'name': k, 'value': self.let_reads[k]} for k in sorted(self.let_reads)]
        return {
            'schema_version': 'mirum_program_ir_v0_2', 'language_version': sm['version'],
            'compiler_version': 'mirum_mel_compiler_v' + sm['version'].replace('.', '_'),
            'registry_version': self.registry(),
            'design': sm['design'],
            'construction': {'schema_version': 'mirum_construction_graph_v0_2', 'steps': self.steps},
            'names': self.aliases,
            'output': out_ent.copy_of if out_ent.copy_of is not None else last['name'],
            'check_plan': {'schema_version': 'mirum_check_plan_v0_2', 'predicates': self.predicates,
                           'reads': reads},
            'provenance': {'kind': 'language', 'source_sha256': sm['source_sha256'],
                           **({'source_id': self.source_id} if self.source_id is not None else {})},
            'span': self.span(sm['block_span']),
        }

    # ------------------------------------------------------------ Reverie 0.4 components
    def check_components(self) -> None:
        for idx, comp in enumerate(self.smap.get('components', [])):
            self.plain(comp['name'], comp['name_span'])
            self.only_once(comp, idx)
            names = set()
            for prm in comp['params']:
                self.plain(prm['name'], prm['name_span'])
                if prm['name'] in names:
                    raise _no('MEL-C005', prm['name_span'], 'parameter declared twice')
                names.add(prm['name'])
                if prm['type'] not in PARAM_DIMS:
                    raise _no('MEL-C027', prm['type_span'], 'unknown parameter type')
            for it in comp['items']:
                if it['item'] == 'ask':  # Reverie 0.11
                    raise _no('MEL-C048', it['span'], 'a component that asks')
                if it['item'] in ('require', 'field'):
                    raise _no('MEL-C027', it['span'], 'require or a capability field in a component')
                self.plain(it['name'], it['name_span'])
            self.contract_rules(comp)
            self.comps[comp['name']] = (idx, comp)
        for it in self.smap['items']:
            if it['item'] in ('let', 'ask', 'name', 'step', 'use'):
                self.plain(it['name'], it['name_span'])

    # What Reverie 0.11 has otherwise (derive_v0_11.py): components that share a name
    def only_once(self, comp: dict, idx: int) -> None:
        if comp['name'] in self.comps:
            raise _no('MEL-C005', comp['name_span'], 'component declared twice')

    def listed_as(self, comp: dict) -> str:
        return comp['name']

    def called(self, it: dict):
        found = self.comps.get(it['component'])
        return found if found is not None and found[0] < self.visible else None

    def plain(self, name: str, sp: dict) -> None:
        if '__' in name:
            raise _no('MEL-C027', sp, 'names with __ are kept for expansion')

    def item(self, it: dict) -> None:
        if it['item'] == 'field':
            raise _no('MEL-C001', it['span'], 'a capability field in a construction design')
        it = self.canonical(it)
        if it['item'] == 'require' and self.is_part:
            raise _no('MEL-C032', it['span'], 'a part has no require block')
        {'let': self.let, 'name': self.alias, 'require': self.require, 'step': self.step,
         'use': self.use, 'import': self.import_}[it['item']](it)

    def canonical(self, it: dict) -> dict:
        def ref(r):
            ent = self.env.get(r['parts'][0])
            if ent is None or ent.what != 'instance':
                return r
            if len(r['parts']) < 2:
                raise _no('MEL-C007', r['span'], 'an instance is not a value')
            if r['parts'][1] not in ent.exports:
                raise _no('MEL-C008', r['span'], 'no such step or name in the instance')
            return {**r, 'parts': [ent.exports[r['parts'][1]]] + list(r['parts'][2:])}
        return _remap(it, ref, fresh=False)

    def use(self, it: dict) -> None:
        self.charge(10, it['span'])
        if self.depth + 1 > MAX_CALLS:
            raise _no('MEL-R007', it['span'], 'calls nested too deep')
        found = self.called(it)
        if found is None:
            raise _no('MEL-C006', it['component_span'], 'component not declared above')
        idx, comp = found
        inst = f"{self.scope}__{it['name']}" if self.scope else it['name']
        if inst in self.env or inst in ('require', 'design'):
            raise _no('MEL-C005', it['name_span'], 'already defined')
        if len(inst) > 64:
            raise _no('MEL-R008', it['name_span'], 'expanded name too long')
        params = {p['name'] for p in comp['params']}
        given: dict = {}
        for a in it['args']:
            if a['name'] in given:
                raise _no('MEL-C005', a['name_span'], 'argument given twice')
            given[a['name']] = a
        for a in it['args']:
            if a['name'] not in params:
                raise _no('MEL-C003', a['name_span'], 'unknown parameter')
        for p in comp['params']:
            if p['name'] not in given:
                raise _no('MEL-C004', it['name_span'], 'missing argument')
        ent = Entity('instance', exports={})
        self.env[inst] = ent
        local = {}
        for p in comp['params']:
            local[p['name']] = self.bind(p, given[p['name']], f"{inst}__{p['name']}")
            if p.get('where'):
                self.decide(inst, p['where'], local, f"where.{p['name']}", given[p['name']]['value']['span'])
        k = 0
        for c in comp.get('clauses', []):
            if c['kind'] == 'requires':
                k += 1
                self.decide(inst, c['parts'], local, f'requires.{k}', it['name_span'])
        saved = (self.scope, self.visible, self.depth)
        self.scope, self.visible, self.depth = inst, idx, self.depth + 1
        self.arith.scope = inst
        try:
            for body in comp['items']:
                renamed = self.rename(body, local, inst)
                self.item(renamed)
                if body['item'] == 'use':
                    local[body['name']] = f"{inst}__{body['name']}"
                else:
                    local[body['name']] = renamed['name']
                    if body['item'] in ('step', 'name'):
                        ent.exports[body['name']] = renamed['name']
        finally:
            self.scope, self.visible, self.depth = saved
            self.arith.scope = saved[0]
        self.ensures(comp, inst, local)

    # ------------------------------------------------------------ Reverie 0.4 (R3) contracts
    def contract_rules(self, comp: dict) -> None:
        params = comp['params']
        values = {p['name'] for p in params if p['type'] != 'solid'}
        for i, p in enumerate(params):
            if p.get('where'):
                if p['type'] == 'solid':
                    raise _no('MEL-C027', p['where'][0]['span'], 'a solid takes no where')
                allowed = {q['name'] for q in params[:i + 1] if q['type'] != 'solid'}
                for c in p['where']:
                    _reads_only(c['left'], allowed)
                    _reads_only(c['right'], allowed)
        lets = {it['name'] for it in comp['items'] if it['item'] == 'let'}
        solids = {it['name'] for it in comp['items'] if it['item'] in ('step', 'name')}
        for c in comp.get('clauses', []):
            if c['kind'] == 'ensures_measured':
                rule = MEASURES.get(c['measure'])
                if rule is None:
                    raise _no('MEL-C027', c['measure_span'], 'unknown measure')
                if len(c['subjects']) != rule[0]:
                    raise _no('MEL-C027', c['measure_span'], 'wrong number of steps')
                if c['op'] not in rule[1]:
                    raise _no('MEL-C027', c['op_span'], 'comparison not allowed for this measure')
                for r in c['subjects']:
                    if r['parts'][0] not in solids:
                        raise _no('MEL-C006', r['span'], 'not a step of the component')
                _reads_only(c['limit'], values)
            else:
                allowed = values | (lets if c['kind'] == 'ensures_value' else set())
                for part in c['parts']:
                    _reads_only(part['left'], allowed)
                    _reads_only(part['right'], allowed)
        self.interfaces[self.listed_as(comp)] = interface_hash(comp)

    def decide(self, inst: str, parts: list, local: dict, label: str, at: dict) -> None:
        saved = self.arith.scope
        self.arith.scope = inst
        try:
            for k, c in enumerate(parts, 1):
                self.charge(1, c['span'])
                ld, llo, lhi, _ = self.arith.value(_map_value(c['left'], local))
                rd, rlo, rhi, _ = self.arith.value(_map_value(c['right'], local))
                if tuple(ld) != tuple(rd):
                    raise _no('MEL-C010', c['span'], 'compares different dimensions')
                lo, hi = rlo - lhi, rhi - llo
                sign = 1 if lo > 0 else -1 if hi < 0 else 0 if lo == hi == 0 else None
                if sign is None:
                    raise _no('MEL-C026', c['span'], 'comparison not decided')
                if sign not in CMP_HOLDS[c['op']]:
                    raise _no('MEL-C025', at, 'contract clause fails')
                self.contracts.append((f'contract.{inst}.{label}.{k}', c['span'], sign, unit_text(tuple(ld)),
                                       'cmp:' + c['op']))
        finally:
            self.arith.scope = saved

    def ensures(self, comp: dict, inst: str, local: dict) -> None:
        n = m = 0
        for c in comp.get('clauses', []):
            if c['kind'] == 'ensures_value':
                n += 1
                self.decide(inst, c['parts'], local, f'ensures.{n}', c['span'])
            elif c['kind'] == 'ensures_measured':
                m += 1
                self.measured(c, inst, local, m)

    def measured(self, c: dict, inst: str, local: dict, m: int) -> None:
        subjects = []
        for r in c['subjects']:
            step, sel, sp = self.target({**r, 'parts': [local[r['parts'][0]]]})
            if sel is not None or self.env[step].makes != 'solid':
                raise _no('MEL-C007', r['span'], 'not a whole solid')
            subjects.append(step)
        saved = self.arith.scope
        self.arith.scope = inst
        try:
            self.charge(1, c['span'])
            d, _, _, f = self.arith.value(_map_value(c['limit'], local))
        finally:
            self.arith.scope = saved
        volume = c['measure'] == 'volume'
        if tuple(d) != ((3, 0, 0, 0, 0) if volume else (1, 0, 0, 0, 0)):
            raise _no('MEL-C010', c['limit']['span'], 'wrong dimension for the measure')
        cmp = 'le' if c['op'] == '<=' else 'ge'
        kind = f'volume_{cmp}' if volume else 'clearance_ge' if c['measure'] == 'distance' \
            else f"{c['measure']}_le"
        self.predicates.append({'id': f'ensures.{inst}.{m}', 'reads': [], 'span': self.span(c['span']),
                                'inputs': {}, 'kind': kind, 'subjects': subjects,
                                'limit': {'kind': 'quantity', 'dimension': 'volume' if volume else 'length',
                                          'value': 0.0 if f == 0 else f, 'unit': 'mm3' if volume else 'mm'},
                                'comparison': cmp, 'evaluation': 'measured'})


    # ------------------------------------------------------------ Reverie 0.4 (U2): parts and imports
    def import_(self, it: dict) -> None:
        self.charge(10, it['span'])
        if it['target_kind'] != 'hash' or not re.fullmatch('sha256:[0-9a-f]{64}', it['target']):
            raise _no('MEL-C029', it['target_span'], 'an import names a path, URL, bare name or malformed hash')
        self.plain(it['name'], it['name_span'])
        if it['name'] in self.env or it['name'] in ('require', 'design'):
            raise _no('MEL-C005', it['name_span'], 'already defined')
        digest = it['target'][7:]
        part = (self.imports or {}).get(digest)
        if part is None:
            raise _no('MEL-C028', it['target_span'], 'no rechecked unit for this hash')
        if part['kind'] != 'part':
            raise _no('MEL-C032', it['target_span'], 'a design is not a part')
        if part['height'] + 1 > MAX_IMPORT_DEPTH:
            raise _no('MEL-R009', it['target_span'], 'import graph deeper than 64')
        chosen = {n: e['type'] for n, e in part['exports'].items() if e['kind'] == 'selector'}
        self.declare(it['name'], it['name_span'], Entity('step', kind='part.import', makes='solid',
                                                         selectors=chosen, part=part))
        self.steps.append({'id': it['name'], 'operation': 'part.import', 'operation_version': '0.2.0',
                           'args': {'part': text_ir(part['name']), 'content_sha256': text_ir(digest),
                                    'interface_sha256': text_ir(part['interface_sha256'])},
                           'inputs': [], 'produces': 'solid', 'span': self.span(it['span'])})
        self.imported.append((it, part, digest))

    def part_header(self) -> None:
        listed, internal, clauses, seen, m = [], [], [], set(), 0
        for h in self.smap.get('header', []):
            if h['kind'] != 'export':
                m += 1
                rule = MEASURES.get(h['measure'])
                if rule is None:
                    raise _no('MEL-C027', h['measure_span'], 'unknown measure')
                if len(h['subjects']) != rule[0]:
                    raise _no('MEL-C027', h['measure_span'], 'wrong number of steps')
                if h['op'] not in rule[1]:
                    raise _no('MEL-C027', h['op_span'], 'comparison not allowed for this measure')
                _reads_only(h['limit'], set())
                self.measured(h, self.smap['design'], {r['parts'][0]: r['parts'][0] for r in h['subjects']}, m)
                clauses.append(_measured_text(h))
                continue
            self.plain(h['name'], h['name_span'])
            if h['name'] in seen:
                raise _no('MEL-C005', h['name_span'], 'export declared twice')
            seen.add(h['name'])
            self.charge(1, h['span'])
            v = h['value']
            if v['kind'] == 'ref':
                step, sel, _ = self.target(v)
                if sel is None:
                    raise _no('MEL-C009', v['span'], 'an export is a selector or a point')
                ent = self.env[step]
                kind = ent.selectors[sel]
                count = 1
                if kind in ('edges', 'faces'):
                    count = ent.sketch.count if ent.sketch is not None else \
                        ent.part['exports'][sel]['count'] if ent.part is not None else 1
                entry = {'name': h['name'], 'kind': 'selector', 'step_kind': ent.kind, 'selector': sel,
                         'type': kind, 'count': count}
                if self.v5:
                    form = self.kind_entry(step, sel, v['span'])
                    if form.get('surface') == 'none':
                        raise _no('MEL-C033', v['span'], 'a face that sweeps no area cannot be exported')
                    entry['geometry'] = export_form(form)
                listed.append(entry)
                internal.append({'name': h['name'], 'step': step, 'selector': sel})
                continue
            if v['kind'] != 'list' or len(v['items']) != 3:
                raise _no('MEL-C009', v['span'], 'an export is a selector or a point')
            point = []
            for node in v['items']:
                d, lo, hi, _ = self.compute(node)
                if tuple(d) != (1, 0, 0, 0, 0):
                    raise _no('MEL-C010', node['span'], 'a point is three lengths')
                point.append(_decimal(lo, hi, node['span']))
            listed.append({'name': h['name'], 'kind': 'point', 'point': point})
            internal.append({'name': h['name'], 'point': point})
        interface = {'part': self.smap['design'], 'exports': listed, 'clauses': clauses}
        self.unit = {'interface': interface, 'interface_sha256': _json_sha(interface), 'exports': internal}

    def bind(self, p: dict, arg: dict, name: str) -> str:
        v = arg['value']
        if p['type'] == 'solid':
            if v['kind'] != 'ref':
                raise _no('MEL-C009', v['span'], 'must reference a solid')
            step, sel, sp = self.target(v)
            if sel is not None or self.env[step].makes != 'solid':
                raise _no('MEL-C007', sp, 'not a whole solid')
            return v['parts'][0]
        if len(name) > 64:
            raise _no('MEL-R008', arg['name_span'], 'expanded name too long')
        self.let({'item': 'let', 'name': name, 'value': v, 'span': arg['span'], 'name_span': arg['name_span']})
        ent = self.env[name]
        if ent.computed is not None:
            d, lo, hi = ent.computed[0], ent.computed[1], ent.computed[2]
        elif ent.literal['kind'] == 'quantity':
            d, lo, hi, _ = self.compute(ent.literal)
        else:
            raise _no('MEL-C009', v['span'], 'not a single quantity')
        if tuple(d) != PARAM_DIMS[p['type']]:
            raise _no('MEL-C010', v['span'], 'wrong dimension for the parameter')
        if p['type'] == 'count' and not (lo == hi and lo == int(lo) and lo >= 0):
            raise _no('MEL-C012', v['span'], 'a count is a whole number of at least 0')
        return name

    def rename(self, it: dict, local: dict, inst: str) -> dict:
        def ref(r):
            return {**r, 'parts': [local.get(r['parts'][0], '?' + r['parts'][0])] + list(r['parts'][1:])}
        out = _remap(it, ref, fresh=True)
        if it['item'] != 'use':
            out['name'] = f"{inst}__{it['name']}"
            if len(out['name']) > 64:
                raise _no('MEL-R008', it['name_span'], 'expanded name too long')
        return out

    def capability_field(self, item):
        raise _no('MEL-C001', item['span'], 'a capability field in a construction design')

    def declare(self, name: str, sp: dict, ent: Entity) -> None:
        if name in self.env or name in ('require', 'design'):
            raise _no('MEL-C005', sp, 'already defined')
        self.env[name] = ent

    def let(self, item):
        self.charge(1, item['span'])
        v = item['value']
        if self.v3:
            if v['kind'] in EXPRESSION_KINDS:
                computed = self.compute(v)
                ent = Entity('let', literal=as_literal(computed[0], computed[3], v['span']), computed=computed)
            elif v['kind'] == 'ref':
                ent = self.let_alias(v)
            elif v['kind'] == 'list':
                ent = Entity('let', literal=self.let_list(v))
            else:
                self.check_literal(v)
                ent = Entity('let', literal=v)
            self.declare(item['name'], item['name_span'], ent)
            return
        self.check_literal(item['value'])
        self.declare(item['name'], item['name_span'], Entity('let', literal=item['value']))

    def let_alias(self, ref: dict) -> Entity:
        src = self.env.get(ref['parts'][0])
        if ref['parts'][0] == 'require' or src is None:
            raise _no('MEL-C006', ref['span'], 'undefined name')
        if src.part is not None and len(ref['parts']) == 2:  # U2: a point export is a list of three lengths
            export = src.part['exports'].get(ref['parts'][1])
            if export is None:
                raise _no('MEL-C031', ref['span'], 'not exported by the imported part')
            if export['kind'] != 'point':
                raise _no('MEL-C009', ref['span'], 'a selector export is not a value')
            return Entity('let', literal={'kind': 'list', 'span': ref['span'], 'items': [
                {'kind': 'quantity', 'number': x, 'unit': 'mm', 'span': ref['span']} for x in export['point']]})
        if src.what != 'let':
            raise _no('MEL-C009', ref['span'], 'a let cannot name a step')
        if len(ref['parts']) != 1:
            raise _no('MEL-C008', ref['span'], 'a let has no selectors')
        return Entity('let', literal=src.literal, computed=src.computed)

    def let_list(self, v: dict) -> dict:
        out = []
        for i in v['items']:
            if i['kind'] in EXPRESSION_KINDS or i['kind'] == 'ref':
                lit = self.fold(i) if i['kind'] in EXPRESSION_KINDS else self.let_alias(i).literal
                if lit['kind'] == 'value':
                    raise _no('MEL-C010', lit['span'], 'a list item needs a unit of 0.2')
                out.append(lit)
            elif i['kind'] == 'list':
                out.append(self.let_list(i))
            else:
                self.check_literal(i)
                out.append(i)
        return {**v, 'items': out}

    def check_literal(self, v):
        if v['kind'] == 'ref':
            raise _no('MEL-C009', v['span'], 'a let is a literal')
        if v['kind'] == 'list':
            for i in v['items']:
                self.check_literal(i)
        elif v['kind'] == 'quantity':
            if v['unit'] is not None:
                try:
                    exact_quantity('0', v['unit'])
                except LookupError:
                    raise _no('MEL-C011', v['span'], 'unknown unit') from None
        else:
            self.text(v)

    def alias(self, item):
        self.charge(1, item['span'])
        step, sel, _ = self.target(item['target'])
        head = self.env.get(item['target']['parts'][0])
        depth = head.depth + 1 if head is not None and head.what == 'alias' else 1
        if depth > MAX_ALIAS:
            raise _no('MEL-R003', item['target']['span'], 'alias chain too deep')
        whole = self.body_named(item['target']) if self.v3 and sel is None else None
        self.declare(item['name'], item['name_span'], Entity('alias', alias_of=(step, sel), depth=depth,
                                                             names_body=whole))
        self.aliases.append({'id': item['name'], 'target': step if sel is None else f'{step}.{sel}',
                             'span': self.span(item['span'])})

    # ------------------------------------------------------------ steps
    # What Reverie 0.10 has otherwise (derive_v0_10.py)
    step_kinds = STEP_KINDS
    kind_fields = KIND_FIELDS
    most_instances = MAX_INSTANCES

    def registry(self) -> str:
        return 'mirum_operation_registry_v0_9' if self.imported else 'mirum_operation_registry_v0_8'

    def operation_version(self, kind: str) -> str:
        return '0.2.0'

    def step(self, item):
        kind, name = item['kind'], item['name']
        if kind not in self.step_kinds and not (self.v3 and kind == 'copy'):
            raise _no('MEL-C002', item['kind_span'], 'unknown step kind')
        if len(self.steps) >= MAX_STEPS:
            raise _no('MEL-R001', item['span'], 'too many steps')
        if name in self.env or name in ('require', 'design'):
            raise _no('MEL-C005', item['name_span'], 'already defined')
        key = kind
        if kind == 'pattern':
            arr = next((f for f in item['fields'] if f['name'] == 'arrangement'), None)
            if arr is None:
                raise _no('MEL-C004', item['name_span'], 'missing arrangement')
            key = 'pattern/' + self.choice(self.substitute(arr['value']), 'arrangement')
        fields: dict = {}
        for f in item['fields']:
            if f['name'] in fields:
                raise _no('MEL-C005', f['name_span'], 'field set twice')
            fields[f['name']] = f
        for f in item['fields']:
            if f['name'] not in self.kind_fields[key]:
                raise _no('MEL-C003', f['name_span'], 'unknown field')
        for fname in self.kind_fields[key]:
            if fname not in fields:
                raise _no('MEL-C004', item['name_span'], 'missing field')
        self.at = name
        if self.v4:
            self.expanded.append(item)
        if kind == 'copy':
            self.declare(name, item['name_span'], self.copy_step(item, fields))
            return
        args, inputs, ent = getattr(self, 'kind_' + kind)(item, fields)
        ent.kind = kind
        self.declare(name, item['name_span'], ent)
        self.steps.append({'id': name, 'operation': 'construct.' + kind, 'operation_version': self.operation_version(kind),
                           'args': args, 'inputs': list(dict.fromkeys(inputs)), 'produces': ent.makes,
                           'span': self.span(item['span'])})

    def val(self, fields, name):
        return self.substitute(fields[name]['value'])

    def sketch_input(self, fields, name, want):
        v = self.val(fields, name)
        if v['kind'] != 'ref':
            raise _no('MEL-C009', v['span'], 'must reference a sketch')
        step, sel, sp = self.target(v)
        ent = self.env[step]
        if sel is not None or ent.kind != 'sketch' or ent.makes != want:
            raise _no('MEL-C007', sp, 'wrong kind of sketch')
        return step, ent.sketch

    def solid_input(self, fields, name, sets_ok=False, kind=None):
        v = self.val(fields, name)
        if v['kind'] != 'ref':
            raise _no('MEL-C009', v['span'], 'must reference a solid')
        step, sel, sp = self.target(v)
        makes = self.env[step].makes
        if sel is not None or not (makes == 'solid' or (sets_ok and makes == 'solid_set')):
            raise _no('MEL-C007', sp, 'not a solid')
        if self.v3 and (kind, name) in MOVES:
            body = self.body_named(v)
            if body in self.taken:
                raise _no('MEL-C022', sp, 'solid already moved')
            self.taken[body] = self.at
        return step

    def copy_step(self, item, fields):
        v = self.val(fields, 'source')
        step = self.solid_input(fields, 'source', sets_ok=True)
        if self.body_named(v) in self.taken:
            raise _no('MEL-C022', v['span'], 'copy of a solid already moved')
        self.charge(100, item['span'])
        src = self.env[step]
        return Entity('step', kind=src.kind, makes=src.makes, sketch=src.sketch, selectors=dict(src.selectors),
                      copy_of=step, part=src.part, bodies=src.bodies)

    def linear(self, step_items) -> list:
        found = []
        for item in step_items:
            if self.env[item['name']].makes not in ('solid', 'solid_set'):
                continue
            if item is step_items[-1]:
                found.append((item, 'output'))
            elif item['name'] in self.taken:
                found.append((item, self.taken[item['name']]))
            else:
                raise _no('MEL-C023', item['name_span'], 'dead body')
        return found

    def selection(self, fields, name, allowed):
        v = self.val(fields, name)
        listed = v['items'] if v['kind'] == 'list' else [v]
        if not listed:
            raise _no('MEL-C012', v['span'], 'empty selection')
        chosen, steps = [], []
        for entry in listed:
            if entry['kind'] != 'ref':
                raise _no('MEL-C009', entry['span'], 'expected selectors')
            step, sel, sp = self.target(entry)
            if sel is None or self.env[step].selectors[sel] not in allowed:
                raise _no('MEL-C007', sp, 'wrong kind of selector')
            label = f'{step}.{sel}'
            if label in chosen:
                raise _no('MEL-C005', sp, 'selected twice')
            if self.v5:
                value, holds = kind_check(name, self.kind_entry(step, sel, sp))
                if not holds:
                    raise _no('MEL-C033', sp, 'a selector of the wrong kind')
                self.kinds_found.append((f'{self.at}.{name}.{len(chosen)}', sp, value, 'kind:'
                                         + ('planar' if name == 'remove' else 'corner')))
            chosen.append(label)
            steps.append(step)
        return chosen, steps

    def kind_entry(self, step: str, sel: str, sp: dict) -> dict:
        ent = self.env[step]
        if ent.part is not None:
            entry = ent.part['exports'][sel].get('geometry')
            if entry is None:
                raise _no('MEL-C033', sp, 'an export of a 0.4 part has no kind')
            return entry
        return ent.kinds[sel]

    def selected(self, chosen) -> int:
        total = 0
        for label in chosen:
            step, sel = label.split('.')
            ent = self.env[step]
            if ent.selectors[sel] in ('edges', 'faces') and ent.sketch is None and ent.part is None:  # a moved import (0.10)
                total += len(ent.kinds[sel]['members'])
            elif ent.selectors[sel] in ('edges', 'faces'):
                total += ent.sketch.count if ent.sketch is not None else \
                    ent.part['exports'][sel]['count'] if ent.part is not None else 1
            else:
                total += 1
        return total

    # --- sketch
    def kind_sketch(self, item, fields):
        plane = self.choice(self.val(fields, 'plane'), 'plane')
        off = self.val(fields, 'offset')
        offset = self.measure_literal(off, 'length')
        offset_exact = exact_quantity(off['number'], off['unit'])[1]
        prof = self.val(fields, 'profile')
        sk, seg_ir = self.profile(prof, plane, offset_exact, item, fields)
        if sk.form == 'circle':
            self.charge(18, item['span'])
        makes = 'sketch_open' if sk.form == 'open' else 'sketch_closed'
        args = {'plane': text_ir(plane), 'offset': quantity_ir('length', offset), 'form': text_ir(sk.form),
                'segments': {'kind': 'list', 'items': seg_ir}}
        return args, [], Entity('step', makes=makes, sketch=sk)

    def profile(self, prof, plane, offset, item, fields):
        if prof['kind'] != 'list' or not prof['items']:
            raise _no('MEL-C016', prof['span'], 'profile must be a non-empty list')
        entries = prof['items']
        for e in entries:
            if e['kind'] != 'list' or not e['items'] or e['items'][0]['kind'] != 'string':
                raise _no('MEL-C016', e['span'], 'entry must start with a tag')
        first = entries[0]['items'][0]['value']
        if first == 'circle':
            return self.circle(entries, plane, offset, item, fields)
        if first == 'loop' and self.v10:
            return self.loop(entries, plane, offset)
        if first != 'start':
            raise _no('MEL-C016', entries[0]['span'], 'path must start with start')
        start = entries[0]
        if len(start['items']) != 3:
            raise _no('MEL-C016', start['span'], 'start takes u and v')
        rows = [({0: Fraction(1)}, self.exact_coordinate(start['items'][1]), 0),
                ({1: Fraction(1)}, self.exact_coordinate(start['items'][2]), 0)]
        segs, closed = [], False
        for idx in range(1, len(entries)):
            e = entries[idx]
            tag = e['items'][0]['value']
            if closed:
                raise _no('MEL-C016', e['span'], 'close must be last')
            if tag == 'close':
                if len(e['items']) != 1:
                    raise _no('MEL-C016', e['span'], 'close takes nothing')
                closed = True
                continue
            if tag == 'curve' and self.v10:
                pts = self.curve_points(e, 2)
                pnum = len(segs) + 1
                rows += [({2 * pnum + k: Fraction(1)}, pts[-1][k], idx) for k in (0, 1)]
                segs.append((tag, idx, pts[:-1]))
                continue
            if tag not in ('line', 'arc'):
                raise _no('MEL-C016', e['span'], 'unknown entry')
            rest = e['items'][1:]
            via = None
            if tag == 'arc':
                if len(rest) < 3 or rest[0]['kind'] != 'string' or rest[0]['value'] != 'via':
                    raise _no('MEL-C016', e['span'], 'arc needs via du dv')
                via = (self.exact_coordinate(rest[1]), self.exact_coordinate(rest[2]))
                rest = rest[3:]
            pnum = len(segs) + 1
            rows.extend(self.point_rows(rest, pnum, idx))
            segs.append((tag, idx, via))
        n = len(segs) + 1
        self.charge(self.solver_work(rows, n), prof['span'])
        try:
            sol = solve_system(rows, 2 * n)
        except SystemIssue as issue:
            if issue.kind == 'free':
                pnum = issue.where // 2
                at = entries[segs[pnum - 1][1]] if pnum > 0 else start
                raise _no('MEL-C014', at['span'], 'under-constrained') from None
            raise _no('MEL-C015', entries[issue.where]['span'], 'over-constrained') from None
        pts = [(sol[2 * i], sol[2 * i + 1]) for i in range(n)]
        pieces = []
        for i, (tag, idx, via) in enumerate(segs):
            a, b = pts[i], pts[i + 1]
            mid = via if tag == 'curve' else None if via is None else (a[0] + via[0], a[1] + via[1])
            pieces.append((tag, a, b, mid, idx))
        if closed and pts[-1] != pts[0]:
            pieces.append(('line', pts[-1], pts[0], None, len(entries) - 1))
        if not closed and pts[-1] == pts[0]:
            raise _no('MEL-C016', entries[-1]['span'], 'open path returns to its start')
        self.check_path(pieces, closed, entries)
        if any(pc[0] == 'curve' for pc in pieces):
            self.uncrossed(pieces, entries)
        seg_ir = []
        for tag, a, b, mid, _ in pieces:
            coords = (a, mid, b) if tag == 'arc' else (a, *mid, b) if tag == 'curve' else (a, b)
            vals = [text_ir(tag)]
            for p in coords:
                vals.append(quantity_ir('length', to_float(p[0])))
                vals.append(quantity_ir('length', to_float(p[1])))
            seg_ir.append({'kind': 'list', 'items': vals})
        return Sketch(plane, offset, 'closed' if closed else 'open', pts, pieces), seg_ir

    def point_rows(self, rest, p, idx):
        u, v, pu, pv = 2 * p, 2 * p + 1, 2 * p - 2, 2 * p - 1
        one = Fraction(1)
        rows, used, k = [], set(), 0
        while k < len(rest):
            t = rest[k]
            if t['kind'] != 'string':
                raise _no('MEL-C016', t['span'], 'expected a constraint name')
            name = t['value']
            if name in used:
                raise _no('MEL-C015', t['span'], 'constraint given twice')
            used.add(name)
            if name == 'horizontal':
                rows.append(({v: one, pv: -one}, Fraction(0), idx))
                k += 1
                continue
            if name == 'vertical':
                rows.append(({u: one, pu: -one}, Fraction(0), idx))
                k += 1
                continue
            if name not in ('u', 'v', 'du', 'dv'):
                raise _no('MEL-C016', t['span'], 'unknown constraint')
            if k + 1 >= len(rest):
                raise _no('MEL-C016', t['span'], 'constraint needs a length')
            q = self.exact_coordinate(rest[k + 1])
            rows.append({'u': ({u: one}, q, idx), 'v': ({v: one}, q, idx), 'du': ({u: one, pu: -one}, q, idx),
                         'dv': ({v: one, pv: -one}, q, idx)}[name])
            k += 2
        return rows

    def circle(self, entries, plane, offset, item, fields):
        e = entries[0]
        if len(entries) != 1:
            raise _no('MEL-C016', entries[1]['span'], 'a circle is the only entry')
        if len(e['items']) != 4:
            raise _no('MEL-C016', e['span'], 'circle takes u v r')
        cu, cv = self.exact_coordinate(e['items'][1]), self.exact_coordinate(e['items'][2])
        r = self.exact_coordinate(e['items'][3])
        if not r > 0:
            raise _no('MEL-C012', e['items'][3]['span'], 'radius must be positive')
        self.oblige(f"{item['name']}.profile.radius", fields['profile']['span'], to_float(r), 'mm', 'gt0')
        seg_ir = [{'kind': 'list', 'items': [text_ir('circle'), quantity_ir('length', to_float(cu)),
                                             quantity_ir('length', to_float(cv)), quantity_ir('length', to_float(r))]}]
        return Sketch(plane, offset, 'circle', [(cu, cv)], [], radius=r), seg_ir

    def check_path(self, pieces, closed, entries):
        def refuse(piece, msg):
            return _no('MEL-C016', entries[piece[4]]['span'], msg)
        if not pieces:
            raise _no('MEL-C016', entries[0]['span'], 'no segment')
        for pc in pieces:
            tag, a, b, mid, _ = pc
            if a == b:
                raise refuse(pc, 'zero-length segment')
            if tag == 'arc' and orient(a, mid, b) == 0:
                raise refuse(pc, 'collinear arc')
        if closed:
            need = 2 if any(pc[0] in ('arc', 'curve') for pc in pieces) else 3
            if len(pieces) < need:
                raise _no('MEL-C016', entries[-1]['span'], 'too few segments')
        n = len(pieces)
        for i in range(n):
            for j in range(i + 1, n):
                p, q = pieces[i], pieces[j]
                if p[0] != 'line' or q[0] != 'line':
                    continue
                if j == i + 1:
                    corner, pa, qb = p[2], p[1], q[2]
                elif closed and i == 0 and j == n - 1:
                    corner, pa, qb = p[1], p[2], q[1]
                else:
                    if closed_segments_meet(p[1], p[2], q[1], q[2]):
                        raise refuse(q, 'segments cross')
                    continue
                if orient(corner, pa, qb) == 0:
                    if (pa[0] - corner[0]) * (qb[0] - corner[0]) + (pa[1] - corner[1]) * (qb[1] - corner[1]) > 0:
                        raise refuse(q, 'segment folds back')

    # --- solids
    def kind_extrude(self, item, fields):
        sname, sk = self.sketch_input(fields, 'profile', 'sketch_closed')
        dist = self.positive(self.val(fields, 'distance'), 'length', f"{item['name']}.distance",
                             fields['distance']['span'])
        self.charge(100 + 10 * sk.count, item['span'])
        kd = None
        if self.v5:
            dv = self.val(fields, 'distance')
            kd = kinds_of('extrude', sk, distance=exact_quantity(dv['number'], dv['unit'])[1])
        return ({'profile': ref_ir(sname), 'distance': quantity_ir('length', dist)}, [sname],
                Entity('step', makes='solid', sketch=sk, selectors=selectors('extrude', sk), kinds=kd))

    def kind_revolve(self, item, fields):
        sname, sk = self.sketch_input(fields, 'profile', 'sketch_closed')
        axis = self.choice(self.val(fields, 'axis'), 'axis')
        av = self.val(fields, 'angle')
        angle = self.measure_literal(av, 'angle')
        if not (angle > 0 and angle <= 360):
            raise _no('MEL-C012', av['span'], 'angle out of (0, 360]')
        self.oblige(f"{item['name']}.angle", fields['angle']['span'], angle, 'deg', 'in(0,360]')
        u_ax, v_ax, _ = FRAMES[sk.plane]
        direction = AXIS_DIR[axis]
        if sk.offset != 0 or direction not in (u_ax, v_ax):
            raw = fields['axis']['value']
            raise _no('MEL-C017', raw['span'] if raw['kind'] == 'string' else fields['axis']['span'],
                      'axis not in the sketch plane')
        across = 1 if direction == u_ax else 0
        coords = [p[across] for p in outline_points(sk)]
        if any(c > 0 for c in coords) and any(c < 0 for c in coords):
            raise _no('MEL-C017', fields['profile']['span'], 'profile on both sides of the axis')
        self.charge(100 + 10 * sk.count, item['span'])
        kd = kinds_of('revolve', sk, axis=axis, full_turn=angle == 360) if self.v5 else None
        return ({'profile': ref_ir(sname), 'axis': text_ir(axis), 'angle': quantity_ir('angle', angle)}, [sname],
                Entity('step', makes='solid', sketch=sk, selectors=selectors('revolve', sk, angle == 360),
                       kinds=kd))

    def kind_boolean(self, item, fields):
        op = self.choice(self.val(fields, 'operation'), 'operation')
        target = self.solid_input(fields, 'target', kind='boolean')
        tool = self.solid_input(fields, 'tool', sets_ok=True, kind='boolean')
        if tool == target:
            raise _no('MEL-C012', fields['tool']['span'], 'tool is the target')
        self.charge(1000, item['span'])
        return ({'operation': text_ir(op), 'target': ref_ir(target), 'tool': ref_ir(tool)}, [target, tool],
                Entity('step', makes='solid'))

    def edge_kind(self, item, fields, size):
        target = self.solid_input(fields, 'target', kind=item['kind'])
        chosen, steps = self.selection(fields, 'edges', ('edge', 'edges'))
        value = self.positive(self.val(fields, size), 'length', f"{item['name']}.{size}", fields[size]['span'])
        self.charge(500 + 200 * self.selected(chosen), item['span'])
        return ({'target': ref_ir(target), 'edges': {'kind': 'list', 'items': [ref_ir(c) for c in chosen]},
                 size: quantity_ir('length', value)}, [target, *steps], Entity('step', makes='solid'))

    def kind_fillet(self, item, fields):
        return self.edge_kind(item, fields, 'radius')

    def kind_chamfer(self, item, fields):
        return self.edge_kind(item, fields, 'distance')

    def kind_shell(self, item, fields):
        target = self.solid_input(fields, 'target', kind='shell')
        chosen, steps = self.selection(fields, 'remove', ('face', 'faces'))
        t = self.positive(self.val(fields, 'thickness'), 'length', f"{item['name']}.thickness",
                          fields['thickness']['span'])
        self.charge(2000 + 200 * self.selected(chosen), item['span'])
        return ({'target': ref_ir(target), 'remove': {'kind': 'list', 'items': [ref_ir(c) for c in chosen]},
                 'thickness': quantity_ir('length', t)}, [target, *steps], Entity('step', makes='solid'))

    def kind_pattern(self, item, fields):
        target = self.solid_input(fields, 'target', kind='pattern')
        arrangement = self.choice(self.val(fields, 'arrangement'), 'arrangement')
        cv = self.val(fields, 'count')
        if cv['kind'] != 'quantity':
            raise _no('MEL-C009', cv['span'], 'count must be a number')
        if cv['unit'] is not None:
            raise _no('MEL-C010', cv['span'], 'count has no unit')
        count = float(exact_quantity(cv['number'], None)[1])
        if not count.is_integer() or not 2 <= count <= MAX_INSTANCES:
            raise _no('MEL-C012', cv['span'], 'count must be a whole number from 2 to 256')
        n = int(count)
        self.oblige(f"{item['name']}.count", fields['count']['span'], float(n), '1', 'int[2,256]')
        self.instances += n
        if self.instances > MAX_INSTANCES:
            raise _no('MEL-R002', cv['span'], 'too many pattern instances')
        args = {'target': ref_ir(target), 'arrangement': text_ir(arrangement),
                'count': quantity_ir('dimensionless', float(n))}
        if arrangement == 'linear':
            direction = self.choice(self.val(fields, 'direction'), 'axis')
            spacing = self.positive(self.val(fields, 'spacing'), 'length', f"{item['name']}.spacing",
                                    fields['spacing']['span'])
            args['direction'] = text_ir(direction)
            args['spacing'] = quantity_ir('length', spacing)
        else:
            axis = self.choice(self.val(fields, 'axis'), 'axis')
            sv = self.val(fields, 'step')
            step = self.measure_literal(sv, 'angle')
            if not step > 0 or Fraction(step) * n > 360:
                raise _no('MEL-C012', sv['span'], 'step out of range')
            self.oblige(f"{item['name']}.step", fields['step']['span'], step, 'deg', f'polar:{n}')
            args['axis'] = text_ir(axis)
            args['step'] = quantity_ir('angle', step)
        self.charge(1000 * n, item['span'])
        return args, [target], Entity('step', makes='solid_set')

    def kind_sweep(self, item, fields):
        pname, prof = self.sketch_input(fields, 'profile', 'sketch_closed')
        tname, path = self.sketch_input(fields, 'path', 'sketch_open')
        start = in_world(path, path.points[0])
        tag, a, b, mid, _ = path.segments[0]
        if tag == 'line':
            d2 = (b[0] - a[0], b[1] - a[1])
        else:
            c = circle_centre(a, mid, b)
            d2 = (c[1] - a[1], a[0] - c[0])  # perpendicular to the radius at the start
        u_ax, v_ax, _ = FRAMES[path.plane]
        tangent = tuple(d2[0] * x + d2[1] * y for x, y in zip(u_ax, v_ax))
        normal = FRAMES[prof.plane][2]
        cross = (tangent[1] * normal[2] - tangent[2] * normal[1], tangent[2] * normal[0] - tangent[0] * normal[2],
                 tangent[0] * normal[1] - tangent[1] * normal[0])
        if cross != (0, 0, 0):
            raise _no('MEL-C017', fields['profile']['span'], 'profile not perpendicular to the path')
        origin = in_world(prof, (Fraction(0), Fraction(0)))
        if sum((s - o) * k for s, o, k in zip(start, origin, normal)) != 0:
            raise _no('MEL-C017', fields['profile']['span'], 'profile plane misses the path start')
        self.charge(1000 + 100 * (prof.count + path.count), item['span'])
        return ({'profile': ref_ir(pname), 'path': ref_ir(tname)}, [pname, tname],
                Entity('step', makes='solid', selectors=selectors('sweep', None),
                       kinds=kinds_of('sweep', None) if self.v5 else None))

    def kind_loft(self, item, fields):
        v = self.val(fields, 'profiles')
        if v['kind'] != 'list':
            raise _no('MEL-C009', v['span'], 'profiles must be a list')
        if len(v['items']) < 2:
            raise _no('MEL-C012', v['span'], 'need two profiles')
        names, sks = [], []
        for entry in v['items']:
            if entry['kind'] != 'ref':
                raise _no('MEL-C009', entry['span'], 'profiles must be references')
            step, sel, sp = self.target(entry)
            ent = self.env[step]
            if sel is not None or ent.kind != 'sketch' or ent.makes != 'sketch_closed':
                raise _no('MEL-C007', sp, 'not a closed sketch')
            if step in names:
                raise _no('MEL-C005', sp, 'listed twice')
            names.append(step)
            sks.append(ent.sketch)
        mode = self.choice(self.val(fields, 'mode'), 'mode')
        for k in range(1, len(sks)):
            if sks[k].plane != sks[0].plane or not sks[k].offset > sks[k - 1].offset:
                raise _no('MEL-C017', v['items'][k]['span'], 'loft planes')
            if sks[k].count != sks[0].count:
                raise _no('MEL-C017', v['items'][k]['span'], 'loft segment counts')
        self.charge(1000 + 100 * sum(s.count for s in sks), item['span'])
        return ({'profiles': {'kind': 'list', 'items': [ref_ir(n) for n in names]}, 'mode': text_ir(mode)}, names,
                Entity('step', makes='solid', selectors=selectors('loft', None),
                       kinds=kinds_of('loft', None, profiles=sks) if self.v5 else None))

    # ------------------------------------------------------------ requirements (section 9)
    def require(self, item):
        if self.require_seen:
            raise _no('MEL-C005', item['span'], 'second require block')
        self.require_seen = True
        by_name: dict = {}
        for f in item['fields']:
            self.charge(10, f['span'])
            if f['name'] in by_name:
                raise _no('MEL-C005', f['name_span'], 'requirement set twice')
            if f['name'] not in REQUIREMENTS:
                raise _no('MEL-C018', f['name_span'], 'unknown requirement')
            by_name[f['name']] = f
        if ('mass_max' in by_name) != ('density' in by_name):
            present = by_name['mass_max'] if 'mass_max' in by_name else by_name['density']
            raise _no('MEL-C018', present['span'], 'mass_max and density go together')
        density = None
        for f in item['fields']:
            self.reading = set()
            value = self.requirement_value(f)
            read = self.reading
            self.reading = None
            if f['name'] == 'density':
                density = value
            self.require_values[f['name']] = self.lets_only(f['value'])
            for name in read:
                lit = self.env[name].literal
                if lit['kind'] == 'value':
                    raise _no('MEL-C010', lit['span'], 'a requirement reads a let without a unit of 0.2')
                self.let_reads[name] = literal_ir(lit)
            self.add_predicate(f, value, sorted(read))
        if density is not None:
            for p in self.predicates:
                if p['kind'] == 'mass_le':
                    p['inputs'] = {'density': density}

    def lets_only(self, v):
        if self.v3 and v['kind'] in EXPRESSION_KINDS:
            return self.fold(v)
        if v['kind'] == 'ref' and v['parts'][0] in self.env and self.env[v['parts'][0]].what == 'let':
            return self.env[v['parts'][0]].literal
        if v['kind'] == 'list':
            return {**v, 'items': [self.lets_only(i) for i in v['items']]}
        return v

    def reads_lets_only(self, v, fname):
        if v['kind'] == 'binary':
            self.reads_lets_only(v['left'], fname)
            self.reads_lets_only(v['right'], fname)
            return
        if v['kind'] in ('neg', 'sqrt', 'paren'):
            self.reads_lets_only(v[{'neg': 'operand', 'sqrt': 'arg', 'paren': 'inner'}[v['kind']]], fname)
            return
        if v['kind'] == 'ref':
            ent = self.env.get(v['parts'][0])
            if v['parts'][0] == 'require' or ent is None:
                raise _no('MEL-C006', v['span'], 'undefined')
            if ent.what != 'let':
                raise _no('MEL-C019', v['span'], 'requirement reads construction')
        if v['kind'] == 'list':
            for i in v['items']:
                self.reads_lets_only(i, fname)

    def req_measure(self, v, dimension):
        try:
            return self.measure_literal(v, dimension)
        except Refusal as r:
            if r.code in ('MEL-C009', 'MEL-C010', 'MEL-C011', 'MEL-C012'):
                raise _no('MEL-C018', r.span, r.message) from None
            raise

    def req_positive(self, v, dimension, oid, span):
        x = self.req_measure(v, dimension)
        if not x > 0:
            raise _no('MEL-C018', v['span'], 'must be greater than zero')
        self.oblige(oid, span, x, CANONICAL_UNIT[dimension], 'gt0')
        return x

    def requirement_value(self, f):
        name, sp = f['name'], f['span']
        oid = f'require.{name}.value'
        if name == 'clearance':
            v = f['value']
            if v['kind'] != 'list' or len(v['items']) != 3:
                raise _no('MEL-C018', v['span'], 'clearance is [a, b, d]')
            subjects = []
            for s in v['items'][:2]:
                if s['kind'] != 'ref' or len(s['parts']) != 1:
                    raise _no('MEL-C018', s['span'], 'subjects are step names')
                ent = self.env.get(s['parts'][0])
                if ent is None:
                    raise _no('MEL-C006', s['span'], 'undefined')
                if ent.what != 'step' or ent.makes not in ('solid', 'solid_set'):
                    raise _no('MEL-C018', s['span'], 'subjects are solids')
                subjects.append(s['parts'][0])
            if subjects[0] == subjects[1]:
                raise _no('MEL-C018', v['span'], 'two different steps')
            self.reads_lets_only(v['items'][2], name)
            d = self.req_positive(self.substitute(v['items'][2]), 'length', oid, sp)
            return {'subjects': subjects, 'limit': quantity_ir('length', d)}
        self.reads_lets_only(f['value'], name)
        v = self.substitute(f['value'])
        if name in ('mass_max', 'density', 'min_wall'):
            dim = {'mass_max': 'mass', 'density': 'density', 'min_wall': 'length'}[name]
            return quantity_ir(dim, self.req_positive(v, dim, oid, sp))
        if name == 'safety_factor':
            return quantity_ir('dimensionless', self.req_positive(v, 'dimensionless', oid, sp))
        if name == 'envelope':
            if v['kind'] != 'list' or len(v['items']) != 3:
                raise _no('MEL-C018', v['span'], 'envelope is [x, y, z]')
            return [quantity_ir('length', self.req_positive(i, 'length', f'{oid}.{k}', sp))
                    for k, i in enumerate(v['items'])]
        if v['kind'] != 'list' or len(v['items']) != 2:
            raise _no('MEL-C018', v['span'], 'temperature is [low, high]')
        low, high = (self.req_measure(i, 'temperature') for i in v['items'])
        if not 0 <= low < high:
            raise _no('MEL-C018', v['span'], 'temperature order')
        self.oblige(oid, sp, [low, high], 'K', 'range')
        return [quantity_ir('temperature', low), quantity_ir('temperature', high)]

    def add_predicate(self, f, value, read):
        name = f['name']
        if name == 'density':
            return
        base = {'id': f'require.{name}', 'reads': read, 'span': self.span(f['span']), 'inputs': {}}
        table = {
            'mass_max': ('mass_le', [], value, 'le', 'measured'),
            'envelope': ('envelope_le', [], {'kind': 'list', 'items': value} if name == 'envelope' else None, 'le',
                         'measured'),
            'clearance': ('clearance_ge', value['subjects'] if name == 'clearance' else [],
                          value['limit'] if name == 'clearance' else None, 'ge', 'measured'),
            'min_wall': ('min_wall_ge', [], value, 'ge', 'registered_analysis'),
            'safety_factor': ('safety_factor_ge', [], value, 'ge', 'registered_analysis'),
            'temperature': ('temperature_range', [], {'kind': 'list', 'items': value} if name == 'temperature'
                            else None, 'within', 'registered_analysis'),
        }
        kind, subjects, limit, comparison, evaluation = table[name]
        self.predicates.append({**base, 'kind': kind, 'subjects': subjects, 'limit': limit,
                                'comparison': comparison, 'evaluation': evaluation})


def literal_ir(v: dict) -> dict:
    if v['kind'] == 'quantity':
        dim, exact = exact_quantity(v['number'], v['unit'])
        return quantity_ir(dim, float(exact))
    if v['kind'] == 'string':
        return text_ir(v['value'])
    return {'kind': 'list', 'items': [literal_ir(i) for i in v['items']]}


def outline_points(sk: Sketch):
    if sk.form == 'circle':
        (cu, cv), r = sk.points[0], sk.radius
        return [(cu - r, cv), (cu + r, cv), (cu, cv - r), (cu, cv + r)]
    out = list(sk.points)
    for tag, _, _, mid, _ in sk.segments:
        out += mid if tag in ('curve', 'loop') else [mid] if mid is not None else []
    return out


def in_world(sk: Sketch, p):
    u_ax, v_ax, normal = FRAMES[sk.plane]
    return tuple(sk.offset * k + p[0] * x + p[1] * y for x, y, k in zip(u_ax, v_ax, normal))


def derive(smap: dict, imports: dict | None = None) -> tuple[dict, list[dict], int, dict]:
    """(IR record as a plain dict without the fixed-requirements hash, obligations, work units, interface hashes
    of the declared components)."""
    ir, obligations, work, interfaces, _ = derive_unit(smap, imports)
    return ir, obligations, work, interfaces


def derive_unit(smap: dict, imports: dict | None = None):
    """``derive`` plus the unit (Reverie 0.4, U2): kind, name, interface, its hash, the export map, the imports by
    hash and the height. ``imports``: content hash -> the summary this function gave for that part."""
    if smap.get('version') == '0.10':
        from .derive_v0_10 import DerivationV0_10
        d = DerivationV0_10(smap, imports)
    elif smap.get('version') == '0.11':
        from .derive_v0_11 import DerivationV0_11
        d = DerivationV0_11(smap, imports)
    else:
        d = Derivation(smap, imports)
    ir = d.run()
    unit = {'kind': 'part' if d.is_part else 'design', 'name': smap['design'],
            'interface': d.unit.get('interface'), 'interface_sha256': d.unit.get('interface_sha256'),
            'exports': d.unit.get('exports', []),
            'imports': [{'name': it['name'], 'content_sha256': h, 'interface_sha256': part['interface_sha256']}
                        for it, part, h in d.imported],
            'height': max([0] + [part['height'] + 1 for _, part, _ in d.imported])}
    if smap.get('version') == '0.11' and d.asked:  # with the table's own hash, so that a certificate cannot name another one
        table = smap['answers']
        unit['answers'] = {'table': {'name': table['name'], 'sha256': _json_sha(table)}, 'asked': d.asked}
    return ir, d.obligations, d.work, d.interfaces, unit


def summary(unit: dict, level=None) -> dict:
    """What an importer may know of a part: its interface by export name, its height and its rechecked level."""
    face = unit['interface'] or {'exports': []}
    return {'kind': unit['kind'], 'name': unit['name'], 'interface_sha256': unit['interface_sha256'],
            'exports': {e['name']: e for e in face['exports']}, 'height': unit['height'], 'level': level,
            'leaves': unit.get('leaves', 1)}


MAX_IMPORT_DEPTH = 64


def _measured_text(c: dict) -> str:
    subjects = ', '.join('.'.join(r['parts']) for r in c['subjects'])
    return f"ensures measured {c['measure']}({subjects}) {c['op']} {text_of(c['limit'])};"


def _json_sha(value) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True).encode('ascii')).hexdigest()


def _decimal(lo: Fraction, hi: Fraction, span: dict) -> str:
    """An exact length in mm as a decimal number text; refused unless it is exact and terminates."""
    if lo != hi:
        raise _no('MEL-C012', span, 'a point coordinate must be exact')
    q = Fraction(lo)
    twos = fives = 0
    den = q.denominator
    while den % 2 == 0:
        den, twos = den // 2, twos + 1
    while den % 5 == 0:
        den, fives = den // 5, fives + 1
    if den != 1:
        raise _no('MEL-C012', span, 'a point coordinate must be a terminating decimal')
    places = max(twos, fives)
    scaled = abs(q.numerator) * 10 ** places // q.denominator
    whole, frac = divmod(scaled, 10 ** places) if places else (scaled, 0)
    text = str(whole) + ('.' + str(frac).rjust(places, '0').rstrip('0') if places and frac else '')
    return ('-' if q < 0 else '') + text


MEASURES = {'volume': (1, ('<=', '>=')), 'extent_x': (1, ('<=',)), 'extent_y': (1, ('<=',)),
            'extent_z': (1, ('<=',)), 'distance': (2, ('>=',))}
CMP_HOLDS = {'<': (1,), '<=': (0, 1), '>': (-1,), '>=': (-1, 0), '==': (0,), '!=': (-1, 1)}


def _reads_only(n: dict, allowed) -> None:
    k = n['kind']
    if k == 'ref':
        if len(n['parts']) != 1 or n['parts'][0] not in allowed:
            raise _no('MEL-C006', n['span'], 'a contract clause reads a name it may not')
    elif k == 'binary':
        _reads_only(n['left'], allowed)
        _reads_only(n['right'], allowed)
    elif k in ('neg', 'sqrt', 'paren'):
        _reads_only(n[{'neg': 'operand', 'sqrt': 'arg', 'paren': 'inner'}[k]], allowed)
    elif k != 'quantity':
        raise _no('MEL-C009', n['span'], 'a contract clause compares quantities only')


def _map_value(n: dict, local: dict) -> dict:
    k = n['kind']
    if k == 'ref':
        return {**n, 'parts': [local.get(n['parts'][0], '?' + n['parts'][0])] + list(n['parts'][1:])}
    if k == 'binary':
        return {**n, 'left': _map_value(n['left'], local), 'right': _map_value(n['right'], local)}
    if k in ('neg', 'sqrt', 'paren'):
        key = {'neg': 'operand', 'sqrt': 'arg', 'paren': 'inner'}[k]
        return {**n, key: _map_value(n[key], local)}
    return dict(n)


def _cmp_text(parts: list) -> str:
    return ' and '.join(f"{text_of(c['left'])} {c['op']} {text_of(c['right'])}" for c in parts)


def interface_hash(comp: dict) -> str:
    import hashlib
    import json
    clauses = []
    for c in comp.get('clauses', []):
        if c['kind'] == 'requires':
            clauses.append(f"requires {_cmp_text(c['parts'])};")
        elif c['kind'] == 'ensures_value':
            clauses.append(f"ensures value {_cmp_text(c['parts'])};")
        else:
            subjects = ', '.join('.'.join(r['parts']) for r in c['subjects'])
            clauses.append(f"ensures measured {c['measure']}({subjects}) {c['op']} {text_of(c['limit'])};")
    payload = {'component': comp['name'],
               'params': [{'name': p['name'], 'type': p['type'],
                           'where': _cmp_text(p['where']) if p.get('where') else None} for p in comp['params']],
               'clauses': clauses}
    data = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    return hashlib.sha256(data).hexdigest()


def _remap(it: dict, fn, fresh: bool) -> dict:
    """An item with ``fn`` applied to every reference, in tree order; with ``fresh`` every node is a new dict."""
    def value(v):
        k = v['kind']
        if k == 'ref':
            return fn(v)
        if k == 'list':
            return {**v, 'items': [value(x) for x in v['items']]}
        if k == 'binary':
            return {**v, 'left': value(v['left']), 'right': value(v['right'])}
        if k == 'neg':
            return {**v, 'operand': value(v['operand'])}
        if k == 'sqrt':
            return {**v, 'arg': value(v['arg'])}
        if k == 'paren':
            return {**v, 'inner': value(v['inner'])}
        return dict(v) if fresh else v
    out = dict(it)
    if it['item'] == 'let':
        out['value'] = value(it['value'])
    elif it['item'] == 'name':
        out['target'] = fn(it['target'])
    elif it['item'] in ('step', 'require'):
        out['fields'] = [{**f, 'value': value(f['value'])} for f in it['fields']]
    elif it['item'] == 'use':
        out['args'] = [{**f, 'value': value(f['value'])} for f in it['args']]
    return out
