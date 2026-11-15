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


def test_passage_metadata_is_narrow_reader_port(database_url):
    with psycopg.connect(database_url) as db:
        db.execute('SET ROLE rail_record_reader')
        assert db.execute('SELECT eval.passage_metadata(ARRAY[]::uuid[])').fetchone()[0]==[]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):db.execute('SELECT * FROM eval.case_pool')


def test_passage_metadata_preserves_publisher_and_source_identity(database_url):
    with psycopg.connect(database_url) as db:
        _,doc,_,_=issue(db)
        evidence=doc['truths'][0]['truth']['required_evidence'][0]['evidence_id']
        row=db.execute('SELECT r.reading_id,e.id,e.artifact_sha,rd.edition_id FROM core.record r JOIN raw.evidence e ON e.id=r.evidence_id JOIN core.reading rd ON rd.id=r.reading_id WHERE e.id=%s LIMIT 1',(evidence,)).fetchone()
        reading,ev,artifact,edition=row
        document=db.execute("INSERT INTO doc.document(edition_id,artifact_sha,doc_type,title,issuer_label) VALUES(%s,%s,'audit_report','Synthetic audit','Synthetic publisher') RETURNING id",(edition,artifact)).fetchone()[0]
        db.execute("INSERT INTO doc.parse_run(reading_id,pipeline_version,status) VALUES(%s,'synthetic','published')",(reading,))
        passage=db.execute("INSERT INTO doc.passage(reading_id,document_id,ordinal,kind,text,strength,evidence_id) VALUES(%s,%s,1,'paragraph','Synthetic railway audit','native_verified',%s) RETURNING id",(reading,document,ev)).fetchone()[0]
        db.execute('SET LOCAL ROLE rail_record_reader')
        rows=db.execute('SELECT eval.passage_metadata(%s::uuid[])',([passage],)).fetchone()[0]
        assert len(rows)==1 and rows[0]['id']==str(passage)
        assert rows[0]['title']=='Synthetic audit' and rows[0]['publisher']=='Synthetic publisher'
        assert rows[0]['evidence_id']==str(ev) and rows[0]['artifact_sha256']==artifact
        db.rollback()
