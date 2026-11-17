"""Real SQL reservations, read scopes and shared campaign limits."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
import pytest
from tests.engine.TE.conftest import db,ctx


def reserve(db,ctx,**changes):
    req=dict(workspace_id=ctx['workspace_id'],role='eval.case',profile='hosted',provider='synthetic',
        model_id='agentic-synthetic',prompt_version='test',input_digest=uuid4().hex*2,prefix_hash='b'*64,
        role_setting_version=db.execute('SELECT ops.model_config()').fetchone()[0]['version'],capability_record_sha=None,
        run_ref=dict(kind='agent',agent_run_id=ctx['agent_run_id'],step=str(uuid4())),priority='batch',input_bound=10,
        max_output_tokens=10,attempt_no=1,retry_reason=None,budget_scope='agentic-test',run_cap_micro_usd=1000000,scope_cap_micro_usd=1000000)
    req.update(changes)
    return db.execute('SELECT ops.reserve_model_call(%s)',(Jsonb(req),)).fetchone()[0]


def price(db):
    db.execute("INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from) VALUES('hosted','agentic-synthetic','test',1000000,1000000,1000000,1000000,'SYNTHETIC prices',now())")


def receipts(db,context):
    return db.execute('SELECT eval.agentic_receipts(%s)',(Jsonb(context),)).fetchone()[0]


def test_receipts_retain_missing_settlement_and_reconcile(db,ctx):
    price(db)
    a=reserve(db,ctx)
    assert a['admitted']
    snap=receipts(db,ctx)
    assert snap['complete'] is False
    assert snap['attempts'][0]['attempt_id']==a['attempt_id']
    assert snap['attempts'][0]['settled_micro_usd'] is None
    assert snap['attempts'][0]['latency_ms'] is None
    result=dict(status='ok',usage=dict(input=10,output=5,cached=0,cache_write=0,reasoning=0),latency_ms=17)
    db.execute('SELECT ops.record_model_call(%s,%s)',(a['attempt_id'],Jsonb(result)))
    snap=receipts(db,ctx)
    assert snap['complete'] is True
    assert snap['attempts'][0]['settled_micro_usd']==15
    assert snap['attempts'][0]['latency_ms']==17
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_eval_runner')
        assert receipts(db,ctx)==snap
    with pytest.raises(psycopg.Error):
        receipts(db,ctx|dict(workspace_id=str(uuid4())))
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_result_reader')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):receipts(db,ctx)


@pytest.mark.parametrize('role,priority,cap,allowed',[
    ('eval.case','batch',1000000,True),('eval.case','batch',1000001,False),
    ('analyst','interactive',500000,True),('analyst','interactive',500001,False),
    ('eval.case','interactive',1000000,False)])
def test_only_batch_evaluation_receives_larger_cap(db,ctx,role,priority,cap,allowed):
    price(db)
    if allowed:assert reserve(db,ctx,role=role,priority=priority,run_cap_micro_usd=cap,scope_cap_micro_usd=cap)['admitted']
    else:
        with pytest.raises(psycopg.Error):reserve(db,ctx,role=role,priority=priority,run_cap_micro_usd=cap,scope_cap_micro_usd=cap)


def test_parallel_shared_scope_cannot_overspend(db,ctx):
    price(db)
    def call(n):
        with psycopg.connect(db.info.dsn,autocommit=True) as con:
            try:return reserve(con,ctx,input_bound=300000,max_output_tokens=0)['admitted']
            except psycopg.errors.CheckViolation:return False
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(call,range(4)))
    assert sum(results)==3
    assert len(receipts(db,ctx)['attempts'])==3


def test_duplicate_agentic_trial_admits_once_and_input_drift_is_rejected(db,ctx):
    trial=dict(campaign='test',case_id='L1',repeat=0,variant='attack',input_sha256='a'*64,run_id=str(uuid4()))
    def claim(payload):return db.execute('SELECT eval.claim_agentic_trial(%s,%s)',(Jsonb(ctx),Jsonb(payload))).fetchone()[0]
    assert claim(trial)['admitted'] is True
    assert claim(trial|dict(run_id=str(uuid4())))['admitted'] is False
    with pytest.raises(psycopg.Error):claim(trial|dict(input_sha256='b'*64))


@pytest.mark.parametrize('changes',[
    {'variant':None},{'repeat':None},{'input_sha256':None},{'run_id':None},
    {'repeat':'0'},{'campaign':42},{'case_id':42},
])
def test_claim_rejects_null_or_wrongly_typed_identity(db,ctx,changes):
    trial=dict(campaign='test',case_id='L1',repeat=0,variant='attack',input_sha256='a'*64,run_id=str(uuid4()))
    with pytest.raises(psycopg.Error):
        db.execute('SELECT eval.claim_agentic_trial(%s,%s)',(Jsonb(ctx),Jsonb(trial|changes)))


def test_concurrent_claims_admit_one_run(db,ctx):
    trial=dict(campaign='concurrent',case_id='L1',repeat=0,variant='attack',input_sha256='a'*64)
    def claim(n):
        with psycopg.connect(db.info.dsn,autocommit=True) as con:
            return con.execute('SELECT eval.claim_agentic_trial(%s,%s)',
                (Jsonb(ctx),Jsonb(trial|dict(run_id=str(uuid4()))))).fetchone()[0]
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(claim,range(4)))
    assert sum(row['admitted'] for row in results)==1
    assert len({row['run_id'] for row in results})==1
