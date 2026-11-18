"""Commit/cancel races retain checked widgets in observations and durable replay."""
import asyncio
from contextlib import asynccontextmanager
import threading
import time
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.runtime.loop import service
from railway_engine.runtime.loop.host import ask
from railway_engine.tools.workspace.service import WorkspaceTools
from tests.engine.RL.support import LocalPorts, Scripted


QUESTION = 'Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014'


@pytest.mark.parametrize('boundary', ['commit', 'receipt'])
@pytest.mark.parametrize('hosted', [False, True])
def test_committed_widget_survives_cancellation_and_exact_replay(db, ctx, monkeypatch, boundary, hosted):
    records, observed_events, committed = [], [], []
    model = Scripted()
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Cancellation proof'))
    client = str(uuid4())
    original = WorkspaceTools.call

    async def exercise():
        cancel = asyncio.Event()
        loop = asyncio.get_running_loop()
        def render(self, name, arguments, context):
            payload = original(self, name, arguments, context)
            if name == 'render_widget' and payload['ok']:
                committed.append({key: payload['data'][key] for key in ('widget_id', 'version')})
                if boundary == 'commit':
                    released = threading.Event()
                    def stop():
                        cancel.set()
                        loop.call_later(.02, released.set)
                    loop.call_soon_threadsafe(stop)
                    assert released.wait(2)
            return payload
        monkeypatch.setattr(WorkspaceTools, 'call', render)
        class Local(LocalPorts):
            async def widget(self, context, **ref):
                full = await super().widget(context, **ref)
                if boundary == 'receipt':
                    cancel.set()
                return full
        @asynccontextmanager
        async def open_local(context, cancel, deadline, *, observation_sink):
            from tests.engine.RL.routing_support import routed_ports
            yield routed_ports(Local(db, db, db, model, evidence_url='', workspace_url='', cancel=cancel,
                        deadline=deadline, observation_sink=observation_sink),'statistics')
        monkeypatch.setattr(service, 'open_ports', open_local)
        async def entry(workspace, conversation, message, **kwargs):
            from contextlib import aclosing
            async with aclosing(service.run_turn(workspace, conversation, message,
                    observation_sink=records.append, **kwargs)) as events:
                async for event in events:
                    observed_events.append(event)
                    yield event
        context = ctx | boot
        if hosted:
            first = await ask(db, context, QUESTION, client, entry=entry, cancel=cancel)
            calls = model.calls
            replay = await ask(db, context, QUESTION, client, entry=entry)
            assert replay['replayed'] and replay['events'] == first['events']
            assert model.calls == calls and len(records) == 1
            events = first['events']
        else:
            from railway_engine.runtime.loop.host import request
            message = request(context, QUESTION, client)
            context = stream.admit(message)['context']
            events = [e async for e in entry(context['workspace_id'], context['conversation_id'], message,
                context=context, cancel=cancel, deadline=time.monotonic()+45)]
        versions = db.execute('SELECT widget_id::text,version FROM serve.widget_version').fetchall()
        assert len(versions) == 1 and committed == [dict(widget_id=versions[0][0], version=versions[0][1])], events
        assert events[-1]['data']['status'] == 'cancelled'
        assert events[-1]['data']['widget_ids'] == [committed[0]['widget_id']]
        assert [e['data']['widget_id'] for e in events if e['type']=='data-widget'] == [committed[0]['widget_id']]
        assert len(records) == 1
        record = records[0]
        assert record['ask'] and record['pipeline'] and record['phases'] and record['cells']
        assert [e['data']['widget_id'] for e in record['events'] if e['type']=='data-widget'] == [committed[0]['widget_id']]
        assert record['terminal_reason'] == 'CANCELLED'
    asyncio.run(exercise())


@pytest.mark.parametrize('stop', ['aclose', 'host_cancel'])
@pytest.mark.parametrize('boundary', ['data-source', 'data-widget'])
def test_top_level_close_after_real_publication_retains_evidence(db, ctx, monkeypatch, stop, boundary):
    records = []
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Outer widget close'))
    from railway_engine.runtime.loop.host import request
    message = request(ctx | boot, QUESTION, str(uuid4()))
    context = stream.admit(message)['context']
    @asynccontextmanager
    async def open_local(context, cancel, deadline, *, observation_sink):
        from tests.engine.RL.routing_support import routed_ports
        yield routed_ports(LocalPorts(db, db, db, Scripted(), evidence_url='', workspace_url='', cancel=cancel,
            deadline=deadline, observation_sink=observation_sink),'statistics')
    monkeypatch.setattr(service, 'open_ports', open_local)
    async def exercise():
        generator = service.run_turn(context['workspace_id'], context['conversation_id'], message,
            context=context, cancel=asyncio.Event(), deadline=time.monotonic()+45, observation_sink=records.append)
        if stop == 'aclose':
            async for event in generator:
                if event['type'] == boundary:
                    break
            await generator.aclose()
        else:
            reached = asyncio.Event()
            async def host():
                from contextlib import aclosing
                async with aclosing(generator):
                    async for event in generator:
                        if event['type'] == boundary:
                            reached.set()
                            await asyncio.Event().wait()
            pending = asyncio.create_task(host())
            await asyncio.wait_for(reached.wait(), 20)
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        assert len(records) == 1 and records[0]['terminal_reason'] == 'CANCELLED'
        assert records[0]['ask'] and records[0]['pipeline'] and records[0]['phases'] and records[0]['cells']
        assert not records[0]['complete']
    asyncio.run(exercise())
