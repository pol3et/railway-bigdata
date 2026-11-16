"""Frozen discovery/fetch/parse adapter, with no job submission side effects."""

from datetime import UTC, datetime
from uuid import UUID

from .parser import DATASETS, VERSION, configuration_digest
from .service import source_specs


def item(key, url, params=None, media=None, version=None):
    return {
        "item_key": key,
        "url": url,
        "method": "GET",
        "params": params or {},
        "upstream_version": version,
        "expected_media": media,
        "size_hint": None,
        "member_of": None,
    }


class StatisticsAdapter:
    def __init__(self, source_id):
        self.source_id = str(source_id)

    def discover(self, ctx, spec, watermark):
        if spec["source_key"] == "ksh-statistics":
            yield item("sza0016:data", spec["url"], media="text/csv")
            return
        yield item("eurostat:toc", spec["toc_url"], media="application/xml")
        for dataset in spec["datasets"]:
            yield item(
                dataset + ":structure",
                spec["base_url"] + "/sdmx/2.1/dataflow/ESTAT/" + dataset + "/1.0",
                {"references": "descendants"},
                "application/xml",
            )
            yield item(
                dataset + ":data",
                spec["base_url"] + "/sdmx/2.1/data/" + dataset,
                {"format": "SDMX-CSV"},
                spec["expected_media"],
            )

    def fetch(self, ctx, ref, prior):
        outcome = ctx.http.fetch(ref, source_id=self.source_id)
        return {
            "kind": outcome["kind"],
            "fetch_id": outcome.get("fetch_id"),
            "artifact_sha": outcome.get("artifact_sha"),
            "byte_count": outcome.get("byte_count"),
            "http_status": outcome.get("http_status"),
            "headers_subset": outcome.get("headers_subset", {}),
            "upstream_version": outcome.get(
                "upstream_version", ref.get("upstream_version")
            ),
            "rights_check_id": outcome.get("rights_check_id"),
            "error_code": outcome.get("error_code"),
            "retry_after_s": outcome.get("retry_after_s"),
        }

    def parse(self, ctx, artifact):
        """Decode, atomically publish with T, and yield frozen C writer records.

        T supplies the publication clocks required in the wire envelope. The
        store connection's caller retains its transaction; no job is submitted.
        Job execution uses `stats_parse` to also fence publication with the lease.
        """
        from psycopg.rows import dict_row, tuple_row

        from .service import parse_capture

        db = ctx.store.db
        with db.cursor(row_factory=tuple_row) as cur:
            captures = cur.execute(
                "SELECT id,request_key FROM raw.fetch WHERE source_id=%s AND artifact_sha=%s "
                "AND outcome<>'failed' AND request_key LIKE '%%:data' ORDER BY captured_at,id LIMIT 2",
                (self.source_id, artifact["sha256"]),
            ).fetchall()
            if len(captures) > 1:
                raise ValueError("CAPTURE_AMBIGUOUS")
            capture = captures[0] if captures else None
            if capture is None or capture[1].split(":")[0] not in DATASETS:
                raise ValueError("Artifact has no registered statistics data capture")
            workspace = cur.execute(
                "SELECT id FROM app.workspace WHERE slug='system'"
            ).fetchone()[0]
        parse_capture(
            db,
            ctx.store,
            source_id=self.source_id,
            fetch_id=capture[0],
            dataset=capture[1].split(":")[0],
            actor_context={"workspace_id": str(workspace), "user_id": None},
            input_manifest_sha=ctx.input_manifest_sha,
        )

        with db.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(
                """SELECT o.*,r.kind,r.lineage_key,r.reading_id,r.evidence_id,r.known_from,
                r.known_from_basis,r.recorded_at,r.state,e.selector,d.publisher_code
                FROM stats.edition_observation m JOIN core.reading rd ON rd.id=m.reading_id
                JOIN core.edition ed ON ed.id=rd.edition_id JOIN core.dataset d ON d.id=ed.dataset_id
                JOIN raw.fetch f ON f.id=ed.first_fetch_id JOIN stats.observation o ON o.id=m.observation_id
                JOIN core.record r ON r.id=o.id JOIN raw.evidence e ON e.id=m.evidence_id
                WHERE f.artifact_sha=%s AND d.source_id=%s AND rd.status='published'
                AND rd.role='primary' AND rd.processor_key='acq.stats_parse@1'
                AND rd.processor_version=%s ORDER BY rd.published_at DESC,o.series_id,o.period_key""",
                (artifact["sha256"], self.source_id, VERSION),
            ).fetchall()
        emitted = set()
        for row in rows:
            key = (row["series_id"], row["period_key"])
            if key in emitted:
                continue
            emitted.add(key)
            envelope = {
                k: str(row[k])
                if k in ("id", "reading_id", "evidence_id")
                else row[k].isoformat().replace("+00:00", "Z")
                if k in ("known_from", "recorded_at")
                else row[k]
                for k in (
                    "id",
                    "kind",
                    "lineage_key",
                    "reading_id",
                    "evidence_id",
                    "known_from",
                    "known_from_basis",
                    "recorded_at",
                    "state",
                )
            }
            payload = {
                k: row[k]
                for k in (
                    "period_key",
                    "value_raw",
                    "value_status",
                    "missing_reason",
                    "missing_detail",
                    "cell_flags",
                    "flags",
                    "attributes",
                    "content_digest",
                )
            }
            payload.update(
                id=str(row["id"]),
                series_id=str(row["series_id"]),
                value_num=str(row["value_num"])
                if row["value_num"] is not None
                else None,
                valid_period={
                    "start": row["valid_period"].lower.isoformat(),
                    "end": row["valid_period"].upper.isoformat(),
                },
            )
            yield {
                "stream": "stats",
                "natural_key": row["lineage_key"],
                "payload": {
                    "table": "stats.observation",
                    "record": envelope,
                    "row": payload,
                },
                "locator": row["selector"],
                "artifact_sha": artifact["sha256"],
                "parser_id": row["publisher_code"],
                "parser_version": VERSION,
            }


