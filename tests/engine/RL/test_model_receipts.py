"""Production model ports retain worker ownership and ledger receipt identity."""
import asyncio
import threading
import time
from types import SimpleNamespace
from uuid import UUID

import pytest

from railway_engine.runtime.loop.observation import ObservationBuilder
from railway_engine.runtime.loop.planning import plan_statistics
from railway_engine.runtime.loop.ports import Ports, TurnFailure
from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState


ATTEMPT = str(UUID(int=42))
CONTEXT = {'agent_run_id': str(UUID(int=1))}


def planning(gateway, *, deadline_window=None):
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    raw = Ports(None, None, None, gateway, evidence_url='', workspace_url='',
                cancel=turn.cancel, deadline=turn.deadline)
    async def catalogue(ctx):
        return SimpleNamespace(catalogue={}, lookup_data={}, lookup_sha256='b'*64)
    raw.planning_context = catalogue
    class ModelDeadlinePorts(BudgetedPorts):
        async def complete(self,*args,**kwargs):
            if deadline_window is not None:
                # This tests draining an in-flight worker, not schema-building
                # speed. Arm its short window at dispatch, after plan setup;
                # leave the raw gateway's I/O reserve available for cleanup.
                offset=turn.deadline-time.monotonic()-deadline_window
                turn.clock=lambda:time.monotonic()+offset
            return await super().complete(*args,**kwargs)
    observation = ObservationBuilder(CONTEXT['agent_run_id'], turn, heard='passengers')
    skill = SimpleNamespace(skill=SimpleNamespace(id='statistics', version='1.3',
        operations=('select_point',), rules=('plan',), pins_sha256='a'*64, recipes=()), instructions='Use typed tools.',
        tools=('catalogue_search','catalogue_coverage','submit_plan','ask_user','decline'))
    async def run():
        return await plan_statistics(ModelDeadlinePorts(raw, turn),
            {'message': {'text': 'passengers'}, 'selection': []}, CONTEXT,
            turn=turn, observation=observation, skill_run=skill, trusted_context={})
    return run, turn, observation


@pytest.mark.parametrize('error_type', [ValueError, TimeoutError])
@pytest.mark.parametrize('unresolved', [False, True])
def test_settled_gateway_failure_retains_phase_and_model_receipt(error_type, unresolved):
    class Gateway:
        settings = SimpleNamespace(role=lambda role: {'priority': 'interactive'})
        def complete(self, *args, **kwargs):
            error = error_type('private provider detail')
            error.model_attempt_id = ATTEMPT
            if unresolved:
                error.unresolved_attempt_id = ATTEMPT
            raise error
    run, turn, observation = planning(Gateway())
    with pytest.raises(TurnFailure) as caught:
        asyncio.run(run())
    record = observation.finish(caught.value.code)
    assert caught.value.code == ('TIMEOUT' if error_type is TimeoutError else 'INVALID_MODEL_OUTPUT')
    assert record['model_calls'][0]['attempt_id'] == ATTEMPT
    assert record['phases'][0]['model_attempt_id'] == ATTEMPT
    assert record['phases'][0]['cost_micro_usd'] is None and turn.cost is None
    assert caught.value.model_attempt_id == ATTEMPT
    assert caught.value.unresolved_attempt_id == (ATTEMPT if unresolved else None)
    assert 'private provider detail' not in str(caught.value)


