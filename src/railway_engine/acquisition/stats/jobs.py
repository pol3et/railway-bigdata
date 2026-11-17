"""J processor: compute outside the lease fence; publish inside its transaction."""

import os

from psycopg.rows import tuple_row

from railway_engine.jobs.worker import JobError
from railway_engine.storage import Storage

from .common import SchemaDrift
from .registry import decode
from .binding import job_profile, structure_bundle
from .service import pause_source, publish_batch


def open_store(connection):
    return Storage(os.environ["RAIL_RAW_ROOT"], connection)


def _resolve_capture(db, payload):
    """Legacy jobs need a unique supplied time, never the first matching hash."""
    with db.cursor(row_factory=tuple_row) as cur:
        rows = cur.execute(
            """SELECT id,captured_at FROM raw.fetch WHERE source_id=%s AND artifact_sha=%s
            AND request_key=%s AND outcome<>'failed' AND captured_at=%s::timestamptz
            AND (%s::uuid IS NULL OR id=%s::uuid) LIMIT 2""",
            (
                payload["source_id"],
                payload["artifact_sha"],
                payload["parser_id"] + ":data",
                payload["captured_at"],
                payload.get("fetch_id"),
                payload.get("fetch_id"),
            ),
        ).fetchall()
    if len(rows) != 1:
        raise JobError("CAPTURE_AMBIGUOUS" if rows else "CAPTURE_NOT_REGISTERED")
    return rows[0]


def require_grouped_inputs(connection, storage, payload):
    """Validate only the supplied group; absent auxiliary inputs are never inferred."""
    from railway_engine.storage.manifests import ManifestStore

    if not payload.get("input_manifest_sha"):
        raise JobError("GROUPED_INPUT_MANIFEST_REQUIRED")
    ManifestStore(connection, storage).verify(payload["input_manifest_sha"])
    with connection.cursor(row_factory=tuple_row) as cur:
        row = cur.execute(
            "SELECT body FROM raw.manifest WHERE sha256=%s AND kind='input_manifest'",
            (payload["input_manifest_sha"],),
        ).fetchone()
    if row is None:
        raise JobError("GROUPED_INPUT_MANIFEST_REQUIRED")
    used = {(v["sha256"], v["role"]) for v in row[0]["inputs"]}
    if (payload["artifact_sha"], "data") not in used:
        raise JobError("GROUPED_DATA_MISMATCH")
    if ('acquisition' not in row[0]['recipe']['settings'] and
            payload["parser_version"] == "1" and payload["parser_id"] != "sza0016" and not {"structure", "codes"} <= {
        role for _, role in used
    }):
        raise JobError("GROUPED_METADATA_REQUIRED")
    return row[0]


def stats_parse(ctx, payload):
    with ctx.jobs.connection() as db:
        # Verification takes cleanup's graph locks and requires the canonical
        # writer role. Release both before parsing; publication verifies again.
        with db.transaction(), ctx.writer(db):
            body = require_grouped_inputs(db, open_store(db), payload)
        try:
            profile = job_profile(body, payload)
        except (ValueError, KeyError) as exc:
            raise JobError("PARSER_CONFIGURATION_MISMATCH") from exc
        row = _resolve_capture(db, payload)
        actor = {
            "workspace_id": str(ctx.request.workspace_id),
            "user_id": str(ctx.request.user_id) if ctx.request.user_id else None,
        }
        recipe = None
        try:
            with open_store(db).open(
                payload["artifact_sha"],
                {"purpose": "stats_parse", "actor_context": actor},
            ) as stream:
                bundle = structure_bundle(open_store(db), body, profile, actor)
                if 'acquisition' in body['recipe']['settings']:
                    from .recipes import Recipe, decode_recipe
                    recipe = Recipe.from_config(body['recipe']['settings']['acquisition'], profile)
                    batch = decode_recipe(stream.read(), bundle, profile, recipe)
                else:
                    batch = decode(stream.read(), bundle, profile)
        except SchemaDrift as exc:
            with ctx.jobs.connection() as audit:
                pause_source(audit, payload["source_id"], hosts=recipe.hosts if recipe else ())
            raise JobError(exc.code) from exc
        from railway_engine.documents.publication.lineage import config_digest

        expected_config = (
            config_digest(batch.config_digest, payload["input_manifest_sha"])
            if payload.get("input_manifest_sha")
            else batch.config_digest
        )
        if expected_config != payload["config_digest"]:
            raise JobError("PARSER_CONFIGURATION_MISMATCH")
        fetch_id = row[0]
    result = {}
    if not payload.get("input_manifest_sha"):
        raise JobError("INPUT_MANIFEST_REQUIRED")

    def write(connection):
        from railway_engine.storage.manifests import ManifestStore

        ManifestStore(connection, open_store(connection)).verify(
            payload["input_manifest_sha"]
        )
        result.update(
            publish_batch(
                connection,
                batch,
                source_id=payload["source_id"],
                fetch_id=fetch_id,
                run_id=ctx.claim.run["id"],
                input_manifest_sha=payload["input_manifest_sha"],
                profile=profile,
            )
        )

    return ctx.publish(result, write=write)
