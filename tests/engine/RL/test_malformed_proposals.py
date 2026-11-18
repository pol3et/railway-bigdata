"""D4: replay the measured malformed decline through the production ports."""
import asyncio
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest

from railway_engine.api.stream.store import Store
from railway_engine.ask.wire import encode_ask
from tests.engine.AP.test_statistics_ports import request as planned_ask, QUESTION
from tests.engine.RL import test_planner_runtime as runtime_tests


def malformed_ask():
    # Canonical form of b-ag2-eval/a5-measured/D2-understood.json. encode_ask
    # supplies current wire presence fields without correcting the proposal.
    return dict(schema='ask/2', skill='statistics', assumptions=[],
        frequency=dict(value='A', origin={'default':'Annual frequency for a year-specific country comparison.'}),
        geo_set={'id':'all_reporting', 'from':{'heard':'all countries'}},
        geos=[{'id':'AT', 'from':{'heard':'AT'}}],
        highlight=[{'id':'AT', 'from':{'heard':'AT'}}],
        measures=[{'metric':'rail passengers', 'from':{'heard':'rail passengers'}}],
        missing='keep_gaps', normalization=None, not_applied=[],
        outputs=[{'highlight':True, 'show':'step', 'step':1}],
        period={'from':None, 'to':'2025', 'origin':{'heard':'in 2025'}},
        publisher=None, steps=[{'op':'select_point', 'period':'2025'}, {'op':'rank', 'order':'desc'}])


def decline(value):
    return dict(name='decline', arguments=dict(reason='The requested scope could not be compiled.',
        alternatives=[dict(label='Try a held measure', ask=encode_ask(value))]))


def scripted_repairs(monkeypatch):
    class RepairPorts(runtime_tests.ScriptedPorts):
        async def complete(self, messages, tools, ctx, step, **kwargs):
            self.model_calls += 1
            if not hasattr(self, 'planning_calls'):
                self.planning_calls = []
            self.planning_calls.append((deepcopy(messages), kwargs))
            assert kwargs['phase'] in ('plan', 'repair')
            assert kwargs['tool_choice'] == 'required'
            call = next(self.calls)
            assert call['name'] in {tool['name'] for tool in tools}
            return dict(tool_call=call | dict(call_id=str(uuid4())),
                        model_attempt_id=str(uuid4()), cost={'settled':0})
    monkeypatch.setattr(runtime_tests, 'ScriptedPorts', RepairPorts)


@pytest.mark.parametrize('route', ['statistics', 'refusal'])
def test_measured_malformed_decline_gets_one_repair_and_checked_alternative(db, ctx, monkeypatch, route):
    from railway_engine.ask import runtime
    read_catalogue = runtime._read_catalogue
    database_errors = []
    def read(*args, **kwargs):
        try:
            return read_catalogue(*args, **kwargs)
        except psycopg.Error as exc:
            database_errors.append((exc.sqlstate, str(exc)))
            raise
    monkeypatch.setattr(runtime, '_read_catalogue', read)
    scripted_repairs(monkeypatch)
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='D4 repair proof'))
    request = runtime_tests.text_request(boot, QUESTION+'; compare all countries in 2025, highlighting AT.')
    calls = [decline(malformed_ask()), decline(planned_ask())]
    events, live, ports, observation = asyncio.run(runtime_tests.run_request(db, stream, request, calls, route=route))
    assert events[-1]['data']['status'] == 'needs_input', (database_errors, repr(events))
    assert not database_errors
    assert [kw['phase'] for _, kw in ports.planning_calls] == ['plan', 'repair']
    assert 'ASK_SCHEMA' in str(ports.planning_calls[1][0])
    assert observation['compile_attempts'][0]['accepted'] is False
    assert not any(event['type'] == 'data-widget' for event in events)
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0
    choices = next(event['data']['options'] for event in events if event['type'] == 'data-question')
    chip = boot | dict(client_request_id=str(uuid4()), message=None, selection=[], answer_to=None,
                       action=choices[0]['action'])
    answered, _, chip_ports, _ = asyncio.run(runtime_tests.run_request(db, stream, chip))
    assert answered[-1]['data']['status'] == 'completed', answered
    assert chip_ports.model_calls == 0


@pytest.mark.parametrize('terminal', ['decline', 'submit_plan', 'ask_user'])
def test_repeated_malformed_scope_refuses_after_one_repair(db, ctx, monkeypatch, terminal):
    from railway_engine.ask.wire import encode_patch
    scripted_repairs(monkeypatch)
    value = malformed_ask()
    if terminal == 'decline':
        call = decline(value)
    elif terminal == 'submit_plan':
        call = dict(name=terminal, arguments=dict(ask=encode_ask(value), patch=None, base_ref=None))
    else:
        call = dict(name=terminal, arguments=dict(question='Choose a scope.', base_ask=encode_ask(value),
            options=[dict(id=str(i), label='Choice', patch=encode_patch({'outputs':[{'show':'series'}]}))
                     for i in range(2)]))
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='D4 repair bound'))
    events, _, ports, observation = asyncio.run(runtime_tests.run_request(db, stream,
        runtime_tests.text_request(boot), [deepcopy(call) for _ in range(3)]))
    assert events[-1]['data']['status'] == 'refused', repr(events)
    assert [kw['phase'] for _, kw in ports.planning_calls] == ['plan', 'repair']
    assert len(observation['compile_attempts']) == 2
    assert not any(event['type'] in ('data-widget', 'data-question') for event in events)
    assert 'unavailable' not in str(events).lower()


@pytest.mark.parametrize('invalid_first', [False, True])
def test_malformed_alternative_cannot_hide_an_already_checked_choice(db, ctx, monkeypatch, invalid_first):
    scripted_repairs(monkeypatch)
    call = decline(planned_ask())
    invalid = decline(malformed_ask())['arguments']['alternatives'][0]
    call['arguments']['alternatives'].insert(0 if invalid_first else 1, invalid)
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='D4 checked survivor'))
    events, _, ports, _ = asyncio.run(runtime_tests.run_request(db, stream,
        runtime_tests.text_request(boot), [call]))
    assert events[-1]['data']['status'] == 'needs_input', repr(events)
    assert ports.model_calls == 1
    assert any(event['type'] == 'data-question' for event in events)
    assert 'rail passengers' not in str(events)
