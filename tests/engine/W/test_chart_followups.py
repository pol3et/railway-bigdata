"""Country and period edits retain an approved bar chart and exact replay."""
import pytest
from railway_engine.runtime.routing.service import selected_chart
from railway_engine.widgets.versions import apply_patches, spec_hash
from tests.engine.TE.conftest import db, ctx
from .chart_followup_support import saved_bar, followup


def test_bar_country_addition_then_period_filter_preserves_presentation_and_values(db, ctx, monkeypatch):
    _, _, live, before, _ = saved_bar(db,ctx)
    added = followup(db,live,before,monkeypatch)
    assert selected_chart(added)['countries']==['CZ','DE']
    filtered = followup(db,live,added,monkeypatch,period=True)
    chart = selected_chart(filtered)
    assert chart['countries']==['CZ','DE'] and chart['preset']=='bar'
    assert (chart['period_from'],chart['period_to'])==('2017','2018')
    actual = {(r['values']['geo'],r['values']['period']):r['values']['value'] for r in filtered['execution']['table']}
    assert actual=={('CZ','2017'):'101',('CZ','2018'):'102',('DE','2017'):'201',('DE','2018'):'202'}
    for old,new in ((before,added),(added,filtered)):
        assert spec_hash(apply_patches(old['spec'],new['version']['operations']))==new['version']['spec_hash']
        assert spec_hash(apply_patches(new['spec'],new['version']['inverse_operations']))==old['version']['spec_hash']


@pytest.mark.parametrize('query_seconds,expected',[(16,'awaiting_approval'),(31,'refused')])
def test_chart_edit_has_time_to_propose_but_keeps_a_finite_active_budget(db,ctx,monkeypatch,query_seconds,expected):
    from types import SimpleNamespace
    from railway_engine.runtime.loop import edit
    from tests.engine.ES.fixtures import exercise, selection, terminal, head, accept_proposal
    from tests.engine.ES.plans import PLANS, op
    from tests.engine.BE.live_fixture import query_args
    from tests.engine.PA.test_chart_changes import arguments
    _,_,live,before,_=saved_bar(db,ctx)
    real_time=edit.time
    elapsed=0
    monkeypatch.setattr(edit,'time',SimpleNamespace(monotonic=lambda:real_time.monotonic()+elapsed))
    text='Add Germany for those same years.'
    monkeypatch.setitem(PLANS,text,[op('series',geos=['CZ','DE'])])
    query=query_args(['CZ','DE'])|dict(period_from='2016',period_to='2020')
    args=arguments(before['spec']['id'],'series',handle='$append',geos=['CZ','DE'])
    def query_latency(name,*_):
        nonlocal elapsed
        if name=='stats_query': elapsed=query_seconds
    result=exercise(db,live,text,selection(before),[('stats_query',query),('widget_reconfigure',args)],hook=query_latency)
    assert terminal(result)['status']==expected,result['events']
    assert head(db,live,before['spec']['id'])['spec']==before['spec']
    if expected=='refused':
        assert terminal(result)['finish_reason']=='TIMEOUT'
        assert not db.execute("SELECT 1 FROM serve.approval WHERE request->'context'->>'agent_run_id'=%s",(result['ctx']['agent_run_id'],)).fetchone()
        return
    accept_proposal(db,result)
    assert selected_chart(head(db,live,before['spec']['id']))['countries']==['CZ','DE']


def test_pinned_chart_offers_query_then_proposal_without_rediscovery_or_early_final(db,ctx,monkeypatch):
    from tests.engine.ES.fixtures import Script, FINAL
    _,_,live,before,_=saved_bar(db,ctx)
    original=Script.complete
    offered=[]
    def distracted(self,role,messages,tools,*args,**kwargs):
        names={t['name'] for t in tools};offered.append(names)
        if 'catalog_search' in names:
            name='catalog_search'
            values=dict(kind='metrics',query='',metric_id='rail.passenger_km',
                binding_id='eurostat.rail_pa_total.mio_pkm',dimension_id=None,as_of=None,limit=1,cursor=None)
        elif 'final_answer' in names:
            name,values='final_answer',FINAL
        else:
            return original(self,role,messages,tools,*args,**kwargs)
        return dict(cost={'settled':0},tool_call=dict(name=name,arguments=values,call_id='distracted'))
    monkeypatch.setattr(Script,'complete',distracted)
    changed=followup(db,live,before,monkeypatch)
    assert selected_chart(changed)['countries']==['CZ','DE']
    assert offered==[{'stats_query'},{'widget_reconfigure'}]


def test_native_query_schema_excludes_grouping_the_period_axis(db,ctx,monkeypatch):
    from copy import deepcopy
    from jsonschema import Draft202012Validator
    from tests.engine.ES.fixtures import Script
    _,_,live,before,_=saved_bar(db,ctx)
    original=Script.complete
    allowed=[]
    def grouped(self,role,messages,tools,*args,**kwargs):
        reply=original(self,role,messages,tools,*args,**kwargs)
        call=reply['tool_call']
        if call['name']=='stats_query':
            candidate=deepcopy(call['arguments']);candidate['group_by']=['geo','period']
            schema=next(t['parameters'] for t in tools if t['name']=='stats_query')
            permitted=Draft202012Validator(schema).is_valid(candidate);allowed.append(permitted)
            if permitted:call['arguments']=candidate
        return reply
    monkeypatch.setattr(Script,'complete',grouped)
    changed=followup(db,live,before,monkeypatch)
    assert selected_chart(changed)['countries']==['CZ','DE']
    assert allowed==[False]
