"""Synthetic contract tests; no publisher data or paid model requests."""

import importlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest


def jobs_api():
    try:
        return importlib.import_module("railway_engine.jobs")
    except ModuleNotFoundError:
        pytest.fail("lane J jobs implementation is missing", pytrace=False)


def test_no_double_claim(harness):
    run = harness.submit("one")
    barrier = threading.Barrier(8)

    def take(i):
        barrier.wait()
        return harness.runner().claim(str(i), lanes=["cpu"], queue_keys=["cpu"])

    with ThreadPoolExecutor(8) as pool:
        claims = [c for c in pool.map(take, range(8)) if c]
    assert [c.run["id"] for c in claims] == [run]
    assert [e["kind"] for e in harness.runner().events(harness.context)] == [
        "queued",
        "started",
    ]


def test_expired_lease_reclaims(harness):
    old = harness.submit("lease")
    claim = harness.runner().claim("dead", lanes=["cpu"], queue_keys=["cpu"])
    harness.expire(old)
    assert harness.runner().reap() == 1
    new = harness.runner().claim("alive", lanes=["cpu"], queue_keys=["cpu"])
    assert new.run["id"] != old
    assert new.run["retry_of_run_id"] == old
    assert new.run["attempt"] == 2
    with pytest.raises(jobs_api().LeaseLost):
        harness.runner().complete(claim, {"value": 1})
    harness.runner().complete(new, {"value": 2})
    assert harness.runner().wait(old, 0, context=harness.context) == {
        "status": "succeeded",
        "result": {"value": 2},
    }


def test_retry_after_controls_backoff(harness):
    old = harness.submit("retry")
    runner = harness.runner()
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    before = datetime.now(UTC)
    retry = runner.fail(claim, "http_429", retry_after="120")
    row = harness.row(retry)
    assert 119 <= (row["run_after"] - before).total_seconds() <= 123
    assert row["attempt"] == 2 and row["retry_of_run_id"] == old
    assert runner.claim("early", lanes=["cpu"], queue_keys=["cpu"]) is None


def test_host_budget_with_eight_workers(harness):
    harness.host("publisher.test", burst=3, max_concurrent=2)
    for i in range(8):
        harness.submit(f"host-{i}", host_key="publisher.test")
    barrier = threading.Barrier(8)

    def take(i):
        barrier.wait()
        return harness.runner().claim(str(i), lanes=["cpu"], queue_keys=["cpu"])

    with ThreadPoolExecutor(8) as pool:
        claims = [c for c in pool.map(take, range(8)) if c]
    assert len(claims) == 2
    assert (
        harness.scalar(
            "SELECT running FROM ops.host_budget WHERE host_key='publisher.test'"
        )
        == 2
    )
    for claim in claims:
        harness.runner().complete(claim, {"value": 1})
    deadline = time.monotonic() + 2
    third = None
    while third is None and time.monotonic() < deadline:
        third = harness.runner().claim("third", lanes=["cpu"], queue_keys=["cpu"])
        if third is None:
            time.sleep(0.05)
    assert third is not None
    assert harness.runner().claim("fourth", lanes=["cpu"], queue_keys=["cpu"]) is None


def test_duplicate_submit_no_second_effect(harness):
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda _: harness.submit("duplicate"), range(8)))
    assert len(set(ids)) == 1
    runner = harness.runner()
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    with runner.publication(claim) as db:
        db.execute("INSERT INTO j_test_effect(id) VALUES (%s)", (ids[0],))
        runner.complete(claim, {"value": 1}, connection=db)
    assert harness.submit("duplicate") == ids[0]
    assert runner.claim("again", lanes=["cpu"], queue_keys=["cpu"]) is None
    assert harness.scalar("SELECT count(*) FROM j_test_effect") == 1


def test_model_job_held_without_room(harness):
    harness.processor(
        "model.test@1",
        lane="model",
        queue_key="batch.judge",
        cost_class="model",
        model_role_label="judge",
    )
    run = harness.submit(
        "costly", processor_key="model.test@1", cost_estimate_micro_usd=50
    )
    harness.exhaust_budget()
    runner = harness.runner(budget=harness.gateway.room_left)
    assert (
        runner.claim("model-worker", lanes=["model"], queue_keys=["batch.judge"])
        is None
    )
    assert harness.row(run)["status"] == "held"
    assert harness.row(run)["hold_reason"] == "budget"
    assert runner.events(harness.context)[-1]["data"] == {"reason": "budget"}


