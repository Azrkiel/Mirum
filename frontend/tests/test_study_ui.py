from types import SimpleNamespace
from study_ui import consume


def test_approval_consumed_before_io_and_expiry_never_switches_provider():
    account = SimpleNamespace(binding='binding', model='model')
    def claimed(): return {'study_review':{'binding':'binding','model':'model','attempt':'id'}}
    state = claimed()
    assert consume(state,'chatgpt',account)[1] == 'ok'
    assert consume(state,'chatgpt',account) == (None,'absent')
    for provider, current in [('gemini',account),('chatgpt',None),('chatgpt',SimpleNamespace(binding='new',model='model')),('chatgpt',SimpleNamespace(binding='binding', model='other'))]:
        state = claimed()
        assert consume(state,provider,current)[1] == 'session_changed'
        assert not state
