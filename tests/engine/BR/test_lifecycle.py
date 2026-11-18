import asyncio
import time
from uuid import uuid4

import psycopg
import pytest

from railway_engine.runtime.loop import host
from railway_engine.api.stream.http import terminal
from railway_engine.api.stream.store import Store
from tests.engine.RL.test_host import fresh_context


def test_cli_has_lease_and_durable_replay(db, ctx):
    ctx = fresh_context(db, ctx)
    calls = []
    async def entry(*args, context, **kwargs):
        calls.append(1)
        assert db.execute('SELECT active FROM conv.run_control WHERE run_id=%s',
                          (context['agent_run_id'],)).fetchone() == (True,)
        yield terminal(context['agent_run_id'], 'completed', 'test')
    client = str(uuid4())
    first = asyncio.run(host.ask(db, ctx, 'Compare rail passengers', client, entry=entry))
    second = asyncio.run(host.ask(db, ctx, 'Compare rail passengers', client, entry=entry))
    assert calls == [1]
    assert second['replayed'] and first['events'] == second['events']
    assert db.execute('SELECT count(*) FROM conv.stream_event WHERE run_id=%s',
                      (first['run_id'],)).fetchone()[0] == 1


def test_safe_model_failure_detail_is_persisted_and_replayed(db, ctx):
    ctx = fresh_context(db, ctx)
    detail = dict(exception_class='ModelUnavailable', message='Request exceeds conservative input capacity')
    async def entry(*args, context, **kwargs):
        event = terminal(context['agent_run_id'], 'failed', 'MODEL_UNAVAILABLE')
        event['data']['failure_detail'] = detail
        yield event
    client = str(uuid4())
    first = asyncio.run(host.ask(db, ctx, 'Statistics admission proof', client, entry=entry))
    replay = asyncio.run(host.ask(db, ctx, 'Statistics admission proof', client, entry=entry))
    assert first['events'][-1]['data']['failure_detail'] == detail
    assert replay['replayed'] and replay['events'] == first['events']
    assert db.execute("SELECT totals->'failure_detail' FROM conv.agent_run WHERE id=%s",
                      (first['run_id'],)).fetchone()[0] == detail


@pytest.mark.parametrize('question', ['', '   ', None, 'x'*20001], ids=['empty','blank','missing','long'])
def test_invalid_question_never_admitted(db, ctx, question):
    ctx = fresh_context(db, ctx)
    with pytest.raises(ValueError):
        asyncio.run(host.ask(db, ctx, question, str(uuid4())))
    assert db.execute('SELECT count(*) FROM conv.agent_run WHERE conversation_id=%s',
                      (ctx['conversation_id'],)).fetchone()[0] == 0


def test_expired_cli_is_reconciled_without_generation(db, ctx):
    ctx = fresh_context(db, ctx)
    request_id = str(uuid4())
    admitted, _, _ = host.admit(db, ctx, 'Compare passengers', request_id)
    run = admitted['agent_run_id']
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s", (run,))
    async def forbidden(*args, **kwargs):
        pytest.fail('Recovery repeated generation')
        yield
    result = asyncio.run(host.ask(db, ctx, 'Compare passengers', request_id, entry=forbidden))
    assert result['replayed']
    assert result['events'][-1]['data']['status'] == 'failed'
    assert result['events'][-1]['data']['spend_micros'] is None
    assert db.execute('SELECT active FROM conv.run_control WHERE run_id=%s', (run,)).fetchone() == (False,)


def test_active_duplicate_and_changed_identity_refuse(db, ctx):
    from railway_engine.runtime.loop.ports import TurnFailure
    ctx = fresh_context(db, ctx)
    client = str(uuid4())
    host.admit(db, ctx, 'Compare passengers', client)
    with pytest.raises(TurnFailure, match='active'):
        asyncio.run(host.ask(db, ctx, 'Compare passengers', client))
    with pytest.raises(psycopg.errors.SerializationFailure):
        asyncio.run(host.ask(db, ctx, 'Different question', client))


