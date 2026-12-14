"""A heartbeat invalidates the compile snapshot, never its write fence."""
from datetime import UTC, datetime, timedelta
from threading import Event

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from railway_engine.ask import runtime
from railway_engine.api.stream.store import Store
from tests.engine.TE.conftest import db, ctx
from tests.engine.AP.test_statistics_ports import QUESTION, request, policy_compile
from tests.engine.RL.test_planner_runtime import text_request


@pytest.mark.parametrize('stop', [None, 'cancel', 'deadline', 'ended'])
def test_compile_restarts_snapshot_after_heartbeat(db, ctx, monkeypatch, policy_compile, stop):
    policy, compiled = policy_compile
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap({'client_request_id':ctx['idempotency_key'], 'title':'Compile race'})
    admission = stream.admit(text_request(boot))
    context = admission['context']
    cancel = Event()
    expires = (datetime.now(UTC) + timedelta(seconds=40)).isoformat()
    turn = runtime.planning_context(db, context, expires_at=expires)
    original = runtime.evidence_snapshot._persist
    attempts = []
    guard = runtime._guard
    heartbeats = []

    def heartbeat_between_snapshot_and_guard(conn, *args):
        if not heartbeats:
            conn.execute('SELECT 1')  # Pin the repeatable-read cut first.
            assert stream.call('stream_heartbeat', context, admission['lease_token'], producer=True)
            heartbeats.append(True)
        return guard(conn, *args)

    monkeypatch.setattr(runtime, '_guard', heartbeat_between_snapshot_and_guard)

    def race(conn, saved_context, *args):
        attempts.append(saved_context['idempotency_key'])
        if len(attempts) == 1:
            # The independent heartbeat committed after this snapshot began.
            if stop == 'cancel':
                cancel.set()
            elif stop == 'deadline':
                def expired(*args, **kwargs):
                    raise TimeoutError('Original compile deadline reached')
                monkeypatch.setattr(runtime, '_guard', expired)
            elif stop == 'ended':
                with psycopg.connect(db.info.dsn, autocommit=True) as other:
                    other.execute('UPDATE conv.run_control SET active=false WHERE run_id=%s',
                                  (context['agent_run_id'],))
        return original(conn, saved_context, *args)

    monkeypatch.setattr(runtime.evidence_snapshot, '_persist', race)
    if stop:
        with pytest.raises((TimeoutError, psycopg.errors.ObjectNotInPrerequisiteState,
                            psycopg.errors.QueryCanceled)) as caught:
            runtime.compile_statistics(db, context, turn, request(), question=QUESTION,
                trusted_context={}, skill=policy, expires_at=expires, cancel=cancel)
        assert not isinstance(caught.value, psycopg.errors.SerializationFailure)
        assert len(attempts) == (2 if stop == 'ended' else 1)
        assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    else:
        frozen = runtime.compile_statistics(db, context, turn, request(), question=QUESTION,
            trusted_context={}, skill=policy, expires_at=expires, cancel=cancel)
        assert frozen.manifest_handle
        assert len(attempts) == 2 and len(compiled) == 2
        assert attempts[0] == attempts[1]
        assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 1
        assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 1
    assert db.info.transaction_status == TransactionStatus.IDLE


@pytest.mark.parametrize('error,expected', [(psycopg.errors.SerializationFailure, 3),
                                          (psycopg.errors.UniqueViolation, 1)])
def test_compile_retry_is_bounded_and_only_for_serialization(monkeypatch, error, expected):
    attempts = []
    def fail(*args, **kwargs):
        attempts.append(kwargs['expires_at'])
        raise error('fixture conflict')
    monkeypatch.setattr(runtime, '_compile_statistics_once', fail)
    with pytest.raises(error):
        runtime.compile_statistics(None, {}, None, request(), question=QUESTION,
            trusted_context={}, skill=None, expires_at='original-expiry')
    assert attempts == ['original-expiry'] * expected
