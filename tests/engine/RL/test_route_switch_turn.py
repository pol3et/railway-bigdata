"""One actual Loop, two selected skills, one budget and one observation."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from railway_engine.runtime.loop.service import Loop
from railway_engine.runtime.loop.turn_state import TurnState
from .test_routed_turn import RouteLoopPorts, input_for
from .test_explain import catalogue_metadata


class SwitchPorts(RouteLoopPorts):
    def __init__(self, *, primary='statistics', second='capabilities', target=None):
        super().__init__(route=primary)
        self.second, self.target = second, target or second

    async def planning_context(self,*args):
        return SimpleNamespace(lookup_sha256='a'*64,catalogue=catalogue_metadata(),lookup_data={})

    async def complete(self,messages,tools,ctx,step,**kwargs):
        self.calls.append(dict(messages=deepcopy(messages),tools=deepcopy(tools),options=kwargs))
        if kwargs.get('phase') == 'route':
            name='route_decision'
            args=dict(skill_id=self.route,second_choice=self.second,lookups=[])
        else:
            name='wrong_skill';args=dict(skill_id=self.target)
        return dict(model_attempt_id=str(uuid4()),cost=dict(settled=7),
                    tool_call=dict(call_id=str(uuid4()),name=name,arguments=args))


async def execute(ports, turn=None):
    ctx,request=input_for(ports)
    return [event async for event in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],request,
        context=ctx,cancel=turn.cancel if turn else asyncio.Event(),deadline=ports.deadline,turn=turn)]


@pytest.mark.parametrize('primary',['statistics','refusal'])
def test_switch_follows_recorded_choice_and_preserves_primary_observation(primary):
    ports=SwitchPorts(primary=primary)
    events=asyncio.run(execute(ports))
    assert events[-1]['data']['status']=='completed',events
    assert events[-1]['data']['spend_micros']==14
    assert [(s['skill_id'],s['chain_index']) for s in ports.selections]==[(primary,0),('capabilities',1)]
    assert all(s['shortlist']==[primary,'capabilities'] for s in ports.selections)
    assert [r['name'] for r in ports.records]==['route_decision','wrong_skill']
    assert [r['seq'] for r in ports.records]==[1,2]
    assert len(ports.observations)==1
    record=ports.observations[0]
    assert record['skill_id']==primary and record['events']==events
    assert [p['phase'] for p in record['phases']]==['route','plan']
    assert len(record['model_calls'])==2 and len(record['tool_calls'])==2
    assert [e['seq'] for e in events]==list(range(1,len(events)+1))


@pytest.mark.parametrize('second,target',[(None,'capabilities'),('capabilities','refusal')])
def test_unrecorded_switch_never_binds_another_skill(second,target):
    ports=SwitchPorts(second=second,target=target)
    events=asyncio.run(execute(ports))
    assert events[-1]['data']['finish_reason']=='INVALID_MODEL_OUTPUT'
    assert len(ports.selections)==1
    assert [r['name'] for r in ports.records]==['route_decision']
    assert len(ports.observations)==1


def test_switch_cannot_renew_deadline_or_six_call_budget(monkeypatch):
    from railway_engine.runtime.loop import skill_dispatch
    ports=SwitchPorts()
    turn=TurnState(deadline=ports.deadline,cancel=asyncio.Event())
    deadline=turn.deadline
    async def destination(p,request,context,cancel,passed_deadline,skill_run,event,start):
        assert p.turn is turn and passed_deadline==deadline
        for _ in range(5):
            await p.complete([],[],context,0)
        raise AssertionError('The seventh model dispatch must be prevented')
        yield
    monkeypatch.setitem(skill_dispatch.DISPATCH,'capability',destination)
    events=asyncio.run(execute(ports,turn))
    assert events[-1]['data']['finish_reason']=='BUDGET_REACHED'
    assert len(ports.calls)==len(turn.models)==6 and turn.switches==1
    assert turn.deadline==deadline and events[-1]['data']['spend_micros']==42
