"""Versioned acquisition processors; adapters supply discovery and parsing ports."""

import os
from dataclasses import dataclass
from importlib.metadata import entry_points
from uuid import UUID

import psycopg

from railway_engine.jobs.registry import PRIORITIES
from railway_engine.jobs.worker import JobError
from railway_engine.storage import Storage

from .context import AcquisitionContext
from .gateway import FetchGateway
from .http import FetchError


@dataclass(frozen=True)
class Source:
    adapter: object
    spec: dict
    continuations: object = None
    grouping: object = None


_sources = {}


def register_source(source_id, adapter, spec, *, continuations=None, grouping=None):
    """Called by trusted component composition; never from a model payload."""
    _sources[str(source_id)] = Source(adapter, spec, continuations, grouping)


def source_for(source_id):
    if source_id not in _sources:
        for provider in entry_points(group="railway_engine.sources"):
            provider.load()()  # trusted install-time registrations, also in spawned workers
    return _sources.get(source_id)


def make_gateway(ctx):
    if getattr(ctx, "storage", None) is not None:
        return FetchGateway(ctx.storage)
    connection = psycopg.connect(ctx.jobs.dsn, autocommit=True)
    try:
        store = Storage(os.environ["RAIL_RAW_ROOT"], connection)
    except BaseException:
        connection.close()
        raise
    return FetchGateway(store)


def discover(ctx, payload):
    source = source_for(payload["source_id"])
    if source is None:
        raise JobError("SOURCE_NOT_REGISTERED")
    items = []
    adapter_context = AcquisitionContext(ctx, make_gateway)
    try:
        for ref in source.adapter.discover(
            adapter_context, source.spec, {"window": payload["window"]}
        ):
            if len(items) >= 1000:
                raise JobError("DISCOVERY_LIMIT")
            items.append(
                {
                    "processor_key": "acq.fetch@1",
                    "payload": {
                        "source_id": payload["source_id"],
                        "item": ref,
                        "window": ref.get("upstream_version") or payload["window"],
                        "artifact_class": source.spec.get(
                            "artifact_class", "publisher_response"
                        ),
                    },
                }
            )

        def prepare(connection):
            if source.grouping:
                source.grouping.prepare(
                    connection, claim=ctx.claim, payload=payload, items=items
                )

        return ctx.publish(
            {"discovered": len(items)}, write=prepare, continuations=items
        )
    finally:
        adapter_context.close()


