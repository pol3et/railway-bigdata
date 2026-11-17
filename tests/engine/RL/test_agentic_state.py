"""Cumulative accounting is shared by planning, repair and the edit switch."""
import asyncio
from types import SimpleNamespace

import pytest

from railway_engine.runtime.loop.ports import TurnFailure


def state(now=100.0, deadline=200.0):
    from railway_engine.runtime.loop.turn_state import TurnState
    clock = SimpleNamespace(value=now)
    return TurnState(deadline=deadline, cancel=asyncio.Event(), clock=lambda: clock.value), clock


def test_absolute_deadline_survives_switch_and_repairs():
    turn, clock = state()
    assert turn.deadline == 145.0
    turn.model('plan')
    turn.tool('catalogue_search')
    clock.value = 120
    turn.switch('widget-edit')
    turn.model('repair')
    assert turn.deadline == 145.0
    clock.value = 145
    with pytest.raises(TurnFailure, match='deadline') as error:
        turn.tool('execute_statistics')
    assert error.value.code == 'TIMEOUT'
    assert len(turn.tools) == 1


def test_call_and_tool_reservations_survive_failed_dispatch():
    turn, _ = state()
    for i in range(6):
        assert turn.model('plan') == i
    with pytest.raises(TurnFailure) as error:
        turn.model('plan')
    assert error.value.code == 'BUDGET_REACHED'
    for i in range(8):
        assert turn.tool('catalogue_search') == i + 1
    with pytest.raises(TurnFailure):
        turn.tool('publish_statistics')
    assert len(turn.models) == 6 and len(turn.tools) == 8


def test_repair_and_switch_caps_and_monotone_sequences():
    turn, _ = state()
    turn.model('repair'); turn.model('repair')
    with pytest.raises(TurnFailure):
        turn.model('repair')
    turn.switch('widget-edit')
    with pytest.raises(TurnFailure):
        turn.switch('widget-edit')
    assert [turn.sequence() for _ in range(4)] == [1, 2, 3, 4]
    assert turn.record_sequence() == 1
    assert turn.record_sequence() == 2


def test_delegated_timing_includes_statistics_preflight():
    turn,clock=state()
    clock.value=105
    progress=turn.delegated_event(dict(seq=1,part_id='op:edit',type='data-progress',
        data={'elapsed_ms':200}),offset_ms=4800)
    terminal=turn.delegated_event(dict(seq=2,part_id='r:edit',type='data-run',
        data={'first_widget_ms':100,'latency_ms':200}),offset_ms=4800)
    assert progress['data']['elapsed_ms']==5000
    assert terminal['data']['first_widget_ms']==4900 and terminal['data']['latency_ms']==5000
    assert [progress['seq'],terminal['seq']]==[1,2]


def test_cancel_prevents_reservation_and_receipts_keep_unknown_cost():
    turn, _ = state(deadline=130)
    assert turn.deadline == 130
    i = turn.model('plan')
    turn.receipt(i, {'attempt_id': 'attempt-a', 'cost': {'settled': None}})
    assert turn.cost is None
    turn.cancel.set()
    with pytest.raises(TurnFailure) as error:
        turn.model('plan')
    assert error.value.code == 'CANCELLED'
    assert len(turn.models) == 1
    assert turn.models[0]['attempt_id'] == 'attempt-a'


def test_observation_finalizes_once_including_failed_attempt():
    from railway_engine.runtime.loop.observation import ObservationBuilder
    turn, clock = state()
    records = []
    observation = ObservationBuilder('00000000-0000-4000-8000-000000000001', turn, heard='passengers')
    i = turn.model('plan')
    turn.receipt(i, {'attempt_id': None, 'cost': {'settled': None}})
    clock.value += 1.5
    first = observation.finish('MODEL_UNAVAILABLE', sink=records.append)
    second = observation.finish('answered', sink=records.append)
    assert first == second and len(records) == 1
    assert first['terminal_reason'] == 'MODEL_UNAVAILABLE'
    assert first['wall_ms'] == 1500
    assert first['heard'] == ['passengers']
    assert first['model_calls'] == [{'phase': 'plan', 'attempt_id': None, 'dispatched': True}]
    assert not first['complete']


def test_delegated_edit_cannot_reset_call_or_record_sequences():
    from railway_engine.runtime.loop.turn_state import BudgetedPorts
    turn, _ = state()
    calls, records = [], []

    class Ports:
        deadline = 200

        def check(self, reserve=0): pass

        async def complete(self, messages, tools, ctx, step, **kwargs):
            calls.append((step, kwargs))
            return {'attempt_id': f'call-{step}', 'cost': {'settled': 7}}

        async def record(self, ctx, seq, name, arguments):
            records.append(seq)
            return ctx

    async def execute():
        ports = BudgetedPorts(Ports(), turn)
        await ports.complete([], [], {}, 0, phase='plan', tool_choice='required')
        await ports.record({}, 1, 'catalogue_search', {})
        turn.switch('widget-edit')
        await ports.record({}, 1, 'snapshot', {})
        for _ in range(5):
            await ports.complete([], [], {}, 0)
        with pytest.raises(TurnFailure):
            await ports.complete([], [], {}, 0)

    asyncio.run(execute())
    assert [c[0] for c in calls] == list(range(6))
    assert calls[0][1] == dict(phase='plan', tool_choice='required')
    assert records == [1, 2]
    assert turn.cost == 42