def test_recovery_preserves_committed_widget_once(db, ctx):
    from contextlib import aclosing
    from tests.engine.RL.support import LocalPorts, Scripted
    from tests.engine.RL.routing_support import routed_ports
    from railway_engine.runtime.loop.service import Loop
    ctx = fresh_context(db, ctx)
    client = str(uuid4())
    question = 'Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014'
    c, message, _ = host.admit(db, ctx, question, client)
    run = c['agent_run_id']
    async def commit_first_widget():
        cancel = asyncio.Event()
        deadline = time.monotonic()+45
        model = Scripted()
        # One native-series output makes the single-widget recovery invariant
        # independent of the planner's default derived comparison outputs.
        model.value['steps'] = []
        model.value['outputs'] = [{'show': 'series'}]
        ports = LocalPorts(db,db,db,model,evidence_url='',workspace_url='',cancel=cancel,deadline=deadline)
        routed_ports(ports,'statistics')
        # Simulate interruption after exactly one commit, before the host
        # persists stream events.
        async with aclosing(Loop(ports).run(c['workspace_id'],c['conversation_id'],message,
                context=c,cancel=cancel,deadline=deadline)) as stream:
            async for event in stream:
                if event['type'] == 'data-widget':
                    return event
        pytest.fail('The real planner did not commit a widget')
    widget = asyncio.run(commit_first_widget())
    assert c['agent_run_id'] == run
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s", (run,))
    async def forbidden(*args, **kwargs):
        pytest.fail('Recovery repeated generation')
        yield
    result = asyncio.run(host.ask(db, ctx, question, client, entry=forbidden))
    assert result['run_id'] == run and result['replayed']
    recovered = [e for e in result['events'] if e['type'] == 'data-widget']
    assert len(recovered) == 1
    assert recovered[0]['data']['version'] == widget['data']['version']
    assert recovered[0]['data']['widget_id'] == widget['data']['widget_id']
    assert result['events'][-1]['data']['status'] == 'partial'
    assert result['events'][-1]['data']['widget_ids'] == [widget['data']['widget_id']]
    assert db.execute('SELECT active FROM conv.run_control WHERE run_id=%s', (run,)).fetchone() == (False,)
    assert db.execute("SELECT count(*) FROM conv.stream_event WHERE run_id=%s AND event->>'type'='data-widget'", (run,)).fetchone() == (1,)
    assert asyncio.run(host.ask(db, ctx, question, client, entry=forbidden))['events'] == result['events']


def test_setup_failure_preserves_unknown_spend(monkeypatch, ctx):
    from contextlib import asynccontextmanager
    from railway_engine.runtime.loop import service
    from railway_engine.runtime.loop.ports import TurnFailure
    context = ctx | {'agent_run_id': str(uuid4())}
    message = host.request(context, 'Compare passengers', str(uuid4()))
    opened = []
    @asynccontextmanager
    async def unavailable(admitted, *args, **kwargs):
        opened.append(admitted)
        raise TurnFailure('TIMEOUT','Uncertain paid attempt',unresolved_attempt_id=str(uuid4()))
        yield
    monkeypatch.setattr(service,'open_ports',unavailable)
    async def run():
        return [event async for event in service.run_turn(context['workspace_id'],context['conversation_id'],message,
            context=context,cancel=asyncio.Event(),deadline=time.monotonic()+45)]
    events=asyncio.run(run())
    assert opened == [context]
    assert events[-1]['type'] == 'data-run'
    assert events[-1]['data']['status'] == 'failed'
    assert events[-1]['data']['finish_reason'] == 'TIMEOUT'
    assert events[-1]['data']['spend_micros'] is None
    assert events[-1]['data']['budget']=='reserved'


