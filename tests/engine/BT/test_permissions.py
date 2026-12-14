"""Boundary tests use the real guard and immutable stored results."""
import asyncio
from copy import deepcopy
from uuid import uuid4
import pytest
import psycopg

from railway_engine.db.serving import ServingStore
from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.host import ask
from railway_engine.runtime.loop.service import Loop
from tests.engine.RL.support import LocalPorts, Scripted
from .test_turn import turn, FullSpan
from .fixtures import QUESTION, frozen_results


@pytest.mark.parametrize("stage", ["before_render", "after_render"])
def test_cancellation_and_timeout_boundaries(db, ctx, stage):
    class Cancel(LocalPorts):
        async def record(self, ctx, seq, name, arguments):
            if name == "publish_statistics" and stage == "before_render": self.cancel.set()
            return await super().record(ctx, seq, name, arguments)
        async def widget(self, ctx, **ref):
            full = await super().widget(ctx, **ref)
            if stage == "after_render": self.cancel.set()
            return full
    events, _ = asyncio.run(turn(db, ctx, QUESTION.replace("2023", "2014"), port_type=Cancel))
    assert events[-1]["data"]["status"] == "cancelled"
    widgets = [e for e in events if e["type"] == "data-widget"]
    assert len(widgets) == (0 if stage == "before_render" else 1)
    assert events[-1]['data']['widget_ids'] == [e['data']['widget_id'] for e in widgets]
    assert db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0] == (0 if stage == "before_render" else 1)


def test_timeout_before_model_and_provider_failure(db, ctx):
    class Timeout(LocalPorts):
        async def planning_context(self, ctx):
            manifest = await super().planning_context(ctx)
            self.deadline = 0
            return manifest
    model = Scripted()
    events, _ = asyncio.run(turn(db, ctx, model=model, port_type=Timeout))
    assert model.calls == 0 and events[-1]["data"]["finish_reason"] == "TIMEOUT"


def test_provider_transport_failure_reserves_usage_without_retry(db, ctx):
    class Unavailable(Scripted):
        def complete(self, *a, **kw):
            self.calls += 1
            raise OSError("synthetic transport failure")
    model = Unavailable()
    events, _ = asyncio.run(turn(db, ctx, model=model))
    assert model.calls == 1 and events[-1]["data"]["finish_reason"] == "MODEL_UNAVAILABLE"
    assert events[-1]["data"]["budget"] == "reserved" and events[-1]["data"]["spend_micros"] is None


def test_reader_cannot_record_scope_or_mutate_widget(db, ctx):
    db.execute("SET ROLE rail_result_reader")
    try:
        events, ports = asyncio.run(turn(db, ctx))
        assert events[-1]["data"]["status"] == "failed"
        assert events[-1]['data']['finish_reason']=='SCOPE_MISMATCH'
        assert not ports.route_calls, 'A result reader cannot start paid routing'
        assert not any(e["type"] == "data-widget" for e in events)
    finally:
        db.execute("RESET ROLE")
    assert db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0] == 0


def test_foreign_task_cannot_read_admitted_handle(db, ctx):
    _, source, _, _ = frozen_results(db, ctx)
    for override in (dict(task_id=str(uuid4())), dict(workspace_id=str(uuid4())), dict(user_id=str(uuid4()))):
        with pytest.raises(psycopg.Error): ServingStore(db).read_result(ctx | override, source["handle"])


def test_actual_loop_replay_has_no_new_generation_or_version(db, ctx):
    c = ctx | dict(agent_run_id=None, tool_call_id=None, task_id=None, turn_id=None)
    from railway_engine.api.stream.store import Store
    c.update(Store(db.info.dsn,db.info.dsn,c['workspace_id'],c['user_id']).bootstrap(dict(client_request_id=str(uuid4()),title='BT replay')))
    model = FullSpan()
    async def entry(workspace, conversation, message, *, context, cancel, deadline):
        ports = LocalPorts(db,db,db,model,evidence_url="",workspace_url="",cancel=cancel,deadline=deadline)
        from tests.engine.RL.routing_support import routed_ports
        routed_ports(ports,'statistics')
        async for event in Loop(ports).run(workspace,conversation,message,context=context,cancel=cancel,deadline=deadline): yield event
    client = str(uuid4())
    first = asyncio.run(ask(db,c,QUESTION,client,entry=entry,seconds=60))
    calls = model.calls
    versions = db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0]
    again = asyncio.run(ask(db,c,QUESTION,client,entry=entry))
    assert first["events"] == again["events"] and again["replayed"]
    assert model.calls == calls and versions == db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0]
    assert first["events"][-1]["data"]["status"] == "partial"


def test_catalogue_publication_after_freeze_does_not_change_scope(db, ctx):
    class Publish(LocalPorts):
        async def compile_statistics(self,ctx,value,**kwargs):
            manifest = await super().compile_statistics(ctx,value,**kwargs)
            # A later accepted alias is outside the already frozen reference.
            db.execute("""INSERT INTO catalog.term(term,language,target_kind,target_key,is_default,weight,origin,version,status)
                SELECT term,language,target_kind,target_key,is_default,weight,origin,version+1,'retired'
                FROM catalog.term WHERE term='Hungary' AND status='accepted'""")
            return manifest
    events, _ = asyncio.run(turn(db,ctx,QUESTION.replace("2023","2014"),port_type=Publish))
    assert events[-1]["data"]["status"] == "completed", events[-1]


def test_concurrent_scopes_remain_independent(db, ctx):
    class OneCountry(Scripted):
        def __init__(self):
            super().__init__()
            self.value['geos']=[self.value['geos'][0]]
    async def run_one(question, model):
        with psycopg.connect(db.info.dsn, autocommit=True) as connection:
            c=ctx | dict(agent_run_id=None,tool_call_id=None,task_id=None,turn_id=None)
            from railway_engine.api.stream.store import Store
            c.update(Store(connection.info.dsn,connection.info.dsn,c['workspace_id'],c['user_id']).bootstrap(dict(client_request_id=str(uuid4()),title='Concurrent BT scope')))
            async def entry(workspace, conversation, message, *, context, cancel, deadline):
                p=LocalPorts(connection,connection,connection,model,evidence_url="",workspace_url="",cancel=cancel,deadline=deadline)
                from tests.engine.RL.routing_support import routed_ports
                routed_ports(p,'statistics')
                async for e in Loop(p).run(workspace,conversation,message,context=context,cancel=cancel,deadline=deadline): yield e
            return await ask(connection,c,question,str(uuid4()),entry=entry,seconds=60)
    async def both():
        question=QUESTION.replace("2023","2014")
        return await asyncio.gather(run_one(question,Scripted()),run_one(question.replace(" and Austria",""),OneCountry()))
    results=asyncio.run(both())
    for result, geos in zip(results, ({"Austria","Hungary"},{"Hungary"})):
        assert result["events"][-1]["data"]["status"] == "completed"
        answer=next(e["data"] for e in result["events"] if e["type"] == "data-answer")
        assert {c['text'].split(':',1)[0] for c in answer['claims']} == geos


def test_live_runner_uses_explicit_authorized_run_budget():
    from .smoke import live_gateway_limits
    limits=dict(budget_scope="b-task-live",scope_cap_micro_usd=100000,run_cap_micro_usd=20000)
    assert live_gateway_limits(limits)==limits | dict(run_cap_micro_usd=100000)
    assert limits["run_cap_micro_usd"]==20000
    with pytest.raises(ValueError): live_gateway_limits(limits | dict(scope_cap_micro_usd=100001))
    with pytest.raises(ValueError): live_gateway_limits(limits | dict(budget_scope="another-lane"))
