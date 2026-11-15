"""These tests catch overspend, lost charges, replay payments and bad attribution."""
from concurrent.futures import ThreadPoolExecutor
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
    denied = reserve(db, dict(request, input_digest='c'*64, input_bound=200_000))
    assert denied['reason'] == 'document_daily_cap'
    evaluation = dict(request, role='eval.case', input_digest='d'*64, input_bound=1_500_000)
    assert reserve(db, evaluation)['admitted']
    assert room(db, evaluation)['state'] == 'restricted'
    assert reserve(db, dict(evaluation, input_digest='e'*64))['reason'] == 'campaign_cap'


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
        attempt = reserve(db, dict(req, input_digest=uuid4().hex*2))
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
