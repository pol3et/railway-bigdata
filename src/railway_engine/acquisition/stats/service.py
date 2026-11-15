"""Statistics publication through the real T writer; transaction belongs to caller."""

import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from psycopg.types.json import Jsonb

from railway_engine.db.time import CanonicalWriter
from railway_engine.documents.publication.lineage import config_digest as lineage_digest

from .parser import VERSION, Batch, SchemaDrift, digest, parse_bytes

ROOT = Path(__file__).resolve().parents[4]


def source_specs():
    import yaml

    return yaml.safe_load((ROOT / "config/sources/statistics.yaml").read_text())[
        "sources"
    ]


def prepare_sources(db):
    """Explicit administrative bootstrap of this component's source configuration."""
    for spec in source_specs():
        db.execute(
            """INSERT INTO raw.source(id,source_key,publisher_label,kind,home_url,reuse_class)
            VALUES (%s,%s,%s,'statistical',%s,'public_statistics') ON CONFLICT (source_key) DO NOTHING""",
            (
                spec["source_id"],
                spec["source_key"],
                spec["publisher"],
                spec["home_url"],
            ),
        )
        host = urlsplit(spec["home_url"]).hostname
        if not db.execute(
            "SELECT 1 FROM acq.host_policy WHERE host=%s", (host,)
        ).fetchone():
            db.execute(
                """INSERT INTO acq.host_policy(host,politeness,in_registry)
                VALUES (%s,%s,true)""",
                (
                    host,
                    Jsonb(
                        {
                            "rate_per_min": spec["rate_per_min"],
                            "max_concurrent": spec["max_concurrent"],
                        }
                    ),
                ),
            )


def processor_manifest():
    return json.loads(Path(__file__).with_name("processors.json").read_text())


def register_processor(db):
    from railway_engine.jobs.registry import validate_manifest

    p = validate_manifest(processor_manifest())
    p = p | {
        "event_fields": {
            k: p["result_schema"]["properties"][k] for k in p["event_fields"]
        },
        "test_ref": json.dumps(p["test_ref"], sort_keys=True),
    }
    db.execute("SELECT ops.register_processor(%s)", (Jsonb(p),))


def _scalar(db, query, params=()):
    from psycopg.rows import tuple_row

    with db.cursor(row_factory=tuple_row) as cur:
        return cur.execute(query, params).fetchone()[0]


def publication_result(db, batch, reading_id):
    count = _scalar(
        db,
        "SELECT count(*) FROM stats.edition_observation WHERE reading_id=%s",
        (reading_id,),
    )
    return {
        "artifact_sha": batch.artifact_sha,
        "byte_count": batch.byte_count,
        "record_count": count,
        "upstream_version": None,
        "reading_id": str(reading_id),
        "output_ids": [],
        "counters": batch.counters | {"possible_break": len(batch.diagnostics)},
        "failures": [
            {
                "code": d["code"],
                "subject": d["series_key"] + ":" + d["period"],
                "detail": json.dumps(d, sort_keys=True),
            }
            for d in batch.diagnostics
        ],
    }


