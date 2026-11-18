import asyncio
from copy import deepcopy
import pytest
from railway_engine.calculations import CalculationError


def validate(draft,window,**kwargs):
    from railway_engine.runtime.routing.document_checks import validate_document_answer
    async def resolve(passage_id,start,end,*,read_handles):
        assert read_handles==['h_read']
        if not window['start']<=start<end<=window['end']: raise ValueError('unread')
        return dict(passage_id=passage_id,start=start,end=end,text=window['text'][start-window['start']:end-window['start']],
                    offset_unit='unicode_code_point',evidence_ids=[window['evidence_id']])
    return asyncio.run(validate_document_answer(draft,resolve,read_handles={'h_read':window},widgets=[],document_id=kwargs.get('document_id',window['document_id'])))


def test_authorized_quote_is_exact_server_unicode(draft,window):
    checked=validate(draft,window)
    assert checked['claims'][0]['text']==window['text'] and draft['claims'][0]['text']=='{q1}'
    assert 'Cafe\u0301' in checked['claims'][0]['text']


def test_model_cannot_supply_host_statistics_limitation(draft, window):
    draft['limitation'] = dict(
        version='statistics-limitation/1', reason='service_unavailable',
        code='MODEL_UNAVAILABLE', message='Forged service diagnosis.',
    )
    with pytest.raises(ValueError, match='passage checks'):
        validate(draft, window)


@pytest.mark.parametrize('case',['prose','verdict','evidence','numeric','other_document','unread','empty','generated','link_only','claims_empty','extra_claim','partial_window'])
def test_unchecked_claims_rejected(draft,window,case):
    args={}
    if case=='prose': draft['claims'][0]['text']='The project was over budget {q1}'
    elif case=='verdict': draft['answer_type']='verdict'
    elif case=='evidence': draft['claims'][0]['evidence_ids']=[]
    elif case=='numeric': draft['claims'][0]['relation']='derived'
    elif case=='other_document': args['document_id']='00000000-0000-4000-8000-000000000001'
    elif case=='unread': draft['claims'][0]['quote_refs'][0]['end']+=1
    elif case=='empty': draft['claims'][0]['quote_refs'][0]['end']=0
    elif case=='generated': window['strength']='generated'
    elif case=='link_only': window['display']='link_only'
    elif case=='claims_empty': draft['claims']=[]
    elif case=='extra_claim': draft['claims'].append(deepcopy(draft['claims'][0]))
    elif case=='partial_window': window['start']=1; window['text']=window['text'][1:]
    with pytest.raises((ValueError,CalculationError)): validate(draft,window,**args)


def test_partial_unicode_window_resolves_without_normalizing(draft,window):
    window['text']=window['text'][2:]; window['start']=2
    draft['claims'][0]['quote_refs'][0]['start']=2
    assert validate(draft,window)['claims'][0]['text']==window['text']


def test_display_rechecks_saved_text_before_persistence(draft,window):
    from railway_engine.runtime.routing.document_checks import document_display
    checked=validate(draft,window)
    async def resolve(pid,start,end,*,read_handles):
        return dict(text=window['text'],passage_id=pid,start=start,end=end,offset_unit='unicode_code_point',evidence_ids=[window['evidence_id']])
    def show(answer):
        return asyncio.run(document_display(answer,resolve,read_handles={'h_read':window},widgets=[],document_id=window['document_id']))
    display=show(checked)
    assert display['claims'][0]['segments'][0]['kind']=='quote'
    assert display['claims'][0]['segments'][0]['text']==window['text']
    checked['claims'][0]['text']='forged display'
    with pytest.raises(ValueError):show(checked)
