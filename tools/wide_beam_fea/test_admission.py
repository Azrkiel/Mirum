"""Real adapter settings, not values copied from the case's own metadata."""
import copy
import json
from math import inf, nextafter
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


@pytest.mark.parametrize('adapter', ['primary', 'reference'])
@pytest.mark.parametrize('setting,changed,field,expected,actual,unit', [
    ('FORCE', 0.05, 'load.resultant_n', [0.0, 0.0, 50.0], [0.0, 0.0, 0.05], 'N'),
    ('MODULUS', 70, 'material.youngs_modulus_mpa', 70000, 70, 'MPa'),
    ('POISSON', 0.25, 'material.poisson_ratio', 0.3, 0.25, '1'),
])
def test_worker_refuses_a_live_solver_setting_change(monkeypatch, adapter, setting, changed, field,
                                                     expected, actual, unit):
    import asyncio
    from engineering.program.adapters import _wide_beam_worker as worker, wide_beam as controller
    from tools.wide_beam_fea import replay

    case = controller.load_reviewed_case()
    monkeypatch.setattr({'primary': primary, 'reference': reference}[adapter], setting, changed)
    monkeypatch.setattr(replay, 'runtime', lambda: {'platform': 'runtime test double'})
    calls = []

    async def dispatch(_ctx, stage, request):
        calls.append(stage)
        assert stage == 'settings'
        return worker.settings(request)

    monkeypatch.setattr(controller, '_worker', dispatch)
    result = asyncio.run(controller.probe_wide_beam_settings(case))
    assert calls == ['settings']
    assert result['outcome'] == 'settings_mismatch'
    consumed, *others = result['settings_check']['mismatches']
    assert consumed == {
        'field': f'{adapter}.{field}', 'reviewed': expected, 'effective': actual, 'unit': unit, 'agrees': False,
    }
    # A wrong force or modulus also stops the coarse solve of that path; a small Poisson change does not.
    if setting == 'POISSON':
        assert others == []
    else:
        stopped, = others
        assert stopped.pop('effective').startswith('NumericalError: ')
        assert stopped == {'field': 'applied', 'reviewed': 'coarse solve completed', 'unit': None, 'agrees': False}


def test_worker_probes_both_sides_at_each_exact_decision_boundary(monkeypatch):
    from engineering.program.adapters import _wide_beam_worker as worker
    from tools.wide_beam_fea import replay

    points = []
    verdict = model.verdict

    def record(displacement, allowance):
        points.append(displacement)
        return verdict(displacement, allowance)

    monkeypatch.setattr(model, 'verdict', record)
    result = worker._probe(model, replay, {'limit_mm': 0.5, 'allowance_floor_mm': 0.001,
                                          'length_mm': 100, 'width_mm': 20})
    lower, upper = 0.5 - 0.001, 0.5 + 0.001
    assert points == [nextafter(lower, -inf), lower, nextafter(lower, inf),
                      nextafter(upper, -inf), upper, nextafter(upper, inf)]
    assert list(result['comparator'].values()) == ['pass', 'inconclusive', 'inconclusive',
                                                  'inconclusive', 'inconclusive', 'fail']
    for point, boundary in zip(points, [lower] * 3 + [upper] * 3):
        assert f'{point:.6f}' == f'{boundary:.6f}'
