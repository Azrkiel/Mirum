import json
from pathlib import Path
import pytest
from verify_public import check

ROOT = Path(__file__).resolve().parent


def test_actual():
    check(ROOT, ROOT.parent / 'source')


@pytest.mark.parametrize('kind', ['native', 'test', 'citation'])
def test_changes(kind, tmp_path):
    import shutil
    for name in ['evidence', 'native', 'public-regression.json', 'clause-addendum.json']:
        p = ROOT / name
        if p.is_dir():
            shutil.copytree(p, tmp_path / name)
        else:
            shutil.copyfile(p, tmp_path / name)
    target = tmp_path / {'native': 'native/native.json', 'test': 'public-regression.json', 'citation': 'clause-addendum.json'}[kind]
    obj = json.loads(target.read_bytes())
    if kind == 'native':
        obj['commit'] = '0' * 40
    elif kind == 'test':
        obj['study']['passed'].pop()
    else:
        obj['items']['B16.05']['line'] = -1
    target.write_text(json.dumps(obj), encoding='utf8')
    with pytest.raises(ValueError, match=kind):
        check(tmp_path, ROOT.parent / 'source')
