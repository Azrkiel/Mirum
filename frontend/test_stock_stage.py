import hashlib
import pytest


def test_verified_stage_only():
    import stock_stage as api
    source = b'fixture'
    pid, head, rid, fixed = '1'*32, '2'*32, '3'*32, 'a'*64
    revision = dict(revision_id=rid, program_id=pid, parent=head, state='staged', is_current=False,
                    source_sha256=hashlib.sha256(source).hexdigest(), fixed_requirements_sha256=fixed,
                    brief_sha256='b'*64)
    calls = []
    class Client:
        def request(self, method, path, **kw):
            calls.append((method,path))
            if method == 'POST':
                assert path == f'/programs/{pid}/revisions'
                assert kw['source']==source and kw['parent']==head and kw['guard']==fixed
                return dict(revision=dict(revision), review_fields=list(api.FIELDS))
            assert path==f'/programs/{pid}/history'
            return dict(head_revision_id=head,revisions=[dict(revision_id=head,program_id=pid,state='published',is_current=True),revision])
        def artifact(self,key,fmt,expected_sha):
            assert (key,fmt,expected_sha)==(rid,'program-source',revision['source_sha256'])
            return source
    assert api.stage_only(Client(),pid,head,fixed,source)==rid
    assert len(calls)==2


@pytest.mark.parametrize('fault,message', [
    ('head','Head changed'),('program','Inconsistent'),('source','Inconsistent'),('parent','Inconsistent'),
    ('state','Inconsistent'),('brief','Inconsistent'),('fixed','Inconsistent'),('current','Inconsistent'),
    ('bytes','Different staged source'),('duplicate','Revision count'),('missing','Revision count'),
    ('stale','Head changed'),('unpublished','Head changed'),('fields','Invalid staged'),
    ('same','Invalid revision'),('malformed','Invalid revision'),('post','transport'),('get','transport')])
def test_refuses_inconsistent_stage(fault,message):
    import stock_stage as api
    pid, head, rid, fixed = '1'*32, '2'*32, '3'*32, 'a'*64
    source = b'fixture'
    row = dict(revision_id=rid, program_id=pid, parent=head, state='staged', is_current=False,
               source_sha256=hashlib.sha256(source).hexdigest(), fixed_requirements_sha256=fixed,
               brief_sha256='b'*64)
    ids = []
    class Client:
        def request(self, method, path, **kw):
            if fault==('post' if method=='POST' else 'get'):
                raise OSError('transport')
            if method == 'POST':
                return dict(revision=dict(row,revision_id={'same':head,'malformed':'not-an-id'}.get(fault,rid)), review_fields=[] if fault=='fields' else list(api.FIELDS))
            altered = dict(row)
            key = {'program':'program_id', 'source':'source_sha256', 'parent':'parent',
                   'fixed':'fixed_requirements_sha256','state':'state', 'brief':'brief_sha256'}.get(fault)
            if key:
                altered[key]='f'*len(row[key])
            if fault=='current':
                altered['is_current']=True
            published=dict(revision_id=head,program_id=pid,state='failed' if fault=='unpublished' else 'published',is_current=fault!='stale')
            return dict(head_revision_id=rid if fault=='head' else head,
                        revisions=[published]+[altered]*{'duplicate':2,'missing':0}.get(fault,1))
        def artifact(self,*args,**kwargs):
            return b'changed' if fault=='bytes' else source
    with pytest.raises(OSError if fault in ('post','get') else ValueError,match=message):
        api.stage_only(Client(),pid,head,fixed,source,on_created=ids.append)
    assert ids==([] if fault in ('post','same','malformed') else [rid])
