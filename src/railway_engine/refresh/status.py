"""Read-only timer readiness and conservative, grouped publication freshness."""

from collections import defaultdict

from . import config as configuration
from .config import SELECT_SCHEDULE, RefreshPaused, definition_matches


def health(jobs, config):
    try:
        configuration.require_storage()
        recipe = configuration.recipe_snapshot(config)
        with jobs.connection() as db, db.transaction():
            db.execute("SET LOCAL statement_timeout='5s'")
            row = db.execute(SELECT_SCHEDULE, (config.job_key, config.flow_key)).fetchone()
            now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
        if row and row["paused_reason"]:
            return {"component": "refresh", "status": "paused", "reason": row["paused_reason"]}
        if not row or not definition_matches(row, config, recipe):
            raise RefreshPaused("definition")
        age = (now - row["heartbeat_at"]).total_seconds() if row["heartbeat_at"] else None
        return {"component": "refresh", "status": "ready" if age is not None and 0 <= age < 75 else "unhealthy",
                "heartbeat_age_s": age}
    except Exception:
        return {"component": "refresh", "status": "unhealthy", "reason": "readiness_failed"}


def status(jobs, config):
    with jobs.connection() as db, db.transaction():
        db.execute("SET LOCAL statement_timeout='5s'")
        row = db.execute(SELECT_SCHEDULE, (config.job_key, config.flow_key)).fetchone()
        if not row or str(row["workspace_id"]) != config.workspace_id:
            raise RefreshPaused("Refresh setup missing or workspace mismatch")
        now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
        roots = db.execute("""SELECT id,status,queued_at,checkpoint FROM ops.run WHERE job_id=%s
            AND workspace_id=%s AND queue_key='flow' ORDER BY queued_at DESC,id DESC LIMIT 40""",
            (row["job_id"], config.workspace_id)).fetchall()
        held = db.execute("SELECT 1 FROM ops.run WHERE workspace_id=%s AND root_run_id=ANY(%s::uuid[]) AND status='held' LIMIT 1",
                          (config.workspace_id, [r["id"] for r in roots[:1]])).fetchone()
        groups = db.execute("""SELECT g.*,least(d.captured_at,t.captured_at,s.captured_at) AS checked_at,
            published.published_at FROM admin.v_stats_input_groups g
            JOIN raw.fetch d ON d.id=g.data_fetch_id AND d.outcome<>'failed'
            JOIN raw.fetch t ON t.id=g.toc_fetch_id AND t.outcome<>'failed'
            JOIN raw.fetch s ON s.id=g.structure_fetch_id AND s.outcome<>'failed'
            LEFT JOIN LATERAL (SELECT r.published_at FROM core.reading r
              JOIN core.edition e ON e.id=r.edition_id JOIN core.dataset ds ON ds.id=e.dataset_id
              JOIN core.edition_capture ec ON ec.edition_id=e.id AND ec.fetch_id=g.data_fetch_id
              WHERE r.input_manifest_sha=g.input_manifest_sha AND r.status='published' AND r.role='primary'
              AND ds.source_id=g.source_id AND ds.publisher_code=g.dataset
              ORDER BY r.published_at DESC LIMIT 1) published ON true
            WHERE g.workspace_id=%s AND g.source_id=%s AND g.root_run_id=ANY(%s::uuid[])
            AND g.sealed_at IS NOT NULL AND g.spec_digest=%s""",
            (config.workspace_id, config.source_id, [r["id"] for r in roots], row["recipe"]["group_spec_digest"])).fetchall()
    by_root = defaultdict(list)
    for group in groups:
        by_root[group["root_run_id"]].append(group)
    captures, published_captures, publications = [], [], []
    for root in roots:
        members = by_root[root["id"]]
        if {g["dataset"] for g in members} != set(row["recipe"]["datasets"]):
            continue
        checked = min(g["checked_at"] for g in members)
        captures.append(checked)
        if root["status"] == "succeeded" and all(g["published_at"] for g in members):
            published_captures.append(checked)
            publications.append(max(g["published_at"] for g in members))
    capture = max(captures, default=None)
    published = max(published_captures, default=None)
    lag = max(0, (now - published).total_seconds()) if published else None
    latest = roots[0] if roots else None
    state = ("held" if row["paused_reason"] or held
             else "failed" if latest and latest["status"] in ("failed", "cancelled")
             else "never" if published is None else "late" if lag > config.freshness_s else "fresh")
    return {"job_key": config.job_key, "timezone": config.timezone,
            "due_at": row["last_planned_window"], "next_due_at": row["next_due_at"],
            "last_attempt_at": latest["queued_at"] if latest else None,
            "last_successful_capture_at": capture, "last_published_capture_at": published,
            "latest_published_at": max(publications, default=None), "lag_s": lag,
            "freshness_s": config.freshness_s, "state": state, "paused_reason": row["paused_reason"],
            "windows": roots, "groups": groups, "history_limit_windows": 40,
            "review_dependent_corpus_cap": 0,
            "corpus_cap_reason": "No genuine timed human review measurements"}
