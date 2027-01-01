"""What Reverie 0.11 adds (LANGUAGE-0.11.md sections 2 to 4), derived again for the rechecker: names for lines, questions and components
that share a name. Written apart from the compiler: the kind of an argument is found by working it out on the side, where the compiler
reads it from the text. Standard library only."""
from __future__ import annotations

import re

from .arith import Arith, Problem
from .derive import PARAM_DIMS, Entity, Refusal, _no
from .derive_v0_10 import DerivationV0_10
from .exact import exact_quantity

FROM_A_LINE = ('side', 'start_edge', 'end_edge', 'side_edge')
NUMBER = re.compile(r'(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)(?: ?([A-Za-z_][A-Za-z0-9_]*))?')
UNSURE = object()


def named_lists(v: dict, depth: int):
    """(depth, span of the name) of every list with a name in ``v``."""
    if v['kind'] == 'list':
        if 'label' in v:
            yield depth, v['label_span']
        for x in v['items']:
            yield from named_lists(x, depth + 1)
    else:
        for key in ('left', 'right', 'operand', 'arg', 'inner'):
            if key in v:
                yield from named_lists(v[key], depth + 1)


def written_as(comp: dict) -> str:
    return comp['name'] + '(' + ', '.join(p['name'] + ': ' + p['type'] for p in comp['params']) + ')'


class DerivationV0_11(DerivationV0_10):
    def __init__(self, smap: dict, imports: dict | None = None):
        super().__init__(smap, imports)
        self.asked: list[dict] = []
        self.namesakes: dict[str, list] = {}

    # ------------------------------------------------------------ names for lines
    def item(self, it: dict) -> None:
        if it['item'] == 'let':
            self.no_names(it['value'], 1)
        for f in it.get('fields', it.get('args', ())):
            self.no_names(f['value'], 1 if (it['item'], it.get('kind'), f['name']) == ('step', 'sketch', 'profile') else None)
        if it['item'] == 'ask':
            self.ask(it)
        else:
            super().item(it)

    @staticmethod
    def no_names(v: dict, but: int | None) -> None:
        for depth, sp in named_lists(v, 0):
            if depth != but:
                raise _no('MEL-C046', sp, 'a name on something else than a line')

    def val(self, fields, name):
        v = super().val(fields, name)
        self.no_names(v, 1 if name == 'profile' else None)
        return v

    def kind_sketch(self, item, fields):
        args, inputs, ent = super().kind_sketch(item, fields)
        sk = ent.sketch
        drawn = {0: 1} if sk.form in ('circle', 'loop') else {piece[-1]: k for k, piece in enumerate(sk.segments, 1)}
        sk.lines = {}
        for k, entry in enumerate(self.val(fields, 'profile')['items']):
            if 'label' not in entry:
                continue
            if entry['label'] in sk.lines:
                raise _no('MEL-C005', entry['label_span'], 'two lines of one name')
            if k not in drawn:
                raise _no('MEL-C046', entry['label_span'], 'this entry draws no line')
            sk.lines[entry['label']] = drawn[k]
        return args, inputs, ent

    def target(self, v: dict):
        parts = v['parts']
        ent = self.env.get(parts[0]) if len(parts) == 3 and parts[1] in FROM_A_LINE else None
        if ent is not None and ent.what in ('step', 'alias') and ent.part is None:
            step, sel, _ = super().target({**v, 'parts': parts[:1]})
            made = self.env[step]
            if sel is None and made.sketch is not None and made.kind != 'sketch':
                if parts[2] not in made.sketch.lines:
                    raise _no('MEL-C008', v['span'], 'no line of that name')
                v = {**v, 'parts': [parts[0], f'{parts[1]}_{made.sketch.lines[parts[2]]}']}
        return super().target(v)

    # ------------------------------------------------------------ questions
    def ask(self, it: dict) -> None:
        if self.is_part:
            raise _no('MEL-C048', it['span'], 'a part that asks')
        want = PARAM_DIMS.get(it['type'])
        if want is None:
            raise _no('MEL-C027', it['type_span'], 'unknown type')
        self.charge(1, it['span'])
        what, sp = self.text(it['value']), it['value']['span']
        said = (self.smap.get('answers') or {}).get('answers', {}).get(it['type'], {}).get(what)
        found = NUMBER.fullmatch(said) if isinstance(said, str) else None
        if found is None or len(found.group(1)) > 32:
            raise _no('MEL-C047', sp, 'no answer')
        try:
            dimension, exact = exact_quantity(*found.groups())
        except LookupError:
            raise _no('MEL-C047', sp, 'an answer with an unknown unit') from None
        vector = PARAM_DIMS['number' if dimension == 'dimensionless' else dimension]
        if vector != want or it['type'] == 'count' and (exact != int(exact) or exact < 0):
            raise _no('MEL-C047', sp, 'an answer that does not fit')
        literal = {'kind': 'quantity', 'number': found.group(1), 'unit': found.group(2), 'span': sp}
        self.measure_literal(literal, dimension)
        self.declare(it['name'], it['name_span'], Entity('let', literal=literal))
        self.asked.append({'name': it['name'], 'type': it['type'], 'what': what, 'answer': said})

    # ------------------------------------------------------------ components that share a name
    def only_once(self, comp: dict, idx: int) -> None:
        def form(c):
            return sorted((p['name'], 'number' if p['type'] == 'count' else p['type']) for p in c['params'])
        for _, other in self.namesakes.setdefault(comp['name'], []):
            if form(other) == form(comp):
                raise _no('MEL-C005', comp['name_span'], 'no call can tell them apart')
        self.namesakes[comp['name']].append((idx, comp))

    def listed_as(self, comp: dict) -> str:
        shared = [c for c in self.smap['components'] if c['name'] == comp['name']]
        return written_as(comp) if len(shared) > 1 else comp['name']

    def called(self, it: dict):
        seen = [c for c in self.namesakes.get(it['component'], []) if c[0] < self.visible]
        if len(seen) <= 1:
            return seen[0] if seen else None
        kinds = {a['name']: self.kind_of(a['value']) for a in it['args']}
        if len(kinds) == len(it['args']):
            for found in seen:
                wanted = {p['name']: p['type'] for p in found[1]['params']}
                if wanted.keys() == kinds.keys() and all(kinds[n] is UNSURE or kinds[n] == (PARAM_DIMS[t] or 'solid')
                                                         for n, t in wanted.items()):
                    return found
        raise _no('MEL-C049', it['component_span'], 'none of them takes these arguments')

    def kind_of(self, v: dict):
        """What an argument is, worked out on the side: no work is charged and no obligation is kept."""
        if v['kind'] in ('string', 'list'):
            return None
        if v['kind'] == 'ref' and v['parts'][0] != 'require':
            ent = self.env.get(v['parts'][0])
            if ent is None:
                return UNSURE
            if ent.what != 'let':
                try:
                    step, sel, _ = self.target(v)
                except Refusal:
                    return None
                return 'solid' if sel is None and self.env[step].makes == 'solid' else None
            if ent.computed is None and ent.literal['kind'] != 'quantity':
                return None
        try:
            return tuple(Arith(self.read_value, lambda *_: None).value(v)[0])
        except (Problem, Refusal):
            return UNSURE
