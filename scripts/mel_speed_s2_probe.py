"""MEL speed S2, known-risk probe: does continuing from a cached B-rep reproduce a cold build's STEP bytes?

    PYTHONPATH=.:backend python scripts/mel_speed_s2_probe.py --out S2-probe.json     # needs OCP

For every program of the frozen MEL 0.2 corpus (154, manifest hash checked first) the probe builds the program
cold with the OCCT construct worker's own functions, then rebuilds it in five cache modes and compares the
output STEP bytes (MIRUM_STEP_REPRODUCIBLE time stamp, so only content can differ) and the measurements:

* ``brep_text``: every step's solid is written with BRepTools and read back before later steps use it;
* ``brep_binary``: the same with BinTools;
* ``brep_text_norm`` / ``brep_binary_norm``: as above, but STEP bytes compared after rewriting ``-0.`` as ``0.``;
* ``in_memory``: the live shapes of an earlier build in the same process are reused for every step but the
  last, which is rebuilt from them (no serialization).

It writes one row per program and the first differing case with its STEP diff. It builds nothing that is kept.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'backend/tests/fixtures/mel_v0_2/corpus'
CORPUS_MANIFEST_SHA256 = 'c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4'
MODES = ('brep_text', 'brep_binary', 'brep_text_norm', 'brep_binary_norm', 'in_memory')
_NEG_ZERO = re.compile(rb'(?<![0-9.])-0\.(?=[,)])')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    sys.path[:0] = [str(ROOT / 'backend'), str(ROOT), str(ROOT / 'backend/engineering/program/adapters')]
    manifest = (CORPUS / 'manifest.json').read_bytes()
    if hashlib.sha256(manifest).hexdigest() != CORPUS_MANIFEST_SHA256:
        raise SystemExit('corpus manifest changed; refusing to run')
    import _occt_construct_worker as W
    from OCP.BinTools import BinTools
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    from engineering.language.semantic import compile_construction
    from engineering.program.ir_v0_2 import canonical_json_v2
    W.O = W._occ()
    tmp = Path(tempfile.mkdtemp(prefix='mel-speed-s2-probe-'))

    def step_bytes(shape) -> bytes:
        path = tmp / 'model.step'
        W.write_step(shape, path, reproducible=True)
        return path.read_bytes()

    def roundtrip(shape, fmt):
        path = tmp / 'cache.brep'
        out = TopoDS_Shape()
        if fmt == 'text':
            BRepTools.Write_s(shape, str(path))
            BRepTools.Read_s(out, str(path), BRep_Builder())
        else:
            BinTools.Write_s(shape, str(path))
            BinTools.Read_s(out, str(path))
        return out

    def build_from_cache(ir, cached: dict, rebuild_last_only: bool, fmt: str | None):
        steps = ir['construction']['steps']
        shapes, sketches, signatures = {}, {}, {}
        for step in steps:
            sid, op, a = step['id'], step['operation'].split('.')[1], step['args']
            if op == 'sketch':
                sketches[sid] = W.G.sketch_from_args(a)
                continue
            built = W._step(op, sid, a, shapes, sketches, signatures)  # also fills this step's signatures
            if rebuild_last_only and step is not steps[-1]:
                shapes[sid] = cached[sid]
                continue
            shapes[sid] = built
            if op != 'pattern':
                W._postcheck(op, sid, a, shapes)
            if fmt is not None:
                shapes[sid] = roundtrip(shapes[sid], fmt)
        return shapes[ir['output']]

    rows, first = [], {}
    for entry in json.loads(manifest)['programs']:
        source = (CORPUS / entry['file']).read_bytes()
        ir = json.loads(canonical_json_v2(compile_construction(source).ir))
        cold_shapes, _ = W.build(ir)
        cold = cold_shapes[ir['output']]
        cold_step, cold_measure = step_bytes(cold), W.measure(cold)
        earlier, _ = W.build(ir)
        row = {'file': entry['file'], 'cold_step_sha256': hashlib.sha256(cold_step).hexdigest()}
        outputs = {'brep_text': build_from_cache(ir, {}, False, 'text'),
                   'brep_binary': build_from_cache(ir, {}, False, 'binary'),
                   'in_memory': build_from_cache(ir, earlier, True, None)}
        for mode in MODES:
            shape = outputs[mode.removesuffix('_norm')]
            got = step_bytes(shape)
            same_measure = W.measure(shape) == cold_measure
            same_step = got == cold_step if not mode.endswith('_norm') else \
                _NEG_ZERO.sub(b'0.', got) == _NEG_ZERO.sub(b'0.', cold_step)
            row[mode] = {'step_identical': same_step, 'measurements_identical': same_measure}
            if not (same_step and same_measure) and mode not in first:
                diff = list(difflib.unified_diff(cold_step.decode('utf-8', 'replace').splitlines(),
                                                 got.decode('utf-8', 'replace').splitlines(), 'cold', mode,
                                                 lineterm='', n=0))[:24]
                first[mode] = {'file': entry['file'], 'step_identical': same_step,
                               'measurements_identical': same_measure, 'step_diff': diff}
        rows.append(row)
    summary = {mode: {'identical': sum(r[mode]['step_identical'] and r[mode]['measurements_identical']
                                       for r in rows),
                      'step_differs': sum(not r[mode]['step_identical'] for r in rows),
                      'measurements_differ': sum(not r[mode]['measurements_identical'] for r in rows)}
               for mode in MODES}
    payload = {'programs': len(rows), 'summary': summary, 'first_differing_case': first,
               'corpus_manifest_sha256': CORPUS_MANIFEST_SHA256,
               'environment': {'python': sys.version.split()[0], 'platform': platform.platform(),
                               'cpu_count': os.cpu_count(), 'image': os.environ.get('MIRUM_IMAGE_DIGEST')},
               'rows': rows}
    if args.out:
        Path(args.out).write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(json.dumps({'programs': len(rows), 'summary': summary}, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