def test_event_replay_after_disconnect(harness):
    runner = harness.runner()
    first = harness.submit("replay")
    seen = runner.events(harness.context)
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    runner.progress(claim, stage="parsing", done=1, total=2, unit="pages")
    runner.complete(claim, {"value": 7})
    replay = runner.events(harness.context, after_seq=seen[-1]["seq"])
    assert [x["kind"] for x in replay] == ["started", "progress", "succeeded"]
    assert all(x["run_id"] == first for x in replay)
    assert runner.events(harness.other_context) == []
    with pytest.raises(jobs_api().ScopeError):
        runner.wait(first, 0, context=harness.other_context)


def test_cancel_propagates(harness):
    root = harness.submit("parent")
    child = harness.submit("child", parent_run_id=root)
    running = harness.runner().claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    runner = harness.runner()
    runner.cancel(root, context=harness.context)
    assert harness.row(child)["status"] == "cancelled"
    assert harness.row(root)["cancel_requested"]
    assert not runner.heartbeat(running)
    with pytest.raises(jobs_api().LeaseLost):
        runner.complete(running, {"value": 9})
    assert harness.row(root)["status"] == "cancelled"
    assert (
        harness.scalar(
            "SELECT count(*) FROM ops.admin_action WHERE action='cancel_run'"
        )
        == 1
    )


def test_killed_handler_no_half_publish(harness):
    run = harness.submit("killed")
    runner = harness.runner()
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    # Terminate a real database session while its publication transaction is open.
    with pytest.raises(psycopg.OperationalError), runner.publication(claim) as db:
        db.execute("INSERT INTO j_test_effect(id) VALUES (%s)", (run,))
        pid = db.info.backend_pid
        harness.execute("SELECT pg_terminate_backend(%s)", (pid,))
        runner.complete(claim, {"value": 1}, connection=db)
    assert harness.scalar("SELECT count(*) FROM j_test_effect") == 0
    harness.expire(run)
    runner.reap()
    retry = runner.claim("recovery", lanes=["cpu"], queue_keys=["cpu"])
    with runner.publication(retry) as db:
        db.execute("INSERT INTO j_test_effect(id) VALUES (%s)", (run,))
        runner.complete(retry, {"value": 1}, connection=db)
    assert harness.scalar("SELECT count(*) FROM j_test_effect") == 1


def test_fallback_backend_same_contract(harness):
    runner = harness.runner()
    run = harness.submit("transport")
    if harness.backend == "pgqueuer":
        assert harness.scalar("SELECT count(*) FROM job_queue.pgqueuer") == 1
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    runner.complete(claim, {"value": 3})
    assert runner.wait(run, 0, context=harness.context) == {
        "status": "succeeded",
        "result": {"value": 3},
    }
    if harness.backend == "pgqueuer":
        assert harness.scalar("SELECT count(*) FROM job_queue.pgqueuer") == 0


def test_batch_queue_cannot_take_interactive_slot(harness):
    harness.host("model:test", burst=10, max_concurrent=2)
    harness.processor(
        "model.test@1",
        lane="model",
        queue_key="batch.judge",
        cost_class="model",
        model_role_label="judge",
    )
    harness.processor(
        "model.interactive@1",
        lane="model",
        queue_key="interactive",
        cost_class="model",
        model_role_label="analyst",
    )
    for key in ["batch1", "batch2"]:
        harness.submit(key, processor_key="model.test@1", host_key="model:test")
    interactive = harness.submit(
        "interactive",
        processor_key="model.interactive@1",
        host_key="model:test",
        priority_class="interactive",
    )
    runner = harness.runner(budget=harness.gateway.room_left)
    assert (
        runner.claim(
            "express", lanes=["model"], queue_keys=["interactive"], min_priority=100
        ).run["id"]
        == interactive
    )
    assert (
        runner.claim("batch1", lanes=["model"], queue_keys=["batch.judge"]) is not None
    )
    assert runner.claim("batch2", lanes=["model"], queue_keys=["batch.judge"]) is None
    assert (
        runner.claim(
            "express2", lanes=["model"], queue_keys=["interactive"], min_priority=100
        )
        is None
    )


def test_component_registry_rejects_missing_conformance(harness):
    manifest = harness.manifest("invalid@1")
    manifest["test_ref"] = {}
    manifest["idempotency_template"] = "{key}"
    with pytest.raises(ValueError):
        harness.runner().register(manifest)