def publish_batch(
    db, batch: Batch, *, source_id, fetch_id, input_manifest_sha, run_id=None
):
    """No committed reading or fact can survive a failed enclosing publication."""
    from psycopg.rows import tuple_row

    writer = CanonicalWriter(db)
    # On a non-autocommit connection this lookup opens the caller's transaction;
    # our transaction block is then a savepoint and cannot commit its work.
    with db.cursor(row_factory=tuple_row) as cur:
        capture = cur.execute(
            "SELECT source_id,artifact_sha FROM raw.fetch WHERE id=%s", (fetch_id,)
        ).fetchone()
    if (
        not capture
        or str(capture[0]) != str(source_id)
        or capture[1] != batch.artifact_sha
    ):
        raise ValueError("Batch must match the registered source capture")
    with db.transaction(), db.cursor(row_factory=tuple_row) as cur:
        cur.execute("SELECT raw.manifest_write_lock()")
        _scalar(
            db,
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"statistics:{source_id}:{batch.dataset}",),
        )
        row = cur.execute(
            "SELECT id FROM core.dataset WHERE source_id=%s AND publisher_code=%s AND release_lineage='1'",
            (source_id, batch.dataset),
        ).fetchone()
        dataset_id = (
            row[0]
            if row
            else writer.create_dataset(
                {
                    "source_id": str(source_id),
                    "publisher_code": batch.dataset,
                    "release_lineage": "1",
                    "title": batch.dataset,
                    "domain": "stats",
                }
            )
        )
        series = {}
        for cell in batch.cells:
            if cell.series_key in series:
                continue
            row = cur.execute(
                "SELECT id,dimensions,unit_code,unit_multiplier,population_note FROM stats.series WHERE dataset_id=%s AND series_key=%s",
                (dataset_id, cell.series_key),
            ).fetchone()
            multiplier = {
                "MIO_PKM": "1000000",
                "THS_PAS": "1000",
                "MIO_PAS": "1000000",
            }[cell.dimensions["unit"]]
            if row:
                if (
                    row[1] != cell.dimensions
                    or row[2] != cell.dimensions["unit"]
                    or str(row[3]) != multiplier
                    or row[4] != cell.population_note
                ):
                    raise SchemaDrift("Immutable series semantics changed")
                series[cell.series_key] = row[0]
            else:
                series[cell.series_key] = writer.create_series(
                    {
                        "dataset_id": str(dataset_id),
                        "series_key": cell.series_key,
                        "dimensions": cell.dimensions,
                        "unit_code": cell.dimensions["unit"],
                        "unit_multiplier": multiplier,
                        "geography_classification": "ISO3166-1+Eurostat aggregates",
                        "population_note": cell.population_note,
                    }
                )
        scope = {
            "series_ids": sorted(str(x) for x in series.values()),
            "period_keys": sorted({c.period for c in batch.cells}),
        }
        edition = writer.register_edition(
            {
                "dataset_id": str(dataset_id),
                "edition_key": batch.artifact_sha,
                "first_fetch_id": str(fetch_id),
                "captured_basis": "captured",
                "scope": scope,
                "completeness": "complete_scoped",
            }
        )
        reading = writer.start_reading(
            edition,
            "acq.stats_parse@1",
            VERSION,
            lineage_digest(batch.config_digest, input_manifest_sha),
            run_id=run_id,
        )
        state = _scalar(db, "SELECT status FROM core.reading WHERE id=%s", (reading,))
        if state == "published":
            return publication_result(db, batch, reading)
        if state != "running":
            raise ValueError(
                "Reading is terminal; select a new parser version or configuration"
            )
        evidence = []
        observations = []
        existing = {
            x[0]: x[1]
            for x in cur.execute(
                "SELECT selector_digest,id FROM raw.evidence WHERE artifact_sha=%s",
                (batch.artifact_sha,),
            )
        }
        for cell in batch.cells:
            selector_digest = digest(cell.locator)
            evidence_id = existing.get(selector_digest)
            if evidence_id is None:
                evidence_id = uuid5(
                    NAMESPACE_URL, batch.artifact_sha + ":" + selector_digest
                )
                evidence.append(
                    {
                        "id": str(evidence_id),
                        "artifact_sha": batch.artifact_sha,
                        "selector_type": "csv_cell",
                        "selector": cell.locator,
                        "selector_digest": selector_digest,
                        "retention": "original_bytes",
                        "display": "full",
                        "strength": "native_verified",
                    }
                )
                existing[selector_digest] = evidence_id
            observations.append(
                dict(
                    series_id=str(series[cell.series_key]),
                    period_key=cell.period,
                    evidence_id=str(evidence_id),
                    **cell.values(),
                )
            )
        writer.publish_reading(
            reading,
            {
                "evidence": evidence,
                "observations": observations,
                "input_manifest_sha": input_manifest_sha,
                "counters": batch.counters,
            },
        )
        return publication_result(db, batch, reading)


def pause_source(db, source_id):
    from psycopg.rows import tuple_row

    with db.cursor(row_factory=tuple_row) as cur:
        row = cur.execute(
            "SELECT home_url FROM raw.source WHERE id=%s", (source_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Unknown source")
        host = urlsplit(row[0]).hostname
        cur.execute(
            """INSERT INTO ops.host_budget(host_key,rate_per_min,burst,max_concurrent,tokens,paused_until,pause_reason)
            VALUES (%s,60,60,2,0,'infinity','SOURCE_SCHEMA_CHANGED')
            ON CONFLICT(host_key) DO UPDATE SET paused_until='infinity',pause_reason='SOURCE_SCHEMA_CHANGED' """,
            (host,),
        )


def parse_capture(
    db,
    store,
    *,
    source_id,
    fetch_id,
    dataset,
    actor_context,
    input_manifest_sha,
    run_id=None,
):
    sha = _scalar(
        db,
        "SELECT artifact_sha FROM raw.fetch WHERE id=%s AND source_id=%s",
        (fetch_id, source_id),
    )
    from railway_engine.storage.manifests import ManifestStore

    ManifestStore(db, store).verify(input_manifest_sha)
    try:
        with store.open(
            sha, {"purpose": "stats_parse", "actor_context": actor_context}
        ) as stream:
            batch = parse_bytes(stream.read(), dataset)
        return publish_batch(
            db,
            batch,
            source_id=source_id,
            fetch_id=fetch_id,
            run_id=run_id,
            input_manifest_sha=input_manifest_sha,
        )
    except SchemaDrift:
        pause_source(db, source_id)
        raise
