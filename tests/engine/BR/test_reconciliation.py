"""Real-role audited reconciliation; all migrations, including stream fences."""
from concurrent.futures import ThreadPoolExecutor
import time
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest
from railway_engine.models.settings import load_settings


@pytest.fixture
def attempt(db, ctx):
    db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,
        input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,
        output_micro_usd_per_million,source_note,valid_from)
        VALUES ('hosted','br-test','test',1000000,100000,2000000,3000000,'Synthetic BR prices','2026-01-01')""")
    expiry = db.execute("SELECT clock_timestamp()+interval '800 milliseconds'").fetchone()[0]
    req=dict(workspace_id=ctx['workspace_id'],role='analyst',profile='hosted',provider='synthetic',
             model_id='br-test',prompt_version='test',input_digest=uuid4().hex*2,prefix_hash=None,
             role_setting_version=load_settings().version,capability_record_sha=None,
             run_ref={'kind':'agent','agent_run_id':ctx['agent_run_id'],'step':'1'},
             priority='interactive',input_bound=100,max_output_tokens=100,deadline_at=expiry.isoformat())
    reserved=db.execute('SELECT ops.reserve_model_call(%s)',(Jsonb(req),)).fetchone()[0]
    return req, reserved, expiry


def result(**kw):
    return dict(status='ok',usage=dict(input=100,cached=0,cache_write=0,output=10,reasoning=None),
                latency_ms=10,ttft_ms=None,provider_request_id='synthetic-receipt',response_artifact_sha=None) | kw


def stage(db, attempt, value=None):
    req, reserved, expiry=attempt
    return db.execute('SELECT ops.stage_model_completion(%s,%s,%s)',
                      (reserved['attempt_id'],Jsonb(value or result()),expiry)).fetchone()[0]


def expire(attempt, db):
    # The database owns the fence; a host-clock sleep does not prove expiry.
    until = time.monotonic()+5
    while time.monotonic()<until:
        seconds = db.execute('SELECT extract(epoch FROM %s::timestamptz-clock_timestamp())', (attempt[2],)).fetchone()[0]
        if seconds<=0:
            return
        time.sleep(min(.05,float(seconds)))
    pytest.fail('Database deadline did not expire within the bounded wait')


def decide(db, ctx, attempt, receipt, *, request_id=None, action='settle', value=None):
    decision=dict(action=action,reason='Checked synthetic provider receipt',receipt_sha=receipt,
                  result=(value or result()) if action=='settle' else None)
    with db.transaction():
        db.execute('SET LOCAL ROLE admin_ops')
        return db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',
            (ctx['workspace_id'],attempt[1]['attempt_id'],ctx['user_id'],request_id or str(uuid4()),Jsonb(decision))).fetchone()[0]


def test_receipt_then_operator_settles_once(db,ctx,attempt):
    receipt=stage(db,attempt)
    assert receipt == stage(db,attempt)
    with pytest.raises(psycopg.Error):
        decide(db,ctx,attempt,receipt['receipt_sha'])
    expire(attempt, db)
    request=str(uuid4())
    first=decide(db,ctx,attempt,receipt['receipt_sha'],request_id=request)
    assert first['settled']==130
    assert decide(db,ctx,attempt,receipt['receipt_sha'],request_id=request)==first
    assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(attempt[1]['attempt_id'],)).fetchone()[0]==1
    with pytest.raises(psycopg.Error):
        decide(db,ctx,attempt,receipt['receipt_sha'],request_id=request,action='retain')


def test_unresolved_logical_step_blocks_fresh_digest(db,attempt):
    req, original, _=attempt
    other=db.execute('SELECT ops.reserve_model_call(%s)',(Jsonb(req | {'input_digest':uuid4().hex*2}),)).fetchone()[0]
    assert not other['admitted'] and other['reason']=='unresolved_attempt'
    assert other['attempt_id']==original['attempt_id']


def test_no_evidence_retains_liability_and_inspection_is_read_only(db,ctx,attempt):
    expire(attempt, db)
    assert decide(db,ctx,attempt,None,action='retain')['state']=='unresolved'
    with pytest.raises(psycopg.Error):
        decide(db,ctx,attempt,None)
    with db.transaction():
        db.execute('SET LOCAL ROLE admin_ro')
        row=db.execute('SELECT state,outstanding_reservation FROM admin.v_model_reconciliation WHERE attempt_id=%s',(attempt[1]['attempt_id'],)).fetchone()
        assert row==('unresolved',500)
    with db.transaction():
        db.execute('SET LOCAL ROLE app_rw')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',(ctx['workspace_id'],attempt[1]['attempt_id'],ctx['user_id'],str(uuid4()),Jsonb({})))


def test_foreign_workspace_and_incomplete_usage_refuse(db,ctx,attempt):
    receipt=stage(db,attempt,result(usage=None))
    expire(attempt, db)
    with pytest.raises(psycopg.Error):
        decide(db,ctx,attempt,receipt['receipt_sha'],value=result(usage=None))
    foreign=str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
    with pytest.raises(psycopg.Error):
        decide(db,ctx | {'workspace_id':foreign},attempt,receipt['receipt_sha'])


def test_late_runtime_finish_is_fenced(db,attempt):
    expire(attempt, db)
    with pytest.raises(psycopg.Error):
        db.execute('SELECT ops.record_model_call(%s,%s)',(attempt[1]['attempt_id'],Jsonb(result())))
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE id=%s',(attempt[1]['attempt_id'],)).fetchone()[0]==0


def test_concurrent_decision_and_immutable_unknown_completion(db,ctx,attempt):
    # Unknown usage is immutable; later settlement adds ledger/audit entries.
    db.execute('SELECT ops.record_model_call(%s,%s)',(attempt[1]['attempt_id'],Jsonb(result(usage=None))))
    receipt=stage(db,attempt)
    expire(attempt, db)
    request=str(uuid4())
    def invoke(_):
        with psycopg.connect(db.info.dsn,autocommit=True) as connection:
            return decide(connection,ctx,attempt,receipt['receipt_sha'],request_id=request)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(invoke,range(2)))
    assert results[0]==results[1] and results[0]['settled']==130
    assert db.execute('SELECT usage_known FROM ops.model_call WHERE id=%s',(attempt[1]['attempt_id'],)).fetchone()==(False,)


def test_closed_decision_schema():
    from railway_engine.models.completion import validate_decision
    value=dict(action='retain',reason='Wait for receipt',receipt_sha=None,result=None)
    assert validate_decision(value)==value
    for bad in [value | {'text':'leaked response'}, value | {'result':result()}, value | {'reason':''}]:
        with pytest.raises(ValueError):
            validate_decision(bad)


def test_pending_and_reconcile_cli_are_scoped(db,ctx,attempt,monkeypatch,tmp_path,capsys):
    import json
    from psycopg.conninfo import make_conninfo
    from railway_engine.models.cli import main
    receipt=stage(db,attempt)
    expire(attempt, db)
    monkeypatch.setenv('RAIL_ADMIN_RO_DATABASE_URL',make_conninfo(db.info.dsn,options='-c role=admin_ro'))
    monkeypatch.setenv('RAIL_ADMIN_OPS_DATABASE_URL',make_conninfo(db.info.dsn,options='-c role=admin_ops'))
    assert main(['pending','--workspace-id',ctx['workspace_id']])==0
    rows=json.loads(capsys.readouterr().out)
    assert rows[0]['attempt_id']==attempt[1]['attempt_id']
    decision=tmp_path/'decision.json'
    decision.write_text(json.dumps(dict(action='settle',reason='Verified receipt',receipt_sha=receipt['receipt_sha'],result=result())))
    args=['reconcile','--workspace-id',ctx['workspace_id'],'--attempt-id',attempt[1]['attempt_id'],
          '--operator-id',ctx['user_id'],'--request-id',str(uuid4()),'--decision',str(decision)]
    assert main(args)==0
    first=json.loads(capsys.readouterr().out)
    assert main(args)==0 and json.loads(capsys.readouterr().out)==first
