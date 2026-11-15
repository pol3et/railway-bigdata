"""Synthetic contract tests; no publisher data or paid model requests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import importlib
import threading
import time
from uuid import uuid4

import pytest


def jobs_api():
    try:
        return importlib.import_module('railway_engine.jobs')
    except ModuleNotFoundError:
        pytest.fail('lane J jobs implementation is missing', pytrace=False)


def test_no_double_claim(harness):
    run = harness.submit('one')
    barrier = threading.Barrier(8)
    def take(i):
        barrier.wait()
        return harness.runner().claim(str(i), lanes=['cpu'], queue_keys=['cpu'])
    with ThreadPoolExecutor(8) as pool:
        claims = [c for c in pool.map(take, range(8)) if c]
    assert [c.run['id'] for c in claims] == [run]
    assert [e['kind'] for e in harness.runner().events(harness.context)] == ['queued', 'started']


def test_expired_lease_reclaims(harness):
    old = harness.submit('lease')
    claim = harness.runner().claim('dead', lanes=['cpu'], queue_keys=['cpu'])
    harness.expire(old)
    assert harness.runner().reap() == 1
    new = harness.runner().claim('alive', lanes=['cpu'], queue_keys=['cpu'])
    assert new.run['id'] != old
    assert new.run['retry_of_run_id'] == old
    assert new.run['attempt'] == 2
    with pytest.raises(jobs_api().LeaseLost):
        harness.runner().complete(claim, {'value': 1})
    harness.runner().complete(new, {'value': 2})
    assert harness.runner().wait(old, 0, context=harness.context) == {'status': 'succeeded', 'result': {'value': 2}}


def test_retry_after_controls_backoff(harness):
    old = harness.submit('retry')
    runner = harness.runner()
    claim = runner.claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    before = datetime.now(timezone.utc)
    retry = runner.fail(claim, 'http_429', retry_after='120')
    row = harness.row(retry)
    assert 119 <= (row['run_after'] - before).total_seconds() <= 123
    assert row['attempt'] == 2 and row['retry_of_run_id'] == old
    assert runner.claim('early', lanes=['cpu'], queue_keys=['cpu']) is None


def test_host_budget_with_eight_workers(harness):
    harness.host('publisher.test', burst=3, max_concurrent=2)
    for i in range(8):
        harness.submit(f'host-{i}', host_key='publisher.test')
    barrier = threading.Barrier(8)
    def take(i):
        barrier.wait()
        return harness.runner().claim(str(i), lanes=['cpu'], queue_keys=['cpu'])
    with ThreadPoolExecutor(8) as pool:
        claims = [c for c in pool.map(take, range(8)) if c]
    assert len(claims) == 2
    assert harness.scalar("SELECT running FROM ops.host_budget WHERE host_key='publisher.test'") == 2
    for claim in claims:
        harness.runner().complete(claim, {'value': 1})
    deadline = time.monotonic() + 2
    third = None
    while third is None and time.monotonic() < deadline:
        third = harness.runner().claim('third', lanes=['cpu'], queue_keys=['cpu'])
        if third is None:
            time.sleep(0.05)
    assert third is not None
    assert harness.runner().claim('fourth', lanes=['cpu'], queue_keys=['cpu']) is None


def test_duplicate_submit_no_second_effect(harness):
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda _: harness.submit('duplicate'), range(8)))
    assert len(set(ids)) == 1
    runner = harness.runner()
    claim = runner.claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    with runner.publication(claim) as db:
        db.execute('INSERT INTO j_test_effect(id) VALUES (%s)', (ids[0],))
        runner.complete(claim, {'value': 1}, connection=db)
    assert harness.submit('duplicate') == ids[0]
    assert runner.claim('again', lanes=['cpu'], queue_keys=['cpu']) is None
    assert harness.scalar('SELECT count(*) FROM j_test_effect') == 1


def test_model_job_held_without_room(harness):
    harness.processor('model.test@1', lane='model', queue_key='batch.judge', cost_class='model', model_role_label='judge')
    run = harness.submit('costly', processor_key='model.test@1', cost_estimate_micro_usd=50)
    runner = harness.runner(budget=harness.no_room)
    assert runner.claim('model-worker', lanes=['model'], queue_keys=['batch.judge']) is None
    assert harness.row(run)['status'] == 'held'
    assert harness.row(run)['hold_reason'] == 'budget'
    assert runner.events(harness.context)[-1]['data'] == {'reason': 'budget'}


def test_event_replay_after_disconnect(harness):
    runner = harness.runner()
    first = harness.submit('replay')
    seen = runner.events(harness.context)
    claim = runner.claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    runner.progress(claim, stage='parsing', done=1, total=2, unit='pages')
    runner.complete(claim, {'value': 7})
    replay = runner.events(harness.context, after_seq=seen[-1]['seq'])
    assert [x['kind'] for x in replay] == ['started', 'progress', 'succeeded']
    assert all(x['run_id'] == first for x in replay)
    assert runner.events(harness.other_context) == []
    with pytest.raises(jobs_api().ScopeError):
        runner.wait(first, 0, context=harness.other_context)


def test_cancel_propagates(harness):
    root = harness.submit('parent')
    child = harness.submit('child', parent_run_id=root)
    running = harness.runner().claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    runner = harness.runner()
    runner.cancel(root, context=harness.context)
    assert harness.row(child)['status'] == 'cancelled'
    assert harness.row(root)['cancel_requested']
    assert not runner.heartbeat(running)
    with pytest.raises(jobs_api().LeaseLost):
        runner.complete(running, {'value': 9})
    assert harness.row(root)['status'] == 'cancelled'
    assert harness.scalar("SELECT count(*) FROM ops.admin_action WHERE action='cancel_run'") == 1


def test_killed_handler_no_half_publish(harness):
    run = harness.submit('killed')
    runner = harness.runner()
    claim = runner.claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    # Terminate a real database session while its publication transaction is open.
    with pytest.raises(Exception):
        with runner.publication(claim) as db:
            db.execute('INSERT INTO j_test_effect(id) VALUES (%s)', (run,))
            pid = db.info.backend_pid
            harness.execute('SELECT pg_terminate_backend(%s)', (pid,))
            runner.complete(claim, {'value': 1}, connection=db)
    assert harness.scalar('SELECT count(*) FROM j_test_effect') == 0
    harness.expire(run)
    runner.reap()
    retry = runner.claim('recovery', lanes=['cpu'], queue_keys=['cpu'])
    with runner.publication(retry) as db:
        db.execute('INSERT INTO j_test_effect(id) VALUES (%s)', (run,))
        runner.complete(retry, {'value': 1}, connection=db)
    assert harness.scalar('SELECT count(*) FROM j_test_effect') == 1


def test_fallback_backend_same_contract(harness):
    runner = harness.runner()
    run = harness.submit('transport')
    if harness.backend == 'pgqueuer':
        assert harness.scalar('SELECT count(*) FROM job_queue.pgqueuer') == 1
    claim = runner.claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    runner.complete(claim, {'value': 3})
    assert runner.wait(run, 0, context=harness.context) == {'status': 'succeeded', 'result': {'value': 3}}
    if harness.backend == 'pgqueuer':
        assert harness.scalar('SELECT count(*) FROM job_queue.pgqueuer') == 0


def test_batch_queue_cannot_take_interactive_slot(harness):
    harness.host('model:test', burst=10, max_concurrent=2)
    harness.processor('model.test@1', lane='model', queue_key='batch.judge', cost_class='model', model_role_label='judge')
    harness.processor('model.interactive@1', lane='model', queue_key='interactive', cost_class='model', model_role_label='analyst')
    for key in ['batch1', 'batch2']:
        harness.submit(key, processor_key='model.test@1', host_key='model:test')
    interactive = harness.submit('interactive', processor_key='model.interactive@1', host_key='model:test', priority_class='interactive')
    runner = harness.runner(budget=harness.room)
    assert runner.claim('express', lanes=['model'], queue_keys=['interactive'], min_priority=100).run['id'] == interactive
    assert runner.claim('batch1', lanes=['model'], queue_keys=['batch.judge']) is not None
    assert runner.claim('batch2', lanes=['model'], queue_keys=['batch.judge']) is None
    assert runner.claim('express2', lanes=['model'], queue_keys=['interactive'], min_priority=100) is None


def test_component_registry_rejects_missing_conformance(harness):
    manifest = harness.manifest('invalid@1')
    manifest['test_ref'] = {}
    with pytest.raises(ValueError):
        harness.runner().register(manifest)


def test_retry_is_audited_and_idempotent(harness):
    old = harness.submit('failed')
    runner = harness.runner()
    claim = runner.claim('worker', lanes=['cpu'], queue_keys=['cpu'])
    assert runner.fail(claim, 'permanent') is None
    context = harness.context
    a = runner.retry(old, context=context)
    b = runner.retry(old, context=context)
    assert a == b and a != old
    assert harness.row(a)['attempt'] == 2
    assert harness.scalar("SELECT count(*) FROM ops.admin_action WHERE action='retry_run'") == 1
