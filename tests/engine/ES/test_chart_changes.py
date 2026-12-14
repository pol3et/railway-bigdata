"""Exact query grids, source lineage and consent for typed chart operations."""
from copy import deepcopy
from dataclasses import asdict, replace
import pytest

from railway_engine.approvals import apply_accepted
from railway_engine.calculations import CalculationError
from railway_engine.statistics.types import ScopeError
from railway_engine.db.serving import ServingStore
from railway_engine.runtime.routing.edit_request import resolve_edit_request
from railway_engine.runtime.loop.edit_scope import bind_edit_scope, initial_outcomes, admit_edit_call
from railway_engine.tools.evidence.snapshot import freeze
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.BE.live_fixture import query_args, expiry
from tests.engine.TF.fixtures import context, next_call
from tests.engine.ES.plans import op
from tests.engine.PA.test_chart_changes import arguments
from tests.engine.W.helpers import content


@pytest.mark.parametrize('kind,values,target', [
    ('series',dict(geos=['HU','EU27_2020']),(['EU27_2020','HU'],'2010','2014')),
    ('filter_period',dict(period_from='2011',period_to='2013'),(['AT','HU'],'2011','2013')),
    ('filter_period',dict(period_from='2011',period_to=None),(['AT','HU'],'2011','2014')),
    ('filter_period',dict(period_from=None,period_to='2012'),(['AT','HU'],'2010','2012')),
])
def test_checked_chart_source_proposes_then_accepts_with_exact_values_and_undo(db,selected,kind,values,target):
    seed,pin=selected
    ctx=context(db,seed['conversation_id'])
    slots=resolve_edit_request(dict(operations=[op(kind,**values)]),selection=[pin])
    mh=freeze(db,ctx,widget_ref={k:pin[k] for k in ('widget_id','version','render_hash')},
              chart_change=asdict(slots.operations[0]),expires_at=expiry())
    versions=WidgetVersions(db); tools=WorkspaceTools(versions,expires_at=expiry(),manifest_handle=mh)
    before=tools.read(ctx,pin['widget_id'])
    old_source=read_complete(ServingStore(db),ctx,before['spec']['sources'][0]['handle'])
    scope=bind_edit_scope(slots,widget=before,source=old_source,manifest_handle=mh)
    outcomes=initial_outcomes(scope)
    geos,first,last=target
    qa=query_args(geos)|dict(period_from=first,period_to=last)
    assert admit_edit_call(scope,outcomes,'stats_query',qa,source=None).operation_id=='1'
    ctx=next_call(db,ctx,'stats_query',2)
    query=EvidenceTools(db,manifest_handle=mh,expires_at=expiry()).call('stats_query',qa,ctx)
    assert query['ok'],query
    source=read_complete(ServingStore(db),ctx,query['handle'])
    args=arguments(pin['widget_id'],'series' if kind=='series' else 'period',handle=query['handle'],**values)
    assert admit_edit_call(scope,outcomes,'widget_reconfigure',args,source=source).operation_id=='1'
    ctx=next_call(db,ctx,'widget_reconfigure',3)|dict(base_version=1)
    result=tools.call('widget_reconfigure',args,ctx)
    assert result.get('code')=='APPROVAL_REQUIRED',result
    assert versions.read(ctx,pin['widget_id'])['spec']==before['spec']
    row=ServingStore(db)._call('serve.approval_read',ctx,result['item_id'],False)
    assert row['preview']['after_scope']==dict(series=geos,period_from=first,period_to=last)
    assert apply_accepted(db,ctx,row['id'])['code']=='APPROVAL_REQUIRED'
    ServingStore(db)._call('serve.approval_decide',ctx,row['id'],'accepted',row['preview']['sha256'])
    applied=apply_accepted(db,ctx,row['id'])
    assert applied['ok'],applied
    after=tools.read(ctx,pin['widget_id'])
    assert after['execution']['table']==source['data']
    assert all(c['citations'] for c in applied['widget']['cells'])
    undo_ctx=ctx|dict(origin='undo',agent_run_id=None,tool_call_id=None,task_id=None,turn_id=None,base_version=2,idempotency_key='undo-'+row['id'])
    restored=versions.undo(undo_ctx,pin['widget_id'],'call')
    assert restored['ok'],restored
    assert content(restored['spec'])==content(before['spec'])
    assert restored['execution']['table']==before['execution']['table']


@pytest.mark.parametrize('damage',['query','grid','duplicate','lineage','citations','definition','manifest'])
def test_replacement_source_cannot_smuggle_unrequested_or_uncited_data(db,selected,damage):
    seed,pin=selected
    before=WorkspaceTools(WidgetVersions(db)).read(seed,pin['widget_id'])
    source=read_complete(ServingStore(db),seed,before['spec']['sources'][0]['handle'])
    slots=resolve_edit_request(dict(operations=[op('series',geos=['AT','HU'])]),selection=[pin])
    scope=bind_edit_scope(slots,widget=before,source=source,manifest_handle=source['render_tables']['manifest_handle'])
    args=arguments(pin['widget_id'],'series',geos=['AT','HU'],handle=source['handle'])
    admit_edit_call(scope,initial_outcomes(scope),'widget_reconfigure',args,source=source)
    source=deepcopy(source)
    if damage=='query':source['render_tables']['query_ref']['arguments']['metric_id']='other'
    if damage=='grid':source['data'].pop()
    if damage=='duplicate':source['data'].append(deepcopy(source['data'][0]))
    if damage=='lineage':source['render_tables']['row_lineage']={}
    if damage=='citations':source['render_tables']['citations']=[]
    if damage=='definition':source['render_tables']['source_metadata']['definition_id']='other'
    if damage=='manifest':source['render_tables']['manifest_handle']='foreign'
    with pytest.raises(CalculationError):
        admit_edit_call(scope,initial_outcomes(scope),'widget_reconfigure',args,source=source)


