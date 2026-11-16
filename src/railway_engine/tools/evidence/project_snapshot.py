"""Freeze a bounded project in the common v2 evidence manifest."""

from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from .snapshot import guard
from .capture_refs import pack


def freeze_project(db, context, *, project_id, expires_at, cancel=None):
    if db.info.transaction_status != TransactionStatus.IDLE:
        raise CalculationError(
            "INVALID_ARGUMENT", "Snapshot requires an idle connection."
        )
    if cancel is not None and cancel.is_set():
        raise TimeoutError("Snapshot cancelled")
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        guard(db, context, expires_at)
        sha = db.execute(
            "SELECT serve.register_project_manifest(%s,%s)",
            (Jsonb(context), project_id),
        ).fetchone()[0]
        manifest = db.execute(
            "SELECT agent_v.project_manifest(%s,%s)", (Jsonb(context), sha)
        ).fetchone()[0]
        payload = dict(
            kind="record_detail",
            normalised_args=dict(private_manifest_version=2, project_id=project_id),
            source_time_basis="captured",
            engine_version="project-manifest/1",
            status="success",
            evidence_manifest_sha=sha,
            output=[],
            row_count=0,
            columns=[],
            coverage={},
            warnings=[],
            catalog_refs=[],
            render_tables=dict(
                manifest=manifest,
                task_id=context["task_id"],
                evidence_manifest_sha=sha,
                catalogue_snapshot={},
                capture_details=pack([]),
            ),
        )
        handle = ServingStore(db).save_result(context, payload, [])["handle"]
        if cancel is not None and cancel.is_set():
            raise TimeoutError("Snapshot cancelled")
        guard(db, context, expires_at)
        return handle
