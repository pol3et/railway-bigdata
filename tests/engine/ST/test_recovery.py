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
    req=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Compare rail passengers'),selection=[],answer_to=None)
    return store,boot,store.admit(req)


def test_real_calculation_display_and_scope(db):
    store,boot,a=setup(db)
    events=asyncio.run(exercise(db,a['context']))
    assert events[-1]['data']['status']=='completed'
    for e in events[:-1]: store.append(a['context'],e)
    store.finish(a['context'],events[-1])
    answer=store.display(a['run_id'])
    assert len(answer['claims'])==2
    for claim in answer['claims']:
        segment=claim['segments'][1]
        assert len(segment['evidence_ids'])==2
        assert store.inspect(a['run_id'],segment['evidence_ids'][0])['captures'][0]['record_id']
    assert sum(p['part']['type']=='data-widget' for p in store.snapshot(boot['report_id'])['parts'])==1


def test_crash_after_widget_commit_recovers_before_terminal(db):
    store,boot,a=setup(db)
    events=asyncio.run(exercise(db,a['context']))
    assert any(e['type']=='data-widget' for e in events)
    # W committed but the process died before appending the widget event.
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s",(a['run_id'],))
    store.reconcile()
    stored=store.read(a['run_id'])['events']
    assert [e['event']['type'] for e in stored]==['data-widget','data-run']
    assert stored[-1]['event']['data']['status']=='partial'
    assert len(store.snapshot(boot['report_id'])['parts'])==2