def test_retry_is_audited_and_idempotent(harness):
    old = harness.submit("failed")
    runner = harness.runner()
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    assert runner.fail(claim, "permanent") is None
    context = harness.context
    a = runner.retry(old, context=context)
    b = runner.retry(old, context=context)
    assert a == b and a != old
    assert harness.row(a)["attempt"] == 2
    assert (
        harness.scalar("SELECT count(*) FROM ops.admin_action WHERE action='retry_run'")
        == 1
    )


def test_launch_preserves_context_and_request_id(harness):
    runner = harness.runner()
    runner.register_job("documents", "synthetic", "test.work@1", {"key": "flow"})
    root = runner.launch(
        "documents",
        job_key="synthetic",
        params={},
        trigger="manual",
        requested_by="system",
        context=harness.context,
    )
    assert (
        runner.launch(
            "documents",
            job_key="synthetic",
            params={},
            trigger="manual",
            requested_by="system",
            context=harness.context,
        )
        == root
    )
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    assert claim.run["root_run_id"] == root
    assert claim.run["parent_run_id"] == root
    assert claim.run["workspace_id"] == harness.context.workspace_id
    runner.complete(claim, {"value": 4})
    assert runner.wait(root, 0, context=harness.context)["status"] == "succeeded"
    assert harness.scalar("SELECT count(*) FROM ops.run") == 2


def test_continuation_is_atomic_and_inherits_attribution(harness):
    harness.processor("test.parent@1", continuations=["test.work@1"])
    run = harness.submit("parent", processor_key="test.parent@1")
    runner = harness.runner()
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    with pytest.raises(ValueError):
        runner.complete(
            claim,
            {"value": 1},
            continuations=[{"processor_key": "bad@1", "payload": {"key": "child"}}],
        )
    assert harness.row(run)["status"] == "running"
    runner.complete(
        claim,
        {"value": 1},
        continuations=[{"processor_key": "test.work@1", "payload": {"key": "child"}}],
    )
    child = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    assert (
        child.run["request_id"] == harness.context.request_id
        and child.run["parent_run_id"] == run
        and child.run["workspace_id"] == harness.context.workspace_id
    )


def test_held_job_can_be_released_after_budget_returns(harness):
    harness.processor(
        "model.test@1",
        lane="model",
        queue_key="batch.judge",
        cost_class="model",
        model_role_label="judge",
    )
    run = harness.submit(
        "hold", processor_key="model.test@1", cost_estimate_micro_usd=100
    )
    assert (
        harness.runner().claim("closed", lanes=["model"], queue_keys=["batch.judge"])
        is None
    )
    harness.exhaust_budget()
    assert harness.runner(budget=harness.gateway.room_left).release_held() == 0
    harness.release_budget()
    runner = harness.runner(budget=harness.gateway.room_left)
    assert runner.release_held() == 1
    claim = runner.claim("open", lanes=["model"], queue_keys=["batch.judge"])
    assert claim.run["id"] == run and claim.run["attempt"] == 1


def test_express_worker_executes_handler_and_stops(harness):
    from railway_engine.jobs.worker import Worker

    harness.submit("worker")
    runner = harness.runner()
    assert (
        Worker(runner, lanes=["cpu"], queue_keys=["cpu"], min_priority=100).run_once()
        is False
    )
    assert Worker(runner, lanes=["cpu"], queue_keys=["cpu"]).run_once() is True
    assert harness.scalar("SELECT count(*) FROM ops.run WHERE status='succeeded'") == 1


def test_handler_timeout_terminates_process_without_publication(harness):
    from railway_engine.jobs.worker import Worker

    harness.processor(
        "test.slow@1", handler="test_handlers:slow", timeout_s=2, heartbeat_s=1
    )
    run = harness.submit("slow", processor_key="test.slow@1")
    runner = harness.runner()
    assert Worker(runner, lanes=["cpu"], queue_keys=["cpu"]).run_once()
    assert harness.row(run)["status"] == "failed"
    assert harness.row(run)["error_code"] == "timeout"
    assert harness.scalar("SELECT count(*) FROM j_test_effect") == 0


def test_blocked_host_does_not_starve_another(harness):
    harness.host("blocked.test", burst=0, max_concurrent=1)
    harness.host("available.test", burst=2, max_concurrent=1)
    harness.submit("first", host_key="blocked.test")
    ready = harness.submit("second", host_key="available.test")
    runner = harness.runner()
    claims = [
        runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"]) for _ in range(3)
    ]
    assert [c.run["id"] for c in claims if c] == [ready]


