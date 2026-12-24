"""View edits (Reverie roadmap M5): a dimension dragged in the model view, as a structured patch on the source.

``view_edit(source, target, value)`` decides what a drag on ``target`` may write and builds the
``mel_patch_v0_1`` for it (docs/plans/2026-12-22-mel-m5-sync.md):

- a literal (``8 mm``, or a list element that is one) is set where it stands;
- a bare reference to a ``let`` is followed to the let that holds a literal, and that let is set (its reach lists
  every field it changes); the field itself is never overwritten;
- an expression, or a reference that ends in one, is refused with MEL-E006, offering the lets it reads;
- a step of a component instance (``k.pin.distance``) is refused with MEL-E007, offering the call's arguments;
  a call argument (``k.r``) is edited under the rules above;
- requirements and the lets they read stay protected (MEL-E004, from the patch layer).

Targets are ``step.field``, ``step.field[i]``, ``instance.argument``, ``instance.step.field`` or a let's name.
Nothing is evaluated; the patch layer applies, formats and checks the result. The source is never modified here.
"""
from __future__ import annotations

import re

from .diagnostics import ReverieError
from .patch import EDIT_HINTS, PATCH_VERSION, _refs, _Source, apply_patch, sha256

__all__ = ['view_edit', 'VIEW_CODES', 'VIEW_HINTS']

VIEW_CODES = {
    'MEL-E006': 'The value is an expression or a reference; a view edit writes only literals',
    'MEL-E007': 'The target is inside a component body; edit the call instead',
}
_TARGET = re.compile(r'^([a-z][a-z0-9_]{0,63})(?:\.([a-z][a-z0-9_]{0,63}))?(?:\.([a-z][a-z0-9_]{0,63}))?'
                     r'(?:\[(\d{1,3})\])?$')


VIEW_HINTS = {
    'MEL-E006': 'Edit one of the offered lets, or edit the source by hand.',
    'MEL-E007': 'Edit one of the offered call arguments; a component body is shared by every instance.',
}


def _refusal(code: str, message: str, offers=()) -> dict:
    hint = EDIT_HINTS.get(code) or VIEW_HINTS[code]
    return {'ok': False, 'error': {'code': code, 'message': message, 'hint': hint, 'op': None},
            'offers': sorted(offers)}


def _literal(node) -> bool:
    from .syntax import ListV2, Quantity, String
    if isinstance(node, (Quantity, String)):  # a negative number literal is a Quantity too
        return True
    if isinstance(node, ListV2):
        return all(_literal(x) for x in node.items)
    return False


def _lets_read(node, lets: dict) -> set[str]:
    return {r.parts[0] for r in _refs(node, []) if r.parts[0] in lets}


def view_edit(source: bytes | str, target: str, value: str) -> dict:
    """{'ok': True, 'patch', 'source', 'source_sha256', 'reach'} or {'ok': False, 'error', 'offers'}."""
    from .syntax import LetDecl, ListV2, Ref, StepDecl, UseDecl
    raw = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    if not isinstance(target, str) or not isinstance(value, str) or len(value) > 16384:
        return _refusal('MEL-E001', 'target and value must be strings')
    m = _TARGET.match(target)
    if m is None:
        return _refusal('MEL-E001', 'target is step.field, step.field[i], instance.argument, instance.step.field '
                                    'or a let name')
    try:
        src = _Source(raw)
    except ReverieError as exc:
        d = exc.diagnostic
        return {'ok': False, 'error': {'code': d.code, 'message': d.message, 'hint': d.hint, 'op': None},
                'offers': []}
    head, second, third, index = m.group(1), m.group(2), m.group(3), m.group(4)
    lets = {it.name: it for it in src.items if isinstance(it, LetDecl)}
    item = src.named.get(head)
    if item is None:
        return _refusal('MEL-E003', f'no item named {head!r}')
    if isinstance(item, UseDecl):
        args = [a.name for a in item.args]
        offers = [f'{head}.{a}' for a in args]
        if third is not None or (second is not None and second not in args):
            return _refusal('MEL-E007', f'{target!r} is inside the body of component {item.component!r}', offers)
        if second is None:
            return _refusal('MEL-E003', f'{head!r} is a component call; name one of its arguments', offers)
        node = next(a.value for a in item.args if a.name == second)
        path = f'{head}.{second}'
    elif third is not None:
        return _refusal('MEL-E003', f'{head!r} is not a component call')
    elif isinstance(item, StepDecl):
        if second is None:
            return _refusal('MEL-E003', f'{head!r} has fields; name one ({head}.<field>)')
        f = next((x for x in item.fields if x.name == second), None)
        if f is None:
            return _refusal('MEL-E003', f'{head!r} has no field {second!r}')
        node, path = f.value, f'{head}.{second}'
    elif isinstance(item, LetDecl) and second is None:
        node, path = item.value, head
    else:
        return _refusal('MEL-E003', f'{target!r} is not a value a view edit can write')
    if index is not None:
        if not isinstance(node, ListV2) or int(index) >= len(node.items):
            return _refusal('MEL-E003', f'{target!r}: no such list element')
        node, path = node.items[int(index)], f'{path}[{index}]'
    seen = set()
    while isinstance(node, Ref) and len(node.parts) == 1 and node.parts[0] in lets and node.parts[0] not in seen:
        seen.add(node.parts[0])  # a bare reference: follow it to the let that holds the value
        path = node.parts[0]
        node = lets[path].value
    if not _literal(node):
        return _refusal('MEL-E006', f'{target!r} holds an expression or a reference, not a literal',
                        _lets_read(node, lets))
    patch = {'schema': PATCH_VERSION, 'base_source_sha256': sha256(raw),
             'ops': [{'op': 'set', 'path': path, 'value': value}]}
    got = apply_patch(raw, patch)
    if not got['ok']:
        return {'ok': False, 'error': got['error'], 'offers': []}
    return {'ok': True, 'patch': patch, 'source': got['source'], 'source_sha256': got['source_sha256'],
            'reach': got['ops'][0]}

