"""The public generator owns nested cleanup and one complete host observation."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
import time
from uuid import UUID

import pytest

from railway_engine.runtime.loop.observation import ObservationBuilder


@pytest.mark.parametrize('stage', ['compiled', 'widget'])
@pytest.mark.parametrize('stop', ['aclose', 'host_cancel'])
def test_outer_close_retains_statistics_evidence_before_ports_close(monkeypatch, stage, stop):
    from railway_engine.runtime.loop import service, statistics_turn
    from railway_engine.runtime.loop.host import request
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from tests.engine.AP.fixtures import ask, snapshot, TERRITORIES, Q1
    from tests.engine.RL.test_agentic_answer import result
    from railway_engine.calculations.contracts import validator

    ident = lambda n: str(UUID(int=n))
    context = dict(workspace_id=ident(1), user_id=ident(2), conversation_id=ident(3), agent_run_id=ident(4),
        task_id=ident(5), turn_id=ident(5), tool_call_id=None, idempotency_key='close', origin='chat',
        base_version=None, task=None, source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')
    pipeline = compile_ask(ask(), snapshot(), question=Q1, reference=ReferenceData(territories=TERRITORIES))
    records, order, emitted = [], [], []

    @asynccontextmanager
    async def ports(*args, observation_sink, **kwargs):
        try:
            from tests.engine.RL.test_routed_turn import RouteLoopPorts
            value=RouteLoopPorts(route='statistics')
            value.observe=observation_sink
            yield value
        finally:
            order.append('ports_closed')
    async def bind(ports, context, skill_run):
        return skill_run
    async def statistics(ports, message, ctx, *, turn, skill_run, observation=None, **kwargs):
        observation = observation or ObservationBuilder(ctx['agent_run_id'], turn, heard=Q1)
        observation.record['skill_id'] = 'statistics'
        observation.compiled(pipeline)
        observation.record['phases'].append(dict(phase='plan', attempt=1, tool_name='submit_plan',
            model_attempt_id=ident(7), lookup_sha256='b'*64, snapshot_sha256=pipeline.snapshot_sha256,
            pipeline_sha256=pipeline.sha256, rule_digest=pipeline.rules_sha256, accepted=True,
            violation_codes=[], elapsed_ms=1, cost_micro_usd=None))
        if stage == 'widget':
            observation.executed([result()])
        event = turn.event('data-progress', dict(operation_id=ctx['agent_run_id'], tool_call_id=None,
            slot_id=None, stage='evidence', status='running', label='Checked statistics', elapsed_ms=1,
            completed=None, total=None, placement=None), 'op:'+ctx['agent_run_id'])
        observation.event(event)
        emitted.append(event)
        try:
            yield event
        finally:
            order.append('statistics_closed')
            observation.finish('CANCELLED', sink=ports.observe)
    monkeypatch.setattr(service, 'open_ports', ports)
    monkeypatch.setattr(service, 'bind_run', bind)
    monkeypatch.setattr(statistics_turn, 'run_statistics', statistics)

    async def exercise():
        cancel = asyncio.Event()
        generator = service.run_turn(context['workspace_id'], context['conversation_id'], request(context, Q1, 'close'),
            context=context, cancel=cancel, deadline=time.monotonic()+45, observation_sink=records.append)
        if stop == 'aclose':
            await anext(generator)
            await generator.aclose()
        else:
            reached = asyncio.Event()
            async def host():
                from contextlib import aclosing
                async with aclosing(generator):
                    async for event in generator:
                        reached.set()
                        await asyncio.Event().wait()  # host is persisting the event
            pending = asyncio.create_task(host())
            await reached.wait()
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        assert order == ['statistics_closed', 'ports_closed']
        assert len(records) == 1
        record = records[0]
        assert record['ask'] == pipeline.ask and record['pipeline'] == json.loads(json.dumps(pipeline.to_dict()))
        assert record['skill_id'] == 'statistics' and record['phases'][1]['model_attempt_id'] == ident(7)
        assert bool(record['cells']) == (stage == 'widget')
        assert record['events'] == emitted  # shared observers must not double-record events
        assert record['terminal_reason'] == 'CANCELLED' and not record['complete']
        validator('schema/agentic-observation.schema.json').validate(record)
    asyncio.run(exercise())
