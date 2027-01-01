"""One Reverie part through Morpheus: ``python -m engineering.program.morpheus PART.mir --binary MORPHEUS [--step OUT.step] [--compare]``.

Prints JSON: Morpheus's report, which binary it was, and with ``--compare`` how far the part is from the one that OpenCascade makes. The STEP
file of a pass goes to ``--step`` (never over a file that is there). Exit 0 for a part, 1 for a refusal, 2 for a wrong call or design.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .adapters import morpheus_construct as M


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(prog='python -m engineering.program.morpheus', description='Build one Reverie part with Morpheus.')
    parser.add_argument('part', type=Path, help='a part in Reverie (.mir)')
    parser.add_argument('--binary', type=Path, required=True, help='the morpheus program')
    parser.add_argument('--step', type=Path, help='where the STEP file goes')
    parser.add_argument('--compare', action='store_true', help='build it with OpenCascade too, and give the differences')
    parser.add_argument('--seconds', type=float, default=M.SECONDS, help='how long Morpheus may take')
    args = parser.parse_args(argv)
    from ..language.diagnostics import ReverieError
    from ..language.semantic import compile_construction
    try:
        ir = json.loads(compile_construction(args.part.read_bytes()).ir_bytes)
        made = M.build(ir, binary=args.binary, part=args.part.stem, seconds=args.seconds)
        out = {'binary_sha256': made.binary_sha256, 'version': made.version, 'report': made.report}
        if made.ok and args.step:
            with open(args.step, 'xb') as f:
                f.write(made.step)
    except M.NotMade as exc:
        print(json.dumps({'refused': str(exc), 'step': exc.step, 'operation': exc.operation}))
        return 1
    except ReverieError as exc:
        print(f'{args.part}: {exc.diagnostic.code} {exc.diagnostic.message}', file=sys.stderr)
        return 2
    except (OSError, M.NoAnswer) as exc:
        print(exc, file=sys.stderr)
        return 2
    if made.ok and args.compare:
        from .adapters import _occt_construct_worker as W
        shapes, _ = W.build(ir)
        out['against_opencascade'] = M.differences(made.report, W.measure(shapes[ir['output']]))
    print(json.dumps(out, indent=1))
    return 0 if made.ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
