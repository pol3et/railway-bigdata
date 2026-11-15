"""Scoped edit task choice consumption, frozen context and stale choices."""
from uuid import uuid4
import psycopg
import pytest
from psycopg.types.json import Jsonb


def test_task_choice_is_single_consumer_and_scope_checked(h):
    exists=h.conn.execute("SELECT to_regprocedure('conv.edit_task_put(jsonb,jsonb)')").fetchone()[0]
    assert exists, 'Edit-task persistence missing'
    c=h.ctx(1)
    p=dict(question_id=str(uuid4()),widget_id=str(uuid4()),version=1,render_hash='a'*64,
           manifest_handle=h.left,source_asof=c['source_asof'],system_asof=c['system_asof'],
           options=['published_eu','country_mean'],completed=[],active_ms=12,tool_count=2,model_count=1)
    def call(name,*args):
        return h.conn.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',tuple(Jsonb(x) if isinstance(x,dict) else x for x in args)).fetchone()[0]
    call('edit_task_put',c,p)
    task=call('edit_task_get',c,p['question_id'])
    assert task['task_id']==c['task_id'] and task['payload']==p
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
        call('edit_task_get',c|{'conversation_id':str(uuid4())},p['question_id'])
    with pytest.raises(psycopg.errors.InvalidParameterValue), h.conn.transaction():
        call('edit_task_claim',c,p['question_id'],'made-up')
    claimed=call('edit_task_claim',c,p['question_id'],'published_eu')
    assert call('edit_task_claim',c,p['question_id'],'published_eu')==claimed
    with pytest.raises(psycopg.errors.SerializationFailure),h.conn.transaction():
        call('edit_task_claim',c,p['question_id'],'country_mean')


def test_resume_admission_retains_task_and_claims_once(h):
    c=h.ctx(1)
    question=str(uuid4())
    state=dict(question_id=question,widget_id=str(uuid4()),version=1,render_hash='a'*64,manifest_handle=h.left,
               source_asof=c['source_asof'],system_asof=c['system_asof'],options=['published_eu','country_mean'],completed=[],active_ms=20,tool_count=1,model_count=1)
    h.conn.execute('SELECT conv.edit_task_put(%s,%s)',(Jsonb(c),Jsonb(state)))
    h.store.finish_run(c,h.run,dict(status='needs_input',terminal_reason='EU_MEANING'))
    req=dict(conversation_id=c['conversation_id'],report_id=None,client_request_id=uuid4().hex,message=dict(id=str(uuid4()),text='published_eu'),selection=[],answer_to=question)
    def admit(req):return h.conn.execute("SELECT conv.stream_admit(%s,%s,clock_timestamp()+interval '15 seconds')",(Jsonb(h.context),Jsonb(req))).fetchone()[0]
    resumed=admit(req)
    assert resumed['context']['task_id']==c['task_id']
    assert resumed['context']['agent_run_id']!=h.run
    assert resumed['context']['source_asof']==c['source_asof']
    assert admit(req)['run_id']==resumed['run_id']
    with pytest.raises(psycopg.errors.SerializationFailure),h.conn.transaction():
        admit(req|{'client_request_id':uuid4().hex})


def test_manifest_authorization_refuses_unregistered_handle(h):
    c=h.ctx(1)
    assert h.conn.execute('SELECT conv.edit_manifest_allowed(%s,%s)',(Jsonb(c),h.left)).fetchone()[0] is False


def test_expired_active_budget_cannot_consume_choice(h):
    c=h.ctx(1);qid=str(uuid4())
    state=dict(question_id=qid,widget_id=str(uuid4()),version=1,render_hash='a'*64,manifest_handle=h.left,
               source_asof=c['source_asof'],system_asof=c['system_asof'],options=['published_eu','country_mean'],completed=[],active_ms=15000,tool_count=1,model_count=1)
    h.conn.execute('SELECT conv.edit_task_put(%s,%s)',(Jsonb(c),Jsonb(state)))
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState),h.conn.transaction():
        h.conn.execute('SELECT conv.edit_task_claim(%s,%s,%s)',(Jsonb(c),qid,'published_eu'))
    assert h.conn.execute('SELECT conv.edit_task_get(%s,%s)',(Jsonb(c),qid)).fetchone()[0]['claimed_run_id'] is None
