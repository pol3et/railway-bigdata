"""Actual gateway and immutable SQL liability accounting, scripted providers only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from tests.engine.BR.test_bounds import gateway
from tests.engine.BR.test_reconciliation import attempt, result, stage, expire, decide


def aged(db, attempt, *, age=600, undated=False):
    req = attempt[0] | {'input_digest': uuid4().hex*2,
        'run_ref': attempt[0]['run_ref'] | {'step': uuid4().hex},
        'deadline_at': (datetime.now(UTC)-timedelta(seconds=age)).isoformat()}
    if undated:
        req.pop('deadline_at')
    # Seed the pre-upgrade admission path; runtime admission cannot backdate calls.
    reservation = db.execute('SELECT ops._reserve_model_call_before_reconciliation(%s)', (Jsonb(req),)).fetchone()[0]
    return reservation['attempt_id']


def reap(db):
    with db.transaction():
        db.execute('SET LOCAL ROLE job_runner')
        return db.execute('SELECT ops.reap_model_reservations()').fetchone()[0]


def view(db, ident):
    return db.execute('SELECT state,outstanding_reservation,settlement,settlement_basis '
                      'FROM admin.v_model_reconciliation WHERE attempt_id=%s', (ident,)).fetchone()


def test_gateway_reserves_own_payload_and_output_limit(db, gateway):
    from railway_engine.models.gateway import encoded, input_token_bound
    from railway_engine.models.transport import build_request
    obj, ref, calls = gateway
    obj.budget_limits = dict(budget_scope='test-sizing', scope_cap_micro_usd=500000, run_cap_micro_usd=40000)
    messages = [{'role':'user', 'content':'München 🚆'}]
    reply = obj.complete('analyst', messages, None, None, None, ref, 'interactive', max_output_tokens=20)
    payload = build_request(obj.profile, messages, None, None, None, 20)
    expected = input_token_bound(payload)
    assert len(encoded(payload)) <= expected < 32768
    assert reply['cost']['reserved'] == expected * 2 + 20 * 3
    assert reply['cost']['reserved'] < 40000


def test_expired_reservation_settles_once_and_pending_stays(db, attempt):
    ident = aged(db, attempt)
    pending = attempt[1]['attempt_id']
    assert reap(db) == 1
    assert reap(db) == 0
    assert view(db, ident) == ('settled', 0, 500, 'estimated')
    assert view(db, pending)[0] == 'pending'
    assert db.execute('SELECT usage_known,latency_ms FROM ops.model_call WHERE id=%s', (ident,)).fetchone() == (False,None)
    assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'", (ident,)).fetchone() == (1,)


def test_reconciliation_window_retains_unknown_liability(db, attempt):
    ident = aged(db, attempt, age=10)
    assert reap(db) == 0
    assert view(db, ident) == ('unresolved', 500, None, None)


@pytest.mark.parametrize('usage,expected', [(dict(input=100,cached=0,cache_write=0,output=10),130),
    (dict(input=1000,cached=0,cache_write=0,output=100),1300),
    (dict(input=0,cached=0,cache_write=0,output=0),0)])
def test_late_usage_corrects_estimate_without_undercount(db, ctx, attempt, usage, expected):
    ident = aged(db, attempt)
    assert reap(db) == 1
    receipt = result(usage=usage)
    intake = dict(provider='synthetic', evidence_sha=uuid4().hex*2, reason='Synthetic provider receipt', result=receipt)
    with db.transaction():
        db.execute('SET LOCAL ROLE admin_ops')
        db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
                   (ctx['workspace_id'],ident,ctx['user_id'],str(uuid4()),Jsonb(intake)))
    reap(db)
    assert view(db, ident) == ('settled', 0, expected, 'provider')
    assert reap(db) == 0
    total = db.execute('SELECT sum(amount_micro_usd) FROM ops.spend_entry WHERE id=%s OR model_call_id=%s', (ident,ident)).fetchone()[0]
    assert total == expected
    room = db.execute("SELECT ops.model_room_left(%s,'analyst','hosted')", (ctx['workspace_id'],)).fetchone()[0]
    assert room['known_spend'] == expected


def test_staged_usage_settles_automatically_after_timeout(db, attempt):
    stage(db, attempt)
    expire(attempt, db)
    assert reap(db) == 1
    assert view(db, attempt[1]['attempt_id']) == ('settled', 0, 130, 'provider')


def test_reaper_is_idempotent_under_concurrency(db, attempt):
    ident = aged(db, attempt)
    def invoke(_):
        with psycopg.connect(db.info.dsn, autocommit=True) as conn:
            return reap(conn)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(invoke, range(2))) == [0, 1]
    assert view(db, ident) == ('settled', 0, 500, 'estimated')


def test_cap_refusal_is_typed_and_does_not_dispatch(db, gateway):
    from railway_engine.models.settings import BudgetExhausted
    obj, ref, calls = gateway
    obj.budget_limits = dict(budget_scope='test-full', scope_cap_micro_usd=1, run_cap_micro_usd=1)
    with pytest.raises(BudgetExhausted) as caught:
        obj.complete('analyst', [], None, None, None, ref, 'interactive')
    assert caught.value.code == 'BUDGET_EXHAUSTED'
    assert not calls
    assert db.execute('SELECT count(*) FROM ops.spend_entry').fetchone() == (0,)


def test_cancelled_gateway_keeps_returned_usage(db, gateway):
    import threading
    obj, ref, _ = gateway
    cancelled = threading.Event()
    def late_transport(*args, **kwargs):
        cancelled.set()
        return dict(output='scripted', usage=result()['usage'], provider_request_id='late-cancel')
    obj.transport = late_transport
    with pytest.raises(TimeoutError) as caught:
        obj.complete('analyst', [], None, None, None, ref, 'interactive', cancel=cancelled)
    assert caught.value.model_cost['settled'] == 130
    assert view(db, caught.value.model_attempt_id) == ('settled', 0, 130, 'provider')


def test_undated_legacy_orphan_requires_terminal_run(db, ctx, attempt):
    legacy = str(uuid4())
    db.execute("""INSERT INTO conv.agent_run SELECT (jsonb_populate_record(NULL::conv.agent_run,
        to_jsonb(a)||jsonb_build_object('id',%s::text,'client_request_id',%s::text,
        'started_at',clock_timestamp()-interval '12 minutes'))).* FROM conv.agent_run a WHERE id=%s""",
        (legacy,str(uuid4()),ctx['agent_run_id']))
    legacy_attempt = (attempt[0] | {'run_ref':attempt[0]['run_ref'] | {'agent_run_id':legacy}}, *attempt[1:])
    ident = aged(db, legacy_attempt, undated=True)
    assert reap(db) == 0
    with db.transaction():
        db.execute('SET LOCAL ROLE data_owner')
        db.execute("UPDATE conv.agent_run SET status='failed',finished_at=clock_timestamp()-interval '10 minutes' WHERE id=%s", (legacy,))
    assert reap(db) == 1
    assert view(db, ident) == ('settled', 0, 500, 'estimated')
    payload = dict(provider='synthetic',evidence_sha=uuid4().hex*2,reason='Verified legacy receipt',result=result())
    receipt = db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
        (ctx['workspace_id'],ident,ctx['user_id'],str(uuid4()),Jsonb(payload))).fetchone()[0]
    corrected = decide(db,ctx,(legacy_attempt[0],{'attempt_id':ident},attempt[2]),receipt['receipt_sha'])
    assert corrected['settled'] == 130
    assert view(db,ident) == ('settled',0,130,'provider')


def test_runtime_receipt_after_timeout_settles_and_cannot_replay_on_another_attempt(db, attempt):
    ident = aged(db, attempt, age=1)
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_agent_writer')
        got = db.execute('SELECT ops.record_model_accounting_receipt(%s,%s)', (ident,Jsonb(result()))).fetchone()[0]
    assert got['settled'] == 130
    assert view(db,ident) == ('settled',0,130,'provider')
    other = aged(db, attempt, age=1)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        db.execute('SELECT ops.record_model_accounting_receipt(%s,%s)', (other,Jsonb(result())))
    with db.transaction():
        db.execute('SET LOCAL ROLE app_rw')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute('SELECT ops.reap_model_reservations()')


def test_operator_receipt_can_correct_estimated_settlement(db, ctx, attempt):
    ident = aged(db, attempt)
    reap(db)
    payload = dict(provider='synthetic',evidence_sha=uuid4().hex*2,reason='Verified fixture',result=result())
    receipt = db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
        (ctx['workspace_id'],ident,ctx['user_id'],str(uuid4()),Jsonb(payload))).fetchone()[0]
    corrected = decide(db,ctx,(attempt[0],{'attempt_id':ident},attempt[2]),receipt['receipt_sha'])
    assert corrected['settled'] == 130
    assert view(db,ident) == ('settled',0,130,'provider')


def test_actual_reaper_service_settles_existing_orphans(db, attempt):
    from railway_engine.jobs.runner import Jobs
    ids = [aged(db,attempt) for _ in range(7)]
    jobs = Jobs(db.info.dsn)
    jobs.reap()
    assert [view(db,ident) for ident in ids] == [('settled',0,500,'estimated')]*7
    jobs.reap()
    assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=ANY(%s::uuid[]) AND kind='release'",(ids,)).fetchone() == (7,)


def test_partial_receipt_never_reduces_possible_charge(db, ctx, attempt):
    ident = aged(db,attempt)
    for usage in (dict(input=2000,cached=None,cache_write=None,output=None), dict(input=1,cached=None,cache_write=None,output=None)):
        payload = dict(provider='synthetic',evidence_sha=uuid4().hex*2,reason='Partial fixture',result=result(usage=usage))
        db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
            (ctx['workspace_id'],ident,ctx['user_id'],str(uuid4()),Jsonb(payload)))
    reap(db)
    assert view(db,ident)[2] >= 2000  # Earlier provider input cannot disappear behind a later incomplete receipt.


def test_partial_usage_after_estimate_can_only_increase_liability(db, ctx, attempt):
    ident = aged(db,attempt)
    reap(db)
    payload = dict(provider='synthetic',evidence_sha=uuid4().hex*2,reason='Late partial fixture',
        result=result(usage=dict(input=2000,cached=None,cache_write=None,output=None)))
    db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
        (ctx['workspace_id'],ident,ctx['user_id'],str(uuid4()),Jsonb(payload)))
    reap(db)
    assert view(db,ident) == ('settled',0,4300,'estimated')
    assert reap(db) == 0