def test_cross_workspace_parent_is_refused(harness):
    root = harness.submit("root")
    with pytest.raises(jobs_api().ScopeError):
        harness.runner().submit(
            "test.work@1",
            {"key": "foreign"},
            "scheduled",
            parent_run_id=root,
            context=harness.other_context,
        )


def test_event_notifications_are_durable_and_metadata_only(harness):
    import psycopg

    with psycopg.connect(harness.runner().dsn, autocommit=True) as listener:
        listener.execute("LISTEN ops_run_event")
        harness.submit("notify")
        notices = list(listener.notifies(timeout=1, stop_after=1))
    assert len(notices) == 1
    event = harness.runner().events(harness.context)[0]
    assert str(event["seq"]) == notices[0].payload
    assert event["data"] == {
        "processor_key": "test.work@1",
        "priority_class": "scheduled",
    }


def test_parser_exhausts_one_retry(harness):
    old = harness.submit("bad")
    runner = harness.runner()
    claim = runner.claim("one", lanes=["cpu"], queue_keys=["cpu"])
    new = runner.fail(claim, "parse_error", retry_after=0)
    claim2 = runner.claim("two", lanes=["cpu"], queue_keys=["cpu"])
    assert runner.fail(claim2, "parse_error") is None
    assert harness.row(new)["final"] is True
    assert runner.wait(old, 0, context=harness.context)["status"] == "failed"


def test_single_slot_provider_rejects_batch_but_accepts_interactive(harness):
    harness.host("model:single", burst=10, max_concurrent=1)
    harness.processor(
        "model.batch@1",
        lane="model",
        queue_key="batch.judge",
        cost_class="model",
        model_role_label="judge",
    )
    harness.processor(
        "model.user@1",
        lane="model",
        queue_key="interactive",
        cost_class="model",
        model_role_label="analyst",
    )
    harness.submit("batch", processor_key="model.batch@1", host_key="model:single")
    user = harness.submit(
        "user",
        processor_key="model.user@1",
        host_key="model:single",
        priority_class="interactive",
    )
    runner = harness.runner(budget=harness.gateway.room_left)
    assert runner.claim("batch", lanes=["model"], queue_keys=["batch.judge"]) is None
    assert (
        runner.claim(
            "user", lanes=["model"], queue_keys=["interactive"], min_priority=100
        ).run["id"]
        == user
    )


def test_fallback_reaper_removes_abandoned_transport_delivery(harness):
    if harness.backend != "pgqueuer":
        return
    old = harness.submit("abandoned")
    runner = harness.runner()
    runner.claim("dead", lanes=["cpu"], queue_keys=["cpu"])
    harness.expire(old)
    runner.reap()
    assert harness.scalar("SELECT count(*) FROM job_queue.pgqueuer") == 1


def test_fallback_switch_recovers_existing_ledger_jobs(harness):
    if harness.backend != "pgqueuer":
        return
    thin = jobs_api().Jobs(harness.runner().dsn, backend="thin-ledger")
    run = thin.submit(
        "test.work@1", {"key": "switch"}, "scheduled", context=harness.context
    )["run_id"]
    runner = harness.runner()
    runner.install_transport()
    assert runner.claim("fallback", lanes=["cpu"], queue_keys=["cpu"]).run["id"] == run


def test_two_concurrent_flow_children_settle_root(harness):
    runner = harness.runner()
    runner.register_job("documents", "first", "test.work@1", {"key": "first"})
    runner.register_job("documents", "second", "test.work@1", {"key": "second"})
    root = runner.launch("documents", context=harness.context)
    claims = [runner.claim(str(i), lanes=["cpu"], queue_keys=["cpu"]) for i in range(2)]
    barrier = threading.Barrier(2)

    def finish(claim):
        barrier.wait()
        runner.complete(claim, {"value": 1})

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(finish, claims))
    assert runner.wait(root, 0, context=harness.context)["status"] == "succeeded"


def test_repeated_flow_launch_does_not_leave_an_empty_running_root(harness):
    runner = harness.runner()
    runner.register_job("documents", "one", "test.work@1", {"key": "repeat"})
    root1 = runner.launch("documents", context=harness.context)
    runner.complete(
        runner.claim("one", lanes=["cpu"], queue_keys=["cpu"]), {"value": 1}
    )
    context = jobs_api().JobContext(harness.context.workspace_id, uuid4())
    root2 = runner.launch("documents", context=context)
    assert root1 == root2
    assert runner.wait(root2, 0, context=context)["status"] == "succeeded"


