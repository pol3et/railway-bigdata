"""These tests catch overspend, lost charges, replay payments and bad attribution."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest


def reserve(db, request):
    return db.execute('SELECT ops.reserve_model_call(%s)', (Jsonb(request),)).fetchone()[0]


def finish(db, attempt, **changes):
    result = dict(status='ok', usage={'input':100,'cached':0,'cache_write':0,
                    'output':10,'reasoning':None}, latency_ms=10, ttft_ms=None,
                    provider_request_id='synthetic', response_artifact_sha=None)
    result.update(changes)
    return db.execute('SELECT ops.record_model_call(%s,%s)',
                      (attempt, Jsonb(result))).fetchone()[0]


def room(db, request):
    return db.execute('SELECT ops.model_room_left(%s,%s,%s)',
                      (request['workspace_id'],request['role'],request['profile'])).fetchone()[0]


def test_atomic_parallel_reservation(database, db, request_factory):
    requests = [dict(request_factory(), input_bound=1_000_000, max_output_tokens=0)
                for _ in range(8)]
    def submit(request):
        with psycopg.connect(**database) as conn:
            return reserve(conn, request)
    with ThreadPoolExecutor(max_workers=8) as workers:
        results = list(workers.map(submit, requests))
    # Worst-case cache-write input costs $2 per request; only two fit in $5.
    assert sum(r['admitted'] for r in results) == 2
    assert room(db, requests[0])['reserved'] == 4_000_000


def test_campaign_and_daily_caps(db, request_factory):
    request = dict(request_factory(), role='doc.claim_extract', input_bound=900_000,
                   max_output_tokens=0)
    first = reserve(db, request)
    assert first['admitted']
    denied = reserve(db, dict(request, input_digest='c'*64, input_bound=200_000, run_ref=request['run_ref'] | {'step':'daily-cap-check'}))
    assert denied['reason'] == 'document_daily_cap'
    evaluation = dict(request, role='eval.case', input_digest='d'*64, input_bound=1_500_000)
    assert reserve(db, evaluation)['admitted']
    assert room(db, evaluation)['state'] == 'restricted'
    assert reserve(db, dict(evaluation, input_digest='e'*64, run_ref=evaluation['run_ref'] | {'step':'campaign-cap-check'}))['reason'] == 'campaign_cap'


def test_missing_usage_keeps_reservation(db, request_factory):
    req = request_factory()
    attempt = reserve(db, req)
    out = finish(db, attempt['attempt_id'], usage=None)
    assert out['settled'] is None
    assert room(db, req)['reserved'] == 500
    assert room(db, req)['known_spend'] == 0
    assert db.execute('SELECT usage_known,input_tokens FROM ops.model_call').fetchone() == (False,None)


def test_exact_settlement_and_idempotent_finish(db, request_factory):
    req = request_factory()
    attempt = reserve(db, req)
    assert attempt['reserved'] == 500
    assert finish(db, attempt['attempt_id'])['settled'] == 130
    assert finish(db, attempt['attempt_id'])['settled'] == 130
    assert room(db, req)['known_spend'] == 130
    assert room(db, req)['reserved'] == 0
    assert db.execute('SELECT sum(amount_micro_usd) FROM ops.spend_entry').fetchone()[0] == 130


def test_all_attempts_have_role_and_run(db, request_factory):
    req = request_factory()
    for status in ['ok','error','timeout','rejected','refused']:
        attempt = reserve(db, dict(req, input_digest=uuid4().hex*2, run_ref=req['run_ref'] | {'step':'status:'+status}))
        finish(db, attempt['attempt_id'], status=status, usage=None)
    rows = db.execute('SELECT role_label,run_id,status FROM ops.model_call').fetchall()
    assert len(rows) == 5
    assert all(row[0] == 'eval.case' and str(row[1]) == req['run_ref']['run_id'] for row in rows)
    with pytest.raises(psycopg.Error):
        reserve(db, dict(req, run_ref={'kind':'job','step':'bad'}))


def test_unknown_rates_do_not_become_free(db, request_factory):
    req = dict(request_factory(), model_id='not-priced')
    result = reserve(db, req)
    assert result['admitted'] is False
    assert result['reason'] == 'unknown_rate'
    assert db.execute('SELECT status FROM ops.model_call').fetchone()[0] == 'refused'


def test_unresolved_attempt_is_not_repaid(db, request_factory):
    req = request_factory()
    first = reserve(db, req)
    duplicate = reserve(db, req)
    assert duplicate['admitted'] is False
    assert duplicate['attempt_id'] == first['attempt_id']
    assert duplicate['reason'] == 'unresolved_attempt'
    assert room(db, req)['reserved'] == 500


def test_restricted_batch_and_state_audit(db, request_factory):
    req = dict(request_factory(), input_bound=1_600_000, max_output_tokens=0)
    reserve(db, req)
    denied = reserve(db, dict(req, role='judge', input_bound=1, input_digest='f'*64))
    assert denied['reason'] == 'restricted'
    rows = db.execute("SELECT result->>'state' FROM ops.admin_action WHERE action='ledger_state_change'").fetchall()
    assert ('restricted',) in rows


def test_model_functions_do_not_grant_public_or_mutate_history(db):
    assert db.execute("""SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='ops' AND p.prosecdef AND has_function_privilege('public',p.oid,'execute')""").fetchone()[0] == 0
    for table in ['model_call','spend_entry']:
        with pytest.raises(psycopg.Error):
            db.execute(f'UPDATE ops.{table} SET id=id WHERE false')


def test_pending_attempt_can_be_recovered_without_releasing_money(db, request_factory):
    req = request_factory()
    attempt = reserve(db, req)
    finish(db, attempt['attempt_id'],status='timeout',usage=None,retry_reason='worker_lost')
    assert db.execute('SELECT retry_reason,status FROM ops.model_call').fetchone() == ('worker_lost','timeout')
    assert room(db, req)['reserved'] == 500


def test_invalid_auxiliary_scope_rejected_before_reserving(db, request_factory):
    req = request_factory()
    req['run_ref']['reading_id'] = str(uuid4())
    with pytest.raises(psycopg.Error):
        reserve(db, req)
    assert db.execute('SELECT count(*) FROM ops.spend_entry').fetchone()[0] == 0


def test_known_partial_usage_remains_nullable_not_discarded(db, request_factory):
    req = request_factory()
    attempt = reserve(db, req)
    finish(db, attempt['attempt_id'], usage={'input':100,'cached':None,'cache_write':None,'output':10,'reasoning':None})
    assert db.execute('SELECT input_tokens,cached_tokens,output_tokens FROM ops.model_call').fetchone() == (100,None,10)
    assert room(db, req)['reserved'] == 500


def test_read_committed_required_for_atomic_budget(db, request_factory):
    req = request_factory()
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        with pytest.raises(psycopg.Error, match='READ COMMITTED'):
            reserve(db, req)


def test_policy_reference_matches_configuration(db):
    from railway_engine.models import load_settings
    settings = load_settings()
    for label in settings.data['roles']:
        assert db.execute('SELECT ops.model_policy(%s)',(label,)).fetchone()[0] == settings.role(label)


def test_signed_integer_rounding_and_cache_cost(db, request_factory):
    req = request_factory()
    attempt = reserve(db,req)
    finish(db,attempt['attempt_id'],usage={'input':11,'cached':5,'cache_write':2,'output':1,'reasoning':None})
    # 4 ordinary + .5 cached + 4 write + 3 output = 11.5 microdollars, ceil 12.
    assert room(db,req)['known_spend'] == 12


def test_role_allowance_and_daily_call_gate_are_atomic(db, request_factory):
    req = request_factory()
    db.execute("""INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
        SELECT workspace_id,action,target_kind,target_id,uuidv7(),
        jsonb_set(jsonb_set(params,'{roles,eval.case,cap_micro_usd}','600'),
                  '{roles,eval.case,calls_per_day}','2'),'{}',clock_timestamp()
        FROM ops.admin_action WHERE action='set_policy' ORDER BY at DESC LIMIT 1""")
    first = reserve(db,req)
    assert first['admitted']
    assert reserve(db,dict(req,input_digest='1'*64,run_ref=req['run_ref'] | {'step':'role-cap-check'}))['reason'] == 'role_cap'
    finish(db,first['attempt_id'])
    second = reserve(db,dict(req,input_digest='2'*64,input_bound=1,max_output_tokens=1,run_ref=req['run_ref'] | {'step':'second-call'}))
    assert second['admitted']
    assert reserve(db,dict(req,input_digest='3'*64,input_bound=1,max_output_tokens=1,run_ref=req['run_ref'] | {'step':'daily-call-check'}))['reason'] == 'daily_calls'


def test_settlement_above_reserved_is_accounted_honestly(db, request_factory):
    req = request_factory()
    attempt = reserve(db,req)
    finish(db,attempt['attempt_id'],usage={'input':5_000_000,'cached':0,'cache_write':0,'output':0,'reasoning':None})
    assert room(db,req)['known_spend'] == 5_000_000
    assert room(db,req)['state'] == 'off'
    assert reserve(db,dict(req,input_digest='a'*64))['reason'] == 'campaign_cap'


def test_repeated_finish_with_conflicting_payload_is_refused(db, request_factory):
    req = request_factory()
    attempt = reserve(db,req)
    finish(db,attempt['attempt_id'])
    with pytest.raises(psycopg.Error,match='Conflicting'):
        finish(db,attempt['attempt_id'],status='error')


def test_retries_after_known_failure_get_distinct_numbered_attempts(db, request_factory):
    req = request_factory()
    first = reserve(db,req)
    finish(db,first['attempt_id'],status='error')
    second = reserve(db,req)
    finish(db,second['attempt_id'],status='ok')
    assert first['attempt_id'] != second['attempt_id']
    assert db.execute('SELECT attempt_no FROM ops.model_call ORDER BY created_at,id').fetchall() == [(1,),(2,)]


def test_unknown_usage_error_keeps_reservation_and_blocks_retry(db, request_factory):
    req=request_factory()
    first=reserve(db,req)
    assert finish(db,first['attempt_id'],status='error',usage=None)['settled'] is None
    for retry in (req,dict(req,input_digest=uuid4().hex*2)):
        blocked=reserve(db,retry)
        assert not blocked['admitted'] and blocked['reason']=='unresolved_attempt'
        assert blocked['attempt_id']==first['attempt_id']
    assert room(db,req)['reserved']==500
    assert room(db,req)['known_spend']==0
    assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()==(1,)


def test_rolling_window_and_earlier_campaign_threshold(db, request_factory):
    req = request_factory()
    card = db.execute("SELECT id FROM ops.rate_card WHERE provider_profile='hosted'").fetchone()[0]
    db.execute("""INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,created_at)
                 VALUES(%s,'settlement','evaluation','eval.case',3500000,%s,now()-interval '8 days')""",(req['workspace_id'],card))
    assert room(db,req)['state'] == 'normal'
    reserve(db,dict(req,input_bound=250000,max_output_tokens=0))
    assert room(db,req)['state'] == 'restricted'  # $4 campaign, only $0.5 recent


def test_functions_add_no_business_tables(db):
    root=Path(__file__).resolve().parents[3]
    manifest=json.loads((root/'contracts/migrations.json').read_text())
    registered=json.loads((root/'contracts/table-keys.json').read_text())['tables']
    expected={entry['table'] for entry in registered}
    assert len(expected)==manifest['business_table_count']
    actual={row[0] for row in db.execute(
        "SELECT schemaname||'.'||tablename FROM pg_tables WHERE schemaname=ANY(%s)",
        (list(manifest['schema_table_counts']),))}
    assert actual==expected


def test_lower_configured_campaign_cap_is_enforced(db, request_factory):
    req = request_factory()
    db.execute("""INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
        SELECT workspace_id,action,target_kind,target_id,uuidv7(),
        jsonb_set(params,'{caps,campaign_micro_usd}','600'),'{}',clock_timestamp()
        FROM ops.admin_action WHERE action='set_policy' ORDER BY at DESC LIMIT 1""")
    assert reserve(db,req)['admitted']
    assert reserve(db,dict(req,input_digest='9'*64,run_ref=req['run_ref'] | {'step':'lower-cap-check'}))['reason'] == 'campaign_cap'


def test_course_unknown_rate_is_not_treated_as_unbilled(db, request_factory):
    request = request_factory()
    request.update(profile='course', model_id='synthetic-unpriced')
    result = db.execute('SELECT ops.reserve_model_call(%s)', (Jsonb(request),)).fetchone()[0]
    assert result['admitted'] is False and result['reason'] == 'unknown_rate'
    assert db.execute('SELECT count(*) FROM ops.spend_entry').fetchone()[0] == 0
