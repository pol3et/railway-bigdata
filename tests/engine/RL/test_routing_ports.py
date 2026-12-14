import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time

import pytest

from railway_engine.models.settings import load_settings
from railway_engine.runtime.loop.ports import Ports, TurnFailure
from railway_engine.runtime.routing.model import route_schema


class Gateway:
    def __init__(self):
        self.settings=load_settings()
        self.routing_qualified=True
        self.planning_qualified=True
        self.profile=SimpleNamespace(capabilities=dict(named_tool_choice=True,tool_calling=True))
        self.calls=[]
    def complete(self,*args,**kwargs):
        self.calls.append((args,kwargs))
        return dict(tool_call=dict(name='route_decision',arguments=dict(skill_id='refusal',second_choice=None,lookups=[])),cost=dict(settled=3))


def ports():
    value=Ports(None,None,None,Gateway(),evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
    value.routing_registry_digest='a'*64
    return value


def test_route_has_router_role_independent_of_executor_limits():
    value=ports()
    tools=[dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)]
    asyncio.run(value.complete([],tools,dict(agent_run_id='run'),0,phase='route',tool_choice='route_decision'))
    args,kw=value.gateway.calls[0]
    assert args[0]=='router'
    assert kw['prompt_version']=='routing/1:'+'a'*64
    assert kw['max_output_tokens']==2048
    assert kw['tool_choice']=='route_decision'


@pytest.mark.parametrize('damage',['qualification','tool','choice','already_selected'])
def test_routing_cannot_skip_qualification_or_run_after_executor_binding(damage):
    value=ports()
    tool=dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)
    choice='route_decision'
    if damage=='qualification': value.gateway.routing_qualified=False
    if damage=='tool': tool['name']='final_answer'
    if damage=='choice': choice='required'
    if damage=='already_selected': value.skill_run=SimpleNamespace(limits=dict(model_calls=0),tools=())
    with pytest.raises(TurnFailure):
        asyncio.run(value.complete([],[tool],dict(agent_run_id='run'),0,phase='route',tool_choice=choice))
    assert value.gateway.calls==[]


@pytest.mark.parametrize('kind',['widget','point'])
def test_facts_validate_current_authorized_widget_without_exposing_content(kind):
    from railway_engine.runtime.routing.model import routing_facts
    value=ports()
    async def availability(ctx): return dict(statistics=True,documents=False)
    async def widget(ctx,ident,version):
        assert version is None
        return dict(ok=True,spec=dict(widget_id=ident,version=2,title='POISON'),presentation=dict(render_hash='b'*64))
    value.routing_availability=availability;value.widget=widget
    pin=dict(widget_id='widget',version=2,render_hash='b'*64,kind=kind,title='POISON')
    result=asyncio.run(routing_facts(value,{},dict(selection=[pin])))
    assert result.widgets==({k:pin[k] for k in ('widget_id','version','render_hash','kind')},)
    assert result.evidence==frozenset({'statistics'})
    assert result.model==frozenset({'named_tools','forced_plan'})
    assert result.network==frozenset()
    pin['version']=1
    with pytest.raises(TurnFailure,match='changed'):
        asyncio.run(routing_facts(value,{},dict(selection=[pin])))


def test_rejected_route_preserves_paid_receipt_without_provider_details():
    value=ports()
    def reject(*args,**kwargs):
        error=ValueError('private provider response')
        error.model_attempt_id='00000000-0000-0000-0000-000000000011'
        error.model_cost=dict(reserved=40,settled=7)
        raise error
    value.gateway.complete=reject
    tools=[dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)]
    with pytest.raises(TurnFailure) as caught:
        asyncio.run(value.complete([],tools,dict(agent_run_id='run'),0,phase='route',tool_choice='route_decision'))
    assert caught.value.code=='INVALID_MODEL_OUTPUT'
    assert caught.value.model_cost['settled']==7
    assert caught.value.model_attempt_id=='00000000-0000-0000-0000-000000000011'
    assert 'private' not in str(caught.value)
    assert dict(name='model_output_contract',outcome='blocked') in value.guard_receipts


def test_cancellation_joins_provider_thread_and_keeps_its_final_receipt():
    import threading
    value=ports();started=threading.Event();release=threading.Event();finished=threading.Event()
    def delayed(*args,**kwargs):
        started.set();release.wait(timeout=1);finished.set()
        return dict(attempt_id='00000000-0000-0000-0000-000000000011',cost=dict(reserved=40,settled=7))
    value.gateway.complete=delayed
    async def run():
        tools=[dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)]
        pending=asyncio.create_task(value.complete([],tools,dict(agent_run_id='run'),0,phase='route',tool_choice='route_decision'))
        assert await asyncio.to_thread(started.wait,.5)
        pending.cancel()
        asyncio.get_running_loop().call_later(.02,release.set)
        try:
            with pytest.raises(asyncio.CancelledError) as caught: await pending
            assert finished.is_set(), 'The provider thread must be joined before the turn finishes'
            assert caught.value.model_cost['settled']==7
            assert caught.value.model_attempt_id=='00000000-0000-0000-0000-000000000011'
        finally:
            release.set()
            await asyncio.to_thread(finished.wait,.5)
    asyncio.run(run())


