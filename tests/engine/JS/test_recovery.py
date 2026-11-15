from uuid import uuid4

from psycopg.types.json import Jsonb
from railway_engine.jobs import JobContext, Jobs


def create_run(jobs, identity):
    from railway_engine.jobs.bootstrap import setup
    setup(jobs)
    payload = {'source_id':str(uuid4()), 'window':uuid4().hex}
    run = jobs.submit('acq.discover@1', payload, 'admin', context=identity)['run_id']
    claim = jobs.claim('js-recovery', lanes=['net'], queue_keys=['net'])
    assert claim.run['id'] == run
    return run, claim


def admitted_attempt(jobs, identity, run):
    # Real audit and reservation schema; no provider request is sent.
    attempt = uuid4()
    with jobs.connection() as db:
        rate = db.execute("INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from) VALUES ('hosted','synthetic-js',%s,1,1,1,1,'Synthetic lifecycle test',now()) RETURNING id", (uuid4().hex,)).fetchone()['id']
        params = {'admitted':True,'run_ref':{'kind':'job','run_id':str(run)}}
        db.execute("INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result) VALUES (%s,'model_attempt_started','model_call',%s,%s,%s,'{\"admitted\":true}')", (identity.workspace_id, str(attempt), attempt, Jsonb(params)))
        db.execute("INSERT INTO ops.spend_entry(id,workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,run_id) VALUES (%s,%s,'reservation','pipeline','doc.claim_extract',42,%s,%s)", (attempt, identity.workspace_id, rate, run))
    return attempt


def test_unknown_paid_response_held_and_never_resent(jobs, identity):
    run, claim = create_run(jobs, identity)
    attempt = admitted_attempt(jobs, identity, run)
    with jobs.connection() as db:
        db.execute("UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE id=%s", (run,))
    jobs.reap()
    jobs.reap()
    jobs.release_held()
    with jobs.connection() as db:
        row = db.execute('SELECT * FROM ops.run WHERE id=%s', (run,)).fetchone()
        assert (row['status'], row['hold_reason'], row['error_code']) == ('held','approval','unresolved_model_attempt')
        assert row['lease_owner'] is None
        assert db.execute('SELECT amount_micro_usd FROM ops.spend_entry WHERE id=%s', (attempt,)).fetchone()['amount_micro_usd'] == 42
        assert db.execute('SELECT count(*) AS n FROM ops.run WHERE root_run_id=%s', (run,)).fetchone()['n'] == 1
    assert jobs.retry(run, context=JobContext(identity.workspace_id, uuid4(), identity.user_id)) == run
    events = jobs.events(identity, root_run_id=run)
    assert len({e['seq'] for e in events}) == len(events)


def test_unresolved_failure_is_held_before_automatic_retry(jobs, identity):
    run, claim = create_run(jobs, identity)
    admitted_attempt(jobs, identity, run)
    jobs.fail(claim, 'TIMEOUT')
    with jobs.connection() as db:
        assert db.execute('SELECT status FROM ops.run WHERE id=%s', (run,)).fetchone()['status'] == 'held'


def test_cancelling_unresolved_hold_does_not_unlock_resubmission(jobs, identity):
    run, claim = create_run(jobs, identity)
    admitted_attempt(jobs, identity, run)
    jobs.fail(claim, 'TIMEOUT')
    jobs.cancel(run, context=JobContext(identity.workspace_id, uuid4(), identity.user_id))
    duplicate = jobs.submit('acq.discover@1',claim.run['payload'],'admin',context=identity)
    assert duplicate['run_id'] == run
    with jobs.connection() as db:
        assert db.execute('SELECT status,cancel_requested FROM ops.run WHERE id=%s',(run,)).fetchone() == {'status':'held','cancel_requested':True}
