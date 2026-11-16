"""Bounded processors; all durable effects commit behind J's publication fence."""

from railway_engine.acquisition.gateway.handlers import make_gateway
from psycopg.rows import dict_row

from . import feeds, notices, publication
from .contracts import validate
from .portfolio import HEADERS, digest
from .seeds import item_ref


def result(sha, size, reading=None, counters=None):
    return {
        "artifact_sha": sha,
        "byte_count": size,
        "record_count": sum(
            v
            for k, v in (counters or {}).items()
            if k != "source_rows" and not k.startswith("ted_")
        ),
        "upstream_version": None,
        "reading_id": reading,
        "output_ids": [],
        "counters": counters or {},
        "failures": [],
    }


def _resolve_capture(db, payload, *, request_key=None):
    with db.cursor(row_factory=dict_row) as cur:
        captures = cur.execute(
            """SELECT id,request_key FROM raw.fetch WHERE artifact_sha=%s AND source_id=%s
            AND outcome<>'failed' AND captured_at=%s::timestamptz
            AND (%s::uuid IS NULL OR id=%s::uuid)
            AND (%s::text IS NULL OR request_key=%s) LIMIT 2""",
            (
                payload["artifact_sha"],
                payload["source_id"],
                payload["captured_at"],
                payload.get("fetch_id"),
                payload.get("fetch_id"),
                request_key,
                request_key,
            ),
        ).fetchall()
    if len(captures) != 1:
        raise ValueError("CAPTURE_AMBIGUOUS" if captures else "CAPTURE_NOT_REGISTERED")
    return captures[0]


def _parse(ctx, payload, notice=False):
    validate(
        "jobs/acq."
        + ("notice_parse" if notice else "projects_parse")
        + ".payload.schema.json",
        payload,
    )
    if payload["parser_version"] not in (("1",) if notice else ("1", "2")):
        raise ValueError("Unsupported parser version")
    kind = None if notice else payload["parser_id"].removeprefix("cinea_csv:")
    if not notice and (
        not payload["parser_id"].startswith("cinea_csv:") or kind not in HEADERS
    ):
        raise ValueError("Parser must name its CINEA file kind")
    gateway = make_gateway(ctx)
    try:
        with gateway.store.open(
            payload["artifact_sha"],
            {
                "purpose": "parse",
                "actor_context": {
                    "workspace_id": str(ctx.request.workspace_id),
                    "user_id": str(ctx.request.user_id)
                    if ctx.request.user_id
                    else None,
                },
            },
        ) as f:
            data = f.read()
        with ctx.jobs.publication(ctx.claim) as db:
            capture = _resolve_capture(db, payload, request_key=kind)
            with ctx.writer(db):
                from railway_engine.storage import Storage
                from railway_engine.documents.publication.lineage import (
                    register_capture_inputs,
                )

                input_sha = register_capture_inputs(
                    db,
                    Storage(gateway.store.root, db),
                    source_id=payload["source_id"],
                    sha=payload["artifact_sha"],
                    processor_key="acq.notice_parse@1"
                    if notice
                    else "acq.projects_parse@1",
                    processor_version=payload["parser_version"],
                    settings={
                        "parser_id": payload["parser_id"],
                        "config_digest": payload["config_digest"],
                    },
                    code_path=__file__,
                    run_id=str(ctx.claim.run["id"]),
                )
                if notice:
                    records = list(
                        notices.parse_notice(
                            data, payload["artifact_sha"], payload["source_id"]
                        )
                    )
                    published = publication.publish_records(
                        db,
                        records,
                        source_id=payload["source_id"],
                        sha=payload["artifact_sha"],
                        fetch_id=str(capture["id"]),
                        dataset_key="ted:koralm",
                        semantic=digest(payload["artifact_sha"]),
                        source_rows=1,
                        processor="acq.notice_parse@1",
                        config_digest=payload["config_digest"],
                        run_id=str(ctx.claim.run["id"]),
                        input_manifest_sha=input_sha,
                    )
                else:
                    published = publication.publish_csv(
                        db,
                        data,
                        kind,
                        payload["artifact_sha"],
                        payload["source_id"],
                        str(capture["id"]),
                        config_digest=payload["config_digest"],
                        run_id=str(ctx.claim.run["id"]),
                        input_manifest_sha=input_sha,
                        parser_version=payload["parser_version"],
                    )

            if notice:
                import re

                match = re.search(r"[0-9]{1,8}-([0-9]{4})$", capture["request_key"])
                if match:
                    year = match[1]
                    published["counters"].update(
                        {
                            f"ted_{year}_eligible": 1,
                            f"ted_{year}_current_format": 1,
                            f"ted_{year}_parsed": 1,
                            f"ted_{year}_unsupported_format": 0,
                            f"ted_{year}_failed": 0,
                            f"ted_{year}_pending": 0,
                        }
                    )
            output = result(
                payload["artifact_sha"],
                len(data),
                published["reading_id"],
                published["counters"],
            )
            ctx.jobs.complete(ctx.claim, output, connection=db)
            return output
    finally:
        gateway.db.close()


def parse_projects(ctx, payload):
    return _parse(ctx, payload)


def parse_notice(ctx, payload):
    return _parse(ctx, payload, True)


def poll_feed(ctx, payload):
    validate("jobs/acq.feed_poll.payload.schema.json", payload)
    gateway = make_gateway(ctx)
    try:
        ref = item_ref(
            {
                "id": "feed:" + digest(payload["feed_url"])[:32],
                "url": payload["feed_url"],
                "expected_media": "application/xml",
            }
        )
        fetched = gateway.fetch(
            ref, source_id=payload["source_id"], run_id=str(ctx.claim.run["id"])
        )
        if not fetched.get("artifact_sha"):
            raise ValueError("Feed capture failed: " + fetched["kind"])
        with gateway.store.open(
            fetched["artifact_sha"],
            {
                "purpose": "feed",
                "actor_context": {
                    "workspace_id": str(ctx.request.workspace_id),
                    "user_id": str(ctx.request.user_id)
                    if ctx.request.user_id
                    else None,
                },
            },
        ) as f:
            data = f.read()
        links = feeds.candidates(
            data,
            feed_url=payload["feed_url"],
            keywords=payload["keywords"],
            window=payload["window"],
        )
        for link in links:
            link["found_in_artifact_sha"] = fetched["artifact_sha"]
        output = result(
            fetched["artifact_sha"], len(data), counters={"candidates": len(links)}
        )
        return ctx.publish(output, lambda db: publication.register_links(db, links))
    finally:
        gateway.db.close()
