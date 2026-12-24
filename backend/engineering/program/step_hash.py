"""Step hashes for incremental Reverie 0.2 construction builds (Reverie speed plan, phase S2).

A step hash names what a step builds, not what it is called. It covers the operation id and version, the
canonical arguments with every reference replaced by the referenced step's hash (and its selector, if any), the
input hashes in order, and the build environment: construct adapter version, the OCP wheel's content hash,
the tolerance policy and the C library. Step names, spans, provenance, the design name, ``names`` aliases and
the output name stay out, so renaming a step changes no hash.

Hashes are computed beside the IR and never change it: the IR record, its bytes and its hash are untouched.

PURE: stdlib only. The environment key comes from the worker that will build (it knows its own OCP wheel and C
library) and is passed in.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

__all__ = ['STEP_HASH_VERSION', 'BuildEnvironment', 'step_hashes', 'dependents']

STEP_HASH_VERSION = 'mirum_step_hash_v0_1'


@dataclass(frozen=True)
class BuildEnvironment:
    """Everything outside the IR that can change a built B-rep. ``key`` is its own hash."""

    adapter_version: str
    ocp_wheel_sha256: str
    tolerance_policy: str
    c_library: str

    def as_dict(self) -> dict:
        return {'adapter_version': self.adapter_version, 'ocp_wheel_sha256': self.ocp_wheel_sha256,
                'tolerance_policy': self.tolerance_policy, 'c_library': self.c_library}

    @property
    def key(self) -> str:
        return _sha256(self.as_dict())


def _sha256(value) -> str:
    text = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


def _canonical_value(value, hashes: dict):
    kind = value.get('kind')
    if kind == 'ref':
        owner, _, selector = value['target'].partition('.')
        if owner not in hashes:
            raise KeyError(f'reference to {owner!r} before it is defined')
        out = {'kind': 'ref', 'input': hashes[owner]}
        if selector:
            out['selector'] = selector
        return out
    if kind == 'list':
        return {'kind': 'list', 'items': [_canonical_value(v, hashes) for v in value['items']]}
    return dict(value)


def step_hashes(ir_record: dict, env: BuildEnvironment) -> dict:
    """``{step id: step hash}`` for a ProgramIR v0.2 record (the dict of its canonical JSON)."""
    hashes: dict[str, str] = {}
    env_key = env.key
    for step in ir_record['construction']['steps']:
        body = {
            'step_hash_version': STEP_HASH_VERSION,
            'operation': step['operation'], 'operation_version': step['operation_version'],
            'args': {k: _canonical_value(v, hashes) for k, v in sorted(step['args'].items())},
            'inputs': [hashes[i] for i in step.get('inputs', ())],
            'produces': step['produces'],
            'environment': env_key,
        }
        hashes[step['id']] = _sha256(body)
    return hashes


def dependents(ir_record: dict, changed: set) -> set:
    """Every step that depends, directly or not, on a step in ``changed`` (the changed steps included)."""
    out = set(changed)
    for step in ir_record['construction']['steps']:
        refs = set(step.get('inputs', ()))
        for value in step['args'].values():
            stack = [value]
            while stack:
                v = stack.pop()
                if v.get('kind') == 'ref':
                    refs.add(v['target'].partition('.')[0])
                elif v.get('kind') == 'list':
                    stack.extend(v['items'])
        if refs & out:
            out.add(step['id'])
    return out
