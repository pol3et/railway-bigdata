"""J processor: compute outside the lease fence; publish inside its transaction."""

import os

from psycopg.rows import tuple_row

from railway_engine.jobs.worker import JobError
from railway_engine.storage import Storage

from .parser import DATASETS, VERSION, SchemaDrift, parse_bytes
from .service import pause_source, publish_batch


def open_store(connection):
    return Storage(os.environ["RAIL_RAW_ROOT"], connection)


def stats_parse(ctx, payload):
    if payload["parser_id"] not in DATASETS or payload["parser_version"] != VERSION:
        raise JobError("UNSUPPORTED_STATISTICS_PARSER")
    with ctx.jobs.connection() as db:
        with db.cursor(row_factory=tuple_row) as cur:
            row = cur.execute(
                """SELECT id,captured_at FROM raw.fetch WHERE source_id=%s AND artifact_sha=%s
                AND request_key=%s AND outcome<>'failed' ORDER BY captured_at,id LIMIT 1""",
                (
                    payload["source_id"],
                    payload["artifact_sha"],
                    payload["parser_id"] + ":data",
                ),
            ).fetchone()
        if not row:
            raise JobError("CAPTURE_NOT_REGISTERED")
        if row[1].isoformat().replace("+00:00", "Z") != payload["captured_at"]:
            raise JobError("CAPTURE_TIME_MISMATCH")
        actor = {
            "workspace_id": str(ctx.request.workspace_id),
            "user_id": str(ctx.request.user_id) if ctx.request.user_id else None,
        }
        try:
            with open_store(db).open(
                payload["artifact_sha"],
                {"purpose": "stats_parse", "actor_context": actor},
            ) as stream:
                batch = parse_bytes(stream.read(), payload["parser_id"])
        except SchemaDrift as exc:
            with ctx.jobs.connection() as audit:
                pause_source(audit, payload["source_id"])
            raise JobError(exc.code) from exc
        if batch.config_digest != payload["config_digest"]:
            raise JobError("PARSER_CONFIGURATION_MISMATCH")
        fetch_id = row[0]
    result = {}

    def write(connection):
        result.update(
            publish_batch(
                connection,
                batch,
                source_id=payload["source_id"],
                fetch_id=fetch_id,
                run_id=ctx.claim.run["id"],
            )
        )

    return ctx.publish(result, write=write)
