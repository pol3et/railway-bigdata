"""The real entry loop must use the model decision, even with selected context."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time
from uuid import uuid4

import pytest

from railway_engine.calculations.contracts import validator
from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.service import Loop
from tests.engine.RL.test_explain import catalogue_metadata, saved, pin


class RouteLoopPorts:
    def __init__(self, *, route='capabilities', error=None):
        self.route, self.error = route, error
        self.calls, self.records, self.selections, self.observations = [], [], [], []
        self.deadline=time.monotonic()+45
        self.gateway=SimpleNamespace(planning_qualified=True, routing_qualified=True,
            profile=SimpleNamespace(capabilities=dict(named_tool_choice=True,tool_calling=True)))
        self.full=saved()

    def check(self, reserve=0): pass
    def observe(self, value): self.observations.append(deepcopy(value))
    async def widget(self,*args): return deepcopy(self.full)
    async def routing_availability(self,*args): return dict(statistics=True, documents=False)
    async def planning_context(self,*args): return SimpleNamespace(lookup_sha256='a'*64)
    async def catalogue(self,*args): return catalogue_metadata()
    async def select_skill(self,ctx,run): self.selections.append(run.selection.entry())
    async def record(self,ctx,seq,name,args):
        self.records.append(dict(seq=seq,name=name,arguments=deepcopy(args)))
        return ctx | dict(tool_call_id=str(uuid4()))
    async def complete(self,messages,tools,ctx,step,**kwargs):
        self.calls.append(dict(messages=deepcopy(messages),tools=deepcopy(tools),options=kwargs))
        if self.error: raise self.error
        return dict(attempt_id=str(uuid4()), cost=dict(settled=7),
            tool_call=dict(call_id='route',name='route_decision',arguments=dict(skill_id=self.route,second_choice=None,lookups=[])))


def input_for(ports, *, selected=False, text='A question whose intent belongs to the model'):
    ctx={key:str(uuid4()) for key in ('workspace_id','user_id','conversation_id','agent_run_id','task_id','turn_id')}
    ctx.update(tool_call_id=None,idempotency_key='route-test',origin='chat',base_version=None,task=None,
               source_asof='2026-11-17T22:00:00Z',system_asof='2026-11-17T22:00:00Z')
    request=dict(conversation_id=ctx['conversation_id'],report_id=None,client_request_id=str(uuid4()),
        message=dict(id=str(uuid4()),text=text),selection=[pin(ports.full)] if selected else [],answer_to=None)
    return ctx,request


async def exercise(ports, *, selected=False):
    ctx,request=input_for(ports,selected=selected)
    events=[e async for e in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],request,
        context=ctx,cancel=asyncio.Event(),deadline=ports.deadline)]
    for event in events: validator('schema/stream.schema.json').validate(event)
    return events


@pytest.mark.parametrize('selected',[False,True])
def test_host_skill_uses_one_model_route_and_includes_its_spend(selected):
    ports=RouteLoopPorts()
    events=asyncio.run(exercise(ports,selected=selected))
    assert events[-1]['data']['status']=='completed',events
    assert events[-1]['data']['spend_micros']==7
    assert len(ports.calls)==1 and ports.calls[0]['options']=={'phase':'route','tool_choice':'route_decision'}
    assert ports.selections[0]['skill_id']=='capabilities'
    assert ports.selections[0]['selected_by']=='model'
    assert [r['name'] for r in ports.records]==['route_decision']
    assert [e['seq'] for e in events]==list(range(1,len(events)+1))
    assert len(ports.observations)==1
    observed=ports.observations[0]
    validator('schema/agentic-observation.schema.json').validate(observed)
    assert observed['events']==events and len(observed['model_calls'])==1
    assert observed['phases'][0]['phase']=='route'


def test_malformed_route_stops_without_binding_or_keyword_fallback():
    ports=RouteLoopPorts(route='not-offered')
    events=asyncio.run(exercise(ports))
    assert events[-1]['data']['finish_reason']=='INVALID_MODEL_OUTPUT'
    assert events[-1]['data']['spend_micros']==7
    assert not ports.selections and not ports.records
    assert len(ports.observations)==1 and len(ports.observations[0]['model_calls'])==1


def test_provider_rejection_retains_settled_route_cost():
    error=TurnFailure('INVALID_MODEL_OUTPUT','Rejected result',model_attempt_id=str(uuid4()),
                      model_cost=dict(reserved=40,settled=7))
    ports=RouteLoopPorts(error=error)
    events=asyncio.run(exercise(ports))
    assert events[-1]['data']['spend_micros']==7
    assert events[-1]['data']['budget']=='settled'
    record=ports.observations[0]
    assert len(ports.observations)==1 and record['phases'][0]['cost_micro_usd']==7
    assert record['model_calls'][0]['attempt_id']==error.model_attempt_id
    assert not ports.selections and not ports.records


def test_absent_provider_receipt_is_unknown_spend_without_dispatch():
    class Empty(RouteLoopPorts):
        async def complete(self,*args,**kwargs):return None
    ports=Empty()
    events=asyncio.run(exercise(ports))
    assert events[-1]['data']['finish_reason']=='INVALID_MODEL_OUTPUT'
    assert events[-1]['data']['spend_micros'] is None and events[-1]['data']['budget']=='reserved'
    assert not ports.selections and not ports.records
    assert len(ports.observations)==1 and len(ports.observations[0]['model_calls'])==1


def test_lookup_outage_preserves_the_valid_primary_route_before_execution():
    class LookupOutage(RouteLoopPorts):
        async def complete(self,*args,**kwargs):
            reply=await super().complete(*args,**kwargs)
            reply['tool_call']['arguments']['lookups']=[dict(text='Austria',kind='geo')]
            return reply
        async def catalogue_lookup(self,*args):
            raise TurnFailure('TOOL_UNAVAILABLE','Catalogue unavailable')
    ports=LookupOutage()
    events=asyncio.run(exercise(ports))
    assert events[-1]['data']['finish_reason']=='TOOL_UNAVAILABLE'
    assert len(ports.selections)==1 and ports.selections[0]['skill_id']=='capabilities'
    assert [record['name'] for record in ports.records]==['route_decision','catalogue_search']
    assert ports.observations[0]['skill_id']=='capabilities'
    assert ports.observations[0]['phases'][0]['accepted']


def test_cancellation_after_provider_settlement_retains_receipt_and_stops_dispatch():
    from railway_engine.runtime.loop.turn_state import TurnState
    cancel=asyncio.Event()
    class Cancelled(RouteLoopPorts):
        async def complete(self,*args,**kwargs):
            result=await super().complete(*args,**kwargs)
            cancel.set()
            return result
    ports=Cancelled()
    ctx,request=input_for(ports)
    turn=TurnState(deadline=ports.deadline,cancel=cancel)
    async def run():
        return [event async for event in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],request,
            context=ctx,cancel=cancel,deadline=ports.deadline,turn=turn)]
    events=asyncio.run(run())
    assert events[-1]['data']['status']=='cancelled' and events[-1]['data']['spend_micros']==7
    assert not ports.selections and not ports.records
    assert len(ports.observations)==1 and len(ports.observations[0]['model_calls'])==1
    assert ports.observations[0]['phases'][0]['cost_micro_usd']==7


def test_host_close_after_terminal_preserves_completed_reason(monkeypatch):
    from contextlib import asynccontextmanager,aclosing
    from railway_engine.runtime.loop import service
    ports=RouteLoopPorts()
    ctx,request=input_for(ports)
    records=[]
    cancel=asyncio.Event()
    @asynccontextmanager
    async def opened(*args,observation_sink,**kwargs):
        ports.observe=observation_sink
        yield ports
    monkeypatch.setattr(service,'open_ports',opened)
    async def run():
        async with aclosing(service.run_turn(ctx['workspace_id'],ctx['conversation_id'],request,
                context=ctx,cancel=cancel,deadline=ports.deadline,observation_sink=records.append)) as stream:
            async for event in stream:
                if event['type']=='data-run':
                    terminal=event
                    break
        assert len(records)==1 and records[0]['complete']
        assert records[0]['terminal_reason']==terminal['data']['finish_reason']
        assert not cancel.is_set()
    asyncio.run(run())


@pytest.mark.parametrize('skill',['statistics','capabilities'])
@pytest.mark.parametrize('stop',['aclose','host_cancel'])
def test_routed_executor_closes_before_ports_and_observation(monkeypatch,skill,stop):
    from contextlib import asynccontextmanager,aclosing
    from railway_engine.runtime.loop import service,statistics_turn,skill_dispatch
    value=RouteLoopPorts(route=skill)
    ctx,request=input_for(value)
    order,observations=[],[]
    @asynccontextmanager
    async def opened(*args,observation_sink,**kwargs):
        value.observe=observation_sink
        try:yield value
        finally:order.append('ports_closed')
    async def delegated(*args,**kwargs):
        try:
            yield dict(seq=1,type='data-progress',part_id='op:'+ctx['agent_run_id'],data=dict(
                operation_id=ctx['agent_run_id'],tool_call_id=None,slot_id=None,stage='evidence',
                status='running',label='Checked work',elapsed_ms=0,completed=None,total=None,placement=None))
        finally:order.append('executor_closed')
    monkeypatch.setattr(service,'open_ports',opened)
    monkeypatch.setattr(statistics_turn,'run_statistics',delegated)
    monkeypatch.setitem(skill_dispatch.DISPATCH,'capability',delegated)
    async def run():
        cancel=asyncio.Event()
        stream=service.run_turn(ctx['workspace_id'],ctx['conversation_id'],request,
            context=ctx,cancel=cancel,deadline=value.deadline,observation_sink=observations.append)
        if stop=='aclose':
            await anext(stream)
            await stream.aclose()
        else:
            reached=asyncio.Event()
            async def host():
                async with aclosing(stream):
                    async for event in stream:
                        reached.set()
                        await asyncio.Event().wait()
            pending=asyncio.create_task(host())
            await reached.wait()
            pending.cancel()
            await asyncio.gather(pending,return_exceptions=True)
        assert order==['executor_closed','ports_closed']
        assert len(observations)==1 and observations[0]['terminal_reason']=='CANCELLED'
        assert not observations[0]['complete'] and observations[0]['skill_id']==skill
        assert len(observations[0]['model_calls'])==1 and len(observations[0]['events'])==1
    asyncio.run(run())
