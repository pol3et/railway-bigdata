"""A model route is append-only, scoped, and witnessed by recorded controls."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg.types.json import Jsonb

from railway_engine.db.serving import ServingStore


def payload(ident='statistics', *, chain=0, second='capabilities'):
    return dict(selection=dict(skill_id=ident, skill_version='1.0', skill_digest='a'*64,
        registry_digest='b'*64, selected_by='model', rule='route_decision' if chain == 0 else 'wrong_skill',
        shortlist=['statistics'] + ([second] if second else []), rule_margin=None, classifier_used=True,
        ambiguity=None, decision='proceed', chain_index=chain, first_tool_seq=None,last_tool_seq=None),
        prompt_profile='planning' if ident=='statistics' else 'evidence',budget_profile='standard',prompt_manifest_version='b'*64)


def record(db, ctx, value):
    return db.execute('SELECT conv.record_skill_selection(%s,%s)',(Jsonb(ctx),Jsonb(value))).fetchone()[0]


def control(db, ctx, seq, name, args):
    return ServingStore(db).record_tool_call(ctx | dict(tool_call_id=None),dict(seq=seq,attempt_no=1,
        mcp_server='harness',tool_name=name,contract_version='1',args=args,allowed=True,status='ok'))


def route(db, ctx, second='capabilities'):
    control(db,ctx,2,'route_decision',dict(skill_id='statistics',second_choice=second,lookups=[]))


def test_recorded_model_route_and_second_choice_append_once(db, ctx):
    route(db,ctx)
    primary=payload()
    first=record(db,ctx,primary)
    assert first['route_plans']==[primary['selection']]
    assert record(db,ctx,primary)==first
    control(db,ctx,3,'wrong_skill',dict(skill_id='capabilities'))
    switched=payload('capabilities',chain=1)
    second=record(db,ctx,switched)
    assert second['route_plans']==[primary['selection'],switched['selection']]
    assert record(db,ctx,switched)==second
    # Primary attribution and its profile do not disappear after a switch.
    assert second['prompt_profile']=='planning'
    assert record(db,ctx,primary)==second
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        record(db,ctx,payload('refusal',chain=1))


def test_no_route_no_switch_and_changed_retry_are_rejected(db, ctx):
    with pytest.raises(psycopg.errors.InvalidParameterValue): record(db,ctx,payload())
    route(db,ctx)
    record(db,ctx,payload())
    with pytest.raises(psycopg.errors.InvalidParameterValue): record(db,ctx,payload('capabilities',chain=1))
    changed=payload();changed['selection']['skill_digest']='c'*64
    with pytest.raises(psycopg.errors.InvalidParameterValue): record(db,ctx,changed)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        record(db,ctx | dict(task_id='00000000-0000-0000-0000-000000000099'),payload())


@pytest.mark.parametrize('effect',['submit_plan','docs_read','step_append'])
def test_switch_after_accepted_planning_or_source_exposure_is_rejected(db, ctx, effect):
    route(db,ctx)
    record(db,ctx,payload())
    control(db,ctx,3,effect,{})
    control(db,ctx,4,'wrong_skill',dict(skill_id='capabilities'))
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        record(db,ctx,payload('capabilities',chain=1))


def test_finish_keeps_primary_and_chain_tool_ranges(db,ctx):
    route(db,ctx)
    record(db,ctx,payload())
    control(db,ctx,3,'wrong_skill',dict(skill_id='capabilities'))
    record(db,ctx,payload('capabilities',chain=1))
    control(db,ctx,4,'catalogue_search',dict(lookups=[]))
    store=ServingStore(db)
    terminal=dict(status='completed',route_plans=[],terminal_reason='fixture')
    row=store.finish_run(ctx,ctx['agent_run_id'],terminal)
    assert [e['skill_id'] for e in row['route_plans']]==['statistics','capabilities']
    assert [(e['first_tool_seq'],e['last_tool_seq']) for e in row['route_plans']]==[(1,3),(4,4)]
    assert store.finish_run(ctx,ctx['agent_run_id'],terminal)==row
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState): record(db,ctx,payload())


def test_concurrent_identical_selection_has_one_entry(db,ctx):
    route(db,ctx)
    url=db.info.dsn
    def write():
        with psycopg.connect(url,autocommit=True) as conn:
            return record(conn,ctx,payload())['route_plans']
    with ThreadPoolExecutor(max_workers=2) as workers:
        rows=list(workers.map(lambda _:write(),range(2)))
    assert rows==[[payload()['selection']]]*2


def test_availability_is_scoped_metadata_and_clock_bound(db,ctx):
    def read(c):
        return db.execute('SELECT agent_v.routing_availability(%s)',(Jsonb(c),)).fetchone()[0]
    result=read(ctx)
    assert result=={'statistics':True,'documents':False}
    assert read(ctx | dict(source_asof='1900-01-01T00:00:00Z',system_asof='1900-01-01T00:00:00Z'))=={
        'statistics':False,'documents':False}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        read(ctx | dict(task_id='00000000-0000-0000-0000-000000000099'))
    db.execute('SET ROLE rail_agent_writer')
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege): read(ctx)
    finally:
        db.execute('RESET ROLE')
