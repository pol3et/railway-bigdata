"""One migration-owner transaction through the real T, R and H contracts."""

import io
import json
from uuid import NAMESPACE_URL, uuid5

from psycopg.types.json import Jsonb

from railway_engine.db.time import CanonicalWriter, encode_payload
from railway_engine.documents.publication.lineage import (
    input_manifest,
    input_entry,
    config_digest,
)
from railway_engine.storage.manifests import ManifestStore
from railway_engine.review import digest, validate

VERSION = "1"
PROCESSOR = "seed.import@1"


def import_seed(connection, storage, prepared, *, handoff=None):
    """Import only a fully verified PreparedImport in one transaction/savepoint.

    Requires the migration identity (SET ROLE data_owner), never a runtime writer.
    Storage and SQL share the transaction; R's orphan reconciliation handles SIGKILL.
    Call prepare again on rerun to revalidate inputs before receipt reuse.
    """

    def uid(key):
        return str(
            uuid5(NAMESPACE_URL, "railway:seed:" + prepared.manifest_sha + ":" + key)
        )

    def scalar(query, params=()):
        return connection.execute(query, params).fetchone()[0]

    def evidence(
        row, *, retention="original_bytes", strength="native_verified", quote=None
    ):
        selector = row["selector"]
        eid = uid("evidence:" + row["artifact_sha"] + ":" + digest(selector))
        return eid, {
            "id": eid,
            "artifact_sha": row["artifact_sha"],
            "selector_type": selector["selector_type"],
            "selector": selector,
            "selector_digest": digest(selector),
            "retention": retention,
            "display": "excerpt" if retention != "original_bytes" else "full",
            "strength": strength,
            "quote_exact": quote,
        }

    def record(kind, key, ev, data):
        return {
            "id": uid(key),
            "kind": kind,
            "lineage_key": key,
            "evidence_id": ev,
            "data": data,
        }

    with connection.transaction():
        connection.execute("SET LOCAL ROLE data_owner")
        prior = scalar("SELECT ops.seed_import_receipt(%s)", (prepared.manifest_sha,))
        if prior is not None:
            # An optional artifact cannot be silently added to a completed import.
            if handoff is not None and prior.get("handoff_sha") != handoff["sha256"]:
                raise ValueError("handoff differs from completed import")
            return prior
        writer = CanonicalWriter(connection)
        workspace = str(scalar("SELECT id FROM app.workspace WHERE slug='system'"))
        source_ids = {}
        definitions = [
            {
                "id": "legacy-seed",
                "publisher": "Frozen legacy development export",
                "url": "urn:railway:legacy-seed",
            }
        ] + prepared.sources
        for source in definitions:
            source_ids[source["id"]] = str(
                scalar(
                    """INSERT INTO raw.source(source_key,publisher_label,kind,home_url)
                VALUES (%s,%s,%s,%s) ON CONFLICT (source_key) DO NOTHING RETURNING id""",
                    (
                        "legacy:" + source["id"],
                        source["publisher"],
                        "legacy_output"
                        if source["id"] == "legacy-seed"
                        else "statistical"
                        if any(
                            r["source_key"] == source["id"]
                            for r in prepared.observations
                        )
                        else "registry"
                        if source["id"].startswith("ted-")
                        else "news",
                        source["url"],
                    ),
                )
                or scalar(
                    "SELECT id FROM raw.source WHERE source_key=%s",
                    ("legacy:" + source["id"],),
                )
            )
        connection.execute(
            """INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,
            timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
            VALUES (%s,'acq_writer','cpu','seed_import','admin',1,'{}',300,10,'manifest_sha','{}','{}','none',1,'none','{}',
            'railway_engine.seed_import:import_seed','tests/engine/I') ON CONFLICT DO NOTHING""",
            (PROCESSOR,),
        )
        for artifact in prepared.artifacts.values():
            stored = storage.put(
                io.BytesIO(artifact["bytes"]),
                {
                    "source_id": source_ids[artifact["source_key"]],
                    "artifact_class": artifact["artifact_class"],
                    "durability": artifact["durability"],
                    "retention_class": artifact["durability"],
                    "run_id": None,
                    "media_type": artifact["media_type"],
                },
            )
            from . import sha256

            if stored["sha256"] != sha256(artifact["bytes"]):
                raise ValueError("registered artifact hash mismatch")
        handoff_sha = None
        if handoff is not None:
            handoff_sha = storage.put(
                io.BytesIO(handoff["bytes"]),
                {
                    "source_id": source_ids["legacy-seed"],
                    "artifact_class": "legacy_export",
                    "durability": "unique_derived",
                    "retention_class": "unique_derived",
                    "run_id": None,
                    "media_type": "text/csv",
                },
            )["sha256"]
            if handoff_sha != handoff["sha256"]:
                raise ValueError("handoff hash mismatch")

        def inputs_for(source, version, data_sha):
            entries = [input_entry(data_sha, "data", "sha256:" + data_sha)]
            for sha in sorted(prepared.artifacts):
                if sha != data_sha:
                    entries.append(input_entry(sha, "attachment", "sha256:" + sha))
            body = input_manifest(
                entries,
                processor_key=PROCESSOR,
                processor_version=version,
                code_path=__file__,
                settings={
                    "seed_manifest_sha": prepared.manifest_sha,
                    "importer_version": VERSION,
                    "source_id": source,
                },
                pages=[],
                models=[],
                parents=[],
            )
            return ManifestStore(connection, storage).put(
                "input_manifest", body, source_id=source, run_id=None
            )

        mapping, accounting = {}, {r["legacy_id"]: dict(r) for r in prepared.accounting}
        for source in prepared.sources:
            key = source["id"]
            sid = source_ids[key]
            dataset = writer.create_dataset(
                {
                    "id": uid("dataset:" + key),
                    "source_id": sid,
                    "publisher_code": key,
                    "release_lineage": "legacy-seed/1",
                    "title": source["title"],
                    "domain": "stats"
                    if any(r["source_key"] == key for r in prepared.observations)
                    else "legacy",
                }
            )
            fetch = scalar(
                """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at,capture_precision)
                VALUES (%s,%s,%s,'{}','legacy_capture','legacy_capture','new_bytes',%s,%s,%s) RETURNING id""",
                (
                    sid,
                    prepared.manifest_sha,
                    source["url"],
                    source["artifact_sha"],
                    source["captured_at"],
                    "instant" if source.get("original_retrieved_at") else "day",
                ),
            )
            edition = writer.register_edition(
                {
                    "dataset_id": str(dataset),
                    "edition_key": prepared.manifest_sha + ":" + key,
                    "first_fetch_id": str(fetch),
                    "captured_basis": source["basis"],
                    "captured_at": source["captured_at"],
                    "scope": {},
                    "completeness": "partial",
                    "publisher_released_at": source.get("publisher_released_at"),
                    "publisher_released_precision": source.get(
                        "publisher_released_precision"
                    ),
                }
            )
            input_sha = inputs_for(sid, VERSION, source["artifact_sha"])
            reading = writer.start_reading(
                edition,
                PROCESSOR,
                VERSION,
                config_digest(prepared.manifest_sha, input_sha),
            )
            source_rows = [
                r
                for r in prepared.observations + prepared.money + prepared.documents
                if r["source_key"] == key
            ]
            rows = {"evidence": [], "records": [], "observations": [], "series": []}
            source_evidence = None
            for row in source_rows:
                is_doc = "old" in row
                retention = (
                    "transcription"
                    if row["basis"] == "inherited_unverified"
                    else "excerpt_only"
                    if is_doc
                    else "original_bytes"
                )
                ev, evrow = evidence(
                    row,
                    retention=retention,
                    strength="generated"
                    if row["basis"] == "inherited_unverified"
                    else "native_verified",
                    quote=row.get("old", {}).get("passage"),
                )
                row_ev = ev
                if not any(v["id"] == ev for v in rows["evidence"]):
                    rows["evidence"].append(evrow)
                source_evidence = source_evidence or row_ev
            anchor = uid("anchor:" + key)
            rows["records"].append(
                record(
                    "entity",
                    "anchor:" + key,
                    source_evidence,
                    {
                        "entity_type": "contract"
                        if prepared.money
                        and any(r["source_key"] == key for r in prepared.money)
                        else "document",
                        "origin_source_id": sid,
                        "native_namespace": "legacy_source",
                        "native_key": key,
                    },
                )
            )
            rows["records"].append(
                record(
                    "entity_name",
                    "name:" + key,
                    source_evidence,
                    {
                        "entity_id": anchor,
                        "name": source["title"],
                        "name_kind": "source_label",
                    },
                )
            )
            if any(r["source_key"] == key for r in prepared.money):
                rows["records"].append(
                    record(
                        "contract",
                        "contract:" + key,
                        source_evidence,
                        {
                            "entity_id": anchor,
                            "issuing_source_id": sid,
                            "buyer_scoped_key": "B0106-01",
                            "scope_text": "Exploratory Wolf 2–Padastertal works; not total project cost",
                        },
                    )
                )
            series = {}
            for row in source_rows:
                is_doc = "old" in row
                retention = (
                    "transcription"
                    if row["basis"] == "inherited_unverified"
                    else "excerpt_only"
                    if is_doc
                    else "original_bytes"
                )
                ev, _ = evidence(
                    row,
                    retention=retention,
                    strength="generated"
                    if row["basis"] == "inherited_unverified"
                    else "native_verified",
                    quote=row.get("old", {}).get("passage"),
                )
                for legacy in row["legacy_ids"]:
                    rows["records"].append(
                        record(
                            "entity_identifier",
                            "legacy:" + legacy,
                            ev,
                            {
                                "entity_id": anchor,
                                "scheme": "legacy_seed",
                                "namespace": key,
                                "value": legacy,
                                "assignment_status": "reported",
                            },
                        )
                    )
                if "balance_role" in row:
                    rkey = "money:" + row["balance_role"]
                    rows["records"].append(
                        record(
                            "money_flow",
                            rkey,
                            ev,
                            {
                                "context_id": anchor,
                                "contract_id": anchor,
                                "kind": "contract_value",
                                "amount": str(row["value"]),
                                "amount_raw": row["value_raw"],
                                "currency": row["currency"],
                                "currency_source": "publisher",
                                "price_basis": "unknown",
                                "vat_basis": "unknown",
                                "determination": "reported",
                                "balance_role": row["balance_role"],
                                "qualifiers": {
                                    "not_payment": True,
                                    "not_total_project_cost": True,
                                },
                            },
                        )
                    )
                    mapping.update({legacy: uid(rkey) for legacy in row["legacy_ids"]})
                elif not is_doc:
                    dims = {k: v for k, v in row["dimensions"].items() if k != "time"}
                    skey = (
                        key
                        + ":"
                        + json.dumps(dims, sort_keys=True, ensure_ascii=False)
                        + ":"
                        + row["unit"]
                    )
                    if skey not in series:
                        series[skey] = uid("series:" + skey)
                        rows["series"].append(
                            {
                                "id": series[skey],
                                "dataset_id": str(dataset),
                                "series_key": skey,
                                "dimensions": dims,
                                "unit_code": row["unit"],
                            }
                        )
                    rid = uid("observation:" + key + ":" + digest(row["selector"]))
                    rows["observations"].append(
                        {
                            "id": rid,
                            "series_id": series[skey],
                            "period_key": row["period"],
                            "evidence_id": ev,
                            "value_num": None
                            if row["value"] is None
                            else str(row["value"]),
                            "value_raw": row["value_raw"],
                            "value_status": None
                            if row["value"] is None
                            else "provisional"
                            if "p" in row["flags"]
                            else "estimated_publisher"
                            if "e" in row["flags"]
                            else "observed",
                            "missing_reason": row["missing_reason"],
                            "flags": row["flags"],
                            "cell_flags": ["break"] if "b" in row["flags"] else [],
                            "attributes": {
                                "legacy_metric": row["metric"],
                                "publisher": row["publisher"],
                            },
                        }
                    )
                    mapping.update({legacy: rid for legacy in row["legacy_ids"]})

                else:
                    old = row["old"]
                    document, passage = uid("document:" + key), uid("passage:" + key)
                    rows.setdefault("documents", []).append(
                        {
                            "id": document,
                            "edition_id": str(edition),
                            "artifact_sha": row["artifact_sha"],
                            "doc_type": "transcription"
                            if retention == "transcription"
                            else "web_excerpt",
                            "title": old["title"],
                            "issuer_label": source["publisher"],
                            "retention": retention,
                            "display": "excerpt",
                        }
                    )
                    rows.setdefault("parse_runs", []).append(
                        {
                            "pipeline_version": "legacy-excerpt/1",
                            "status": "published",
                            "policy": {"original_unavailable": True},
                        }
                    )
                    rows.setdefault("passages", []).append(
                        {
                            "id": passage,
                            "document_id": document,
                            "ordinal": 0,
                            "kind": "paragraph",
                            "text": old["passage"],
                            "strength": "generated"
                            if retention == "transcription"
                            else "native_verified",
                            "retention": retention,
                            "display": "excerpt",
                            "evidence_id": ev,
                        }
                    )
            # Document representations publish before a second fact reading (T's primary passage guard).
            if "documents" in rows:
                representations = {
                    k: rows.pop(k) for k in ("documents", "parse_runs", "passages")
                }
                representations["evidence"] = rows.pop("evidence")
                representations["input_manifest_sha"] = input_sha
                writer.publish_reading(reading, representations)
                from railway_engine.documents.publication.families import publish_rows

                for doc in representations["documents"]:
                    publish_rows(
                        connection,
                        storage,
                        doc["id"],
                        reading,
                        input_sha,
                        representations,
                        dict(
                            families=["passages"],
                            pages=None,
                            expected_manifest_sha=None,
                        ),
                    )
                input_sha = inputs_for(sid, VERSION + "-facts", source["artifact_sha"])
                reading = writer.start_reading(
                    edition,
                    PROCESSOR,
                    VERSION + "-facts",
                    config_digest(prepared.manifest_sha, input_sha),
                )
                for row in source_rows:
                    old = row["old"]
                    retention = (
                        "transcription"
                        if row["basis"] == "inherited_unverified"
                        else "excerpt_only"
                    )
                    ev, _ = evidence(
                        row,
                        retention=retention,
                        strength="generated"
                        if retention == "transcription"
                        else "native_verified",
                        quote=old["passage"],
                    )
                    rkey = "statement:" + old["id"]
                    role = {
                        "claim": "promise",
                        "event": "outcome",
                        "operator_report": "observation",
                        "media_attributed_claim": "forecast",
                        "condition": "condition",
                    }[old["role"]]
                    data = {
                        "subject_label": old.get("scope", old["title"]),
                        "property_code": "opening_date"
                        if old["metric"] == "opening"
                        else old["metric"],
                        "statement_role": role,
                        "qualifiers": {
                            "legacy_role": old["role"],
                            "uttered_date": old.get("date", source.get("published_at")),
                            "scope": old.get("scope"),
                            "conditions": old.get("conditions", []),
                            "notes": old.get("notes"),
                            "evidence_limit": "transcription"
                            if retention == "transcription"
                            else "excerpt evidence",
                        },
                        "unit": old["unit"],
                    }
                    value = old["value"]
                    if old["unit"] == "date":
                        data.update(value_type="date", value_date=value)
                    elif isinstance(value, (int,)) or old["unit"] == "passengers/day":
                        data.update(value_type="number", value_num=str(value))
                    else:
                        data.update(value_type="text", value_text=value)
                    rows["records"].append(record("statement", rkey, ev, data))
                    rows["records"].append(
                        record(
                            "claim",
                            "claim:" + old["id"],
                            ev,
                            {
                                "passage_id": uid("passage:" + key),
                                "speaker_label": old.get("issuer", source["publisher"]),
                                "modality": "promise"
                                if role == "promise"
                                else "forecast"
                                if role in {"forecast", "condition"}
                                else "assertion",
                                "polarity": "positive",
                                "quote_exact": old["passage"],
                                "quote_verified": True,
                                "condition_text": "; ".join(old.get("conditions", []))
                                or None,
                                "statement_id": uid(rkey),
                            },
                        )
                    )
                    mapping[old["id"]] = uid(rkey)
            # Empty observation groups are omitted on inference/document reads.
            rows["input_manifest_sha"] = input_sha
            writer.publish_reading(reading, {k: v for k, v in rows.items() if v})
            if any(r["kind"] == "claim" for r in rows["records"]):
                from railway_engine.documents.publication.families import publish_rows

                document = uid("document:" + key)
                parent = scalar(
                    "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
                    (document,),
                )
                publish_rows(
                    connection,
                    storage,
                    document,
                    reading,
                    input_sha,
                    rows,
                    dict(families=["claims"], pages=None, expected_manifest_sha=parent),
                )

        seed_ev_row = {
            "artifact_sha": prepared.manifest_sha,
            "selector": {"selector_type": "json_pointer", "pointer": ""},
        }
        seed_ev, ev = evidence(
            seed_ev_row, retention="transcription", strength="generated"
        )
        input_sha = inputs_for(
            source_ids["legacy-seed"], VERSION, prepared.manifest_sha
        )
        inference = writer.start_reading(
            None,
            PROCESSOR,
            VERSION,
            config_digest(prepared.manifest_sha, input_sha),
            role="inference",
        )
        assertions = []
        for index, relation in enumerate(prepared.relations):
            assertions.append(
                record(
                    "assertion",
                    "relation:" + str(index),
                    seed_ev,
                    {
                        "subject_id": mapping[relation["subject"]],
                        "object_id": mapping[relation["object"]],
                        "predicate": "about",
                        "basis": "inferred",
                        "method": "legacy_rule",
                        "method_ref": json.dumps(relation, sort_keys=True),
                        "score": None,
                    },
                )
            )
        writer.publish_reading(
            inference,
            {"evidence": [ev], "records": assertions, "input_manifest_sha": input_sha},
        )
        proposer = str(
            scalar("""INSERT INTO review.proposer_version(proposer_key,version,method,code_ref,status)
            VALUES ('legacy_rule',1,'rule','frozen prototype/evidence.py relations','shadow') ON CONFLICT DO NOTHING RETURNING id""")
            or scalar(
                "SELECT id FROM review.proposer_version WHERE proposer_key='legacy_rule' AND version=1"
            )
        )
        # H's generic registry supports this link kind, but its interactive demand writer
        # accepts only contract/funding links. Migration-only imports create pending items.
        legacy_rows = {row["id"]: row for row in prepared.seed["records"]}
        relation_receipts = []
        for assertion, relation in zip(assertions, prepared.relations):
            payload = {
                "kind": "pairs",
                "data": {
                    "subject_id": assertion["data"]["subject_id"],
                    "object_id": assertion["data"]["object_id"],
                    "predicate": "about",
                    "subject_label": legacy_rows[relation["subject"]]["title"],
                    "object_label": legacy_rows[relation["object"]]["title"],
                    "evidence_ids": [seed_ev],
                },
            }
            validate("review-bundle", payload, "#/$defs/Payload")
            pdigest = digest(payload)
            item = scalar(
                """INSERT INTO review.item(kind,subject_record_id,subject_refs,workspace_id,payload,payload_sha256,origin)
                VALUES ('match.passage_about_project',%s,%s,%s,%s,%s,'owner') RETURNING id""",
                (
                    assertion["id"],
                    Jsonb({"legacy_relation": relation}),
                    workspace,
                    Jsonb(payload),
                    pdigest,
                ),
            )
            connection.execute(
                """INSERT INTO review.proposal(item_id,proposer_version_id,label,raw_score,probability,features,reason_code,output_valid,input_sha256)
                VALUES (%s,%s,'about',NULL,NULL,%s,'legacy_rule',true,%s)""",
                (
                    item,
                    proposer,
                    Jsonb({"legacy_relation": relation}),
                    pdigest,
                ),
            )
            relation_receipts.append(
                dict(relation, assertion_id=assertion["id"], item_id=str(item))
            )
        for legacy, rid in mapping.items():
            accounting[legacy]["record_id"] = rid
            accounting[legacy]["identifier_id"] = uid("legacy:" + legacy)
        receipt = {
            "manifest_sha": prepared.manifest_sha,
            "importer_version": VERSION,
            "workspace_id": workspace,
            "accounting": list(accounting.values()),
            "observation_count": len(prepared.observations),
            "relation_count": len(assertions),
            "relations": relation_receipts,
            "handoff_sha": handoff_sha,
        }
        return scalar(
            "SELECT ops.seed_import_finish(%s,%s)",
            (prepared.manifest_sha, Jsonb(encode_payload(receipt))),
        )
