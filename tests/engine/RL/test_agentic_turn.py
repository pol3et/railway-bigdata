"""Full statistics control flow, with scoped storage/publication ports isolated."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time
from uuid import UUID

import pytest

from railway_engine.runtime.loop.turn_state import TurnState
from railway_engine.runtime.loop.observation import ObservationBuilder
from railway_engine.runtime.loop.ports import TurnFailure


def test_provider_failure_emits_one_terminal_observation_and_never_executes(monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    records=[]; executions=[]
    async def plan(*args,**kwargs):
        turn=kwargs['turn'];turn.model('plan')
        raise TurnFailure('MODEL_UNAVAILABLE','Unavailable')
    async def no_base(*args,**kwargs): return None
    monkeypatch.setattr(statistics_turn,'plan_statistics',plan)
    monkeypatch.setattr(statistics_turn,'selected_reading',no_base)
    class Ports:
        def check(self,reserve=0):pass
        def observe(self,record):records.append(record)
        async def execute_statistics(self,*args):executions.append(args)
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    observation=ObservationBuilder(context['agent_run_id'],turn,heard='question')
    async def run():
        return [e async for e in statistics_turn.run_statistics(Ports(),dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,observation=observation,skill_run=SimpleNamespace(skill=SimpleNamespace(
                id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64)))]
    events=asyncio.run(run())
    assert events[-1]['type']=='data-run' and events[-1]['data']['finish_reason']=='MODEL_UNAVAILABLE'
    assert len(records)==1 and records[0]['terminal_reason']=='MODEL_UNAVAILABLE'
    assert records[0]['events']==events and not executions


def test_cancel_before_planning_produces_no_model_or_execution(monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    records=[]
    async def forbidden(*args,**kwargs): raise AssertionError('Cancellation must stop planning')
    monkeypatch.setattr(statistics_turn,'plan_statistics',forbidden)
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event());turn.cancel.set()
    raw=SimpleNamespace(check=lambda reserve=0:None,observe=records.append)
    async def run():
        return [e async for e in statistics_turn.run_statistics(raw,dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,skill_run=SimpleNamespace(skill=SimpleNamespace(
                id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64)))]
    events=asyncio.run(run())
    assert events[-1]['data']['status']=='cancelled'
    assert len(records)==1 and records[0]['model_calls']==[] and records[0]['tool_calls']==[]


def test_closing_generator_after_progress_still_observes_cancellation_once():
    from railway_engine.runtime.loop import statistics_turn
    records=[]
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    raw=SimpleNamespace(check=lambda reserve=0:None,observe=records.append)
    skill=SimpleNamespace(skill=SimpleNamespace(id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64))
    async def run():
        generator=statistics_turn.run_statistics(raw,dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,skill_run=skill)
        assert (await anext(generator))['type']=='data-progress'
        await generator.aclose()
    asyncio.run(run())
    assert len(records)==1 and records[0]['terminal_reason']=='CANCELLED'
    assert not records[0]['complete']
