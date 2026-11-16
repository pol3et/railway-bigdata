from tests.engine.K.test_catalogue_service import catalogue
import asyncio
import pytest
from tests.engine.BT.test_turn import turn
from tests.engine.RL.support import LocalPorts
from .fixtures import ScriptedLookup, cell


@pytest.mark.parametrize('geo,period,status', [('AT','2014','completed'),('HU','2011-Q4','completed'),('AT','2010-Q1','refused'),('HU','2023','refused')])
def test_turn_native(db,ctx,runtime_db,geo,period,status):
    model=ScriptedLookup(geo=geo,period=period)
    events,ports=asyncio.run(turn(runtime_db,ctx,f'{geo} rail passenger kilometres {period}',model))
    assert events[-1]['data']['status']==status,events[-1]
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert len(answer['widget_refs'])==1
    if status=='completed':
        assert answer['answer_type']=='key_number' and len(answer['claims'])==1
        assert answer['claims'][0]['relation']=='observed'
        assert model.calls==3
    else:
        assert answer['claims']==[] and answer['answer_type']=='refusal'
        assert model.calls==1
        assert events[-1]['data']['finish_reason'].startswith('LOOKUP_')
        assert any('Try:' in item['detail'] for item in answer['coverage'])
    assert 'analyze' not in [r[0] for r in db.execute('SELECT tool_name FROM conv.tool_call').fetchall()]


@pytest.mark.parametrize('reason', ['suppressed','not_observed','not_applicable','not_covered','not_yet_published','outside_span','not_known_at_date','source_failed','undefined_calculation','undefined_precision','below_coverage_floor','incomplete_period','partial'])
def test_turn_local_refusals(request,reason):
    # Synthetic value mutation at the resolved result boundary exercises host finalization.
    class Synthetic(LocalPorts):
        def result(self,context,handle):
            result=super().result(context,handle)
            if result['kind']=='stats_query':
                row=result['data'][0]
                row['cells']['value']=cell('4',flags=['partial']) if reason=='partial' else cell(None,reason=reason)
                row['values']['value']=row['cells']['value']['value']
            return result
    # Null widget rows must come from persisted rows, so use the pure scope suite for
    # all non-publisher null variants; this turn exercises a non-null partial before mutation.
    if reason != 'partial':
        from railway_engine.runtime.loop.statistics_scope import check_results
        from .fixtures import scoped
        scope,result=scoped(cell(None,reason=reason))
        assert check_results(scope,result,None).finish_reason=='LOOKUP_'+reason.upper()
        return
    db=request.getfixturevalue('db');ctx=request.getfixturevalue('ctx');runtime_db=request.getfixturevalue('runtime_db')
    model=ScriptedLookup()
    events,_=asyncio.run(turn(runtime_db,ctx,'AT rail passenger kilometres 2014',model,Synthetic))
    assert events[-1]['data']['finish_reason']=='LOOKUP_PARTIAL_VALUE',events[-1]
    assert not any(e['type']=='data-widget' for e in events)
    assert model.calls==1


@pytest.mark.parametrize('failure,reason', [('provider','MODEL_UNAVAILABLE'),('usage','USAGE_UNKNOWN'),('malformed','INVALID_MODEL_OUTPUT'),('scope','REQUEST_SCOPE_MISMATCH'),('binding','REQUEST_SCOPE_MISMATCH')])
def test_turn_provider_and_attacks(db,ctx,runtime_db,failure,reason):
    model=ScriptedLookup(failure=failure)
    events,_=asyncio.run(turn(runtime_db,ctx,'AT rail passenger kilometres 2014',model))
    assert events[-1]['data']['finish_reason']==reason
    assert not any(e['type']=='data-widget' for e in events)
    if failure in ('usage','provider'): assert events[-1]['data']['spend_micros'] is None


def test_turn_partial_stops_before_second_model_call(monkeypatch, catalogue):
    """Host-only test; SQL-backed turn tests above remain mandatory."""
    import time
    from uuid import uuid4
    from railway_engine.runtime.loop import service
    from .fixtures import scoped
    scope,result=scoped(cell('4',flags=['partial']))
    result['render_tables']['captures']=[]
    monkeypatch.setattr(service,'resolve_request',lambda *a,**k:scope)
    monkeypatch.setattr(service,'bind_scope',lambda *a,**k:scope)
    class Ports:
        manifest_handle=scope.manifest_handle
        calls=0
        def check(self,*a):pass
        async def record(self,ctx,*a):return ctx
        async def catalogue(self,ctx):return catalogue.snapshot
        async def freeze(self,ctx):return dict(catalogue=catalogue.snapshot,observations=[{}])
        async def complete(self,*a):
            self.calls+=1
            assert self.calls==1, 'Partial native value must finish locally'
            return dict(tool_call=dict(name='stats_query',arguments=result['render_tables']['query_ref']['arguments'],call_id='one'),cost={'settled':0})
        async def tool(self,*a):return dict(ok=True,handle=result['handle']),{}
        def result(self,*a):return result
    p=Ports();cancel=asyncio.Event()
    ctx=dict(workspace_id=str(uuid4()),user_id=str(uuid4()),conversation_id=str(uuid4()),agent_run_id=str(uuid4()),
        task_id=str(uuid4()),turn_id=str(uuid4()),tool_call_id=None,idempotency_key=str(uuid4()),origin='chat',base_version=None,
        task=None,source_asof='2026-11-16T00:00:00Z',system_asof='2026-11-16T00:00:00Z')
    request=dict(conversation_id=ctx['conversation_id'],client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='AT passenger km 2014'),selection=[],answer_to=None,report_id=None)
    async def run():return [e async for e in service.Loop(p).run(ctx['workspace_id'],ctx['conversation_id'],request,context=ctx,cancel=cancel,deadline=time.monotonic()+45)]
    events=asyncio.run(run())
    assert events[-1]['data']['finish_reason']=='LOOKUP_PARTIAL_VALUE',events[-1]
    assert p.calls==1


@pytest.mark.parametrize('boundary', ['cancel','timeout'])
def test_turn_stops_before_widget_commit(db,ctx,runtime_db,boundary):
    import time
    class Stopped(LocalPorts):
        async def tool(self,name,args,context):
            if name=='render_widget':
                if boundary=='cancel':self.cancel.set()
                else:self.deadline=time.monotonic()-1
            return await super().tool(name,args,context)
    events,_=asyncio.run(turn(runtime_db,ctx,'AT rail passenger kilometres 2014',ScriptedLookup(),Stopped))
    assert events[-1]['data']['finish_reason']==('CANCELLED' if boundary=='cancel' else 'TIMEOUT')
    assert not any(e['type']=='data-widget' for e in events)
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==0
