import pytest
from engineering.language.semantic import compile_source
from engineering.language.diagnostics import MelError
from engineering.program import wide_beam_bridge as wb
from tests.test_wide_beam_product_stage import SOURCE

OBJECTIVE='minimum_nominal_volume_among_audited_passes'

def source(stock='7.25,8', choice='8'):
    return SOURCE.read_text().replace('thickness = 8 mm;', f'thickness = {choice} mm;\n  stock_mm = "{stock}";\n  objective = "{OBJECTIVE}";').encode()


def test_historical_case_is_read_only(monkeypatch):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    current = wb.content_from_program(compile_source(SOURCE.read_bytes()).ir)
    record = current.model_dump()
    record['specification']['case_sha256'] = '8f18af1208e73733b9c3aaf07d4b3ed83d9c959f47e368f32d935b13684e0820'
    parse = wb.WideBeamBriefContent.model_validate
    with pytest.raises(ValueError):
        parse(record)
    context = {'stored_job': True}
    archived = parse(record, context=context)
    assert archived.brief_sha256 == 'ff8cf176ab04315518a071552f74622934f13bfebda0432a9a405a44c27d9a62'
    with pytest.raises(ValueError):
        parse(record)
    record['specification']['length_mm'] = 99.0
    with pytest.raises(ValueError):
        parse(record, context=context)


def test_authorization_is_reviewed_not_a_change_in_physics(monkeypatch):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY','1')
    def brief(data):return wb.content_from_program(compile_source(data).ir)
    original=brief(SOURCE.read_bytes())
    # Receipt schema /2 is part of the reviewed case. A /1 approval cannot carry forward.
    assert original.brief_sha256 != 'ff8cf176ab04315518a071552f74622934f13bfebda0432a9a405a44c27d9a62'
    assert original.brief_sha256 == '0b2224c0b20828d64ffbcbae5aaa3d32424835e26bd88f52f79809195ee88585'
    both=brief(source());single=brief(source('8'))
    assert both.fixed_requirements_sha256==single.fixed_requirements_sha256==original.fixed_requirements_sha256
    assert len({both.brief_sha256,single.brief_sha256,original.brief_sha256})==3
    assert both.review_fields[-2:]==('specification.stock_mm','specification.objective')
    assert wb.review_summary(both)['stock_mm']==[7.25,8.0]
    assert brief(source(choice='7.25')).specification.thickness_mm==7.25
    for invalid in ('8','7.25,7.25','7.25,9','7.25,nan','7.25,8,','7.25,8.0000000000000001'):
        with pytest.raises(MelError):brief(source(invalid,'7.25'))
    with pytest.raises(MelError):brief(source().replace(OBJECTIVE.encode(),b'cheapest'))


def test_no_generic_job_read_or_cancel(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from tests.test_program_interface_parity import V1, http_headers, parity_app
    with parity_app(tmp_path,monkeypatch,'stub',strict=True) as w:
        calls=[]
        job=SimpleNamespace(capability=SimpleNamespace(id='wide_beam'),
            model_dump=lambda **kw: {'capability':{'id':'wide_beam'}})
        monkeypatch.setattr(w.service.jobs,'read',lambda key: job)
        monkeypatch.setattr(w.service.jobs,'cancel',lambda key: calls.append(key) or job)
        route=f'{V1}/jobs/'+('a'*32)
        headers=http_headers('another-client')
        responses=[w.c.get(route,headers=headers), w.c.post(route+'/cancel',headers=headers)]
        def absent(*args):
            raise KeyError('absent')
        monkeypatch.setattr(w.service.jobs, 'read', absent)
        assert responses[0].json() == responses[1].json() == w.c.get(route, headers=headers).json()
        assert not calls
        assert [x.status_code for x in responses]==[404,404]


def test_catalogue_staged_for_explicit_acknowledgement(tmp_path,monkeypatch):
    from tests.test_program_equipment_bay_native import CLIENT, stage
    from tests.test_program_interface_parity import V1, http_headers, parity_app
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY','1')
    with parity_app(tmp_path,monkeypatch,'native',strict=True) as w:
        pid=w.c.post(f'{V1}/programs',headers=http_headers(CLIENT)).json()['program_id']
        response=stage(w,pid,source(choice='7.25'))
        assert response.status_code==201,response.text
        assert response.json()['review_fields'][-2:]==['specification.stock_mm','specification.objective']
