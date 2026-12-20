"""Digest every v0.1 .mir source in the repository with whatever MEL frontend is on PYTHONPATH (gate G4).

    PYTHONPATH=<checkout>:<checkout>/backend python scripts/mel_v0_1_replay_digest.py REPO_ROOT

Prints JSON: file -> SHA-256 of the canonical IR JSON, the semantic hash, the source hash, the brief hash,
the formatter output and the language version. Run once on main (b2526e1) to make the golden file and
again on the branch; the two must be byte-identical.
"""
import hashlib
import json
import sys
from pathlib import Path


def main(root: Path) -> int:
    from engineering.language.formatter import format_source
    from engineering.language.semantic import compile_source
    from engineering.program.hashing import canonical_json
    out = {}
    for path in sorted(root.rglob('*.mir')):
        rel = path.relative_to(root).as_posix()
        if 'fixtures/mel_v0_2' in rel or 'node_modules' in rel:
            continue
        data = path.read_bytes()
        compiled = compile_source(data, source_id='replay')
        out[rel] = {
            'ir_sha256': hashlib.sha256(canonical_json(compiled.ir).encode('utf-8')).hexdigest(),
            'semantic_sha256': compiled.semantic_sha256, 'source_sha256': compiled.source_sha256,
            'brief_sha256': compiled.brief_sha256, 'language_version': compiled.language_version,
            'format_sha256': hashlib.sha256(format_source(data).encode('utf-8')).hexdigest(),
        }
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
