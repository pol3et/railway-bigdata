import pytest
from tests.engine.ES.fixtures import *

@pytest.mark.parametrize('override', [dict(base_period='2011'),dict(scale='1'),dict(field='period'),dict(per=[]),dict(show=False),dict(position='end')])
def test_schema_valid_substitution_never_dispatches(db,selected,override):
    seed,sel=selected; wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid,**override))])
    assert terminal(result)['finish_reason']=='REQUEST_SCOPE_MISMATCH'
    assert result['dispatched']==[]
    assert head(db,seed,wid)['spec']['version']==1

@pytest.mark.parametrize('first,expected', [(False,'refused'),(True,'partial')])
def test_early_final_accounts_for_omitted_status(db,selected,first,expected):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010 and show estimates',[sel], [('step_rescale',rescale(wid))] if first else [])
    assert terminal(result)['status']==expected
    assert terminal(result)['finish_reason']=='EDIT_INCOMPLETE'
    assert answer(result)['reason']=='no_progress'
    assert any('estimated' in s and 'EDIT_INCOMPLETE' in s for s in answer(result)['limitations'])


def test_full_task_exact_base_and_latest_reference(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010; add the published EU total; show estimates',[sel],[
        ('step_rescale',rescale(wid,scale='100.0')),('stats_query',query_args(['EU27_2020'])),
        ('step_append',dict(widget_id=wid,handle='$append',position='auto',show=True)),
        ('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))])
    assert terminal(result)['status']=='completed',result['events']
    full=head(db,seed,wid)
    assert full['spec']['version']==4
    assert answer(result)['widget_refs']==[dict(widget_id=wid,version=4)]
    assert len(answer(result)['limitations'])==3


def test_independent_unsupported_clause_does_not_erase_index(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010; show it per capita',[sel],[('step_rescale',rescale(wid))])
    assert terminal(result)['status']=='partial',result['events']
    assert head(db,seed,wid)['spec']['version']==2
    assert any('Requested unsupported edit' in s and 'UNSUPPORTED_FEATURE' in s for s in answer(result)['limitations'])

@pytest.mark.parametrize('extra', ['duplicate','annotation'])
def test_no_unrequested_second_effect(db,selected,extra):
    seed,sel=selected;wid=sel['widget_id']
    call=('step_rescale',rescale(wid)) if extra=='duplicate' else ('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid)),call])
    assert len(result['dispatched'])==1
    assert head(db,seed,wid)['spec']['version']==2

@pytest.mark.parametrize('mode', ['cancel_before','cancel_after','timeout_after','provider','usage'])
def test_interruption_retains_commits_and_valid_answer(db,selected,mode):
    seed,sel=selected;wid=sel['widget_id']
    def hook(name,result,ports,ctx):
        if mode=='cancel_after': ports.cancel.set()
        if mode=='timeout_after': ports.deadline=time.monotonic()
        if mode=='usage': ports.gateway.complete=lambda *a,**kw:dict(cost={'settled':None})
    calls=[('step_rescale',rescale(wid))]
    if mode=='provider': calls.append(RuntimeError('synthetic provider loss'))
    if mode=='cancel_before': calls=[TurnFailure('CANCELLED','Synthetic cancellation')]
    result=exercise(db,seed,'Index to 2010 and show estimates',[sel],calls,hook=hook)
    assert terminal(result)['status'] in ('partial','cancelled','refused')
    assert answer(result)['status']==('refused' if mode=='cancel_before' else 'partial')
    assert head(db,seed,wid)['spec']['version']==(1 if mode=='cancel_before' else 2)
    if mode in ('provider','usage'): assert terminal(result)['budget']=='reserved'


def test_failed_index_blocks_append_but_status_can_proceed(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    result=exercise(db,seed,'Index to 1900; add published EU total; show estimates',[sel],[
        ('step_rescale',rescale(wid,base_period='1900')),
        ('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))])
    assert terminal(result)['status']=='partial',result['events']
    assert head(db,seed,wid)['spec']['version']==2
    assert any('BASE_MISSING' in s for s in answer(result)['limitations'])
    assert any('blocked' in s for s in answer(result)['limitations'])


def test_existing_index_requires_direct_base_control(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))])
    result=exercise(db,seed,'Index to 2011',selection(head(db,seed,wid)),[('step_rescale',rescale(wid,base_period='2011'))])
    assert terminal(result)['status']=='refused'
    assert head(db,seed,wid)['spec']['version']==2


def test_suppressed_append_preserves_edits_and_common_base_offer(db,es_database):
    from tests.engine.BE.live_fixture import saved_widget
    publish_synthetic(db,es_database[1]/'synthetic',suppressed=True)
    seed,sel=saved_widget(db);wid=sel['widget_id']
    result=exercise(db,seed,'Index to 2010; show estimates; add published EU total',[sel],[
        ('step_rescale',rescale(wid)),('widget_annotate',annotation(wid,kind='status_callout',status='estimated')),
        ('stats_query',query_args(['EU27_2020'])),('step_append',dict(widget_id=wid,handle='$append',show=True,position='auto'))])
    assert terminal(result)['status']=='partial' and terminal(result)['finish_reason']=='BASE_MISSING'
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


def test_changed_head_cannot_complete(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    def competing(name,result,ports,ctx):
        if name=='step_rescale' and result['ok']:
            direct=ctx|dict(origin='control',agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,base_version=2,idempotency_key='competing-control')
            changed=WidgetVersions(db).control(direct,wid,kind='base_period',preset=None,base_period='2011')
            assert changed['ok'],changed
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))],hook=competing)
    assert terminal(result)['status']=='partial' and terminal(result)['finish_reason']=='STALE_VERSION'
    assert head(db,seed,wid)['spec']['version']==3


def test_receipt_mismatch_never_reports_completion(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    def corrupt(name,result,ports,ctx):
        if name=='step_rescale' and result['ok']: result['data']['version']=1
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))],hook=corrupt)
    assert terminal(result)['status']=='refused' and terminal(result)['finish_reason']=='REQUEST_SCOPE_MISMATCH'
    assert head(db,seed,wid)['spec']['version']==2
    assert result['model'].count==1


@pytest.mark.parametrize('seconds_left', [5,8])
def test_all_saved_work_finalizes_locally_inside_remaining_reserve(db,selected,seconds_left):
    seed,sel=selected;wid=sel['widget_id']
    def reserve(name,result,ports,ctx):
        if name=='step_rescale' and result['ok']: ports.deadline=time.monotonic()+seconds_left
    result=exercise(db,seed,'Index to 2010',[sel],[('step_rescale',rescale(wid))],hook=reserve)
    assert terminal(result)['status']=='completed'
    assert result['model'].count==1
    assert head(db,seed,wid)['spec']['version']==2
