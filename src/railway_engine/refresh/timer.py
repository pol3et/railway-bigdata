"""One short, locked transaction per tick; fetching belongs to existing workers."""

from contextlib import contextmanager
import json
from uuid import NAMESPACE_URL, uuid5

from psycopg.types.json import Jsonb
from railway_engine.jobs import Jobs, JobContext

from . import config as configuration
from .config import SELECT_SCHEDULE, RefreshPaused, definition_matches
from .schedule import due_window, iso


class _TransactionJobs(Jobs):
    """Adapt the public connection port until Jobs.launch accepts connection=.

    launch's transaction becomes a savepoint inside the tick transaction. Its
    normal submit/transport/fencing code is unchanged; it cannot commit early.
    """
    def __init__(self, jobs, db):
        super().__init__(jobs.dsn, backend=jobs.backend, budget=jobs.budget)
        self.db = db

    @contextmanager
    def connection(self):
        yield self.db


class Timer:
    def __init__(self, jobs, config, *, config_path=None):
        self.jobs, self.config = jobs, config
        self.config_path = config_path

    def tick(self, now=None):
        configuration.require_storage()
        # Read configuration through the current public acquisition interface.
        try:
            recipe = configuration.recipe_snapshot(self.config)
        except Exception:
            recipe = None  # invalid profiles also cause a durable drift pause
        paused = None
        launches = []
        with self.jobs.connection() as db, db.transaction():
            db.execute("SET LOCAL lock_timeout='1s'")
            db.execute("SET LOCAL statement_timeout='5s'")
            row = db.execute(SELECT_SCHEDULE + " FOR UPDATE OF s,j SKIP LOCKED",
                             (self.config.job_key, self.config.flow_key)).fetchone()
            if row is None:
                # Distinguish another timer holding the row from missing setup.
                if not db.execute(SELECT_SCHEDULE, (self.config.job_key, self.config.flow_key)).fetchone():
                    raise RefreshPaused("Refresh setup is missing")
                return []
            clock = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            paused = row["paused_reason"]
            if not definition_matches(row, self.config, recipe):
                paused = "configuration_or_recipe_drift"
            if (row["next_due_at"] is None or (row["last_planned_window"] is not None
                    and row["next_due_at"] <= row["last_planned_window"])):
                paused = "cursor_drift"
            if not paused:
                fault = db.execute("""SELECT child.error_code FROM ops.run root
                    JOIN ops.run child ON child.root_run_id=root.id
                    WHERE root.job_id=%s AND root.queue_key='flow'
                    AND child.finished_at>coalesce(%s, '-infinity'::timestamptz)
                    AND child.error_code=ANY(%s) ORDER BY child.finished_at DESC LIMIT 1""",
                    (row["job_id"], row["resumed_at"], ["SOURCE_SCHEMA_CHANGED", "GROUP_SPEC_CHANGED",
                     "GROUP_SPEC_INVALID", "GROUPED_INPUT_MANIFEST_REQUIRED", "CONFIG_DIGEST_MISMATCH"])).fetchone()
                if fault:
                    paused = fault["error_code"]
            if paused:
                db.execute("UPDATE ops.refresh_schedule SET paused_reason=%s WHERE job_id=%s", (paused, row["job_id"]))
            if not paused:
                db.execute("UPDATE ops.refresh_schedule SET heartbeat_at=%s WHERE job_id=%s", (clock, row["job_id"]))
                due = due_window(row["next_due_at"], now or clock)
                if due and not db.execute("""SELECT 1 FROM ops.run WHERE job_id=%s
                    AND status IN ('queued','running','held') LIMIT 1""", (row["job_id"],)).fetchone():
                    due_at, next_due, missed = due
                    context = JobContext(workspace_id=self.config.workspace_id,
                        request_id=uuid5(NAMESPACE_URL, "rail-refresh:" + self.config.job_key + ":" + iso(due_at)))
                    root = _TransactionJobs(self.jobs, db).launch(
                        self.config.flow_key, self.config.job_key, {"window": iso(due_at)},
                        "scheduled", "planner", context=context)
                    receipt = {"due_at": iso(due_at), "timezone": self.config.timezone,
                               "missed_windows": missed, "config_revision": self.config.config_revision,
                               "freshness_s": self.config.freshness_s, "recipe": recipe}
                    db.execute("UPDATE ops.run SET checkpoint=checkpoint || %s WHERE id=%s",
                               (Jsonb({"refresh": receipt}), root))
                    db.execute("UPDATE ops.job SET last_planned_window=%s,next_due_at=%s WHERE id=%s",
                               (due_at, next_due, row["job_id"]))
                    launches.append({"root_run_id": str(root), **receipt})
        if paused:
            raise RefreshPaused(paused)
        return launches

    def run(self, stop):
        while not stop.is_set():
            if self.config_path is not None:
                try:
                    unchanged = configuration.load(self.config_path) == self.config
                except Exception:
                    unchanged = False
                if not unchanged:
                    set_pause(self.jobs, self.config, "configuration_file_drift")
                    raise RefreshPaused("configuration_file_drift")
            for receipt in self.tick():
                print(json.dumps(receipt), flush=True)
            stop.wait(30)


def set_pause(jobs, config, reason):
    """Pause immediately; resume acknowledges prior faults after pin validation."""
    with jobs.connection() as db, db.transaction():
        db.execute("SET LOCAL lock_timeout='1s'")
        db.execute("SET LOCAL statement_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                   ("refresh:" + config.workspace_id + ":" + config.source_id,))
        row = db.execute(SELECT_SCHEDULE + " FOR UPDATE OF s,j", (config.job_key, config.flow_key)).fetchone()
        if not row or str(row["workspace_id"]) != config.workspace_id:
            raise RefreshPaused("Refresh setup missing or workspace mismatch")
        if reason is None and not definition_matches(row, config, configuration.recipe_snapshot(config)):
            raise RefreshPaused("Cannot resume during configuration_or_recipe_drift")
        if reason is None:
            other = db.execute("""SELECT 1 FROM ops.refresh_schedule s WHERE s.workspace_id=%s
                AND s.definition->>'source_id'=%s AND s.job_id<>%s AND
                (s.paused_reason IS NULL OR EXISTS(SELECT FROM ops.run root JOIN ops.run child ON child.root_run_id=root.id
                WHERE root.job_id=s.job_id AND root.queue_key='flow' AND child.status IN ('queued','running','held')))
                LIMIT 1""", (config.workspace_id, config.source_id, row["job_id"])).fetchone()
            if other:
                raise RefreshPaused("Pause and drain the other refresh revision before resume")
        db.execute("""UPDATE ops.refresh_schedule SET paused_reason=%s,
            resumed_at=CASE WHEN %s::text IS NULL THEN clock_timestamp() ELSE resumed_at END
            WHERE job_id=%s""", (reason, reason, row["job_id"]))
