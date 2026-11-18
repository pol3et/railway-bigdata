import asyncio
import importlib.util
from pathlib import Path
from uuid import uuid4
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from railway_engine.api.stream.store import Store
from railway_engine.api.stream.http import terminal
from tests.engine.RL.support import exercise
spec=importlib.util.spec_from_file_location('st_evidence_fixture',Path(__file__).parents[1]/'TE/conftest.py')
fixtures=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixtures)
db=fixtures.db


def setup(db):
    store=Store(db.info.dsn,db.info.dsn,str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Stored calculation'))
    req=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014'),selection=[],answer_to=None)
    return store,boot,store.admit(req)


def test_real_calculation_display_and_scope(db):
    store,boot,a=setup(db)
    events=asyncio.run(exercise(db,a['context'],request=a['request']))
    assert events[-1]['data']['status']=='completed'
    for e in events[:-1]: store.append(a['context'],e)
    store.finish(a['context'],events[-1])
    answer=store.display(a['run_id'])
    assert len(answer['claims'])==12  # Ten native cells and two checked differences.
    assert len([c for e in events if e['type']=='data-answer' for c in e['data']['claims'] if c['relation']=='derived'])==2
    for claim in answer['claims']:
        segment=next(s for s in claim['segments'] if s.get('evidence_ids'))
        assert len(segment['evidence_ids'])>=1
        capture=store.inspect(a['run_id'],segment['evidence_ids'][0])['captures'][0]
        assert capture['record_id']
        assert capture['observation']['geo'] in ('HU','AT')
        assert capture['observation']['unit']=='MIO_PKM'
        assert capture['observation']['metric']=='rail.passenger_km'
    assert sum(p['part']['type']=='data-widget' for p in store.snapshot(boot['report_id'])['parts'])==3


def test_crash_after_widget_commit_recovers_before_terminal(db):
    store,boot,a=setup(db)
    events=asyncio.run(exercise(db,a['context'],request=a['request']))
    assert any(e['type']=='data-widget' for e in events)
    # W committed but the process died before appending the widget event.
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s",(a['run_id'],))
    store.reconcile()
    stored=store.read(a['run_id'])['events']
    assert [e['event']['type'] for e in stored if e['event']['type'] in ('data-widget','data-run')]==['data-widget']*3+['data-run']
    assert any(e['event']['type']=='data-understood' for e in stored)
    assert stored[-1]['event']['data']['status']=='partial'
    assert sum(p['part']['type']=='data-widget' for p in store.snapshot(boot['report_id'])['parts'])==3


def test_commit_fence_rolls_back_expired_result(db):
    import pytest
    import psycopg
    from railway_engine.db.serving import ServingStore
    store,_,a=setup(db)
    c=a['context'] | {'idempotency_key':str(uuid4())}
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        with db.transaction():
            ServingStore(db).save_result(c,dict(kind='stats_query',normalised_args={},source_time_basis='captured',
                engine_version='test',status='success',row_count=0,output=[],render_tables={}),[])
            db.execute("UPDATE conv.run_control SET deadline_at=clock_timestamp()-interval '1 second' WHERE run_id=%s",(a['run_id'],))
    assert db.execute('SELECT count(*) FROM serve.derived_result WHERE agent_run_id=%s',(a['run_id'],)).fetchone()[0]==0


def test_selection_keeps_exact_identity_and_rejects_bad_render(db):
    import pytest
    import psycopg
    store,_,a=setup(db)
    events=asyncio.run(exercise(db,a['context'],request=a['request']))
    for e in events[:-1]:store.append(a['context'],e)
    store.finish(a['context'],events[-1])
    widget=next(e['data'] for e in events if e['type']=='data-widget')
    selection=dict(kind='point',widget_id=widget['widget_id'],version=widget['version'],render_hash='0'*64,
        row_ids=[widget['render_tables']['main'][0]['row_id']],keys={'geo':'HU'},column='value',range=None,passage_id=None,char_span=None)
    req=a['request'] | {'client_request_id':str(uuid4()),'selection':[selection]}
    with pytest.raises(psycopg.errors.SerializationFailure):store.admit(req)
    selection['render_hash']=widget['render_tables']['main'][0]['values']['_vw_render_hash']
    new=store.admit(req)
    assert new['request']['selection']==[selection]


def test_failure_after_widget_commit_is_partial(db):
    store,_,a=setup(db)
    asyncio.run(exercise(db,a['context'],request=a['request']))
    store.finish(a['context'],terminal(a['run_id'],'failed','HOST_FAILED'))
    saved=store.read(a['run_id'])['events']
    assert [e['event']['type'] for e in saved if e['event']['type'] in ('data-widget','data-run')]==['data-widget']*3+['data-run']
    assert saved[-1]['event']['data']['status']=='partial'
    assert saved[-1]['event']['data']['widget_ids']==[e['event']['data']['widget_id'] for e in saved if e['event']['type']=='data-widget']
