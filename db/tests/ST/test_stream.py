"""Lifecycle invariants on a real, disposable database on rail-shared."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from pathlib import Path
import sys

import psycopg
from psycopg.types.json import Jsonb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope='module')
def url():
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as value:
        yield value


@pytest.fixture
def setup(url):
    with psycopg.connect(url, autocommit=True) as db:
        c = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                 user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        boot = call(db, 'stream_bootstrap', c, dict(client_request_id=str(uuid4()), title='ST test'))
        c['conversation_id'] = boot['conversation_id']
        yield db, c, boot


def call(db, name, *args):
    return db.execute('SELECT conv.' + name + '(' + ','.join(['%s']*len(args)) + ')',
                      tuple(Jsonb(a) if isinstance(a, (dict, list)) else a for a in args)).fetchone()[0]


def request(c):
    return dict(conversation_id=c['conversation_id'], client_request_id=str(uuid4()),
                message=dict(id=str(uuid4()), text='Compare rail passengers'), selection=[], answer_to=None, report_id=None)


def admit(db, c, req):
    return call(db, 'stream_admit', c, req, datetime.now(UTC)+timedelta(seconds=45))


def event(status='completed'):
    return dict(seq=1, part_id='unused', type='data-run', data=dict(status=status, finish_reason='test', widget_ids=[],
        latency_ms=1, first_widget_ms=None, spend_micros=0, budget='settled'))


def test_bootstrap_retry(setup):
    db, c, _ = setup
    payload=dict(client_request_id=str(uuid4()), title='Retry')
    assert call(db,'stream_bootstrap',c | {'conversation_id':None},payload) == call(db,'stream_bootstrap',c | {'conversation_id':None},payload)


def test_request_replay_and_conflict(setup):
    db,c,_=setup; req=request(c)
    first=admit(db,c,req); again=admit(db,c,req)
    assert first['run_id']==again['run_id'] and again['replayed']
    assert first['context']['agent_run_id']==first['run_id']
    with pytest.raises(psycopg.errors.SerializationFailure):
        admit(db,c,req | {'message':req['message'] | {'text':'different'}})
    with pytest.raises(psycopg.errors.SerializationFailure): admit(db,c,request(c))


def test_concurrent_admission_one_winner(url,setup):
    _,c,_=setup
    def attempt(_):
        with psycopg.connect(url,autocommit=True) as db:
            try: return admit(db,c,request(c))['run_id']
            except psycopg.errors.SerializationFailure: return None
    with ThreadPoolExecutor(2) as pool:
        assert sum(x is not None for x in pool.map(attempt,range(2)))==1


def test_journal_dedup_cursor_and_terminal(setup):
    db,c,boot=setup; a=admit(db,c,request(c)); c=a['context']
    progress=dict(seq=1,part_id='op:'+a['run_id'],type='data-progress',data={'label':'Working'})
    assert call(db,'stream_append',c,progress,None)==1
    assert call(db,'stream_append',c,progress,None)==1
    assert len(call(db,'stream_read',c,a['run_id'],0)['events'])==1
    assert call(db,'stream_read',c,a['run_id'],1)['events']==[]
    with pytest.raises(psycopg.errors.InvalidParameterValue): call(db,'stream_read',c,a['run_id'],2)
    call(db,'stream_finish',c,event())
    call(db,'stream_finish',c,event())
    read=call(db,'stream_read',c,a['run_id'],0)
    assert [e['event']['type'] for e in read['events']]==['data-progress','data-run']
    assert not read['active']
    snap=call(db,'stream_snapshot',c,boot['report_id'])
    assert snap['cursors'][a['run_id']]==2
    assert snap['user_messages'][0]['id']==a['request']['message']['id']
    assert admit(db,c | {'agent_run_id':None,'task_id':None,'turn_id':None},request(c))['run_id'] != a['run_id']


def test_cancel_is_terminal_and_fences_producer(setup):
    db,c,_=setup; a=admit(db,c,request(c)); c=a['context']
    assert call(db,'stream_cancel',c,a['run_id'])['status']=='cancelled'
    assert call(db,'stream_cancel',c,a['run_id'])['status']=='cancelled'
    assert not call(db,'stream_heartbeat',c,a['lease_token'])
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        call(db,'stream_append',c,dict(seq=1,part_id='late',type='data-progress',data={}),None)


def test_lease_reconciliation_releases_conversation(setup):
    db,c,_=setup; a=admit(db,c,request(c))
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s",(a['run_id'],))
    call(db,'stream_reconcile',c)
    read=call(db,'stream_read',c,a['run_id'],0)
    assert not read['active'] and read['events'][-1]['event']['data']['finish_reason']=='HOST_INTERRUPTED'
    assert admit(db,c,request(c))['run_id'] != a['run_id']


def test_scope_and_no_base_table_grants(setup):
    db,c,_=setup; a=admit(db,c,request(c))
    wrong=c | {'workspace_id':str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])}
    with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'stream_read',wrong,a['run_id'],0)
    db.execute('SET ROLE app_rw')
    try:
        assert call(db,'stream_read',c,a['run_id'],0)['active']
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM conv.run_control')
        with pytest.raises(psycopg.errors.InsufficientPrivilege): admit(db,c,request(c))
    finally: db.execute('RESET ROLE')