def test_heartbeat_error_cancels_runtime(db,ctx,monkeypatch):
    from railway_engine.runtime import lifecycle
    ctx=fresh_context(db,ctx)
    s=host.store_for(db,ctx)
    a=s.admit(host.request(ctx,'Compare passengers',str(uuid4())))
    original=lifecycle.call
    async def failing_heartbeat(io,operation,**payload):
        if operation=='heartbeat':raise RuntimeError('Synthetic heartbeat outage')
        return await original(io,operation,**payload)
    monkeypatch.setattr(lifecycle,'call',failing_heartbeat)
    observed=[]
    async def runtime(*args,cancel,**kwargs):
        try:await asyncio.wait_for(cancel.wait(),4)
        except TimeoutError:pass
        observed.append(cancel.is_set())
        yield terminal(a['run_id'],'cancelled','CANCELLED')
    asyncio.run(lifecycle.produce(s,runtime,a,asyncio.Event()))
    assert observed==[True]


def test_cli_cancellation_returns_the_durable_terminal(db,ctx):
    ctx=fresh_context(db,ctx)
    async def runtime(*args,cancel,context,**kwargs):
        cancel.set()
        yield terminal(context['agent_run_id'],'completed','ignored-after-cancel')
    result=asyncio.run(host.ask(db,ctx,'Compare passengers',str(uuid4()),entry=runtime))
    assert result['events'][-1]['data']['status']=='cancelled'
    assert db.execute('SELECT active FROM conv.run_control WHERE run_id=%s',(result['run_id'],)).fetchone()==(False,)


def test_cli_longer_allowance_keeps_standard_persisted_deadline(db,ctx):
    from datetime import UTC,datetime
    ctx=fresh_context(db,ctx)
    started=datetime.now(UTC)
    async def runtime(*args,context,**kwargs):
        yield terminal(context['agent_run_id'],'completed','done')
    result=asyncio.run(host.ask(db,ctx,'Compare passengers',str(uuid4()),entry=runtime,seconds=60))
    expires=db.execute('SELECT deadline_at FROM conv.run_control WHERE run_id=%s',(result['run_id'],)).fetchone()[0]
    assert (expires-started).total_seconds()<=45.1
    assert result['events'][-1]['data']['status']=='completed'


@pytest.mark.parametrize('result', [0, 2], ids=['passed', 'failed'])
def test_bootstrap_qualification_closes_its_stream_lease(db, ctx, monkeypatch, tmp_path, result):
    from railway_engine.api.stream.bootstrap import qualify_model
    from railway_engine.models import cli, composition
    profile = composition.scripted_profile()
    monkeypatch.setattr(composition, 'resolve_profile', lambda: profile)
    monkeypatch.setattr(cli, 'require_live_configuration', lambda _: None)
    monkeypatch.setattr(cli, 'main', lambda _: result)
    monkeypatch.setenv('RAIL_API_DATABASE_URL', db.info.dsn)
    monkeypatch.setenv('RAIL_DEMO_WORKSPACE_ID', ctx['workspace_id'])
    monkeypatch.setenv('RAIL_DEMO_USER_ID', ctx['user_id'])
    monkeypatch.setenv('RAIL_MODEL_QUALIFICATION', str(tmp_path / 'qualification.json'))
    monkeypatch.setenv('RAIL_QUALIFICATION_PREFLIGHT', composition.identity_sha256(profile))
    if result:
        with pytest.raises(ValueError, match='qualification failed'):
            qualify_model()
    else:
        qualify_model()
    run = db.execute("SELECT r.id,r.status,c.active FROM conv.agent_run r JOIN conv.run_control c ON c.run_id=r.id "
                     "JOIN conv.conversation v ON v.id=r.conversation_id WHERE v.title='Selected model text/tool qualification' "
                     "ORDER BY r.started_at DESC LIMIT 1").fetchone()
    assert run[1] == ('completed' if result == 0 else 'failed')
    assert run[2] is False
    events = db.execute('SELECT event FROM conv.stream_event WHERE run_id=%s', (run[0],)).fetchall()
    assert events[-1][0]['data']['finish_reason'] == 'model_qualification'
