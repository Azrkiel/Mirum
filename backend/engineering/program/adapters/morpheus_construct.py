"""Reverie parts for Morpheus: a construction record as a request of ``morpheus construct``, and the call.

Only for those who ask for it. Nothing in Mirum chooses this module by itself: it is in no registry, ``construct_supports`` still answers no
for ``mirum-native``, OpenCascade stays the default and the reference, and neither kernel stands in for the other. The caller names the
binary, and the result says which one it was (SHA-256 and version), since the pinned release of Morpheus does not know ``construct`` yet.

What is refused here, by the step that asks for it: the operations that Morpheus does not have (fillet, chamfer, shell, sweep and whatever
comes later). What Morpheus itself refuses comes back in its report. The requirements of a design are not looked at.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

__all__ = ['REQUEST', 'REPORT', 'NotMade', 'NoAnswer', 'Built', 'request', 'build', 'differences']

REQUEST = 'mirum_native_construct_request_v1'
REPORT = 'mirum_native_construct_report_v1'
SECONDS = 120


class NotMade(Exception):
    """A step of the design is of a kind that Morpheus does not have."""

    def __init__(self, step: str, operation: str):
        super().__init__(f'{step}: Morpheus has no {operation}')
        self.step, self.operation = step, operation


class NoAnswer(Exception):
    """The binary is not there, took too long or did not answer as ``morpheus construct`` does."""


@dataclass(frozen=True)
class Built:
    report: dict  # Morpheus's own, a pass or a refusal
    step: bytes | None  # the STEP file of a pass
    binary_sha256: str
    version: dict

    @property
    def ok(self) -> bool:
        return self.step is not None


def _n(value: dict) -> float:
    return float(value['value'])


def _pairs(numbers: list) -> list:
    return [list(p) for p in zip(numbers[::2], numbers[1::2])]


def _segment(items: list) -> dict:
    kind, at = items[0]['text'], [_n(x) for x in items[1:]]
    if kind == 'circle':
        return {'kind': kind, 'center': at[:2], 'radius': at[2]}
    if kind in ('curve', 'loop'):
        return {'kind': kind, 'points': _pairs(at)}
    if kind == 'line':
        return {'kind': kind, 'from': at[:2], 'to': at[2:]}
    if kind == 'arc':
        return {'kind': kind, 'from': at[:2], 'via': at[2:4], 'to': at[4:]}
    raise KeyError(kind)


def _names(refs: dict) -> list:
    return [r['target'] for r in refs['items']]


def _pattern(a: dict) -> dict:
    out = {'target': a['target']['target'], 'count': int(a['count']['value']), 'arrangement': a['arrangement']['text']}
    if out['arrangement'] == 'linear':
        return {**out, 'axis': a['direction']['text'], 'spacing': _n(a['spacing'])}
    return {**out, 'axis': a['axis']['text'], 'step_deg': _n(a['step'])}


_STEPS = {
    'sketch': lambda a: {'plane': a['plane']['text'], 'offset': _n(a['offset']), 'segments': [_segment(e['items']) for e in a['segments']['items']]},
    'extrude': lambda a: {'profile': a['profile']['target'], 'distance': _n(a['distance'])},
    'revolve': lambda a: {'profile': a['profile']['target'], 'axis': a['axis']['text'], 'angle_deg': _n(a['angle'])},
    'coil': lambda a: {'profile': a['profile']['target'], 'axis': a['axis']['text'], 'pitch': _n(a['pitch']), 'turns': _n(a['turns']),
                       'hand': a['hand']['text']},
    'pipe': lambda a: {'points': [[_n(c) for c in p['items']] for p in a['points']['items']], 'bend': _n(a['bend']), 'radius': _n(a['radius']),
                       'hole': _n(a['hole'])},
    'loft': lambda a: {'profiles': _names(a['profiles']), 'mode': a['mode']['text']},
    'move': lambda a: {'target': a['target']['target'], 'turn': [[t['items'][0]['text'], _n(t['items'][1])] for t in a['turn']['items']],
                       'by': [_n(c) for c in a['by']['items']]},
    'group': lambda a: {'solids': _names(a['solids'])},
    'pattern': _pattern,
    'boolean': lambda a: {'operation': a['operation']['text'], 'target': a['target']['target'], 'tool': a['tool']['target']},
}


def request(ir: dict, part: str = 'part') -> dict:
    """The request of a construction record (``json.loads(compiled.ir_bytes)``), or ``NotMade``."""
    steps = []
    for s in ir['construction']['steps']:
        kind = s['operation'].split('.')[1]
        if kind not in _STEPS:
            raise NotMade(s['id'], kind)
        steps.append({'id': s['id'], 'kind': kind, **_STEPS[kind](s['args'])})
    return {'schema': REQUEST, 'units': {'length': 'mm', 'angle': 'deg'}, 'tolerance_mm': 1e-6, 'part': part, 'output': ir['output'], 'steps': steps}


def _run(argv: list, seconds: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, timeout=seconds, env={'LANG': 'C'}, check=False)
    except subprocess.TimeoutExpired:
        raise NoAnswer(f'Morpheus took longer than {seconds:g} s') from None
    except OSError as exc:
        raise NoAnswer(f'Morpheus cannot be started: {exc.strerror}') from None


def build(ir: dict, *, binary: str | Path, part: str = 'part', seconds: float = SECONDS) -> Built:
    """The part from Morpheus. A refusal of Morpheus is a ``Built`` that is not ``ok``; nothing else is tried in its place."""
    asked = json.dumps(request(ir, part), allow_nan=False).encode()
    binary = Path(binary)
    try:
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    except OSError as exc:
        raise NoAnswer(f'There is no Morpheus at {binary}: {exc.strerror}') from None
    try:
        version = json.loads(_run([str(binary), 'version'], 10).stdout)
    except ValueError:
        raise NoAnswer(f'{binary} does not say which version it is') from None
    with tempfile.TemporaryDirectory(prefix='mirum-morpheus-') as folder:
        ask, made = Path(folder, 'request.json'), Path(folder, 'part.step')
        ask.write_bytes(asked)
        ran = _run([str(binary), 'construct', str(ask), '--step', str(made)], seconds)
        try:
            report = json.loads(ran.stdout)
            passed = {(0, 'pass'): True, (1, 'fail'): False}[ran.returncode, report['outcome']]
            if report['schema'] != REPORT or passed != made.is_file() or not (passed or report['diagnostics']):
                raise KeyError
        except (ValueError, KeyError, TypeError):
            raise NoAnswer(f'{binary} does not know construct, or stopped before it answered (exit {ran.returncode})') from None
        return Built(report, made.read_bytes() if passed else None, digest, version)


def differences(report: dict, measured: dict) -> dict:
    """Morpheus's part held against what the OpenCascade worker measured of its own (``_occt_construct_worker.measure``)."""
    lo, hi = report['bounds_mm']
    return {
        'volume': report['volume_mm3'] / measured['volume'] - 1,  # as a part of it
        'centre_mm': max(abs(a - b) for a, b in zip(report['centre_mm'], measured['centroid'])),
        'solids': report['counts']['solids'] - measured['solids'],
        'bounds_mm': max(abs(a - b) for a, b in zip([*lo, *hi], measured['bbox'])),  # OpenCascade's box is up to a tolerance larger
    }
