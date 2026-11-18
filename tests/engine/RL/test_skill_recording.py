"""Durable attribution survives runtime setup failure, cancellation and retry."""
import asyncio
from copy import deepcopy
import time

import psycopg
import pytest
from psycopg.types.json import Jsonb

from railway_engine.api.stream.store import Store
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import select
from railway_engine.runtime.loop.ports import Ports


def message(ctx, text='What can I research?'):
    from railway_engine.runtime.loop.host import request
    return request(ctx, text, 'skills-recording')


def skill(text='What can I research?'):
    return SkillRun(select(dict(message=dict(text=text), selection=[], answer_to=None)))


def test_selection_write_is_scoped_idempotent_and_preserves_immutable_fields(db, ctx):
    run = skill()
    before = db.execute('SELECT to_jsonb(a) FROM conv.agent_run a WHERE id=%s', (ctx['agent_run_id'],)).fetchone()[0]
    def record(context, value):
        return db.execute('SELECT conv.record_skill_selection(%s,%s)', (Jsonb(context),Jsonb(value))).fetchone()[0]
    row = record(ctx, run.record())
    assert record(ctx, run.record()) == row
    assert row['route_plans'] == [run.selection.entry()]
    assert row['prompt_manifest_version'] == run.selection.registry_digest
    immutable = set(before) - {'route_plans', 'prompt_profile', 'budget_profile', 'prompt_manifest_version'}
    assert {k:before[k] for k in immutable} == {k:row[k] for k in immutable}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        record(ctx | dict(task_id='00000000-0000-0000-0000-000000000099'),run.record())
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        record(ctx, skill('Index to 2010').record())


def test_finish_records_outcome_and_tool_sequence_range(db, ctx):
    from railway_engine.db.serving import ServingStore
    run = skill()
    db.execute('SELECT conv.record_skill_selection(%s,%s)', (Jsonb(ctx),Jsonb(run.record())))
    store = ServingStore(db)
    store.record_tool_call(ctx | dict(tool_call_id=None),dict(seq=3,attempt_no=1,mcp_server='rail-evidence',tool_name='snapshot',contract_version='1',args={},allowed=True,status='ok'))
    result=store.finish_run(ctx,ctx['agent_run_id'],dict(status='refused',terminal_reason='synthetic refusal'))
    entry=result['route_plans'][0]
    assert entry['skill_id']=='capabilities' and entry['decision']=='refuse'
    assert entry['first_tool_seq']==1 and entry['last_tool_seq']==3
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        db.execute('SELECT conv.record_skill_selection(%s,%s)', (Jsonb(ctx),Jsonb(run.record())))