def continuations_for(spec, source_id):
    data_urls = {
        ref["url"]: ref["item_key"].split(":")[0]
        for ref in StatisticsAdapter(source_id).discover(None, spec, None)
        if ref["item_key"].endswith(":data")
    }

    def continue_capture(handoff):
        dataset = data_urls.get(handoff["source_url"])
        if dataset is None:
            return []
        if not handoff.get("input_manifest_sha"):
            raise ValueError("GROUPED_INPUT_MANIFEST_REQUIRED")
        fetch_id = str(UUID(handoff["fetch_id"]))
        captured = datetime.fromisoformat(handoff["captured_at"])
        if captured.tzinfo is None:
            raise ValueError("Capture time must include a timezone")
        children = [
            {
                "processor_key": "acq.stats_parse@1",
                "payload": {
                    "artifact_sha": handoff["artifact_sha256"],
                    "parser_id": dataset,
                    "parser_version": VERSION,
                    "fetch_id": fetch_id,
                    "config_digest": configuration_digest(dataset),
                    "source_id": str(source_id),
                    "captured_at": captured.astimezone(UTC)
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
            }
        ]
        if handoff.get("input_manifest_sha"):
            from railway_engine.documents.publication.lineage import config_digest

            payload = children[0]["payload"]
            payload["input_manifest_sha"] = handoff["input_manifest_sha"]
            payload["config_digest"] = config_digest(
                payload["config_digest"], payload["input_manifest_sha"]
            )
        if handoff.get("fetch_id"):
            children[0]["payload"]["fetch_id"] = handoff["fetch_id"]
        return children

    return continue_capture


def register_sources(db, windows=None):
    from railway_engine.acquisition.gateway.handlers import register_source

    from .parser import decode_window
    from .grouping import StatisticsGrouping

    for spec in source_specs():
        from psycopg.rows import tuple_row

        with db.cursor(row_factory=tuple_row) as cur:
            source_id = str(
                cur.execute(
                    "SELECT id FROM raw.source WHERE source_key=%s",
                    (spec["source_key"],),
                ).fetchone()[0]
            )
        register_source(
            source_id,
            StatisticsAdapter(source_id),
            spec,
            continuations=continuations_for(spec, source_id),
            grouping=StatisticsGrouping(spec, source_id),
        )
        if windows is not None:
            windows.register(source_id, decode_window)
