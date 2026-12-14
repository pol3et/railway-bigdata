"""Typed edit admission pauses before each saved change; only a person applies it."""
import pytest
from tests.engine.ES.fixtures import *


@pytest.mark.parametrize('override', [dict(base_period='2011'),dict(scale='1'),dict(field='period'),dict(per=[]),dict(show=False),dict(position='end')])
def test_schema_valid_substitution_never_dispatches(db,selected,override):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid,**override))])
    assert terminal(result)['finish_reason']=='REQUEST_SCOPE_MISMATCH'
    assert result['dispatched']==[]
    assert head(db,seed,wid)['spec']['version']==1


@pytest.mark.parametrize('first',[False,True])
def test_early_final_or_proposal_cannot_claim_completed_status(db,selected,first):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010 and show estimates',[sel],[('step_rescale',rescale(wid))] if first else [])
    assert head(db,seed,wid)['spec']['version']==1
    if first:
        assert terminal(result)['status']=='awaiting_approval'
        assert not any(e['type']=='data-widget' for e in result['events'])
    else:
        assert terminal(result)['status']=='refused'
        assert terminal(result)['finish_reason']=='EDIT_INCOMPLETE'
        assert answer(result)['reason']=='no_progress'


def test_full_task_requires_separate_human_acceptance_for_each_saved_change(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    first=exercise(db,seed,'Index to 2010; add the published EU total; show estimates',[sel],[
        ('step_rescale',rescale(wid,scale='100.0')),('stats_query',query_args(['EU27_2020']))])
    assert terminal(first)['status']=='awaiting_approval'
    assert len(first['dispatched'])==1 and head(db,seed,wid)['spec']['version']==1
    accept_proposal(db,first)
    second=exercise(db,seed,'add published EU total',selection(head(db,seed,wid)),[
        ('stats_query',query_args(['EU27_2020'])),('step_append',dict(widget_id=wid,handle='$append',position='auto',show=True))])
    assert terminal(second)['status']=='awaiting_approval'
    assert head(db,seed,wid)['spec']['version']==2
    accept_proposal(db,second)
    before_annotation = head(db,seed,wid)['spec']['annotations']
    third=exercise(db,seed,'show estimates',selection(head(db,seed,wid)),[
        ('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))])
    assert terminal(third)['status']=='awaiting_approval'
    assert head(db,seed,wid)['spec']['version']==3
    accept_proposal(db,third)
    assert head(db,seed,wid)['spec']['version']==4
    undo=exercise(db,seed,'Undo',selection(head(db,seed,wid)),[])
    assert terminal(undo)['status']=='awaiting_approval', undo['events']
    assert head(db,seed,wid)['spec']['version']==4
    accept_proposal(db,undo)
    restored=head(db,seed,wid)
    assert restored['spec']['version']==5
    assert restored['spec']['annotations']==before_annotation
    assert {r['values']['geo'] for r in restored['execution']['table']}=={'AT','HU','EU27_2020'}


def test_independent_unsupported_clause_does_not_authorize_index(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010; show it per capita',[sel],[('step_rescale',rescale(wid))])
    assert terminal(result)['status']=='awaiting_approval'
    assert head(db,seed,wid)['spec']['version']==1
    accept_proposal(db,result)
    assert head(db,seed,wid)['spec']['version']==2


@pytest.mark.parametrize('extra',['duplicate','annotation'])
def test_no_unrequested_second_effect(db,selected,extra):
    seed,sel=selected;wid=sel['widget_id']
    call=('step_rescale',rescale(wid)) if extra=='duplicate' else ('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid)),call])
    assert len(result['dispatched'])==1 and result['model'].count==1
    assert terminal(result)['status']=='awaiting_approval'
    assert head(db,seed,wid)['spec']['version']==1


@pytest.mark.parametrize('mode',['cancel_before','cancel_after','timeout_after','provider','usage'])
def test_interruption_or_later_model_failure_cannot_apply_a_proposal(db,selected,mode):
    seed,sel=selected;wid=sel['widget_id']
    def hook(name,result,ports,ctx):
        if mode=='cancel_after':ports.cancel.set()
        if mode=='timeout_after':ports.deadline=time.monotonic()
        if mode=='usage':ports.gateway.complete=lambda *a,**kw:dict(cost={'settled':None})
    calls=[('step_rescale',rescale(wid))]
    if mode=='provider':calls.append(RuntimeError('synthetic provider loss'))
    if mode=='cancel_before':calls=[TurnFailure('CANCELLED','Synthetic cancellation')]
    result=exercise(db,seed,'Index to 2010 and show estimates',[sel],calls,hook=hook)
    assert head(db,seed,wid)['spec']['version']==1
    if mode=='cancel_before':assert terminal(result)['status'] in ('cancelled','refused')
    else:
        assert terminal(result)['status']=='awaiting_approval', result['events']
        assert result['model'].count==1
        assert not any(e['type']=='data-widget' for e in result['events'])


def test_failed_index_blocks_append_but_status_still_requires_approval(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 1900; add published EU total; show estimates',[sel],[
        ('step_rescale',rescale(wid,base_period='1900')),
        ('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))])
    assert terminal(result)['status']=='awaiting_approval', result['events']
    assert head(db,seed,wid)['spec']['version']==1
    accept_proposal(db,result)
    full=head(db,seed,wid)
    assert full['spec']['version']==2 and not full['spec']['steps']
    assert full['spec']['annotations']


def test_existing_index_requires_direct_base_control(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    first=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))])
    accept_proposal(db,first)
    result=exercise(db,seed,'Index to 2011',selection(head(db,seed,wid)),[('step_rescale',rescale(wid,base_period='2011'))])
    assert terminal(result)['status']=='refused'
    assert head(db,seed,wid)['spec']['version']==2


def test_suppressed_append_preserves_accepted_edits_and_common_base_offer(db,es_database):
    from tests.engine.BE.live_fixture import saved_widget
    publish_synthetic(db,es_database[1]/'synthetic',suppressed=True)
    seed,sel=saved_widget(db);wid=sel['widget_id']
    first=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))])
    accept_proposal(db,first)
    second=exercise(db,seed,'show estimates',selection(head(db,seed,wid)),[('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))])
    accept_proposal(db,second)
    result=exercise(db,seed,'add published EU total',selection(head(db,seed,wid)),[
        ('stats_query',query_args(['EU27_2020'])),('step_append',dict(widget_id=wid,handle='$append',show=True,position='auto'))])
    assert terminal(result)['finish_reason']=='BASE_MISSING'
    assert head(db,seed,wid)['spec']['version']==3
    assert any('2011' in line and 'Available bases' in line for line in answer(result)['limitations'])


def test_estimates_cannot_be_replaced_with_provisional(db,es_database):
    from tests.engine.BE.live_fixture import saved_widget
    publish_synthetic(db,es_database[1]/'synthetic',provisional=True)
    seed,sel=saved_widget(db);wid=sel['widget_id']
    result=exercise(db,seed,'show estimates',[sel],[
        ('widget_annotate',annotation(wid,kind='status_callout',status='estimated')),
        ('widget_annotate',annotation(wid,kind='status_callout',status='provisional'))])
    assert terminal(result)['status']=='refused'
    assert any('UNKNOWN_STATUS_GROUP' in line for line in answer(result)['limitations'])
    assert len(result['dispatched'])==1 and head(db,seed,wid)['spec']['version']==1


def test_changed_head_cannot_apply_an_accepted_old_proposal(db,selected):
    from railway_engine.approvals import apply_accepted
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))])
    ctx=result['ctx']|dict(origin='control',agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,base_version=1,idempotency_key='competing-control')
    assert WidgetVersions(db).control(ctx,wid,kind='view',preset='table',base_period=None)['ok']
    row=db.execute("SELECT id,preview FROM serve.approval WHERE request->'context'->>'agent_run_id'=%s",(result['ctx']['agent_run_id'],)).fetchone()
    from railway_engine.db.serving import ServingStore
    ServingStore(db)._call('serve.approval_decide',ctx,str(row[0]),'accepted',row[1]['sha256'])
    assert apply_accepted(db,ctx,str(row[0]))['code']=='STALE_VERSION'
    assert head(db,seed,wid)['spec']['version']==2


def test_forged_success_cannot_turn_a_proposal_into_a_saved_receipt(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    def corrupt(name,result,ports,ctx):
        if name=='step_rescale':
            result.clear();result.update(ok=True,data=dict(widget_id=wid,version=1))
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))],hook=corrupt)
    assert terminal(result)['status']=='refused' and terminal(result)['finish_reason']=='REQUEST_SCOPE_MISMATCH'
    assert head(db,seed,wid)['spec']['version']==1
    assert result['model'].count==1


@pytest.mark.parametrize('seconds_left',[5,8])
def test_approval_pause_finalizes_locally_inside_remaining_reserve(db,selected,seconds_left):
    seed,sel=selected;wid=sel['widget_id']
    def reserve(name,result,ports,ctx):
        if name=='step_rescale':ports.deadline=time.monotonic()+seconds_left
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))],hook=reserve)
    assert terminal(result)['status']=='awaiting_approval'
    assert result['model'].count==1
    assert head(db,seed,wid)['spec']['version']==1
