"""Operator intake of evidence received after the runtime deadline."""
from concurrent.futures import ThreadPoolExecutor
import json
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from tests.engine.BR.test_reconciliation import attempt, result, expire, decide


def intake(db,ctx,attempt,value=None,*,request_id=None):
    payload=value or dict(provider='synthetic',evidence_sha='a'*64,
        reason='Verified synthetic provider receipt after timeout',result=result())
    with db.transaction():
        db.execute('SET LOCAL ROLE admin_ops')
        return db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
            (ctx['workspace_id'],attempt[1]['attempt_id'],ctx['user_id'],request_id or str(uuid4()),Jsonb(payload))).fetchone()[0]


def test_late_intake_is_audited_and_keeps_money_until_matching_decision(db,ctx,attempt):
    expire(attempt, db)
    request=str(uuid4())
    receipt=intake(db,ctx,attempt,request_id=request)
    assert intake(db,ctx,attempt,request_id=request)==receipt
    assert intake(db,ctx,attempt)==receipt
    assert db.execute("SELECT count(*) FROM ops.admin_action WHERE action='model_receipt_intake' AND target_id=%s",(attempt[1]['attempt_id'],)).fetchone()==(1,)
    assert db.execute('SELECT outstanding_reservation,state,receipt_sha FROM admin.v_model_reconciliation WHERE attempt_id=%s',(attempt[1]['attempt_id'],)).fetchone()==(500,'unresolved',receipt['receipt_sha'])
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        decide(db,ctx,attempt,receipt['receipt_sha'],value=result(usage=None))
    decision=str(uuid4())
    assert decide(db,ctx,attempt,receipt['receipt_sha'],request_id=decision)['settled']==130
    assert decide(db,ctx,attempt,receipt['receipt_sha'],request_id=decision)['settled']==130
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        decide(db,ctx,attempt,receipt['receipt_sha'])
    assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(attempt[1]['attempt_id'],)).fetchone()==(1,)
    assert db.execute('SELECT count(*) FROM conv.stream_event').fetchone()==(0,)


def test_late_intake_rejects_live_wrong_actor_scope_provider_and_runtime_role(db,ctx,attempt):
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):intake(db,ctx,attempt)
    expire(attempt, db)
    for altered in (ctx | {'workspace_id':str(uuid4())},ctx | {'user_id':str(uuid4())}):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):intake(db,altered,attempt)
    payload=dict(provider='wrong',evidence_sha='b'*64,reason='Synthetic mismatch',result=result())
    with pytest.raises(psycopg.errors.InvalidParameterValue):intake(db,ctx,attempt,payload)
    for role in ('app_rw','rail_agent_writer','admin_ro'):
        with db.transaction():
            db.execute('SET LOCAL ROLE '+role)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',(ctx['workspace_id'],attempt[1]['attempt_id'],ctx['user_id'],str(uuid4()),Jsonb(payload)))
    assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE kind='release'").fetchone()==(0,)


def test_unknown_late_receipt_stays_reserved_and_duplicate_intake_serializes(db,ctx,attempt):
    expire(attempt, db)
    payload=dict(provider='synthetic',evidence_sha='c'*64,reason='Usage not confirmed',result=result(usage=None))
    request=str(uuid4())
    def invoke(_):
        with psycopg.connect(db.info.dsn,autocommit=True) as conn:
            return intake(conn,ctx,attempt,payload,request_id=request)
    with ThreadPoolExecutor(max_workers=2) as pool:receipts=list(pool.map(invoke,range(2)))
    assert receipts[0]==receipts[1]
    with pytest.raises(psycopg.errors.InvalidParameterValue):decide(db,ctx,attempt,receipts[0]['receipt_sha'],value=result(usage=None))
    assert db.execute('SELECT outstanding_reservation FROM admin.v_model_reconciliation WHERE attempt_id=%s',(attempt[1]['attempt_id'],)).fetchone()==(500,)
    for bad in (payload | {'text':'response text'},payload | {'provider':'synthetic','result':result()},payload | {'evidence_sha':'bad'}):
        with pytest.raises(psycopg.errors.InvalidParameterValue):intake(db,ctx,attempt,bad,request_id=request)


def test_receipt_cli_intakes_then_reconciles_without_model(db,ctx,attempt,tmp_path,monkeypatch,capsys):
    from psycopg.conninfo import make_conninfo
    from railway_engine.models.cli import main
    expire(attempt, db)
    monkeypatch.setenv('RAIL_ADMIN_OPS_DATABASE_URL',make_conninfo(db.info.dsn,options='-c role=admin_ops'))
    receipt=tmp_path/'receipt.json'
    receipt.write_text(json.dumps(dict(provider='synthetic',evidence_sha='d'*64,reason='Verified later receipt',result=result())))
    args=['receipt','--workspace-id',ctx['workspace_id'],'--attempt-id',attempt[1]['attempt_id'],
        '--operator-id',ctx['user_id'],'--request-id',str(uuid4()),'--receipt',str(receipt)]
    assert main(args)==0
    registered=json.loads(capsys.readouterr().out)
    assert registered['receipt_sha']
    assert main(args)==0 and json.loads(capsys.readouterr().out)==registered


def test_new_verified_evidence_can_complete_an_unknown_receipt_without_rewriting_it(db,ctx,attempt):
    expire(attempt, db)
    unknown=dict(provider='synthetic',evidence_sha='e'*64,reason='First receipt lacks usage',result=result(usage=None))
    first=intake(db,ctx,attempt,unknown)
    complete=unknown | dict(evidence_sha='f'*64,reason='Verified detailed usage',result=result())
    later=intake(db,ctx,attempt,complete)
    assert later['receipt_sha']!=first['receipt_sha']
    assert decide(db,ctx,attempt,later['receipt_sha'])['settled']==130
    old=db.execute("SELECT params->'completion'->'usage' FROM ops.admin_action WHERE action='model_receipt_intake' AND params->>'receipt_sha'=%s",(first['receipt_sha'],)).fetchone()[0]
    assert old is None