def test_duplicate_active_flow_waits_for_shared_work(harness):
    runner = harness.runner()
    runner.register_job("documents", "one", "test.work@1", {"key": "shared"})
    root1 = runner.launch("documents", context=harness.context)
    context = jobs_api().JobContext(harness.context.workspace_id, uuid4())
    root2 = runner.launch("documents", context=context)
    assert root1 == root2
    assert runner.wait(root2, 0, context=context)["status"] == "running"
    runner.complete(
        runner.claim("one", lanes=["cpu"], queue_keys=["cpu"]), {"value": 1}
    )
    assert runner.wait(root2, 0, context=context)["status"] == "succeeded"


def test_cancel_during_publication_does_not_deadlock(harness):
    runner = harness.runner()
    runner.register_job("documents", "one", "test.work@1", {"key": "race"})
    root = runner.launch("documents", context=harness.context)
    claim = runner.claim("publishing", lanes=["cpu"], queue_keys=["cpu"])
    context = jobs_api().JobContext(harness.context.workspace_id, uuid4())
    with ThreadPoolExecutor(1) as pool:
        with runner.publication(claim) as db:
            cancelled = pool.submit(runner.cancel, root, context=context)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                waiting = harness.scalar(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'"
                )
                if waiting:
                    break
                time.sleep(0.01)
            assert waiting
            runner.complete(claim, {"value": 1}, connection=db)
        cancelled.result(timeout=3)
    assert harness.row(root)["status"] == "succeeded"


def test_success_resets_host_consecutive_failures(harness):
    harness.host("recovered.test", burst=4, max_concurrent=1)
    harness.execute(
        "UPDATE ops.host_budget SET consecutive_failures=4 WHERE host_key='recovered.test'"
    )
    harness.submit("recovered", host_key="recovered.test")
    runner = harness.runner()
    runner.complete(
        runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"]), {"value": 1}
    )
    assert (
        harness.scalar(
            "SELECT consecutive_failures FROM ops.host_budget WHERE host_key='recovered.test'"
        )
        == 0
    )


def test_model_key_cannot_omit_paid_step_identity(harness):
    manifest = harness.manifest(
        "model.unsafe@1",
        lane="model",
        queue_key="batch.judge",
        cost_class="model",
        model_role_label="judge",
    )
    manifest["idempotency_template"] = "{key}"
    with pytest.raises(ValueError):
        harness.runner().register(manifest)


def test_fallback_cancel_and_dequeue_lock_order(harness, monkeypatch):
    if harness.backend != "pgqueuer":
        return
    from railway_engine.jobs import transport

    run = harness.submit("cancel-claim")
    picked, proceed = threading.Event(), threading.Event()
    original = transport.dequeue

    def paused_dequeue(db, entries):
        job = original(db, entries)
        picked.set()
        assert proceed.wait(4)
        return job

    monkeypatch.setattr(transport, "dequeue", paused_dequeue)
    runner = harness.runner()
    with ThreadPoolExecutor(2) as pool:
        claim = pool.submit(runner.claim, "worker", lanes=["cpu"], queue_keys=["cpu"])
        assert picked.wait(3)
        cancel = pool.submit(runner.cancel, run, context=harness.context)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if harness.scalar(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'"
            ):
                break
            time.sleep(0.01)
        proceed.set()
        claim.result(timeout=4)
        cancel.result(timeout=4)
    assert harness.row(run)["status"] == "cancelled"


def test_failed_flow_retry_retries_failed_units(harness):
    runner = harness.runner()
    runner.register_job("documents", "one", "test.work@1", {"key": "flow-retry"})
    root = runner.launch("documents", context=harness.context)
    runner.fail(runner.claim("first", lanes=["cpu"], queue_keys=["cpu"]), "permanent")
    assert runner.wait(root, 0, context=harness.context)["status"] == "failed"
    context = jobs_api().JobContext(harness.context.workspace_id, uuid4())
    new = runner.retry(root, context=context)
    claim = runner.claim("second", lanes=["cpu"], queue_keys=["cpu"])
    assert claim is not None and claim.run["root_run_id"] == new
    runner.complete(claim, {"value": 2})
    assert runner.wait(new, 0, context=context)["status"] == "succeeded"


