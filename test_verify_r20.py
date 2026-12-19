import json
import os
from pathlib import Path
import shutil
import pytest
from verify_r20 import verify, digest, manifest


@pytest.fixture
def bundle(tmp_path):
    p = tmp_path / 'evidence'
    shutil.copytree(Path(os.environ['R20_EVIDENCE']), p)
    return p


def test_original(bundle):
    verify(bundle, digest(bundle / 'SHA256SUMS'))


@pytest.mark.parametrize('name,reason', [
    ('02-weak.accepted.step', 'head'), ('04-borderline.receipt.json', 'receipt'),
    ('native.json', 'lock'), ('controls.json', 'controls'), ('study.json', 'study'),
    ('clauses.json', 'clauses'), ('review.json', 'review'), ('source.json', 'source')])
def test_resealed_mutation(bundle, name, reason):
    p = bundle / name
    if name.endswith('.step'):
        shutil.copyfile(bundle / '03-stock-repair.accepted.step', p)
    else:
        data = json.loads(p.read_bytes())
        if name == 'native.json': data['slots'][-1]['lock'] = '0' * 64
        elif name == 'controls.json': data[0]['record']['source_commit'] = '0' * 40
        elif name == 'study.json': data['passed'][0] = data['passed'][1]
        elif name == 'review.json': data['verdict']['security_concerns'] = ['open']
        elif name == 'clauses.json': data[0] = data[1]
        elif name == 'source.json': data.pop(next(iter(data)))
        else: data['measurement']['displacement_mm'] = 0
        p.write_text(json.dumps(data), encoding='utf8')
    (bundle / 'SHA256SUMS').write_bytes(manifest(bundle))
    with pytest.raises(ValueError, match=reason):
        verify(bundle, digest(bundle / 'SHA256SUMS'))


@pytest.mark.parametrize('name', ['native.json', 'controls.json'])
def test_boolean_exit_is_not_success(bundle, name):
    path = bundle / name
    data = json.loads(path.read_bytes())
    record = data if name == 'native.json' else data[0]
    record['exit'] = False
    path.write_text(json.dumps(data), encoding='utf8')
    (bundle / 'SHA256SUMS').write_bytes(manifest(bundle))
    with pytest.raises(ValueError, match='native runtime|controls'):
        verify(bundle, digest(bundle / 'SHA256SUMS'))


def test_untrusted_manifest(bundle):
    with pytest.raises(ValueError, match='pin'):
        verify(bundle, '0' * 64)
