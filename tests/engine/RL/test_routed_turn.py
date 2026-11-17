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
