import os
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples, load

load()


def test_planform(tmp_path):
    import m0
    built = m0.construct(Path(os.environ['MIRUM_MORPHEUS_BIN']))
    step = tmp_path / 'wing.step'
    step.write_bytes(built.step)
    assert m0.measure(step) == {'span': 1.1, 'root_chord': 0.15, 'taper': 0.6}

@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    import m0
    folder = tmp_path_factory.mktemp('study') / 'run'
    pin = m0.produce(folder, Path(os.environ['MIRUM_MORPHEUS_BIN']))
    return folder, pin


def test_real_glider(baseline):
    import m0
    record = m0.read(*baseline)
    assert record['report']['data']['glide_distance_m'] == pytest.approx(115.4, abs=0.05)
    assert len(record['report']['checks']) == 14
    assert record['report']['passed'] is True

@pytest.mark.parametrize('reason', ['units', 'missing_field', 'stale_geometry', 'frame', 'design', 'report', 'runtime', 'record_digest'])
def test_rejections(baseline, tmp_path, reason):
    import m0
    folder, pin = baseline
    record = m0.read(folder, pin)
    step = (folder / 'wing.step').read_bytes()
    if reason == 'units':
        record['units']['geometry'] = 'm'
    elif reason == 'missing_field':
        del record['design']
    elif reason == 'stale_geometry':
        step += b' '
    elif reason == 'frame':
        record['frame'] = 'reversed'
    elif reason == 'design':
        record['design']['parameters']['wing']['span'] = 1.2
    elif reason == 'report':
        record['report']['checks'] = []
    elif reason == 'runtime':
        record['runtime']['sources']['uyan'] = '0' * 40
    else:
        record['report']['data']['glide_distance_m'] += 1
    payload = m0.encode(record)
    (tmp_path / 'wing.step').write_bytes(step)
    (tmp_path / 'record.json').write_bytes(payload)
    with pytest.raises(ValueError, match='^' + reason + '$'):
        m0.read(tmp_path, pin if reason == 'record_digest' else m0.digest(payload))


@settings(max_examples=examples(200))
@given(st.text(max_size=30).filter(lambda unit: unit != 'mm'))
def test_only_mm(unit):
    import m0
    with pytest.raises(ValueError, match='^units$'):
        m0.check_units(m0.UNITS | {'geometry': unit})

def test_evidence(baseline):
    import m0
    folder, pin = baseline
    assert m0.controls(folder, pin) == {
        'wrong_units': 'units', 'missing_design': 'missing_field', 'changed_step': 'stale_geometry'}
    with pytest.raises(FileExistsError):
        m0.produce(folder, Path(os.environ['MIRUM_MORPHEUS_BIN']))
    assert m0.read(folder, pin)['measured']['span'] == 1.1

def test_runtime_refuses_unregistered_build(tmp_path):
    import m0
    with pytest.raises(ValueError, match='^binary_pin$'):
        m0.runtime(Path(__file__))


def test_frozen_runtime():
    import m0
    import json
    lock = json.loads((m0.HERE / 'runtime.json').read_bytes())
    assert m0.runtime(Path(os.environ['MIRUM_MORPHEUS_BIN']))['packages'] == lock['packages']
