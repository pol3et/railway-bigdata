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


def test_comparison_quotes_keep_each_document_and_exact_page(draft, window):
    from uuid import uuid4
    from railway_engine.runtime.routing.document_checks import validate_document_answer
    from railway_engine.api.stream.display import resolve_document_display
    second=deepcopy(window)
    second.update(document_id=str(uuid4()), passage_id=str(uuid4()), evidence_id=str(uuid4()))
    reads={'first':window, 'second':second}
    claim=deepcopy(draft['claims'][0])
    claim.update(id='c2', evidence_ids=[second['evidence_id']])
    claim['quote_refs'][0]['passage_id']=second['passage_id']
    draft['claims'].append(claim)
    async def resolve(pid, lo, hi, *, read_handles):
        found=next(w for w in reads.values() if w['passage_id']==pid)
        return dict(text=found['text'][lo:hi], passage_id=pid, start=lo, end=hi,
            offset_unit='unicode_code_point', evidence_ids=[found['evidence_id']])
    checked=asyncio.run(validate_document_answer(draft,resolve,read_handles=reads,widgets=[],
        document_id=[window['document_id'],second['document_id']]))
    display=resolve_document_display(checked,resolve,reads)
    assert len(display['claims'])==2
    assert [c['segments'][0]['evidence_ids'] for c in display['claims']]==[[window['evidence_id']],[second['evidence_id']]]
    with pytest.raises(ValueError):
        asyncio.run(validate_document_answer(draft,resolve,read_handles=reads,widgets=[],document_id=[window['document_id']]))


def test_display_accepts_only_the_frozen_search_notice(draft,window):
    from railway_engine.api.stream.display import resolve_document_display
    checked=validate(draft,window)
    checked['limitations']=['Searched 6 of 9 stored documents.']
    async def resolve(pid,start,end,*,read_handles):
        return dict(text=window['text'],passage_id=pid,start=start,end=end,
            offset_unit='unicode_code_point',evidence_ids=[window['evidence_id']])
    receipt=dict(searched_documents=6,total_documents=9)
    display=resolve_document_display(checked,resolve,{'h_read':window},document_selection=receipt)
    assert display['claims'][0]['segments'][0]['text']==window['text']
    for limits in (['Searched 9 of 9 stored documents.'],['unchecked prose'],[]):
        bad=deepcopy(checked);bad['limitations']=limits
        with pytest.raises(ValueError):
            resolve_document_display(bad,resolve,{'h_read':window},document_selection=receipt)
    with pytest.raises(ValueError):
        resolve_document_display(checked,resolve,{'h_read':window})


def test_full_multiline_sentence_keeps_unicode_offsets_and_exact_line_breaks(draft,window):
    text='🚆 Ein vollständiger Satz mit Kostensteigerungen\nund einer unveränderten zweiten Zeile.'
    window.update(text=text,start=37,end=37+len(text))
    window['locator']['selector']['quote']=' '*37+text
    draft['claims'][0]['quote_refs'][0].update(start=37,end=37+len(text))
    assert validate(draft,window)['claims'][0]['text']==text


@pytest.mark.parametrize('text,start,end', [
    ('X' * 23 + ' 31.12.2025 here', 25, 35),
    ('Recorded 31.12.2025 here', 9, 14),
    ('Recorded 12345 here', 10, 14),
    ('Recorded Kostensteigerungen here', 10, 27),
    ('Recorded Cafe\u0301 here', 9, 13),
])
def test_quote_must_not_clip_a_word_number_or_date(draft, window, text, start, end):
    window.update(text=text, start=0, end=len(text))
    draft['claims'][0]['quote_refs'][0].update(start=start, end=end)
    with pytest.raises(ValueError, match='token boundar'):
        validate(draft, window)


def test_whole_date_is_an_authorized_quote(draft, window):
    text='Recorded 31.12.2025 here'
    window.update(text=text, start=0, end=len(text))
    draft['claims'][0]['quote_refs'][0].update(start=9, end=19)
    assert validate(draft, window)['claims'][0]['text']=='31.12.2025'


@pytest.mark.parametrize('start,end',[(10,19),(9,14)])
def test_read_window_edges_cannot_hide_a_split_date(draft,window,start,end):
    original='Recorded 31.12.2025 here'
    window['locator']['selector']['quote']=original
    window.update(text=original[start:end],start=start,end=end,next_offset=end)
    draft['claims'][0]['quote_refs'][0].update(start=start,end=end)
    with pytest.raises(ValueError,match='token boundar'):
        validate(draft,window)


@pytest.mark.parametrize('text,start,end,refused', [
    ('Geschäftsjahr 202\n5\nSeite 1 von 366', 0, len('Geschäftsjahr 202'), True),
    ('Geschäftsjahr 2025\nSeite 1 von 366', 0, len('Geschäftsjahr 2025'), False),
    ('2025\nSeite 1', 0, 4, False),
    ('Geschäftsjahr 202\n5\nSeite 1 von 366', len('Geschäftsjahr 202\n'), len('Geschäftsjahr 202\n5'), True),
    ('Zahl 202 \n\t5', 0, len('Zahl 202'), True),
    ('Zahl 202\n.5', 0, len('Zahl 202'), False),
    ('abc\n5 Seiten', len('abc\n'), len('abc\n5'), False),
    ('Zahl 5\nSeite 1', 0, len('Zahl 5'), False),
])
def test_number_split_across_whitespace_is_not_a_quote_boundary(draft, window, text, start, end, refused):
    window.update(text=text, start=0, end=len(text))
    window['locator']['selector']['quote']=text
    draft['claims'][0]['quote_refs'][0].update(start=start, end=end)
    if refused:
        with pytest.raises(ValueError, match='token boundar'):
            validate(draft, window)
    else:
        assert validate(draft, window)['claims'][0]['text']==text[start:end]


def test_selector_reveals_digit_after_truncated_read(draft, window):
    source='Geschäftsjahr 202\n5\nSeite 1 von 366'
    end=len('Geschäftsjahr 202')
    window.update(text=source[:end], start=0, end=end, next_offset=end)
    window['locator']['selector']['quote']=source
    draft['claims'][0]['quote_refs'][0].update(start=0, end=end)
    with pytest.raises(ValueError, match='token boundar'):
        validate(draft, window)


@pytest.mark.parametrize('text,quote,refused', [
    ('Decline -46.18% here', '46.18%', True),
    ('Decline −46.18% here', '46.18%', True),
    ('Rise +46.18% here', '46.18%', True),
    ('Distance 1 234 km', '234 km', True),
    ('Distance 1\u00a0234 km', '234 km', True),
    ('Distance 1\u202f234 km', '234 km', True),
    ('Year 2025 alone', '2025', False),
    ('Rate 46.18% here', '46.18%', False),
])
def test_signed_and_grouped_numbers_are_indivisible(draft, window, text, quote, refused):
    start = text.index(quote)
    window.update(text=text, start=0, end=len(text))
    window['locator']['selector']['quote'] = text
    draft['claims'][0]['quote_refs'][0].update(start=start, end=start+len(quote))
    if refused:
        with pytest.raises(ValueError, match='token boundar'):
            validate(draft, window)
    else:
        assert validate(draft, window)['claims'][0]['text'] == quote
