"""QA terminal causes must survive publication even when source cells exist."""
import asyncio
import time
from types import SimpleNamespace
from uuid import UUID

import pytest

from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.turn_state import TurnState


@pytest.mark.parametrize('code,words', [
    ('TIMEOUT', 'time limit'), ('BUDGET_REACHED', 'limit'),
    ('CHECK_FAILED', 'checks'), ('CANCELLED', 'cancelled'),
    ('INVALID_MODEL_OUTPUT', 'valid plan'), ('NO_PROGRESS', 'progress'),
    ('PLANNING_FAILED', 'plan'), ('NO_VALID_OPTIONS', 'alternatives'),
])
def test_terminal_cause_has_plain_message_and_next_step(monkeypatch, code, words):
    from railway_engine.runtime.loop import statistics_turn
    async def stop(*args, **kwargs):
        raise TurnFailure(code, 'private implementation detail')
    monkeypatch.setattr(statistics_turn, 'selected_reading', stop)
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    raw = SimpleNamespace(check=lambda reserve=0: None, observe=lambda record: None)
    skill = SimpleNamespace(skill=SimpleNamespace(id='statistics', version='1', operations=(), rules=(), pins_sha256='a'*64))
    async def run():
        return [e async for e in statistics_turn.run_statistics(raw,
            dict(message={'text':'held passengers'}, selection=[], action=None),
            {'agent_run_id':str(UUID(int=1))}, turn=turn, skill_run=skill)]
    events = asyncio.run(run())
    terminal_code = 'CHECK_FAILED:selected_reading:TurnFailure' if code == 'CHECK_FAILED' else code
    assert events[-1]['data']['finish_reason'] == terminal_code
    answer = next((e['data'] for e in events if e['type']=='data-answer'), None)
    assert answer and answer.get('limitation'), events
    notice = answer['limitation']
    assert notice['code'] == terminal_code and words in notice['message']
    assert any(word in notice['message'].lower() for word in ('retry', 'try again', 'choose', 'narrow', 'ask again'))
    assert 'not held' not in notice['message'] and 'No accepted statistics' not in notice['message']
    assert 'private implementation detail' not in str(events)


def test_planning_no_evidence_does_not_assert_catalogue_absence():
    from railway_engine.runtime.loop.limitations import statistics_limitation
    notice = statistics_limitation('NO_EVIDENCE', planning=True)
    assert notice['reason'] == 'planning_failed'
    assert 'No accepted statistics' not in notice['message']


def test_not_applied_is_not_evidence_that_data_is_not_held():
    from railway_engine.runtime.loop.publication import answer_projection
    from tests.engine.RL.test_agentic_answer import result
    pipeline=SimpleNamespace(highlight=(),not_applied=[dict(text='per person',why='unsupported_operation')],
        coverage=dict(expected=2,observed=1,missing=[]))
    source=result('stats_query');source['columns']=source['columns'][:-1]
    answer,_=answer_projection(pipeline,[source],[],status='partial')
    omission=next(item for item in answer['coverage'] if item['scope']=='per person')
    assert omission['state']=='refused'
    assert 'unsupported operation' in omission['detail']
