import hashlib
import pytest


def test_previous_study_database_is_rejected(tmp_path, monkeypatch):
    import shutil
    from cad_evaluations import study_binding as b
    old, new = tmp_path/'old', tmp_path/'new'
    for root in (old,new):
        pin = b.freeze(root,'m','1'*40,'sha256:'+'a'*64,300)
    shutil.copyfile(old/'ledger.db',new/'ledger.db')
    monkeypatch.setenv('MIRUM_STUDY_ROOT',str(new));monkeypatch.setenv('MIRUM_STUDY_PIN',pin)
    with pytest.raises(ValueError,match='ledger identity'): b.snapshot()


def test_two_attempts_bind_to_distinct_runs_even_with_identical_files(tmp_path, monkeypatch):
    from cad_evaluations import study_binding as b
    root = tmp_path/'study'
    pin = b.freeze(root, 'selected', '1'*40, 'sha256:'+'2'*64, 300)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    slots = b.snapshot()['slots']
    assert len(slots) == 6
    data = b'fixture'
    digest = hashlib.sha256(data).hexdigest()
    for n, slot in enumerate(slots[:2],1):
        run = str(n)*32
        args = b.claim(slot['id'], 'chatgpt', 'selected')
        a = args['attempt']
        with pytest.raises(ValueError): b.claim(slot['id'], 'chatgpt', 'selected')
        with pytest.raises(ValueError): b.dispatch(a,'gemini','selected',args['prompt'],'plan')
        b.dispatch(a,'chatgpt','selected',args['prompt'],'plan'+str(n))
        with pytest.raises(ValueError): b.dispatch(a,'chatgpt','selected',args['prompt'],'plan'+str(n))
        if n == 2:
            with pytest.raises(ValueError): b.observe(a,'1'*32,digest)
        b.observe(a,run,digest)
        with pytest.raises(ValueError): b.deliver(a,'3'*32,data)
        with pytest.raises(ValueError): b.deliver(a,run,data+b'x')
        b.deliver(a,run,data)
    report = b.snapshot()
    assert [row['run_id'] for row in report['slots'][:2]] == ['1'*32,'2'*32]
    assert [row['status'] for row in report['slots'][:2]] == ['delivered']*2
    third = b.claim(slots[2]['id'],'chatgpt','selected')['attempt']
    b.fail(third,'download_failed'); assert b.snapshot()['slots'][2]['status']=='download_failed'
