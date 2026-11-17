from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest
from psycopg.conninfo import make_conninfo
from railway_engine.jobs import Jobs

BEFORE = datetime.fromisoformat("2026-11-17T10:00:00Z")
DUE = datetime.fromisoformat("2026-11-17T10:30:00Z")
LATER = datetime.fromisoformat("2026-11-19T10:30:00Z")


def installed(chain, config):
    from railway_engine.refresh.setup import install
    from railway_engine.refresh.timer import Timer
    install(chain.admin_jobs, config, now=BEFORE)
    jobs = Jobs(make_conninfo(chain.db.info.dsn, options="-c role=job_runner"))
    return Timer(jobs, config)


def scheduled(db):
    return db.execute("SELECT * FROM ops.run WHERE queue_key='flow' ORDER BY queued_at,id").fetchall()


def test_timer_repeat_restart_and_workspace_attribution(chain, config, db):
    from railway_engine.refresh.setup import install
    timer = installed(chain, config)
    assert timer.tick(BEFORE) == []
    first = timer.tick(DUE)
    assert len(first) == 1
    assert timer.tick(DUE) == []
    install(chain.admin_jobs, config, now=LATER)
    assert timer.tick(DUE) == []
    roots = scheduled(db)
    assert len(roots) == 1
    root = roots[0]
    assert root["trigger"] == "scheduled"
    assert root["requested_by_kind"] == "planner"
    assert root["workspace_id"] == chain.context.workspace_id
    assert root["conversation_id"] is None and root["turn_id"] is None
    assert root["checkpoint"]["refresh"]["due_at"] == "2026-11-17T10:30:00Z"
    assert root["checkpoint"]["refresh"]["missed_windows"] == 0
    assert db.execute("SELECT payload FROM ops.run WHERE queue_key<>'flow'").fetchone()["payload"] == {
        "source_id": chain.source, "window": "2026-11-17T10:30:00Z"}


def test_timer_latest_catchup_and_active_backlog(chain, config, db):
    timer = installed(chain, config)
    assert timer.tick(LATER)[0]["missed_windows"] == 4
    assert timer.tick(datetime.fromisoformat("2026-11-20T10:30:00Z")) == []
    assert len(scheduled(db)) == 1


def test_timer_concurrent_ticks_commit_one_window(chain, config, db):
    timer = installed(chain, config)
    barrier = Barrier(2)
    def tick(_):
        barrier.wait(timeout=10)
        return timer.tick(DUE)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(tick, range(2)))
    assert sum(map(len, results)) == 1
    assert len(scheduled(db)) == 1


def test_timer_crash_after_launch_rolls_back_root_and_cursor(chain, config, db, monkeypatch):
    timer = installed(chain, config)
    original = Jobs.launch
    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected process failure")
    with monkeypatch.context() as patch:
        patch.setattr(Jobs, "launch", crash)
        with pytest.raises(RuntimeError, match="injected"):
            timer.tick(DUE)
    assert scheduled(db) == []
    assert db.execute("SELECT next_due_at FROM ops.job WHERE job_key=%s", (config.job_key,)).fetchone()["next_due_at"] == DUE
    assert len(timer.tick(DUE)) == 1


def test_timer_definition_drift_durably_pauses(chain, config, db, monkeypatch):
    from railway_engine.refresh import config as module
    from railway_engine.refresh.config import RefreshPaused
    timer = installed(chain, config)
    original = module.recipe_snapshot
    with monkeypatch.context() as patch:
        patch.setattr(module, "recipe_snapshot", lambda c: original(c) | {"parser_version": "changed"})
        with pytest.raises(RefreshPaused, match="drift"):
            timer.tick(DUE)
    with pytest.raises(RefreshPaused):
        timer.tick(DUE)
    assert scheduled(db) == []
    assert db.execute("SELECT paused_reason FROM ops.refresh_schedule").fetchone()["paused_reason"]


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_terminal_window_never_relaunches_and_next_window_can_run(chain, config, db, status):
    timer = installed(chain, config)
    timer.tick(DUE)
    db.execute("UPDATE ops.run SET status=%s,final=true,finished_at=clock_timestamp()", (status,))
    assert timer.tick(DUE) == []
    assert len(timer.tick(LATER)) == 1
    assert len(scheduled(db)) == 2


def test_missing_storage_marker_refuses_before_launch(chain, config, monkeypatch):
    timer = installed(chain, config)
    monkeypatch.setenv("RAIL_EXTERNAL_DRIVE_MARKER", str(chain.raw / "absent"))
    with pytest.raises(RuntimeError, match="T9"):
        timer.tick(DUE)