@pytest.mark.parametrize('patch',[dict(geos=['AT']),dict(period_from='2011'),dict(preset='bar'),dict(widget_id='other')])
def test_chart_mutation_must_match_model_typed_plan(db,selected,patch):
    seed,pin=selected
    before=WorkspaceTools(WidgetVersions(db)).read(seed,pin['widget_id'])
    source=read_complete(ServingStore(db),seed,before['spec']['sources'][0]['handle'])
    slots=resolve_edit_request(dict(operations=[op('series',geos=['AT','HU'])]),selection=[pin])
    scope=bind_edit_scope(slots,widget=before,source=source,manifest_handle=source['render_tables']['manifest_handle'])
    args=arguments(pin['widget_id'],'series',geos=['AT','HU'],handle=source['handle'])|patch
    with pytest.raises((CalculationError,ScopeError)):
        admit_edit_call(scope,initial_outcomes(scope),'widget_reconfigure',args,source=source)


@pytest.mark.parametrize('cell_context', [False,True])
@pytest.mark.parametrize('kind,values,preset', [
    ('view',dict(preset='bar'),'bar'),
    ('series',dict(geos=['HU','EU27_2020']),'line'),
    ('filter_period',dict(period_from='2011',period_to='2013'),'line'),
    ('filter_period',dict(period_from='2011',period_to=None),'line'),
])
def test_language_edit_loop_dispatches_only_typed_checked_proposal(db,selected,monkeypatch,kind,values,preset,cell_context):
    from tests.engine.ES.plans import PLANS
    from tests.engine.ES.fixtures import exercise, terminal, head, accept_proposal
    seed,pin=selected;wid=pin['widget_id']
    if cell_context:
        row=head(db,seed,wid)['execution']['table'][0]
        pin=pin|dict(kind='cell',row_ids=[row['row_id']],keys={k:row['values'][k] for k in ('geo','period')},column='value')
    text='Synthetic explicit chart plan'
    monkeypatch.setitem(PLANS,text,[op(kind,**values)])
    calls=[]
    if kind!='view':
        geos=values.get('geos',['AT','HU'])
        calls.append(('stats_query',query_args(geos)|{k:values[k] for k in ('period_from','period_to') if values.get(k) is not None}))
    args=arguments(wid,{'view':'view','series':'series','filter_period':'period'}[kind],**values)
    if kind!='view':args['handle']='$append'
    calls.append(('widget_reconfigure',args))
    result=exercise(db,seed,text,[pin],calls)
    assert terminal(result)['status']=='awaiting_approval',result['events']
    assert not any(e['type']=='data-widget' for e in result['events'])
    if kind != 'view':
        sources=[e['data'] for e in result['events'] if e['type']=='data-source']
        assert sources, 'The checked query must publish its source receipts before approval'
        for source in sources:
            inspected=ServingStore(db)._call('conv.stream_inspect',seed,result['ctx']['agent_run_id'],source['evidence_id'])
            assert inspected['captures']
    assert head(db,seed,wid)['spec']['version']==1
    accept_proposal(db,result)
    after=head(db,seed,wid)
    assert after['spec']['version']==2
    assert after['spec']['view']['preset']==preset
    if kind=='series':assert {r['values']['geo'] for r in after['execution']['table']}==set(values['geos'])
    if kind=='filter_period':
        expected={str(y) for y in range(int(values.get('period_from') or '2010'),int(values.get('period_to') or '2014')+1)}
        assert {r['values']['period'] for r in after['execution']['table']}==expected


@pytest.mark.parametrize('kind,values', [
    ('series', dict(geos=['AT','HU','EU27_2020'])),
    ('filter_period', dict(period_from='2011',period_to=None)),
])
def test_chart_source_mutation_is_offered_only_after_current_task_query(db,selected,monkeypatch,kind,values):
    from tests.engine.ES.plans import PLANS
    from tests.engine.ES.fixtures import Script, exercise, terminal
    seed,pin=selected
    text='Synthetic chart source prerequisite'
    monkeypatch.setitem(PLANS,text,[op(kind,**values)])
    offered=[];complete=Script.complete
    def observed(self,role,messages,tools,*args,**kwargs):
        offered.append({tool['name'] for tool in tools})
        return complete(self,role,messages,tools,*args,**kwargs)
    monkeypatch.setattr(Script,'complete',observed)
    query=query_args(values.get('geos',['AT','HU']))
    query.update({k:values[k] for k in ('period_from','period_to') if values.get(k) is not None})
    change=arguments(pin['widget_id'],'series' if kind=='series' else 'period',handle='$append',**values)
    result=exercise(db,seed,text,[pin],[('stats_query',query),('widget_reconfigure',change)])
    assert terminal(result)['status']=='awaiting_approval',result['events']
    assert 'stats_query' in offered[0]
    assert 'widget_reconfigure' not in offered[0], 'A saved handle cannot replace a checked query from this task'
    assert 'widget_reconfigure' in offered[1]