def fetch(ctx, payload):
    gateway = make_gateway(ctx)
    try:
        ctx.progress(stage="fetching")

        def publish(write):
            with ctx.jobs.publication(ctx.claim) as connection:
                from .handoff import (
                    document_handoff,
                    register_document_edition,
                    continuation_payload,
                )

                with ctx.writer(connection):
                    result = dict(write(connection))
                # Retain exact capture identity in the compatible v2 result wrapper.
                fetch_id = result.get("fetch_id")
                handoff = None
                continuations = []
                source = (None if ctx.claim.processor['processor_key'] == 'acq.fetch@2'
                          else source_for(payload["source_id"]))
                if result.get("artifact_sha"):
                    try:
                        fetch_id = str(UUID(result.get("fetch_id")))
                    except (ValueError, TypeError, AttributeError) as exc:
                        raise JobError("CAPTURE_NOT_REGISTERED") from exc
                    row = connection.execute(
                        """SELECT f.id,f.captured_at,a.media_type,r.retention,r.display,r.rights_case
                        FROM raw.fetch f JOIN raw.artifact a ON a.sha256=f.artifact_sha
                        LEFT JOIN acq.rights_check r ON r.id=f.rights_check_id
                        WHERE f.id=%s::uuid AND f.source_id=%s::uuid AND f.request_key=%s
                        AND f.artifact_sha=%s AND f.run_id=%s::uuid AND f.outcome<>'failed'""",
                        (
                            fetch_id,
                            payload["source_id"],
                            payload["item"]["item_key"],
                            result["artifact_sha"],
                            ctx.claim.run["id"],
                        ),
                    ).fetchone()
                    if row is None:
                        raise JobError("CAPTURE_NOT_REGISTERED")
                    result["fetch_id"] = fetch_id
                    handoff = {
                        "artifact_sha256": result["artifact_sha"],
                        "media_type": row["media_type"],
                        "source_url": payload["item"]["url"],
                        "captured_at": row["captured_at"].isoformat(),
                        "retention": row["retention"] or "original_bytes",
                        "display": row["display"] or "excerpt",
                        "rights_case": row["rights_case"] or "R3",
                        "priority_class": next(
                            k
                            for k, v in PRIORITIES.items()
                            if v == ctx.claim.run["priority"]
                        ),
                        "trigger": trigger,
                        "conversation_id": str(ctx.request.conversation_id)
                        if ctx.request.conversation_id
                        else None,
                        "turn_id": str(ctx.request.turn_id)
                        if ctx.request.turn_id
                        else None,
                    }
                    if "pages" in payload:
                        handoff["pages"] = payload["pages"]
                    if source and source.continuations and not source.grouping:
                        native_handoff = dict(handoff, fetch_id=fetch_id)
                        continuations = list(source.continuations(native_handoff))
                        for continuation in continuations:
                            if continuation["processor_key"] in (
                                "acq.stats_parse@1",
                                "acq.projects_parse@1",
                                "acq.notice_parse@1",
                            ):
                                body = continuation["payload"]
                                if body.get("fetch_id") not in (None, fetch_id):
                                    raise ValueError("CAPTURE_REFERENCE_MISMATCH")
                                body["fetch_id"] = fetch_id
                    elif (
                        not (source and source.grouping)
                        and (result["kind"] == "new_bytes" or trigger == "on_request")
                        and (
                            row["media_type"] == "application/pdf"
                            or row["media_type"] == "application/warc"
                        )
                    ):
                        keys = [
                            ("doc.parse_on_request@2" if ctx.claim.processor['processor_key'] == 'acq.fetch@2'
                             else "doc.parse_on_request@1")
                            if trigger == "on_request"
                            else "doc.parse@1"
                        ]
                        if row["media_type"] == "application/pdf":
                            keys.insert(0, "doc.page_images@1")
                        # Uninstalled downstream components are an explicit
                        # stored-only handoff. They cannot make Fetch ready.
                        with ctx.writer(connection):
                            row["captured_at"] = register_document_edition(
                                connection, payload, row
                            )
                        canonical = document_handoff(
                            ctx, payload, result["artifact_sha"], row, trigger
                        )
                        for key in keys:
                            if connection.execute(
                                "SELECT 1 FROM ops.processor WHERE processor_key=%s",
                                (key,),
                            ).fetchone():
                                continuations.append(
                                    {
                                        "processor_key": key,
                                        "payload": continuation_payload(key, canonical),
                                    }
                                )
                if source and source.grouping:
                    with ctx.writer(connection):
                        grouped = source.grouping.accept(
                            connection,
                            Storage(
                                gateway.store.root,
                                connection,
                                mount_marker=gateway.store.marker,
                            ),
                            claim=ctx.claim,
                            payload=payload,
                            handoff=dict(handoff, fetch_id=fetch_id)
                            if handoff
                            else None,
                        )
                        for data_handoff in grouped:
                            for child in source.continuations(data_handoff):
                                if (
                                    child["payload"].get("fetch_id")
                                    != data_handoff["fetch_id"]
                                ):
                                    raise ValueError("CAPTURE_REFERENCE_MISMATCH")
                                continuations.append(child)
                result["handoff"] = handoff
                ctx.jobs.complete(
                    ctx.claim,
                    result,
                    connection=connection,
                    continuations=continuations,
                )
            return result

        trigger = ctx.claim.run["trigger"]
        if trigger in ("continuation", "retry"):
            with ctx.jobs.connection() as connection:
                trigger = connection.execute(
                    "SELECT trigger FROM ops.run WHERE id=%s",
                    (ctx.claim.run["root_run_id"],),
                ).fetchone()["trigger"]
            if trigger in ("continuation", "retry"):
                trigger = "manual"
        return gateway.fetch(
            payload["item"],
            source_id=payload["source_id"],
            run_id=str(ctx.claim.run["id"]),
            trigger=trigger,
            artifact_class=payload["artifact_class"],
            _publish=publish,
        )
    except FetchError as e:
        raise JobError(e.code, retry_after=e.retry_after_s) from e
    finally:
        gateway.db.close()
