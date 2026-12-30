"""Host-side Compose contract. Do not interpolate developer credentials."""
import json
from pathlib import Path
import subprocess
import shutil

import pytest


@pytest.mark.skipif(not shutil.which('docker'), reason='host Docker Compose check')
def test_mutable_mounts_outside_product():
    root = Path(__file__).resolve().parents[2]
    command = ['docker', 'compose', '-f', 'docker-compose.yml', 'config',
               '--no-interpolate', '--no-env-resolution', '--format', 'json']
    backend = json.loads(subprocess.check_output(command, cwd=root))['services']['backend']
    for volume in backend['volumes']:
        if not volume.get('read_only'):
            assert not (volume['target'] + '/').startswith('/app/')
    for key, default in [('MIRUM_PARTS_DIR', '/tmp/mirum/parts'),
                         ('MIRUM_TELEMETRY_DIR', '/tmp/mirum/telemetry')]:
        assert backend['environment'][key] == default
