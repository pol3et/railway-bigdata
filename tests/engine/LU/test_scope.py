from copy import deepcopy
import pytest
from railway_engine.runtime.loop.statistics_scope import admit_call, check_results, coverage_gaps
from railway_engine.runtime.routing.statistics import ScopeError
from railway_engine.runtime.routing.checks import validate_answer, derived_title
from .fixtures import scoped, draft, cell, uid


def test_scope_admission():
    scope, result = scoped()
    admit_call(scope,'stats_query',result['render_tables']['query_ref']['arguments'],source_handle=None)
    admit_call(scope,'render_widget',dict(handle=result['handle'],preset='key_number',title=None),source_handle=result['handle'])
    with pytest.raises(ScopeError):
        admit_call(scope,'analyze',dict(handle=result['handle'],recipe='lookup',from_period='2014',to_period='2014',per=['geo'],left_row_id=None,right_row_id=None,base_period=None),source_handle=result['handle'])
    with pytest.raises(ScopeError):
        admit_call(scope,'render_widget',dict(handle=result['handle'],preset='line',title=None),source_handle=result['handle'])


@pytest.mark.parametrize('reason', ['suppressed','not_observed','not_applicable','not_covered','not_yet_published','outside_span','not_known_at_date','source_failed','undefined_calculation','undefined_precision','below_coverage_floor','incomplete_period'])
def test_scope_missing(reason):
    scope, result = scoped(cell(None,reason=reason))
    checked=check_results(scope,result,None)
    assert checked.status=='refused' and checked.finish_reason=='LOOKUP_'+reason.upper()
    assert checked.missing_cells == (('AT','2014',reason),)
    assert reason in checked.coverage[0]['detail']
    if reason in ('suppressed','not_applicable'): assert not coverage_gaps(checked)


def test_scope_partial_and_zero():
    scope, result = scoped(cell('4', flags=['partial']))
    assert check_results(scope,result,None).finish_reason=='LOOKUP_PARTIAL_VALUE'
    scope,result=scoped('0')
    assert check_results(scope,result,None).status=='completed'


@pytest.mark.parametrize('damage',['country','period','unit','binding','manifest','lineage','duplicate','empty','float'])
def test_scope_attacked_result(damage):
    scope,result=scoped()
    if damage=='country':result['data'][0]['values']['geo']='HU'
    if damage=='period':result['data'][0]['values']['period']='2013'
    if damage=='unit':result['render_tables']['binding']['unit']='other'
    if damage=='binding':result['render_tables']['binding']['binding_version_id']='other'
    if damage=='manifest':result['render_tables']['manifest_handle']='other'
    if damage=='lineage':result['render_tables']['row_lineage']={}
    if damage=='duplicate':result['data'].append(deepcopy(result['data'][0]))
    if damage=='empty':result['data']=[]
    if damage=='float':result['data'][0]['values']['value']=result['data'][0]['cells']['value']['value']=123.45
    with pytest.raises(ScopeError):check_results(scope,result,None)


def test_scope_observed_answer_and_status():
    scope,result=scoped(cell('123.450','provisional',flags=['break']))
    widgets=[dict(widget_id=uid('widget'),version=1)]
    answer=validate_answer(draft(result,widgets),lambda h:result,manifest_handle=scope.manifest_handle,widgets=widgets,scope=scope,source=result,analysis=None)
    assert answer['status']=='completed' and answer['claims'][0]['relation']=='observed'
    assert '123.450' in answer['claims'][0]['text']
    assert 'provisional' in answer['claims'][0]['text'] and 'break' in answer['claims'][0]['text']
    assert derived_title(result).endswith(', 2014') and derived_title(result, legacy=True).endswith('(2014)')


@pytest.mark.parametrize('damage',['extra','omitted','duplicate','wrong_value','relation','handle','evidence','stale'])
def test_scope_claim_completeness(damage):
    scope,result=scoped(); widgets=[dict(widget_id=uid('widget'),version=1)]
    answer=draft(result,widgets); resolved=deepcopy(result)
    if damage in ('extra','duplicate'):
        answer['claims'].append(deepcopy(answer['claims'][0]))
        if damage=='extra':answer['claims'][-1]['id']='extra'
    if damage=='omitted':answer['claims']=[]
    if damage=='wrong_value':answer['claims'][0]['text']='AT was 999.'
    if damage=='relation':answer['claims'][0]['relation']='derived'
    if damage=='handle':answer['claims'][0]['value_refs'][0]['handle']='h_foreign'
    if damage=='evidence':answer['claims'][0]['evidence_ids']=[]
    if damage=='stale':resolved['data'][0]['values']['value']='999'
    with pytest.raises(ValueError):
        validate_answer(answer,lambda h:resolved,manifest_handle=scope.manifest_handle,widgets=widgets,scope=scope,source=result,analysis=None)


@pytest.mark.parametrize('probe,geo,period,value,status', [
    ('U01','AT','2014','123.450','completed'),
    ('U02','HU','2023-Q2','98.70','completed'),
    ('U03','AT','2014','13','completed'),
    ('U04','AT','2014','0','completed'),
    ('U05','AT','2014',cell('5','estimated_publisher',flags=['break']),'completed'),
    ('U06','AT','2014',cell(None,reason='suppressed'),'refused'),
    ('U07','AT','2014',cell(None,reason='not_observed'),'refused'),
    ('U08','AT','2014',cell(None,reason='not_applicable'),'refused'),
])
def test_scope_exposed_development_probes(probe,geo,period,value,status):
    scope,result=scoped(value,geo=geo,period=period)
    assert check_results(scope,result,None).status==status
    if status=='completed':
        widgets=[dict(widget_id=uid(probe),version=1)]
        answer=validate_answer(draft(result,widgets),lambda h:result,manifest_handle=scope.manifest_handle,widgets=widgets,scope=scope,source=result,analysis=None)
        assert answer['claims'][0]['value_refs'][0]['row_id']==result['data'][0]['row_id']
        assert result['data'][0]['values']['value'] in answer['claims'][0]['text']
