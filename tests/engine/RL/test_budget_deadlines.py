"""Optional calls must leave time to publish checked evidence."""
import asyncio

import pytest

from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
from tests.engine.RL.test_agentic_planning import fixture, submit
from tests.engine.RL.test_summary_draft import fixture as summary_fixture


@pytest.mark.parametrize('safe', [True, False])
def test_repair_that_cannot_fit_returns_checked_recovery(monkeypatch, safe):
    run, raw, turn, observation = fixture(monkeypatch, [submit()], reject=1, safe=safe)
    original = raw.complete
    async def slow_plan(*args, **kwargs):
        reply = await original(*args, **kwargs)
        turn.clock = lambda: turn.deadline - 15
        return reply
    raw.complete = slow_plan
    outcome = asyncio.run(run())
    assert len(raw.calls) == 1 and turn.repairs == 0
    assert outcome.frozen if safe else len(outcome.options) == 2
    assert 'time' in outcome.qualification.lower()
    assert observation.record['phases'][0]['model_attempt_id'] is None


def test_repair_without_checked_recovery_keeps_timeout(monkeypatch):
    run, raw, turn, _ = fixture(monkeypatch, [submit()], reject=20)
    original = raw.complete
    async def slow_plan(*args, **kwargs):
        reply = await original(*args, **kwargs)
        turn.clock = lambda: turn.deadline - 15
        return reply
    raw.complete = slow_plan
    with pytest.raises(TurnFailure) as caught:
        asyncio.run(run())
    assert caught.value.code == 'TIMEOUT'
    assert len(raw.calls) == 1


def test_narrator_is_skipped_when_expected_latency_cannot_fit():
    from types import SimpleNamespace
    from railway_engine.runtime.loop.summary import summarize
    answer, result = summary_fixture()
    turn = TurnState(deadline=45, cancel=asyncio.Event(), clock=lambda: 0)
    turn.clock = lambda: 35
    async def forbidden(*args, **kwargs):
        pytest.fail('narrator cannot fit its expected latency plus finishing reserve')
    ports = BudgetedPorts(SimpleNamespace(complete=forbidden, check=lambda reserve=0: None), turn)
    summary = asyncio.run(summarize(ports, {}, answer, [result], turn=turn))
    assert summary['source'] == 'fallback' and summary['sentences']
    assert 'time' in ' '.join(answer['limitations']).lower()


def test_latency_estimate_uses_observed_call_duration():
    turn = TurnState(deadline=45, cancel=asyncio.Event(), clock=lambda: 0)
    turn.model_durations.append(('plan', 18))
    turn.clock = lambda: 15
    assert not turn.model_fits('repair')  # 22.5s estimate + 12s reserve > 30s


@pytest.mark.parametrize('durations', [
    [('route', 4.288), ('plan', 4.928), ('plan', 6.048), ('repair', 6.005)],
    [('route', 3.644), ('plan', 6.390)],
    [('route', 3.922), ('plan', 7.686)],
])
def test_run1_narration_skips_calls_slower_than_dispatch_allowance(durations):
    from types import SimpleNamespace
    from railway_engine.runtime.loop.summary import summarize
    answer, result = summary_fixture()
    turn = TurnState(deadline=45, cancel=asyncio.Event(), clock=lambda: 0)
    turn.model_durations = durations
    async def forbidden(*args, **kwargs):
        pytest.fail('run 1 provider durations exceed optional narration allowance')
    ports = BudgetedPorts(SimpleNamespace(complete=forbidden, check=lambda reserve=0: None), turn)
    summary = asyncio.run(summarize(ports, {}, answer, [result], turn=turn))
    assert summary['source'] == 'fallback' and summary['sentences']
    assert turn.models == [] and turn.cost == 0


def test_final_admission_accounts_for_provider_setup_and_receipt_allowance():
    turn = TurnState(deadline=45, cancel=asyncio.Event(), clock=lambda: 0)
    turn.model_durations = [('route', 3.5)]
    # 4.375s expected exceeds the five-second dispatch cap after setup reserve.
    assert not turn.model_fits('final')


def test_budget_admission_reason_reaches_turn():
    from types import SimpleNamespace
    from railway_engine.models.settings import BudgetExhausted
    from tests.engine.RL.test_model_receipts import planning
    class Gateway:
        settings = SimpleNamespace(role=lambda role: {'priority':'interactive'})
        def complete(self, *args, **kwargs):
            raise BudgetExhausted('scope_cap')
    run, turn, _ = planning(Gateway())
    with pytest.raises(TurnFailure) as caught:
        asyncio.run(run())
    assert caught.value.code == 'BUDGET_EXHAUSTED'
    assert 'budget is used up' in str(caught.value)
    assert turn.cost == 0  # Admission refused before any reservation/provider call.


def test_checked_published_values_survive_later_deadline(db, ctx, monkeypatch):
    from uuid import uuid4
    from railway_engine.api.stream.store import Store
    from railway_engine.runtime.loop import gap_offers
    from tests.engine.RL.test_planner_runtime import run_request, text_request, plan_calls, planned_ask
    async def expired(*args, **kwargs):
        raise TurnFailure('TIMEOUT', 'Scripted deadline after checked publication')
    monkeypatch.setattr(gap_offers, 'build_gap_offers', expired)
    store = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = store.bootstrap(dict(client_request_id=str(uuid4()),title='Checked timeout fallback'))
    events, live, _, observation = asyncio.run(run_request(db,store,text_request(boot),plan_calls(planned_ask())))
    assert events[-1]['data']['finish_reason'] == 'BUDGET_REACHED'
    assert events[-1]['data']['status'] == 'partial'
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['claims'] and answer['summary']['source'] == 'fallback'
    assert observation['cells'] and 'TIMEOUT' not in events[-1]['data']['finish_reason']
    replay = store.read(live['agent_run_id'])
    assert any(e['event']['type'] == 'data-answer' and e['event']['data']['claims'] for e in replay['events'])


def test_real_compiler_recovery_without_repair_call(db, ctx, monkeypatch):
    from uuid import uuid4
    from railway_engine.api.stream.store import Store
    from tests.engine.RL.test_planner_runtime import run_request, text_request, plan_calls, planned_ask
    monkeypatch.setattr(TurnState, 'model_fits', lambda self, phase: phase != 'repair')
    value = planned_ask()
    value['period'] = dict(value['period'], **{'from':'2040','to':'2041','origin':{'heard':'2040-2041'}})
    value['steps'] = []
    value['outputs'] = [{'show':'series'}]
    store = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = store.bootstrap(dict(client_request_id=str(uuid4()),title='Checked repair deadline'))
    request = text_request(boot,text='rail passenger kilometres AT 2040-2041')
    events, _, _, observation = asyncio.run(run_request(db,store,request,plan_calls(value)))
    assert events[-1]['data']['status'] in ('completed','partial','needs_input'), events
    assert not any(c['phase'] == 'repair' for c in observation['model_calls'])
    assert any(e['type'] in ('data-widget','data-question') for e in events)
    assert 'not enough time' in str(events).lower()