def test_publisher_schema_drift_pauses_future_windows(chain, config, db):
    from railway_engine.refresh.config import RefreshPaused
    timer = installed(chain, config)
    timer.tick(DUE)
    claim = chain.jobs.claim("RF-schema", lanes=["net"], queue_keys=["net"])
    chain.jobs.fail(claim, "SOURCE_SCHEMA_CHANGED")
    with pytest.raises(RefreshPaused, match="SOURCE_SCHEMA_CHANGED"):
        timer.tick(LATER)
    assert len(scheduled(db)) == 1


def test_pause_resume_requires_matching_recipe(chain, config, db, monkeypatch):
    from railway_engine.refresh.timer import set_pause
    from railway_engine.refresh.config import RefreshPaused
    from railway_engine.refresh import config as module
    timer = installed(chain, config)
    set_pause(timer.jobs, config, "operator")
    with pytest.raises(RefreshPaused):
        timer.tick(DUE)
    original = module.recipe_snapshot
    with monkeypatch.context() as patch:
        patch.setattr(module, "recipe_snapshot", lambda c: original(c) | {"parser_version": "changed"})
        with pytest.raises(RefreshPaused):
            set_pause(timer.jobs, config, None)
    assert db.execute("SELECT paused_reason FROM ops.refresh_schedule").fetchone()["paused_reason"] == "operator"
    set_pause(timer.jobs, config, None)
    assert len(timer.tick(DUE)) == 1


def test_health_requires_recent_tick_and_checks_installed_definition(chain, config, db):
    from railway_engine.refresh.status import health
    from railway_engine.refresh.timer import set_pause
    timer = installed(chain, config)
    assert health(timer.jobs, config)["status"] == "unhealthy"
    timer.tick(BEFORE)
    assert health(timer.jobs, config)["status"] == "ready"
    db.execute("UPDATE ops.refresh_schedule SET heartbeat_at=clock_timestamp()-interval '90 seconds'")
    assert health(timer.jobs, config)["status"] == "unhealthy"
    timer.tick(BEFORE)
    set_pause(timer.jobs, config, "operator")
    assert health(timer.jobs, config)["status"] == "paused"


def test_schedule_pins_immutable_and_reader_cannot_mutate(chain, config, db):
    import psycopg
    installed(chain, config)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        db.execute("UPDATE ops.refresh_schedule SET recipe='{}'")
    with db.transaction(force_rollback=True):
        db.execute("SET LOCAL ROLE admin_ro")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE ops.refresh_schedule SET paused_reason='oops'")


def test_cursor_rewind_pauses_instead_of_rescheduling_failed_window(chain, config, db):
    from railway_engine.refresh.config import RefreshPaused
    timer = installed(chain, config)
    timer.tick(DUE)
    db.execute("UPDATE ops.run SET status='failed',final=true")
    db.execute("UPDATE ops.job SET next_due_at=%s WHERE job_key=%s", (DUE, config.job_key))
    with pytest.raises(RefreshPaused, match="cursor"):
        timer.tick(DUE)
    assert len(scheduled(db)) == 1


def test_new_revision_requires_old_timer_paused_and_drained(chain, config, db):
    from railway_engine.refresh.config import RefreshConfig, RefreshPaused
    from railway_engine.refresh.setup import install
    from railway_engine.refresh.timer import set_pause
    timer = installed(chain, config)
    newer = RefreshConfig.from_dict(config.body() | {"config_revision": "2",
        "job_key": f"{config.workspace_id}:eurostat:2"})
    with pytest.raises(RefreshPaused, match="drain"):
        install(chain.admin_jobs, newer, now=BEFORE)
    timer.tick(DUE)
    set_pause(timer.jobs, config, "operator")
    with pytest.raises(RefreshPaused, match="drain"):
        install(chain.admin_jobs, newer, now=BEFORE)
    db.execute("UPDATE ops.run SET status='cancelled',final=true")
    install(chain.admin_jobs, newer, now=DUE)
    with pytest.raises(RefreshPaused, match="revision"):
        set_pause(timer.jobs, config, None)


def test_run_reloads_config_and_pauses_on_file_drift(chain, config, tmp_path, db):
    import json
    from railway_engine.refresh.timer import Timer
    from railway_engine.refresh.config import RefreshPaused
    timer = installed(chain, config)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config.body() | {"catch_up": "all"}))
    import threading
    with pytest.raises(RefreshPaused, match="configuration_file_drift"):
        Timer(timer.jobs, config, config_path=path).run(threading.Event())
    assert scheduled(db) == []
    assert db.execute("SELECT paused_reason FROM ops.refresh_schedule").fetchone()["paused_reason"] == "configuration_file_drift"