def test_handler_keeps_original_request_id(harness):
    from railway_engine.jobs.worker import HandlerContext

    harness.submit("request-context")
    runner = harness.runner()
    claim = runner.claim("worker", lanes=["cpu"], queue_keys=["cpu"])
    assert (
        HandlerContext(runner, claim).request.request_id == harness.context.request_id
    )


def test_worker_invalid_result_fails_without_publication(harness):
    from railway_engine.jobs.worker import Worker

    harness.processor("test.invalid@1", handler="test_handlers:invalid")
    run = harness.submit("invalid-result", processor_key="test.invalid@1")
    assert Worker(harness.runner(), lanes=["cpu"], queue_keys=["cpu"]).run_once()
    assert harness.row(run)["status"] == "failed"
    assert harness.row(run)["error_code"] == "result_schema"


def test_run_ids_use_database_time_ordered_uuid(harness):
    assert harness.submit("ordered-id").version == 7


@pytest.mark.parametrize('profile', ['hosted', 'course'])
def test_real_budget_admits_both_profiles(harness, profile):
    harness.gateway.profile.name = profile
    harness.processor('profiles.test@1', lane='model', queue_key='batch.judge',
                      cost_class='model', model_role_label='judge')
    run = harness.submit('profile-admission', processor_key='profiles.test@1', cost_estimate_micro_usd=50)
    runner = harness.runner(budget=harness.gateway.room_left)
    current = runner.claim('profile-worker', lanes=['model'], queue_keys=['batch.judge'])
    assert current is not None and current.run['id'] == run


def test_course_admission_survives_hosted_cap_and_releases_hold(harness):
    harness.exhaust_budget()
    harness.processor('course.test@1', lane='model', queue_key='batch.judge',
                      cost_class='model', model_role_label='judge')
    run = harness.submit('course-admission', processor_key='course.test@1', cost_estimate_micro_usd=50)
    runner = harness.runner(budget=harness.gateway.room_left)
    assert runner.claim('profile-worker', lanes=['model'], queue_keys=['batch.judge']) is None
    assert harness.row(run)['status'] == 'held'
    harness.gateway.profile.name = 'course'
    assert runner.release_held() == 1
    assert runner.claim('profile-worker', lanes=['model'], queue_keys=['batch.judge']).run['id'] == run


@pytest.mark.parametrize('operation', ['flow', 'retry'])
def test_persisted_job_times_use_database_clock(harness, monkeypatch, operation):
    import railway_engine.jobs.runner as module
    from datetime import datetime, timedelta
    class Ahead(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(minutes=5)
    monkeypatch.setattr(module, 'datetime', Ahead)
    runner = harness.runner()
    if operation == 'flow':
        runner.register_job('documents', 'clock-test', 'test.work@1', {'key':'clock'})
        root = runner.launch('documents', job_key='clock-test', params={}, trigger='manual',
                             requested_by='system', context=harness.context)
        current = runner.claim('clock-worker', lanes=['cpu'], queue_keys=['cpu'])
        runner.complete(current, {'value':1})
        assert runner.wait(root, 0, context=harness.context)['status'] == 'succeeded'
    else:
        root = harness.submit('clock-retry')
        current = runner.claim('clock-worker', lanes=['cpu'], queue_keys=['cpu'])
        retry_id = runner.fail(current, 'parse_error', retry_after=0)
        retry = runner.claim('retry-worker', lanes=['cpu'], queue_keys=['cpu'])
        assert retry is not None and retry.run['id'] == retry_id


def test_course_call_quota_still_holds_and_prevents_release(harness):
    harness.gateway.profile.name = 'course'
    limit = harness.gateway.settings.role('judge')['calls_per_day']
    harness.execute("""INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,
        request_id,params,result) SELECT %s,'model_attempt_started','model_call',uuidv7()::text,
        uuidv7(),'{"role":"judge","profile":"course","admitted":true}'::jsonb,'{}'
        FROM generate_series(1,%s)""", (harness.context.workspace_id,limit))
    harness.processor('quota.test@1', lane='model', queue_key='batch.judge',
                      cost_class='model', model_role_label='judge')
    run = harness.submit('course-quota', processor_key='quota.test@1', cost_estimate_micro_usd=50)
    runner = harness.runner(budget=harness.gateway.room_left)
    assert harness.gateway.room_left('judge') == {'money_left':None,'calls_left_today':0,'state':'normal'}
    assert runner.claim('profile-worker', lanes=['model'], queue_keys=['batch.judge']) is None
    assert harness.row(run)['status'] == 'held'
    assert runner.release_held() == 0
