"""The installed planning attribution preserves scope, receipts and both selections."""
from copy import deepcopy
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from tests.engine.RL.conftest import db, ctx
from railway_engine.db.serving import ServingStore
from railway_engine.skills.registry import default_registry
from railway_engine.skills.selection import Selection


@pytest.fixture
def proposal(db, ctx):
    ServingStore(db).record_tool_call(ctx|dict(tool_call_id=None),dict(seq=2,attempt_no=1,
        mcp_server='harness',tool_name='route_decision',contract_version='1',
        args=dict(skill_id='statistics',second_choice='widget-edit',lookups=[]),allowed=True,status='ok'))
    return db, ctx


def payload(ident='statistics', index=0):
    registry=default_registry()
    selection=Selection(registry.skills[ident],registry.digest,'statistics' if ident=='statistics' else 'edit',
                        'direct' if ident=='stats-compare' else 'model',
                        'fixture' if ident=='stats-compare' else 'route_decision' if index==0 else 'wrong_skill',
                        shortlist=() if ident=='stats-compare' else ('statistics','widget-edit'),chain_index=index)
    return dict(selection=selection.entry(),prompt_profile='planning' if ident=='statistics' else 'edit',
                budget_profile='standard',prompt_manifest_version=registry.digest)


def record(db,ctx,value):
    return db.execute('SELECT conv.record_skill_selection(%s,%s)',(Jsonb(ctx),Jsonb(value))).fetchone()[0]


def receipt(db,ctx,*,model=True,tool='wrong_skill',seq=3):
    call=ServingStore(db).record_tool_call(ctx|dict(tool_call_id=None),dict(seq=seq,attempt_no=1,
        mcp_server='rail-evidence',tool_name=tool,contract_version='1',args={'skill_id':'widget-edit'},
        allowed=True,status='ok'))
    if model:
        db.execute("INSERT INTO ops.model_call(workspace_id,agent_run_id,role_label,model_profile,provider,model_id,"
                   "prompt_version,input_digest,status,usage_known,role_setting_version) "
                   "VALUES (%s,%s,'analyst','synthetic','scripted','scripted',%s,%s,'ok',true,'test')",
                   (ctx['workspace_id'],ctx['agent_run_id'],'skill:statistics@'+default_registry().skills['statistics'].version,'a'*64))
    return ctx|dict(tool_call_id=call['id'])


def test_planning_admission_is_idempotent_and_preserves_run_identity(proposal):
    db,ctx=proposal
    before=db.execute('SELECT to_jsonb(a) FROM conv.agent_run a WHERE id=%s',(ctx['agent_run_id'],)).fetchone()[0]
    row=record(db,ctx,payload())
    assert row['prompt_profile']=='planning' and row['route_plans']==[payload()['selection']]
    assert record(db,ctx,payload())==row
    mutable={'route_plans','prompt_profile','budget_profile','prompt_manifest_version'}
    assert {k:v for k,v in row.items() if k not in mutable}=={k:v for k,v in before.items() if k not in mutable}


def test_one_switch_retains_both_selections_and_separate_actual_tool_ranges(proposal):
    db,ctx=proposal
    record(db,ctx,payload())
    switched=receipt(db,ctx)
    row=record(db,switched,payload('widget-edit',1))
    assert [p['skill_id'] for p in row['route_plans']]==['statistics','widget-edit']
    assert [p['chain_index'] for p in row['route_plans']]==[0,1]
    assert row['route_plans'][0]['last_tool_seq'] is None  # Terminal writer supplies actual ranges.
    assert record(db,switched,payload('widget-edit',1))==row
    ServingStore(db).record_tool_call(ctx|dict(tool_call_id=None),dict(seq=4,attempt_no=1,
        mcp_server='rail-workspace',tool_name='step_rescale',contract_version='1',args={},allowed=True,status='ok'))
    finish=dict(status='completed',terminal_reason='synthetic',route_plans=[])
    ended=ServingStore(db).finish_run(ctx,ctx['agent_run_id'],finish)
    assert [(p['first_tool_seq'],p['last_tool_seq']) for p in ended['route_plans']]==[(1,3),(4,4)]
    assert ServingStore(db).finish_run(ctx,ctx['agent_run_id'],finish)==ended


@pytest.mark.parametrize('damage',['missing_switch','wrong_receipt','second_model','wrong_target','foreign_scope',
                                  'foreign_receipt','chain_zero','chain_two','wrong_profile'])
def test_switch_rejects_unproven_or_changed_authority(proposal,damage):
    db,ctx=proposal
    record(db,ctx,payload())
    switched=ctx if damage=='missing_switch' else receipt(db,ctx,tool='catalogue_search' if damage=='wrong_receipt' else 'wrong_skill')
    value=payload('widget-edit',1)
    if damage=='second_model':
        receipt(db,ctx,seq=4)
    elif damage=='wrong_target':
        value=payload('widget-undo',1)
    elif damage=='foreign_scope':
        switched['task_id']=str(uuid4())
    elif damage=='foreign_receipt':
        switched['tool_call_id']=str(uuid4())
    elif damage=='chain_zero':
        value['selection']['chain_index']=0
    elif damage=='chain_two':
        value['selection']['chain_index']=2
    elif damage=='wrong_profile':
        value['prompt_profile']='unavailable'
    with pytest.raises((psycopg.errors.InvalidParameterValue,psycopg.errors.InsufficientPrivilege)):
        record(db,switched,value)
    saved=db.execute('SELECT route_plans FROM conv.agent_run WHERE id=%s',(ctx['agent_run_id'],)).fetchone()[0]
    assert saved==[payload()['selection']]


def test_second_switch_or_replacement_cannot_erase_preflight(proposal):
    db,ctx=proposal
    record(db,ctx,payload())
    switched=receipt(db,ctx)
    accepted=record(db,switched,payload('widget-edit',1))
    changed=payload('widget-edit',1)
    changed['selection']['skill_digest']='f'*64
    with pytest.raises(psycopg.errors.InvalidParameterValue):record(db,switched,changed)
    assert record(db,switched,payload())==accepted
    assert record(db,switched,payload('widget-edit',1))==accepted


def test_legacy_pre_model_lookup_refinement_is_unchanged(db,ctx):
    comparison=payload('stats-compare');comparison['prompt_profile']='evidence'
    lookup=deepcopy(comparison)
    bundle=default_registry().skills['stats-lookup']
    lookup['selection'].update(skill_id=bundle.id,skill_version=bundle.version,skill_digest=bundle.digest)
    record(db,ctx,comparison)
    assert record(db,ctx,lookup)['route_plans']==[lookup['selection']]
