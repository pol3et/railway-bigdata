"""An authentic quotation alone cannot establish a requested conclusion."""
from copy import deepcopy
import pytest
from .test_runtime import Ports, exercise


def test_unsupported_premise_has_explicit_limitation_and_checked_source_text(window,stored,hit,draft,search_args,monkeypatch):
    original=Ports.complete
    async def classified(self,*args):
        reply=await original(self,*args)
        if reply['tool_call']['name']=='final_answer':
            reply['tool_call']['arguments']['document_outcome']='unsupported_premise'
        return reply
    monkeypatch.setattr(Ports,'complete',classified)
    _,events=exercise(window,stored,hit,draft,search_args,'direct_final')
    assert events[-1]['data']['status']=='partial',events
    assert events[-1]['data']['finish_reason']=='DOCUMENT_UNSUPPORTED_PREMISE'
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['claims'][0]['text']==window['text']
    assert 'do not support' in ' '.join(answer['limitations'])
    from railway_engine.api.stream.display import resolve_document_display
    async def resolve(pid,start,end,*,read_handles):
        return dict(text=window['text'],passage_id=pid,start=start,end=end,offset_unit='unicode_code_point',evidence_ids=[window['evidence_id']])
    shown=resolve_document_display(answer,resolve,{'h_read':window})
    assert shown['claims'][0]['segments'][0]['text']==window['text']
    forged=deepcopy(answer);forged['limitations']=['The report proves the requested conclusion.']
    with pytest.raises(ValueError):resolve_document_display(forged,resolve,{'h_read':window})
