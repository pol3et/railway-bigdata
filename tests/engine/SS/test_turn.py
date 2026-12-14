"""Typed scope fails before persistence; text itself is always model input."""
import asyncio
from threading import Event
import time
from uuid import uuid4
import pytest
from psycopg.pq import TransactionStatus
from railway_engine.ask.compile import CompileError
from railway_engine.runtime.loop.ports import Ports,TurnFailure
from .fixtures import QUESTION,expiry,ask_value,freeze_planned,policy,trusted,question_for


@pytest.mark.parametrize('damage',['unknown','negation','oversized'])
def test_invalid_scope_never_enters_global_admission(db,ctx,damage):
    value=ask_value()
    if damage=='unknown':value['geos'][0]['id']='Atlantis'
    if damage=='negation':value['geos'][0]={'id':'AU','from':{'heard':'not Hungary'}}
    if damage=='oversized':value['period'].update({'from':'1800','to':'2026'})
    with pytest.raises((CompileError,ValueError)):
        freeze_planned(db,ctx,value)
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0
    assert db.info.transaction_status==TransactionStatus.IDLE


def test_cancelled_before_collection_rolls_back(db,ctx):
    cancel=Event();cancel.set()
    with pytest.raises(TimeoutError):freeze_planned(db,ctx,cancel=cancel)
    assert db.info.transaction_status==TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0


def test_scope_failure_rolls_back_before_persistence(db,ctx):
    value=ask_value();value['measures'][0]['metric']='invented'
    with pytest.raises(CompileError):freeze_planned(db,ctx,value)
    assert db.info.transaction_status==TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0


def test_normal_chart_and_partial_endpoint(db,ctx):
    from railway_engine.api.stream.store import Store
    from tests.engine.RL.test_planner_runtime import run_request,text_request,plan_calls
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Scoped turn'))
    # The provider supplies a typed interpretation; source and numeric work are real.
    value=ask_value()
    events,_,_,_=asyncio.run(run_request(db,stream,text_request(boot,question_for(value)),plan_calls(value)))
    assert events[-1]['data']['status']=='completed',events
    assert any(e['type']=='data-widget' for e in events)
    assert db.info.transaction_status==TransactionStatus.IDLE


def test_database_disconnect_during_freeze_admits_nothing(db,ctx,monkeypatch):
    import psycopg
    from railway_engine.ask import runtime
    dsn=db.info.dsn;original=runtime._read_catalogue
    def disconnected(*args,**kwargs):
        db.close()
        return original(*args,**kwargs)
    monkeypatch.setattr(runtime,'_read_catalogue',disconnected)
    ports=Ports(db,db,db,None,evidence_url='',workspace_url='',cancel=Event(),deadline=time.monotonic()+45)
    with pytest.raises(TurnFailure) as error:
        asyncio.run(ports.compile_statistics(ctx,ask_value(),question=QUESTION,trusted_context=trusted(ask_value()),skill=policy()))
    assert error.value.code=='TOOL_UNAVAILABLE'
    with psycopg.connect(dsn,autocommit=True) as check:
        assert check.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0


def test_saved_followup_freezes_without_global_catalogue(db,ctx):
    from railway_engine.api.stream.store import Store
    from railway_engine.ask.wire import encode_patch
    from tests.engine.RL.test_planner_runtime import run_request,text_request,plan_calls
    from tests.engine.RL.test_explain import pin
    from db.tests.SS.test_registration import forbid_global_collectors
    from railway_engine.widgets.versions import WidgetVersions
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Scoped follow-up'))
    value=ask_value(geos=('AT',),metric='rail.freight_tonnes')
    events,live,ports,_=asyncio.run(run_request(db,stream,text_request(boot,question_for(value)),plan_calls(value)))
    assert events[-1]['data']['status']=='completed',events
    widget=next(e['data'] for e in events if e['type']=='data-widget')
    full=asyncio.run(ports.widget(live,widget['widget_id'],None))
    saved=stream.snapshot(boot['report_id'])['widgets']
    ref=next(e['data']['stored_ask_ref'] for e in events if e['type']=='data-understood')
    forbid_global_collectors(db)
    calls=plan_calls(value)[:1]+[dict(name='submit_plan',arguments=dict(ask=None,base_ref=ref,
        patch=encode_patch({'geos':[{'id':'HU','from':{'heard':'HU'}}]})))]
    events,live,_,record=asyncio.run(run_request(db,stream,text_request(boot,'and HU?',[pin(full,render_hash=full['presentation']['render_hash'])]),calls))
    terminal=events[-1]['data']
    assert terminal['status']=='awaiting_approval',events
    assert terminal['finish_reason'].lower()=='approval_required'
    proposals=db.execute('''SELECT status,request,widget_id::text,report_id::text,
        preview->>'base_version',decided_at,applied_at FROM serve.approval
        WHERE workspace_id=%s AND conversation_id=%s''',
        (live['workspace_id'],live['conversation_id'])).fetchall()
    assert len(proposals)==1
    status,request,target,report,base_version,decided,applied=proposals[0]
    assert (status,request['tool'],report,base_version,decided,applied)==(
        'pending','report_add_widget',boot['report_id'],'0',None,None)
    draft=WidgetVersions(db).read(live,target)
    assert draft['ok'] and target!=widget['widget_id']
    assert request['arguments']==dict(widget_id=target,version=draft['spec']['version'])
    assert request['context']['agent_run_id']==live['agent_run_id']
    current=WidgetVersions(db).read(live,widget['widget_id'])
    assert current['spec']['version']==full['spec']['version']
    assert current['spec']==full['spec']
    assert stream.snapshot(boot['report_id'])['widgets']==saved
    assert not any(e['type']=='data-widget' for e in events)
    assert record['pipeline']['geos']==['HU']
    assert record['ask']['measures'][0]['metric']=='rail.freight_tonnes'
    assert (record['pipeline']['period_from'],record['pipeline']['period_to'])==('2010','2014')
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest WHERE agent_run_id=%s',(live['agent_run_id'],)).fetchone()[0]>=1