def test_model_calls_get_skill_role_and_version_without_changing_prefix():
    from railway_engine.runtime.loop.service import definitions
    calls=[]
    class Gateway:
        from types import SimpleNamespace
        planning_qualified=True
        settings=SimpleNamespace(role=lambda role:{'priority':'interactive'})
        def complete(self,*args,**kwargs):
            calls.append((args,kwargs))
            return dict(cost=dict(settled=0))
    run=skill('Compare annual railway traffic in Austria 2010 to 2014')
    ports=Ports(None,None,None,Gateway(),evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
    ports.skill_run=run
    messages=[dict(role='system',content=run.instructions),dict(role='user',content='synthetic')]
    asyncio.run(ports.complete(messages,run.definitions(),dict(agent_run_id='synthetic'),0,phase='plan',tool_choice='required'))
    args,kwargs=calls[0]
    from railway_engine.runtime.loop.policy import isolate_sources
    assert args[0]=='analyst' and args[1]==isolate_sources(messages) and args[2]==run.definitions()
    assert kwargs['prompt_version']==f'skill:statistics@{run.skill.version}'
    assert kwargs['tool_choice']=='required'


def test_model_and_tools_cannot_exceed_selected_allowlist():
    ports=Ports(None,None,None,None,evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
    ports.skill_run=skill('What can I research?')
    from railway_engine.runtime.loop.ports import TurnFailure
    with pytest.raises(TurnFailure,match='selected skill'):
        asyncio.run(ports.complete([], [dict(name='stats_query')], {}, 0))
    with pytest.raises(TurnFailure,match='selected skill'):
        asyncio.run(ports.tool('stats_query', {}, {}))


@pytest.mark.parametrize('outcome', ['setup_failure', 'cancel'])
def test_admission_keeps_selection_empty_when_routing_never_starts(db, ctx, outcome):
    from .test_host import fresh_context
    from railway_engine.runtime.loop.host import store_for
    from railway_engine.runtime.lifecycle import terminal
    ctx=fresh_context(db,ctx)
    store=store_for(db,ctx)
    request=message(ctx)
    admission=store.admit(request)
    run_id=admission['run_id']
    def read():
        return db.execute('SELECT route_plans,prompt_manifest_version FROM conv.agent_run WHERE id=%s',(run_id,)).fetchone()
    before=read()
    assert before[0] == []
    if outcome=='cancel':
        store.cancel(run_id)
    else:
        store.finish(admission['context'],terminal(run_id,'failed','CONFIGURATION_MISSING'))
    assert store.admit(request)['replayed']
    assert read()==before
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(run_id,)).fetchone()[0]==0


def test_lookup_keeps_statistics_attribution_and_old_bundle_is_disabled(db,ctx):
    from dataclasses import replace
    from railway_engine.skills.registry import default_registry
    comparison=skill('AT rail passenger kilometres 2014')
    assert comparison.skill.id=='statistics'
    with pytest.raises(ValueError,match='Only active'):
        SkillRun(replace(comparison.selection,skill=default_registry().skills['stats-lookup']))
    def record(run):
        return db.execute('SELECT conv.record_skill_selection(%s,%s)',(Jsonb(ctx),Jsonb(run.record()))).fetchone()[0]
    record(comparison)
    assert record(comparison)['route_plans'][0]['skill_id']=='statistics'
    assert record(comparison)['route_plans'][0]['skill_id']=='statistics'


def test_initial_selection_can_attach_to_legacy_running_turn(db,ctx):
    from railway_engine.db.serving import ServingStore
    ServingStore(db).record_tool_call(ctx | dict(tool_call_id=None),dict(seq=2,attempt_no=1,mcp_server='rail-workspace',
        tool_name='step_rescale',contract_version='1',args={},allowed=True,status='ok'))
    run=skill('Index to 2010')
    result=db.execute('SELECT conv.record_skill_selection(%s,%s)',(Jsonb(ctx),Jsonb(run.record()))).fetchone()[0]
    assert result['route_plans']==[run.selection.entry()]


def test_identical_terminal_payload_retry_keeps_enriched_selection(db,ctx):
    from railway_engine.db.serving import ServingStore
    run=skill()
    db.execute('SELECT conv.record_skill_selection(%s,%s)',(Jsonb(ctx),Jsonb(run.record())))
    payload=dict(status='completed',route_plans=[],terminal_reason='synthetic completion')
    store=ServingStore(db)
    first=store.finish_run(ctx,ctx['agent_run_id'],payload)
    assert first['route_plans'][0]['first_tool_seq']==1
    assert store.finish_run(ctx,ctx['agent_run_id'],payload)==first


def test_legacy_route_plan_terminal_retry_is_unchanged(db,ctx):
    from railway_engine.calculations.contracts import validator
    from railway_engine.db.serving import ServingStore
    # Pre-E1 route metadata remains an accepted writer shape after migration.
    route=dict(route_id=ctx['agent_run_id'],created_at='2026-11-16T00:00:00Z',
        intent='statistics',answer_type='comparison',decision='proceed',route_source='rule',
        slots=dict(projects=[],metrics=[],geos=[],period=None,publisher_named=None,
                   documents=[],widget_target=None,aspects=[],sub_edits=[],as_of=None),
        missing=[],profile='evidence',allowed_tools=[],first_tool=None,playbook_id='statistics',
        budget_profile='standard',done_spec=[],signals=dict(rule_top=None,rule_second=None,
            rule_margin=None,classifier_used=False,classifier_valid=None,ambiguity=[],
            intent_logprobs=None,link_candidates_per_slot={},correction_of=None))
    payload=dict(status='completed',route_plans=[route],terminal_reason='legacy completion')
    store=ServingStore(db)
    first=store.finish_run(ctx,ctx['agent_run_id'],payload)
    validator('schema/writers.schema.json#/$defs/conv.agent_run/properties/route_plans/items').validate(route)
    assert first['route_plans']==[route]
    assert store.finish_run(ctx,ctx['agent_run_id'],payload)==first


def test_skill_deadline_is_narrowed_once_and_never_renewed(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from railway_engine.skills import run as runs
    clock=[100.0]
    monkeypatch.setattr(runs,'time',SimpleNamespace(monotonic=lambda:clock[0]),raising=False)
    original=skill('AT rail passenger kilometres 2014')
    manifest=deepcopy(original.skill.manifest);manifest['limits']['deadline_s']=2
    narrowed=SkillRun(replace(original.selection,skill=replace(original.skill,manifest=manifest)))
    ports=SimpleNamespace(deadline=145.)
    asyncio.run(runs.bind_run(ports,{},narrowed))
    assert ports.deadline==102.
    clock[0]=101.
    asyncio.run(runs.bind_run(ports,{},narrowed))
    assert ports.deadline==102.


def test_project_tool_cap_stops_before_first_tool():
    from dataclasses import replace
    from .skill_replay import ReplayPorts,ident
    from railway_engine.runtime.loop.project import run_project
    original=skill("What do accepted sources report about Rail Link's cost?")
    manifest=deepcopy(original.skill.manifest);manifest['limits']['tool_calls']=0
    narrowed=SkillRun(replace(original.selection,skill=replace(original.skill,manifest=manifest)))
    class ProjectPorts(ReplayPorts):
        async def complete(self,*args):
            return dict(cost=dict(settled=0),tool_call=dict(call_id='one',name='record_get',arguments=dict(record_id=ident(13),as_of=None)))
        async def tool(self,*args): raise AssertionError('A zero tool budget must stop before I/O')
    async def execute():
        ports=ProjectPorts()
        return [e async for e in run_project(ports,dict(message=dict(text="What do accepted sources report about Rail Link's cost?")),
            context=dict(agent_run_id=ident(4)),cancel=asyncio.Event(),deadline=ports.deadline,skill_run=narrowed)]
    events=asyncio.run(execute())
    assert events[-1]['data']['finish_reason']=='BUDGET_REACHED',events
