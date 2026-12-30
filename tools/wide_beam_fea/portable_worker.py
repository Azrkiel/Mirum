"""Check the qualified offline Linux/amd64 image without loading or running it.

Run: python -m tools.wide_beam_fea.portable_worker worker-linux-amd64.tar
This checks transport identity only. It cannot attest operator independence.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tarfile

ARCHIVE = '9fbfa33447d3571ccfb08d72dbe7563e1e1fa06854be3cff2d181013c546a34f'
INDEX = 'sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171'
CONFIG = 'sha256:4dc819c4ece60a4e51efd3654ff975f16145fcb57c8c952a3c6f634dffacdba2'
PLATFORM = {'architecture': 'amd64', 'os': 'linux'}


def inspect(path):
    with path.open('rb') as stream:
        # Chunk loop also supports the qualified image's Python 3.10.
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
        if h.hexdigest() != ARCHIVE:
            raise ValueError('archive_sha256 mismatch')
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode='r:') as ar:
            def document(name):
                with ar.extractfile(name) as src:
                    return src.read()

            def blob(desc):
                kind, digest = desc['digest'].split(':')
                raw = document('blobs/sha256/' + digest)
                if kind != 'sha256' or hashlib.sha256(raw).hexdigest() != digest or len(raw) != desc['size']:
                    raise ValueError('OCI descriptor mismatch')
                return json.loads(raw)

            root, = json.loads(document('index.json'))['manifests']
            if root['digest'] != INDEX:
                raise ValueError('image index mismatch')
            target, = (x for x in blob(root)['manifests'] if x.get('platform') == PLATFORM)
            manifest = blob(target)
            cfg = manifest['config']
            config = blob(cfg)
            if cfg['digest'] != CONFIG or any(config.get(k) != v for k, v in PLATFORM.items()):
                raise ValueError('config/platform mismatch')
            return dict(scope='offline transport preflight only', archive_sha256=ARCHIVE,
                        index=INDEX, manifest=target['digest'], config=CONFIG, platform=PLATFORM)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(inspect(args.archive), sort_keys=True))
    except (ValueError, OSError, KeyError, tarfile.TarError) as err:
        print(str(err), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
