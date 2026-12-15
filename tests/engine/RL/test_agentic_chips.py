"""The chip path consumes only authorized stored data, before any model setup."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID
import time

import pytest

from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState


REF = {'ask_id': '00000000-0000-4000-8000-000000000001', 'version': 1}
PATCH = '00000000-0000-4000-8000-000000000002'
REQUEST = dict(report_id='00000000-0000-4000-8000-000000000003', message=None,
               action=dict(kind='ask_patch', stored_ask_ref=REF, patch_ref=PATCH))


def fake(monkeypatch, *, failure=None, recovery=False):
    from railway_engine.runtime.loop import chips
    record = dict(ask={'geos': ['AT']}, compile_context=dict(question='original words', trusted_context={'AT': ['Austria']}),
        offers=[dict(patch_id=PATCH, validation='needs_question' if recovery else 'compiled',
                     proof=[dict(patch={'geos': ['HU']})], patch={'geos': []})])
    calls=[]

    class Store:
        def __init__(self, db): assert db == 'api'
        def load(self, ref, caller):
            calls.append(('load', ref, caller.report_id))
            return deepcopy(failure or record)
        def apply_patch(self, ref, patch, caller):
            calls.append(('apply', ref, patch))
            return {'geos': [] if recovery else ['HU']}
    monkeypatch.setattr(chips, 'AskStore', Store)
    raw=SimpleNamespace(api='api', check=lambda reserve=0: None)
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    return chips, BudgetedPorts(raw,turn), turn, calls


def test_chip_loads_original_compile_context_without_model(monkeypatch):
    chips,ports,turn,calls=fake(monkeypatch)
    loaded=asyncio.run(chips.load_action(ports,REQUEST,{},turn=turn))
    assert loaded.ask == {'geos': ['HU']}
    assert loaded.question == 'original words'
    assert loaded.trusted_context == {'AT': ['Austria']}
    assert loaded.parent_ref == REF
    assert loaded.recovery == []
    assert [c[0] for c in calls] == ['load','apply']
    assert turn.models == []


def test_chip_error_prevents_patch_application(monkeypatch):
    chips,ports,turn,calls=fake(monkeypatch,failure={'error':{'code':'STALE_VERSION','message':'This answer has changed.','retryable':False}})
    with pytest.raises(TurnFailure) as error:
        asyncio.run(chips.load_action(ports,REQUEST,{},turn=turn))
    assert error.value.code == 'STALE_VERSION'
    assert str(error.value) == 'This answer has changed.'
    assert [c[0] for c in calls] == ['load'] and turn.models == []


def test_invalid_undo_retains_recovery_proofs_for_fresh_compilation(monkeypatch):
    chips,ports,turn,_=fake(monkeypatch,recovery=True)
    loaded=asyncio.run(chips.load_action(ports,REQUEST,{},turn=turn))
    assert loaded.ask == {'geos': []}
    assert loaded.recovery == [{'patch': {'geos': ['HU']}}]
    assert turn.models == []


def test_reading_and_actions_commit_together_before_return(monkeypatch):
    from contextlib import contextmanager
    from railway_engine.runtime.loop import chips
    from railway_engine.calculations.contracts import validator
    log=[]
    class DB:
        @contextmanager
        def transaction(self):
            log.append('begin')
            yield
            log.append('commit')
    class Store:
        def __init__(self,db): self.db=db
        def publish(self,*args,**kwargs):
            log.append('publish')
            return deepcopy(REF)
        def sql(self,name,context,event,display):
            assert name=='stream_append'
            validator('schema/stream.schema.json').validate(event)
            log.append(event['type'])
    monkeypatch.setattr(chips,'AskStore',Store)
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    ports=BudgetedPorts(SimpleNamespace(api=DB(),check=lambda reserve=0:None),turn)
    pipeline=SimpleNamespace(understood_as='Annual passengers in Austria.',not_applied=(),corrections=(),assumptions=())
    result=asyncio.run(chips.publish_reading(ports,REQUEST,{'agent_run_id':str(UUID(int=5))},
        pipeline,[],dict(question='original words',trusted_context={}),turn=turn))
    assert log[0]=='begin' and log[-1]=='commit'
    assert result[0]==REF
    assert [e['seq'] for e in result[1]]==[1,2,3,4]
    assert [e['type'] for e in result[1]]==['data-understood','data-corrections','data-assumptions','data-suggestions']


def test_selected_reading_comes_from_authorized_widget_history(monkeypatch):
    from railway_engine.runtime.loop import chips
    widget_id=str(UUID(int=10)); run_id=str(UUID(int=11))
    parts=[dict(run_id=run_id,seq=1,event=dict(type='data-understood',data=dict(stored_ask_ref=REF))),
           dict(run_id=run_id,seq=2,event=dict(type='data-widget',data=dict(widget_id=widget_id,version=1))),
           dict(run_id=str(UUID(int=12)),seq=1,event=dict(type='data-widget',data=dict(widget_id=widget_id,version=2)))]
    class Store:
        def __init__(self,db): pass
        def sql(self,name,context,report):
            assert name=='stream_snapshot'
            return dict(conversation_id='conversation',parts=deepcopy(parts))
        def load(self,ref,owner):
            assert ref==REF
            return dict(ask={'geos':[]},compile_context=dict(question='original words',trusted_context={}))
    monkeypatch.setattr(chips,'AskStore',Store)
    async def widget(*args):
        return dict(ok=True,spec=dict(version=2),presentation=dict(render_hash='hash'))
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    ports=BudgetedPorts(SimpleNamespace(api='api',widget=widget,check=lambda reserve=0:None),turn)
    request=REQUEST|dict(selection=[dict(widget_id=widget_id,version=2,render_hash='hash')])
    loaded=asyncio.run(chips.selected_reading(ports,request,{'conversation_id':'conversation'},turn=turn))
    assert loaded['stored_ask_ref']==REF and loaded['compile_context']['question']=='original words'
    assert 'parts' not in loaded and turn.models==[]


def test_approved_chart_without_published_ask_keeps_checked_followup_context(monkeypatch):
    from railway_engine.runtime.loop import chips
    class Store:
        def __init__(self, db): pass
        def sql(self, name, context, report):
            return dict(conversation_id='conversation', parts=[])
    monkeypatch.setattr(chips, 'AskStore', Store)
    async def widget(*args):
        return dict(ok=True, spec=dict(version=2, view=dict(preset='table'), sources=[dict(query_ref=dict(
            metric_id='rail.passenger_km', binding_id='native', frequency='A'))]),
            presentation=dict(render_hash='hash'), execution=dict(table=[
                dict(values=dict(geo='CZ', period=str(y), value='999999')) for y in range(2016,2019)]))
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    ports=BudgetedPorts(SimpleNamespace(api='api',widget=widget,check=lambda reserve=0:None),turn)
    request=REQUEST|dict(selection=[dict(widget_id=str(UUID(int=10)),version=2,render_hash='hash',kind='cell')])
    loaded=asyncio.run(chips.selected_reading(ports,request,{'conversation_id':'conversation'},turn=turn))
    assert loaded is not None
    assert 'stored_ask_ref' not in loaded
    assert loaded['selected_charts'][0]['chart']['period_to']=='2018'
    assert '999999' not in str(loaded)


def test_repeated_cancellation_joins_store_worker_before_return():
    from threading import Event
    from railway_engine.runtime.loop.chips import stored_call
    entered, release, finished = Event(), Event(), Event()
    def worker():
        entered.set()
        try:
            assert release.wait(2)
        finally:
            finished.set()
    async def execute():
        turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
        ports=BudgetedPorts(SimpleNamespace(check=lambda reserve=0:None),turn)
        task=asyncio.create_task(stored_call(ports,turn,worker))
        assert await asyncio.to_thread(entered.wait,1)
        try:
            task.cancel()
            await asyncio.sleep(0.01)
            task.cancel()
            await asyncio.sleep(0.01)
            assert not task.done(), 'The connection owner must wait for the store transaction worker'
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert finished.is_set() and turn.cancel.is_set()
    asyncio.run(execute())
