"""D3: durable admission and unresolved reservations on isolated real SQL."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
import pytest
from test_truth import database_url, issue
from railway_engine.evaluation.checkpoint.intake import import_truth
from railway_engine.review import digest


def setup(db):
    _,doc,actor,workspace=issue(db)
    import_truth(db,doc,actor_id=actor,workspace_id=workspace)
    truth=db.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s',(doc['truths'][0]['truth']['case_id'],)).fetchone()[0]
    context=dict(workspace_id=workspace,user_id=actor)
    trial=dict(experiment_id='trial-test',case_id=truth['case_id'],case_version=truth['case_version'],arm='engine',repeat=1,
        run_id=str(uuid4()),case_sha256=digest(truth),config_sha256='a'*64,corpus_sha256=truth['corpus_sha256'],start_state_sha256=truth['start_state_sha256'])
    return context,trial


def claim(db,c,t):
    return db.execute('SELECT eval.claim_trial(%s,%s)',(Jsonb(c),Jsonb(t))).fetchone()[0]


def test_trial_function_exists_and_least_privilege(database_url):
    with psycopg.connect(database_url) as db:
        assert db.execute("SELECT to_regprocedure('eval.claim_trial(jsonb,jsonb)') IS NOT NULL").fetchone()[0]
        for role in ('rail_agent_writer','rail_prompt_builder','review_writer'):
            assert not db.execute("SELECT has_function_privilege(%s,'eval.claim_trial(jsonb,jsonb)','EXECUTE')",(role,)).fetchone()[0]
        assert db.execute("SELECT has_function_privilege('rail_eval_runner','eval.claim_trial(jsonb,jsonb)','EXECUTE')").fetchone()[0]


def test_concurrent_claim_admits_once_and_changed_config_rejected(database_url):
    with psycopg.connect(database_url) as db:c,t=setup(db)
    def submit(_):
        with psycopg.connect(database_url) as db:
            db.execute('SET ROLE rail_eval_runner')
            return claim(db,c,t | {'run_id':str(uuid4())})
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(submit,range(2)))
    assert sorted(r['admitted'] for r in results)==[False,True]
    assert results[0]['run_id']==results[1]['run_id']
    with psycopg.connect(database_url) as db:
        db.execute('SET ROLE rail_eval_runner')
        with pytest.raises(psycopg.Error,match='configuration'):claim(db,c,t | {'config_sha256':'b'*64})


@pytest.mark.parametrize('field,value',[('case_sha256','f'*64),('case_version',999),('corpus_sha256','e'*64),('repeat',0)])
def test_invalid_trial_refused_before_dispatch(database_url,field,value):
    with psycopg.connect(database_url) as db:
        c,t=setup(db)
        with pytest.raises(psycopg.Error):
            with db.transaction():
                db.execute('SET LOCAL ROLE rail_eval_runner');claim(db,c,t | {field:value})
        db.rollback()


def test_unknown_actor_refused(database_url):
    with psycopg.connect(database_url) as db:
        c,t=setup(db)
        with pytest.raises(psycopg.Error):
            with db.transaction():claim(db,c | {'user_id':str(uuid4())},t)
        db.rollback()


def test_started_without_terminal_attempt_is_unresolved(database_url):
    from railway_engine.db.serving import ServingStore
    with psycopg.connect(database_url) as db:
        c,t=setup(db);store=ServingStore(db)
        c['conversation_id']=str(store.create_conversation(c,'reservation test'))
        # run_audit accepts a scoped conversation without a run, but must never
        # include another conversation's reservations.
        task=str(uuid4());c.update(task_id=task,turn_id=task,agent_run_id=t['run_id'])
        message=store.append_message(c | {'agent_run_id':None},dict(role='user',parts=[],client_request_id=task))
        store.start_run(c,dict(trigger_message_id=message['id'],client_request_id=task,model_profile='synthetic',prompt_profile='evidence',budget_profile='standard',prompt_manifest_version='1',runtime_version='1'))
        attempt=str(uuid4())
        db.execute("INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result) VALUES(%s,'model_attempt_started','model_call',%s,%s,%s,'{}')",(c['workspace_id'],attempt,attempt,Jsonb(dict(run_ref={'agent_run_id':t['run_id']},admitted=True,input_digest='a'*64))))
        db.execute('SET LOCAL ROLE rail_eval_runner')
        audit=db.execute('SELECT eval.run_audit(%s)',(Jsonb(c),)).fetchone()[0]
        assert audit['reservations'][0]['id']==attempt
        assert audit['reservations'][0]['unresolved'] is True
        assert audit['attempts']==[]
        db.rollback()
