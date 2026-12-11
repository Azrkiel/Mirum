"""Real adapter settings, not values copied from the case's own metadata."""
import copy
import json
from pathlib import Path
import pytest
from tools.wide_beam_fea import primary, reference, model

CASE = Path(__file__).parents[2] / 'backend/cad_evaluations/wide-beam-v1.json'

@pytest.mark.parametrize('path,value,field', [(('load','resultant_n'),[0,0,0.05],'resultant_n'),(('material','youngs_modulus_mpa'),7000,'youngs_modulus_mpa'),(('measurement','limit_mm'),0.6,'limit_mm')])
def test_refuse_changed_case_before_entry(path,value,field):
    from tools.wide_beam_fea import admission
    case=json.loads(CASE.read_bytes());case[path[0]][path[1]]=value
    with pytest.raises(admission.SettingsMismatch,match=field):admission.require_effective_case(case)

@pytest.mark.parametrize('adapter',[primary,reference])
def test_read_consumed_constants_not_a_snapshot(adapter,monkeypatch):
    from tools.wide_beam_fea import admission
    case=json.loads(CASE.read_bytes());assert admission.require_effective_case(case)['decision']['limit_mm']==0.5
    monkeypatch.setattr(adapter,'MODULUS',69000.)
    with pytest.raises(admission.SettingsMismatch,match='youngs_modulus_mpa'):admission.require_effective_case(case)
