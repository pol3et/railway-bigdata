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
    assert first['heard'] == 'passengers'
    assert first['model_calls'] == [{'phase': 'plan', 'attempt_id': None, 'dispatched': True}]
    assert not first['complete']
