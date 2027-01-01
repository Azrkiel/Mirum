"""Builds ``loops.wasm`` from ``loops.rs``. Run it after every change there: ``python build.py``. Needs Rust with ``rustup target add wasm32-unknown-unknown``."""
import hashlib
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
FLAGS = ['-C', 'opt-level=3', '-C', 'lto=fat', '-C', 'panic=abort', '-C', 'strip=symbols', '-C', 'target-feature=+simd128', '--target', 'wasm32-unknown-unknown', '--crate-type', 'cdylib']


def told(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


if __name__ == '__main__':
    subprocess.run(['rustc', *FLAGS, '-o', 'loops.wasm', 'loops.rs'], cwd=HERE, check=True)
    by = subprocess.run(['rustc', '--version'], capture_output=True, text=True, check=True).stdout.strip()
    (HERE / 'loops.json').write_text(json.dumps({'source': told(HERE / 'loops.rs'), 'flags': ' '.join(FLAGS), 'built_by': by}, indent=1) + '\n', encoding='utf-8')
