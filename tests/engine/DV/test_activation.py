import asyncio
from copy import deepcopy
import pytest
from railway_engine.api.stream.store import Store


@pytest.mark.parametrize('document_db',[None,'unsorted'],indirect=True)
def test_saved_inspector_discovers_only_checked_targets(document_db):
    x=document_db
    x.cite()
    s=Store(x.db.info.dsn,x.db.info.dsn,x.scope['workspace_id'],x.scope['user_id'])
    def call(*args,**kwargs):
        with x.db.transaction(): return x.call(*args)
    s.call=call
    s.read=lambda run:x.call('stream_read',x.scope,run,0)
    inspected=s.inspect(x.target['run_id'],x.target['evidence_id'])
    assert inspected['captures']==[]
    assert inspected['documents'][0]['target']==x.target
    assert inspected['documents'][0]['resolution']['quote_exact']==x.window['text']
    lineage=s.document_lineage(x.target)
    assert lineage['manifest_handle'].startswith('h_')
    assert lineage['target']==x.target


def test_shared_display_accepts_checked_quotes_rejects_changed_text(document_db):
    from railway_engine.api.stream.display import resolve_document_display
    x=document_db
    ref=dict(ref='q1',passage_id=x.target['passage_id'],start=0,end=x.target['end'])
    answer=dict(status='completed',reason=None,answer_type='passage',claims=[dict(id='c1',text=x.window['text'],relation='quoted',
        evidence_ids=[x.target['evidence_id']],value_refs=[],quote_refs=[ref],corroborated_by=[],independence=None)],
        verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])
    reads={x.target['read_handle']:x.window}
    async def quote(pid,lo,hi,*,read_handles):
        return dict(passage_id=pid,start=lo,end=hi,text=x.window['text'][lo:hi],evidence_ids=[x.target['evidence_id']],offset_unit='unicode_code_point')
    assert resolve_document_display(answer,quote,reads)['claims'][0]['segments'][0]['text']==x.window['text']
    answer['claims'][0]['text']='Changed source text'
    with pytest.raises(ValueError):resolve_document_display(answer,quote,reads)