def test_failed_provider_attempt_is_retained_and_never_retried():
    from railway_engine.runtime.loop.turn_state import BudgetedPorts
    turn, _ = state()

    class Ports:
        def check(self, reserve=0): pass

        async def complete(self, *args, **kwargs):
            raise TurnFailure('MODEL_UNAVAILABLE', 'Unavailable', unresolved_attempt_id='reserved-call')

    async def execute():
        with pytest.raises(TurnFailure):
            await BudgetedPorts(Ports(), turn).complete([], [], {}, 0, phase='repair')

    asyncio.run(execute())
    assert turn.models == [dict(phase='repair', attempt_id='reserved-call', dispatched=True)]
    assert turn.cost is None


def test_settled_failure_keeps_its_receipt_identity_for_ledger_join():
    from railway_engine.runtime.loop.turn_state import BudgetedPorts
    turn, _ = state()

    class Ports:
        def check(self, reserve=0): pass

        async def complete(self, *args, **kwargs):
            error = TurnFailure('MODEL_UNAVAILABLE', 'Unavailable')
            error.model_attempt_id = 'settled-rejected-call'
            raise error

    async def execute():
        with pytest.raises(TurnFailure):
            await BudgetedPorts(Ports(), turn).complete([], [], {}, 0, phase='plan')

    asyncio.run(execute())
    assert turn.models[0]['attempt_id'] == 'settled-rejected-call'
    assert turn.cost is None  # the observer joins the actual ledger settlement


@pytest.mark.parametrize('stop', ['deadline', 'cancel'])
def test_settled_reply_keeps_receipt_when_stop_wins_delivery(stop):
    from railway_engine.runtime.loop.turn_state import BudgetedPorts
    turn, clock = state()

    class Ports:
        def check(self, reserve=0): pass

        async def complete(self, *args, **kwargs):
            if stop == 'deadline':
                clock.value = turn.deadline
            else:
                turn.cancel.set()
            return {'attempt_id': 'settled-at-stop', 'cost': {'settled': 17}}

    async def execute():
        with pytest.raises(TurnFailure) as error:
            await BudgetedPorts(Ports(), turn).complete([], [], {}, 0, phase='plan')
        assert error.value.code == ('TIMEOUT' if stop == 'deadline' else 'CANCELLED')

    asyncio.run(execute())
    assert turn.models == [dict(phase='plan', attempt_id='settled-at-stop', dispatched=True)]
    assert turn.cost == 17


def test_cancel_during_await_stops_following_work():
    from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
    import time
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    stopped = []

    class Ports:
        def check(self, reserve=0): pass

        async def complete(self, *args, **kwargs):
            turn.cancel.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(True)

    async def execute():
        with pytest.raises(TurnFailure) as error:
            await BudgetedPorts(Ports(), turn).complete([], [], {}, 0, phase='plan')
        assert error.value.code == 'CANCELLED'

    asyncio.run(execute())
    assert stopped == [True]
    assert len(turn.models) == 1 and turn.cost is None


@pytest.mark.parametrize('method', ['planning_context', 'compile_statistics'])
def test_host_preparation_obeys_the_same_turn_deadline(method):
    from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
    import time
    stopped = []

    class Ports:
        def check(self, reserve=0): pass

        async def waiting(self, *args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(True)

        planning_context = compile_statistics = waiting

    async def execute():
        turn = TurnState(deadline=time.monotonic()+0.02, cancel=asyncio.Event())
        ports = BudgetedPorts(Ports(), turn)
        # The outer timeout is a test guard; the turn must fail first with its
        # typed deadline error and join the cancelled preparation coroutine.
        with pytest.raises(TurnFailure) as error:
            await asyncio.wait_for(getattr(ports, method)({}), timeout=0.3)
        assert error.value.code == 'TIMEOUT'
        assert turn.models == [] and turn.tools == []

    asyncio.run(execute())
    assert stopped == [True]


def test_observation_retains_heard_text_as_host_owned_list():
    from railway_engine.runtime.loop.observation import ObservationBuilder
    turn, _ = state()
    heard = ['hungurary', '2015']
    observation = ObservationBuilder('00000000-0000-4000-8000-000000000001', turn, heard=heard)
    heard.append('injected-after-construction')
    assert observation.finish('cancelled')['heard'] == ['hungurary', '2015']
    assert ObservationBuilder('00000000-0000-4000-8000-000000000001', turn,
                              heard='user words').finish('cancelled')['heard'] == ['user words']


def test_observation_cells_keep_empty_reasons_and_exact_input_lineage():
    from railway_engine.runtime.loop.observation import ObservationBuilder
    from tests.engine.RL.test_agentic_answer import result
    turn,_=state()
    observation=ObservationBuilder('00000000-0000-4000-8000-000000000001',turn,heard=[])
    source=result()
    source['render_tables']['cell_lineage']={r['row_id']:{field:[{'record_id':r['row_id']}]
        for field in r['cells']} for r in source['data']}
    observation.executed([source])
    source['data'][0]['cells']['value']['value']='999'
    cells=observation.finish('answered')['cells']
    assert [c['value'] for c in cells]==['100','1',None,None]
    assert all(c['input_refs'] for c in cells)
    assert all(c['empty_reason']=='not_observed' for c in cells if c['value'] is None)


def test_real_pipeline_observation_matches_foundation_schema():
    from railway_engine.runtime.loop.observation import ObservationBuilder
    from railway_engine.calculations.contracts import validator
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from tests.engine.AP.fixtures import ask,snapshot,TERRITORIES,Q1
    turn,_=state()
    observation=ObservationBuilder('00000000-0000-4000-8000-000000000001',turn,heard=[Q1])
    observation.compiled(compile_ask(ask(),snapshot(),question=Q1,reference=ReferenceData(territories=TERRITORIES)))
    validator('schema/agentic-observation.schema.json').validate(observation.finish('checked'))
