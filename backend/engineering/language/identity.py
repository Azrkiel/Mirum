"""The hash of what a component is made of (LANGUAGE-0.11.md section 8).

Two definitions with one hash make the same shape from the same arguments. The name of the component, comments and layout are not in it.
In place of the name of a component that it uses stands the hash of that one, so a change deep down shows in everything above it.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import fields, is_dataclass

from .syntax import ComponentDecl, ProgramV2, UseDecl

__all__ = ['definition_hashes']

_DOMAIN = 'mirum_component_identity_v1'


def definition_hashes(program: ProgramV2) -> dict[str, str]:
    """Component name -> hash. Of several that share a name, each is under its name with its parameters, as in the certificate."""
    from .lower_v0_11 import signature
    names = [c.name for c in program.components]
    out, above = {}, {}  # a use reaches only what is declared above it, so one pass is enough
    for component in program.components:
        found = _hash(component, above)
        out[component.name if names.count(component.name) == 1 else signature(component)] = found
        above.setdefault(component.name, []).append(({p.name for p in component.params}, found))
    return out


def _hash(component: ComponentDecl, above: dict) -> str:
    def plain(node):
        if isinstance(node, (tuple, list)):
            return [plain(n) for n in node]
        if not is_dataclass(node):
            return node
        # what does not count when two trees are compared, places and comments, does not count here
        held = {f.name: node.__dict__[f.name] for f in fields(node) if f.compare}
        if node is component:
            del held['name']
        if isinstance(node, UseDecl):  # of several that share the name, those that these arguments may mean
            given = {a.name for a in node.args}
            held['component'] = sorted(h for params, h in above.get(node.component, ()) if params == given)
        return [type(node).__name__, {k: plain(v) for k, v in held.items()}]
    text = json.dumps([_DOMAIN, plain(component)], sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(text.encode('ascii')).hexdigest()