@pytest.mark.parametrize('method,module_name,function,kwargs',[
    ('freeze','railway_engine.runtime.loop.ports','freeze',{}),
    ('freeze_explanation','railway_engine.tools.evidence.explanation_snapshot','freeze_explanation',{'subject':{}}),
    ('freeze_project','railway_engine.tools.evidence.project_snapshot','freeze_project',{'project_id':'project'}),
])
def test_cancelled_legacy_snapshot_joins_its_database_thread(monkeypatch,method,module_name,function,kwargs):
    import importlib
    import threading
    value=ports();started=threading.Event();release=threading.Event();finished=threading.Event()
    def delayed(*args,**kwargs):
        started.set();release.wait(timeout=1);finished.set()
        return 'handle'
    monkeypatch.setattr(importlib.import_module(module_name),function,delayed)
    monkeypatch.setattr('railway_engine.runtime.loop.ports.load',lambda *args:{'handle':'handle'})
    async def run():
        pending=asyncio.create_task(getattr(value,method)({},**kwargs))
        assert await asyncio.to_thread(started.wait,.5)
        pending.cancel()
        asyncio.get_running_loop().call_later(.02,release.set)
        try:
            with pytest.raises(asyncio.CancelledError):await pending
            assert finished.is_set(), 'The database thread must stop before its connection can close'
            assert value.cancel.is_set()
        finally:
            release.set()
            await asyncio.to_thread(finished.wait,.5)
    asyncio.run(run())


def test_cancelled_capability_catalogue_joins_before_connection_closes(monkeypatch):
    import threading
    from contextlib import nullcontext
    value=ports();started=threading.Event();release=threading.Event();finished=threading.Event()
    value.evidence=SimpleNamespace(transaction=nullcontext)
    monkeypatch.setattr('railway_engine.runtime.loop.ports.guard',lambda *args:None)
    def delayed(*args,**kwargs):
        started.set();release.wait(timeout=1);finished.set()
        return SimpleNamespace(snapshot={})
    monkeypatch.setattr('railway_engine.catalogue.Catalogue.from_connection',delayed)
    async def run():
        pending=asyncio.create_task(value.catalogue(dict(source_asof='fixture',system_asof='fixture')))
        assert await asyncio.to_thread(started.wait,.5)
        pending.cancel()
        asyncio.get_running_loop().call_later(.02,release.set)
        try:
            with pytest.raises(asyncio.CancelledError):await pending
            assert finished.is_set(), 'The catalogue thread must finish before its connection closes'
            assert value.cancel.is_set()
        finally:
            release.set()
            await asyncio.to_thread(finished.wait,.5)
    asyncio.run(run())


@pytest.mark.parametrize('method',['widget','select_skill','record'])
def test_cancelled_route_database_work_joins_before_connection_closes(monkeypatch,method):
    import threading
    from contextlib import nullcontext
    value=ports();started=threading.Event();release=threading.Event();finished=threading.Event()
    def delayed(*args,**kwargs):
        started.set();release.wait(timeout=1);finished.set()
        return SimpleNamespace(fetchone=lambda:[{}])
    connection=SimpleNamespace(transaction=nullcontext,execute=delayed)
    value.api=value.workspace=connection
    monkeypatch.setattr('railway_engine.runtime.loop.ports.guard',lambda *args:None)
    monkeypatch.setattr('railway_engine.runtime.loop.ports.WorkspaceTools.read',delayed)
    def record(*args,**kwargs):
        delayed();return {'id':'record'}
    monkeypatch.setattr('railway_engine.runtime.loop.ports.ServingStore.record_tool_call',record)
    async def run():
        context={'agent_run_id':'run'}
        if method=='widget':call=value.widget(context,'widget',None)
        elif method=='select_skill':call=value.select_skill(context,SimpleNamespace(record=lambda:{}))
        else:call=value.record(context,1,'route_decision',{})
        pending=asyncio.create_task(call)
        assert await asyncio.to_thread(started.wait,.5)
        pending.cancel()
        asyncio.get_running_loop().call_later(.02,release.set)
        try:
            with pytest.raises(asyncio.CancelledError):await pending
            assert finished.is_set(), 'Route database work must finish before its connection closes'
            assert value.cancel.is_set()
        finally:
            release.set()
            await asyncio.to_thread(finished.wait,.5)
    asyncio.run(run())


def test_source_isolation_is_a_named_trace_guard():
    value=ports()
    tools=[dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)]
    asyncio.run(value.complete([],tools,dict(agent_run_id='run'),0,phase='route',tool_choice='route_decision'))
    assert value.guard_receipts == [dict(name='isolation_prefix',outcome='applied')]


def test_observation_includes_guard_receipts_without_mutating_the_callers_trace():
    from railway_engine.ask.observations import ObservationSink
    value=ports();records=[]
    value.observation_sink=ObservationSink(records.append)
    value.guard_receipts=[dict(name='isolation_prefix',outcome='applied')]
    original=dict(checks=[])
    value.observe(original)
    assert original==dict(checks=[])
    assert records[0]['checks']==[dict(id='guard:isolation_prefix',passed=True,reason='applied',evidence_refs=[])]


def test_failed_guard_receipt_cannot_replace_the_original_refusal():
    value=ports();value.api=object()
    async def unavailable(*args,**kwargs):
        raise TurnFailure('TIMEOUT','No time remains to persist optional diagnostics')
    value._statistics_call=unavailable
    asyncio.run(value.record_guard({},'checked_answer','blocked'))
    assert value.guard_receipts==[dict(name='checked_answer',outcome='blocked')]
