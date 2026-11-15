import asyncio
from uuid import uuid4

import psycopg
import pytest

from railway_engine.runtime.loop import host


def fresh_context(db, ctx):
    from railway_engine.db.serving import ServingStore
    ctx=ctx | dict(agent_run_id=None,tool_call_id=None,task_id=None,turn_id=None)
    ctx['conversation_id']=str(ServingStore(db).create_conversation(ctx,'CLI test'))
    return ctx


def test_admission_replay_and_changed_retry(db,ctx):
    assert hasattr(host,'admit'), 'CLI admission missing'
    ctx=fresh_context(db,ctx)
    client=str(uuid4())
    admitted,message,old=host.admit(db,ctx,'Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014',client)
    assert old is None
    again,_,old=host.admit(db,ctx,message['message']['text'],client)
    assert again['agent_run_id']==admitted['agent_run_id'] and old['status']=='running'
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        host.admit(db,ctx,'A different question',client)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        host.admit(db,ctx,'Another question',str(uuid4()))


def test_cli_persists_terminal_events_and_duplicate_never_runs(db,ctx):
    assert hasattr(host,'ask'), 'CLI lifecycle missing'
    ctx=fresh_context(db,ctx)
    calls=[]
    async def entry(workspace,conversation,message,**kwargs):
        calls.append(message)
        yield dict(seq=1,part_id='r:'+kwargs['context']['agent_run_id'],type='data-run',data=dict(status='refused',finish_reason='NO_EVIDENCE',
            widget_ids=[],latency_ms=1,first_widget_ms=None,spend_micros=0,budget='settled'))
    client=str(uuid4())
    first=asyncio.run(host.ask(db,ctx,'Compare rail passenger transport',client,entry=entry))
    second=asyncio.run(host.ask(db,ctx,'Compare rail passenger transport',client,entry=entry))
    assert len(calls)==1 and first['events']==second['events'] and second['replayed']
    assert db.execute('SELECT status FROM conv.agent_run WHERE id=%s',(first['run_id'],)).fetchone()[0]=='refused'


def test_admission_rejects_other_conversation_owner(db,ctx):
    assert hasattr(host,'admit'), 'CLI admission missing'
    other=db.execute("SELECT id FROM app.user_account WHERE id<>%s LIMIT 1",(ctx['user_id'],)).fetchone()
    if other is None:
        other=db.execute("INSERT INTO app.user_account(display_name) VALUES('Other CLI user') RETURNING id").fetchone()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        host.admit(db,ctx | {'user_id':str(other[0]),'agent_run_id':None,'tool_call_id':None},'Compare rail transport',str(uuid4()))
