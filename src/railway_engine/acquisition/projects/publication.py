"""Source-owned assembly; T alone controls canonical publication and clocks."""

import hashlib
from collections import Counter

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.db.time import CanonicalWriter
from railway_engine.documents.publication.lineage import config_digest as lineage_digest

from .contracts import validate
from .portfolio import (
    PARSER_VERSION,
    digest,
    fiche_links,
    identity,
    parse_csv,
    rows,
    semantic_hash,
)


def register_source(db, key, publisher, kind, home_url=None):
    with db.cursor(row_factory=dict_row) as c:
        c.execute(
            "INSERT INTO raw.source(source_key,publisher_label,kind,home_url) VALUES (%s,%s,%s,%s) ON CONFLICT(source_key) DO NOTHING",
            (key, publisher, kind, home_url),
        )
        return str(
            c.execute(
                "SELECT id FROM raw.source WHERE source_key=%s", (key,)
            ).fetchone()["id"]
        )


def register_links(db, links):
    for link in links:
        db.execute(
            """INSERT INTO acq.link_ref(link_id,url,host,origin,found_in_artifact_sha,found_in_record_id,locator)
          VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(link_id) DO NOTHING""",
            (
                link["link_id"],
                link["url"],
                link["host"],
                link["origin"],
                link["found_in_artifact_sha"],
                link["found_in_record_id"],
                Jsonb(link["locator"]),
            ),
        )


def publish_csv(
    db,
    data,
    kind,
    sha,
    source_id,
    fetch_id,
    *,
    config_digest=None,
    run_id=None,
    parser_version=PARSER_VERSION,
    input_manifest_sha,
):
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("Artifact hash mismatch")
    semantic = semantic_hash(data, kind)
    count = sum(1 for _ in rows(data, kind))
    return publish_records(
        db,
        parse_csv(data, kind, sha, source_id, parser_version=parser_version),
        source_id=source_id,
        sha=sha,
        fetch_id=fetch_id,
        dataset_key="cinea:" + kind,
        semantic=semantic,
        source_rows=count,
        processor="acq.projects_parse@1",
        config_digest=config_digest
        or digest({"parser": "cinea_csv@" + parser_version, "kind": kind}),
        parser_version=parser_version,
        run_id=run_id,
        links=fiche_links(data, sha) if kind == "projects" else [],
        input_manifest_sha=input_manifest_sha,
    )


def publish_records(
    db,
    records,
    *,
    source_id,
    sha,
    fetch_id,
    dataset_key,
    semantic,
    source_rows,
    processor,
    config_digest,
    run_id=None,
    links=(),
    parser_version="1",
    input_manifest_sha,
):
    with db.transaction(), db.cursor(row_factory=dict_row) as c:
        c.execute("SELECT raw.manifest_write_lock()")
        # Lock entire source so shared native anchors across all three files never race.
        c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("projects:" + source_id,),
        )
        capture = c.execute(
            "SELECT * FROM raw.fetch WHERE id=%s AND source_id=%s AND artifact_sha=%s AND outcome<>'failed'",
            (fetch_id, source_id, sha),
        ).fetchone()
        if capture is None:
            raise ValueError("Registered capture required")
        writer = CanonicalWriter(db)
        ds = c.execute(
            "SELECT id FROM core.dataset WHERE source_id=%s AND publisher_code=%s AND release_lineage='1'",
            (source_id, dataset_key),
        ).fetchone()
        dataset = (
            str(ds["id"])
            if ds
            else str(
                writer.create_dataset(
                    {
                        "source_id": source_id,
                        "publisher_code": dataset_key,
                        "release_lineage": "1",
                        "title": dataset_key,
                        "domain": "registry",
                    }
                )
            )
        )
        # Every occurrence reaches the canonical writer. Semantic equality is
        # diagnostic only: changed bytes require their own locators and reading.
        edition = str(
            writer.register_edition(
                {
                    "dataset_id": dataset,
                    "edition_key": sha,
                    "first_fetch_id": fetch_id,
                    "captured_basis": "captured",
                    "scope": {},
                    "completeness": "partial",
                }
            )
        )
        reading = str(
            writer.start_reading(
                edition,
                processor,
                parser_version,
                lineage_digest(config_digest, input_manifest_sha),
                run_id=run_id,
            )
        )
        prior = c.execute(
            "SELECT status,counters FROM core.reading WHERE id=%s", (reading,)
        ).fetchone()
        if prior["status"] == "published":
            return {
                "dataset_id": dataset,
                "edition_id": edition,
                "reading_id": reading,
                "duplicate": True,
                "counters": prior["counters"],
            }
        if prior["status"] != "running":
            raise ValueError(
                "Terminal failed reading requires a new parser/config version"
            )
        evidence = {}
        entities = {
            str(r["id"])
            for r in c.execute(
                "SELECT id FROM entity.entity WHERE origin_source_id=%s", (source_id,)
            )
        }
        payload = []
        counts = Counter(source_rows=source_rows)
        for record in records:
            body = dict(record.payload)
            validate("schema/writers.schema.json#/$defs/" + record.table, body)
            validate("schema/locator.schema.json", record.locator)
            if record.table == "entity.entity" and body["id"] in entities:
                continue
            if record.table == "entity.entity":
                entities.add(body["id"])
            else:
                body["id"] = identity(reading, body["id"])
            selector_digest = digest(record.locator)
            eid = identity(sha, selector_digest)
            if eid not in evidence:
                existing = c.execute(
                    "SELECT id FROM raw.evidence WHERE artifact_sha=%s AND selector_digest=%s",
                    (sha, selector_digest),
                ).fetchone()
                evidence[eid] = (
                    None
                    if existing
                    else {
                        "id": eid,
                        "artifact_sha": sha,
                        "selector_type": record.locator["selector_type"],
                        "selector": record.locator,
                        "selector_digest": selector_digest,
                        "retention": "original_bytes",
                        "display": "full",
                        "strength": "native_verified",
                    }
                )
                if existing:
                    evidence[eid] = {"existing": str(existing["id"])}
            actual_eid = evidence[eid].get("existing", eid) if evidence[eid] else eid
            # Generated database column remains a wire projection only.
            body.pop("normalised_name", None)
            rid = body.pop("id")
            payload.append(
                {
                    "id": rid,
                    "kind": record.table.split(".")[1],
                    "lineage_key": record.natural_key,
                    "evidence_id": actual_eid,
                    "data": body,
                }
            )
            counts[record.table] += 1
        writer.publish_reading(
            reading,
            {
                "records": payload,
                "input_manifest_sha": input_manifest_sha,
                "evidence": [e for e in evidence.values() if e and "existing" not in e],
                "counters": dict(counts),
            },
        )
        register_links(db, links)
        return {
            "dataset_id": dataset,
            "edition_id": edition,
            "reading_id": reading,
            "duplicate": False,
            "counters": dict(counts),
        }
