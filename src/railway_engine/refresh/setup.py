"""Explicit installation only; no timer is started by setup."""

from uuid import NAMESPACE_URL, uuid5
from psycopg.types.json import Jsonb

from . import config as configuration
from .config import SELECT_SCHEDULE, RefreshPaused, definition_matches
from .schedule import next_window


def install(jobs, config, *, now=None):
    configuration.require_storage()
    recipe = configuration.recipe_snapshot(config)
    with jobs.connection() as db, db.transaction():
        db.execute("SET LOCAL lock_timeout='1s'")
        db.execute("SET LOCAL statement_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                   ("refresh:" + config.workspace_id + ":" + config.source_id,))
        existing = db.execute(SELECT_SCHEDULE, (config.job_key, config.flow_key)).fetchone()
        if existing:
            if not definition_matches(existing, config, recipe):
                raise RefreshPaused("Installed refresh definition drift; use a new revision after draining")
            return existing["job_id"]
        previous = db.execute("""SELECT * FROM ops.refresh_schedule WHERE workspace_id=%s
            AND definition->>'source_id'=%s FOR UPDATE""", (config.workspace_id, config.source_id)).fetchall()
        for prior in previous:
            active = db.execute("""SELECT 1 FROM ops.run root JOIN ops.run child ON child.root_run_id=root.id
                WHERE root.job_id=%s AND root.workspace_id=%s AND root.queue_key='flow'
                AND child.status IN ('queued','running','held') LIMIT 1""",
                (prior["job_id"], config.workspace_id)).fetchone()
            if not prior["paused_reason"] or active:
                raise RefreshPaused("Pause and drain the previous refresh revision before setup")
        clock = now or db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
        if not db.execute("SELECT 1 FROM raw.source WHERE id=%s AND source_key='eurostat-statistics'", (config.source_id,)).fetchone():
            raise ValueError("Run jobs setup before refresh setup")
        job = db.execute("""INSERT INTO ops.job(flow_id,job_key,processor_key,params,schedule,timezone,next_due_at)
            SELECT id,%s,'acq.discover@1',%s,'daily:11:30,23:30',%s,%s FROM ops.flow
            WHERE flow_key=%s AND enabled RETURNING id""",
            (config.job_key, Jsonb({"source_id": config.source_id}), config.timezone,
             next_window(clock), config.flow_key)).fetchone()
        if not job:
            raise ValueError("stats_refresh flow unavailable")
        db.execute("""INSERT INTO ops.refresh_schedule(job_id,workspace_id,definition,recipe)
            VALUES (%s,%s,%s,%s)""", (job["id"], config.workspace_id, Jsonb(config.body()), Jsonb(recipe)))
        db.execute("""INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result)
            VALUES (%s,'refresh_setup','job',%s,%s,%s,%s)""",
            (config.workspace_id, str(job["id"]), uuid5(NAMESPACE_URL, "rail-refresh-setup:" + config.job_key),
             Jsonb(config.body()), Jsonb({"recipe": recipe})))
        return job["id"]
