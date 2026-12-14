"""Native display is written from checked cells; missing/partial never become numbers."""
from copy import deepcopy
import pytest
from railway_engine.runtime.loop.publication import answer_projection
from railway_engine.api.stream.display import resolve_display
from railway_engine.runtime.routing.checks import derived_title
from .fixtures import scoped,cell,uid

REASON_LABELS = {
    'suppressed': 'withheld (suppressed)',
    'not_observed': 'not observed in the held data',
    'not_applicable': 'marked not applicable',
    'not_covered': "outside the source's coverage",
    'not_yet_published': 'not yet been published',
    'outside_span': 'outside the available period span',
    'not_known_at_date': 'not known at the selected date',
    'source_failed': 'could not be read',
    'undefined_calculation': 'could not be calculated from the available inputs',
    'undefined_precision': 'undefined calculation precision',
    'below_coverage_floor': 'do not meet the required coverage',
    'incomplete_period': 'cover incomplete publisher periods',
}


@pytest.mark.parametrize('reason',['suppressed','not_observed','not_applicable','not_covered','not_yet_published',
    'outside_span','not_known_at_date','source_failed','undefined_calculation','undefined_precision','below_coverage_floor','incomplete_period'])
def test_scope_missing(reason):
    plan,result=scoped(cell(None,reason=reason))
    answer,_=answer_projection(plan,[result],[],status='partial')
    assert not answer['claims']
    assert any(REASON_LABELS[reason] in item['detail'] and item['gap']['missing_reason'] == reason
               for item in answer['coverage'])
    assert result['data'][0]['cells']['value']['value'] is None


def test_scope_partial_and_zero():
    plan,result=scoped(cell('4',flags=['partial']))
    assert not answer_projection(plan,[result],[],status='partial')[0]['claims']
    plan,result=scoped('0')
    answer,_=answer_projection(plan,[result],[],status='completed')
    assert len(answer['claims'])==1 and 'was 0 units' in answer['claims'][0]['text']


def test_scope_observed_answer_and_status():
    plan,result=scoped(cell('123.450','provisional',flags=['break']))
    widgets=[dict(widget_id=uid('widget'),version=1)]
    answer,_=answer_projection(plan,[result],widgets,status='completed')
    assert answer['status']=='completed' and answer['claims'][0]['relation']=='observed'
    assert '123.450' in answer['claims'][0]['text'] and 'provisional' in answer['claims'][0]['text'] and 'break' in answer['claims'][0]['text']
    assert derived_title(result).endswith(', 2014') and derived_title(result,legacy=True).endswith('(2014)')


@pytest.mark.parametrize('damage',['wrong_value','relation','handle','evidence','stale','extra_claim_field'])
def test_scope_claim_binding(damage):
    plan,result=scoped();answer,_=answer_projection(plan,[result],[],status='completed')
    if damage=='wrong_value':answer['claims'][0]['text']='AT was 999.'
    if damage=='relation':answer['claims'][0]['quote_refs']=[{}]
    if damage=='handle':answer['claims'][0]['value_refs'][0]['handle']='foreign'
    if damage=='evidence':answer['claims'][0]['evidence_ids']=[]
    if damage=='stale':result['data'][0]['values']['value']='999'
    if damage=='extra_claim_field':
        from railway_engine.ask.wire import decode_plan_call
        with pytest.raises(ValueError):decode_plan_call('final_answer',answer)
        return
    def resolve(handle):
        if handle!=result['handle']:raise ValueError('Foreign handle')
        return result
    with pytest.raises((ValueError,KeyError)):resolve_display(answer,resolve)


@pytest.mark.parametrize('probe,geo,period,value,status',[
    ('U01','AT','2014','123.450','completed'),('U02','HU','2023-Q2','98.70','completed'),
    ('U03','AT','2014','13','completed'),('U04','AT','2014','0','completed'),
    ('U05','AT','2014',cell('5','estimated_publisher',flags=['break']),'completed'),
    ('U06','AT','2014',cell(None,reason='suppressed'),'partial'),
    ('U07','AT','2014',cell(None,reason='not_observed'),'partial'),
    ('U08','AT','2014',cell(None,reason='not_applicable'),'partial')])
def test_scope_exposed_development_probes(probe,geo,period,value,status):
    plan,result=scoped(value,geo=geo,period=period)
    answer,_=answer_projection(plan,[result],[],status=status)
    if status=='completed':
        assert answer['claims'][0]['value_refs'][0]['row_id']==result['data'][0]['row_id']
        assert result['data'][0]['values']['value'] in answer['claims'][0]['text']
    else:assert not answer['claims'] and answer['coverage']
