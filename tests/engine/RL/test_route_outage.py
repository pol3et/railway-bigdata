"""No semantic attribution may be invented when the routing model never ran."""
from uuid import uuid4

from railway_engine.runtime.lifecycle import terminal
from railway_engine.runtime.loop.host import request, store_for
from tests.engine.RL.test_host import fresh_context


def test_setup_outage_keeps_admitted_route_empty_and_replay_stable(db,ctx):
    ctx=fresh_context(db,ctx)
    store=store_for(db,ctx)
    message=request(ctx,'What can I research?',str(uuid4()))
    admitted=store.admit(message)
    run=admitted['run_id']
    def row():
        return db.execute('SELECT route_plans,status FROM conv.agent_run WHERE id=%s',(run,)).fetchone()
    assert row()==([], 'running')
    store.finish(admitted['context'],terminal(run,'failed','MODEL_UNQUALIFIED'))
    assert row()==([], 'failed')
    assert store.admit(message)['replayed']
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(run,)).fetchone()[0]==0