@pytest.mark.parametrize('stop', ['token', 'task', 'deadline'])
@pytest.mark.parametrize('outcome', ['success', 'rejected'])
def test_real_model_worker_drains_before_final_observation(stop, outcome):
    release = threading.Event()
    exited = threading.Event()
    async def exercise():
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        class Gateway:
            settings = SimpleNamespace(role=lambda role: {'priority': 'interactive'})
            def complete(self, *args, **kwargs):
                loop.call_soon_threadsafe(started.set)
                try:
                    assert release.wait(3), 'test did not release the gateway'
                    if outcome == 'rejected':
                        error = ValueError('settled rejection')
                        error.model_attempt_id = ATTEMPT
                        raise error
                    return {'model_attempt_id': ATTEMPT, 'cost': {'settled': 17}}
                finally:
                    exited.set()
        run, turn, observation = planning(Gateway(), deadline_window=.1 if stop=='deadline' else None)
        async def owned_turn():
            reason = 'answered'
            try:
                await run()
            except TurnFailure as exc:
                reason = exc.code
                raise
            except asyncio.CancelledError:
                reason = 'CANCELLED'
                raise
            finally:
                observation.finish(reason)
        pending = asyncio.create_task(owned_turn())
        await asyncio.wait_for(started.wait(), 1)
        if stop == 'token':
            turn.cancel.set()
        elif stop == 'task':
            pending.cancel()
        try:
            await asyncio.sleep(.15 if stop=='deadline' else .03)
            assert not pending.done(), 'turn ended while its gateway thread was running'
            pending.cancel()  # repeated cancellation must not abandon cleanup
            await asyncio.sleep(.01)
            assert not pending.done() and not exited.is_set()
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
        assert exited.is_set() and turn.cancel.is_set()
        record = observation.record
        assert record['terminal_reason'] == ('TIMEOUT' if stop=='deadline' else 'CANCELLED')
        assert record['model_calls'][0]['attempt_id'] == ATTEMPT
        assert record['phases'][0]['model_attempt_id'] == ATTEMPT
        assert turn.cost == (17 if outcome == 'success' else None)
    asyncio.run(exercise())


def test_outer_turn_keeps_ports_open_until_gateway_worker_exits(monkeypatch):
    from contextlib import asynccontextmanager
    from railway_engine.runtime.loop import service
    from railway_engine.runtime.loop.host import request
    ident = lambda n: str(UUID(int=n))
    context = dict(workspace_id=ident(1), user_id=ident(2), conversation_id=ident(3), agent_run_id=ident(4),
        task_id=ident(5), turn_id=ident(5), tool_call_id=None, idempotency_key='drain', origin='chat',
        base_version=None, task=None, source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')
    release, exited = threading.Event(), threading.Event()
    records, closed = [], []
    async def exercise():
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        class Gateway:
            settings = SimpleNamespace(role=lambda role: {'priority': 'interactive'})
            def complete(self, *args, **kwargs):
                loop.call_soon_threadsafe(started.set)
                try:
                    assert release.wait(3)
                    error = ValueError('settled rejection')
                    error.model_attempt_id = ATTEMPT
                    raise error
                finally:
                    exited.set()
        @asynccontextmanager
        async def open_local(ctx, cancel, deadline, *, observation_sink):
            raw = Ports(None, None, None, Gateway(), evidence_url='', workspace_url='',
                cancel=cancel, deadline=deadline, observation_sink=observation_sink)
            raw.gateway.routing_qualified=raw.gateway.planning_qualified=True
            raw.gateway.profile=SimpleNamespace(capabilities=dict(named_tool_choice=True,tool_calling=True))
            async def availability(ctx):return dict(statistics=True,documents=False)
            raw.routing_availability=availability
            async def catalogue(ctx):
                return SimpleNamespace(catalogue={}, lookup_data={}, lookup_sha256='b'*64)
            raw.planning_context = catalogue
            try:
                yield raw
            finally:
                closed.append(exited.is_set())
        async def bind(ports, context, skill_run):
            return skill_run
        monkeypatch.setattr(service, 'open_ports', open_local)
        monkeypatch.setattr(service, 'bind_run', bind)
        async def run():
            return [event async for event in service.run_turn(context['workspace_id'], context['conversation_id'],
                request(context, 'passengers', 'drain'), context=context, cancel=asyncio.Event(),
                deadline=time.monotonic()+45, observation_sink=records.append)]
        pending = asyncio.create_task(run())
        await asyncio.wait_for(started.wait(), 1)
        try:
            pending.cancel()
            await asyncio.sleep(.02)
            pending.cancel()
            await asyncio.sleep(.02)
            assert not pending.done() and not closed and not records
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
        assert closed == [True] and len(records) == 1
        assert records[0]['model_calls'][0]['attempt_id'] == ATTEMPT
        assert records[0]['phases'][0]['model_attempt_id'] == ATTEMPT
        assert records[0]['terminal_reason'] == 'CANCELLED'
    asyncio.run(exercise())
