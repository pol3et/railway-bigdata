import asyncio
from types import SimpleNamespace
from uuid import UUID
import time

import pytest

from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.turn_state import TurnState
from tests.engine.RL.test_routed_turn import RouteLoopPorts, exercise, input_for
from tests.engine.RL.test_explain import catalogue_metadata


def answer(events):
    return next(e['data'] for e in events if e['type']=='data-answer')


@pytest.mark.parametrize('missing,reason', [('statistics','no_accepted_statistics'), ('planning','model_not_qualified')])
def test_capabilities_discloses_structural_statistics_ineligibility(missing,reason):
    ports=RouteLoopPorts()
    # Keep a browsable catalogue in this fixture: the capability result must
    # survive even when the independent routing availability check excludes execution.
    from tests.engine.AP.fixtures import snapshot
    async def catalogue(*args):return snapshot()
    ports.catalogue=catalogue
    if missing=='statistics':
        async def availability(*args):return dict(statistics=False,documents=False)
        ports.routing_availability=availability
    else:
        ports.gateway.planning_qualified=False
    events=asyncio.run(exercise(ports))
    assert len(ports.calls)==1, 'the available model must still read the question'
    assert 'statistics' not in ports.calls[0]['tools'][0]['parameters']['properties']['skill_id']['enum']
    assert events[-1]['data']['status']=='partial'
    payload=answer(events)
    assert payload['answer_type']=='coverage' and payload['coverage']
    assert payload['limitation']['version']=='statistics-limitation/1'
    assert payload['limitation']['reason']==reason
    assert payload['status']=='partial'
    if missing=='planning': assert 'planning' in payload['limitation']['message']


def test_deliberate_capabilities_with_eligible_statistics_stays_completed():
    events=asyncio.run(exercise(RouteLoopPorts()))
    assert events[-1]['data']['status']=='completed'
    assert 'limitation' not in answer(events)


@pytest.mark.parametrize('code,reason', [('MODEL_UNAVAILABLE','service_unavailable'),
    ('MODEL_UNQUALIFIED','model_not_qualified'),('TOOL_UNAVAILABLE','service_unavailable')])
def test_route_outage_has_visible_typed_limitation(code,reason):
    ports=RouteLoopPorts(error=TurnFailure(code,'private provider detail'))
    events=asyncio.run(exercise(ports))
    assert events[-1]['data']['status']=='failed'
    assert answer(events)['limitation']['reason']==reason
    assert 'Saved options' in answer(events)['limitation']['message']
    assert 'private provider detail' not in str(events)


def test_refusal_without_checked_alternatives_never_becomes_completed_catalogue(monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    async def no_base(*args,**kwargs):return None
    async def decline(*args,**kwargs):raise TurnFailure('NO_EVIDENCE','No proposed alternative has held cells.')
    monkeypatch.setattr(statistics_turn,'selected_reading',no_base)
    monkeypatch.setattr(statistics_turn,'plan_statistics',decline)
    class Ports:
        def check(self,reserve=0):pass
        async def catalogue(self,*args):return catalogue_metadata()
        def observe(self,record):pass
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    skill=SimpleNamespace(skill=SimpleNamespace(id='refusal',version='1.0',operations=(),rules=(),pins_sha256='a'*64))
    async def run():
        return [e async for e in statistics_turn.run_statistics(Ports(),dict(message={'text':'question'},selection=[],action=None),
            {'agent_run_id':str(UUID(int=1))},turn=turn,skill_run=skill)]
    events=asyncio.run(run())
    assert events[-1]['data']['status']=='refused'
    assert events[-1]['data']['finish_reason']=='NO_EVIDENCE'
    assert answer(events)['limitation']['reason']=='unsupported_request'
    assert answer(events)['answer_type']=='refusal'


def test_setup_failure_before_loop_has_saved_visible_limitation(monkeypatch):
    from contextlib import asynccontextmanager
    from railway_engine.runtime.loop import service
    ports=RouteLoopPorts()
    ctx,request=input_for(ports)
    @asynccontextmanager
    async def unavailable(*args,**kwargs):
        raise TurnFailure('MODEL_UNQUALIFIED','private setup detail')
        yield
    monkeypatch.setattr(service,'open_ports',unavailable)
    async def run():
        return [e async for e in service.run_turn(ctx['workspace_id'],ctx['conversation_id'],request,
            context=ctx,cancel=asyncio.Event(),deadline=ports.deadline)]
    events=asyncio.run(run())
    assert answer(events)['limitation']['reason']=='model_not_qualified'
    assert events[-1]['data']['status']=='failed'
    assert 'private setup detail' not in str(events)


def test_model_answer_schema_excludes_host_owned_gap_and_limitation_metadata():
    from railway_engine.runtime.loop.service import definitions, strict_parameters
    schema=definitions(['final_answer'])[0]['parameters']
    assert 'limitation' not in schema['properties']
    assert 'gap' not in schema['properties']['coverage']['items']['properties']
    def closed(node):
        if isinstance(node,dict):
            if node.get('type')=='object':
                assert node['additionalProperties'] is False
                assert set(node['properties'])==set(node['required'])
            for child in node.values():closed(child)
        elif isinstance(node,list):
            for child in node:closed(child)
    closed(strict_parameters(schema))
