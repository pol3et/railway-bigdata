"""Caller-owned T transactions: HTML representations and cumulative claim readings."""

import hashlib
from copy import deepcopy
from datetime import UTC, datetime
from io import BytesIO
from time import perf_counter

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.db.time import CanonicalWriter
from railway_engine.storage.manifests import ManifestStore
from railway_engine.documents.publication.lineage import (
    require_inputs,
    config_digest as lineage_digest,
)
from railway_engine.documents.publication.families import publish_rows, FamilyPublisher
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json, stable_id

from .claims import normalize, parse_date
from .html import MAX_WARC, VERSION, read_warc
from .preparation import parse_result


def digest(value):
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _one(db, query, params=()):
    with db.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)
        return cur.fetchone()


def ensure_current_primary(db, reading_id):
    row = _one(
        db,
        """SELECT r.id FROM core.reading r WHERE r.id=%s AND r.status='published' AND r.role='primary'
        AND NOT EXISTS (SELECT 1 FROM core.reading newer WHERE newer.edition_id=r.edition_id
            AND newer.processor_key=r.processor_key AND newer.status='published' AND newer.role='primary'
            AND (newer.published_at,newer.id)>(r.published_at,r.id))""",
        (reading_id,),
    )
    if not row:
        raise ValueError("claims_require_current_primary_text")


def _begin(db):
    if db.info.transaction_status == TransactionStatus.IDLE:
        db.execute("BEGIN")


def _store(storage, value, source, sha, run):
    return storage.put(
        BytesIO(canonical_json(value)),
        {
            "source_id": str(source),
            "artifact_class": "parse_output",
            "durability": "regenerable",
            "retention_class": "regenerable",
            "source_artifact_sha": sha,
            "run_id": run,
            "media_type": "application/json",
        },
    )


def document_model(article, handoff, run_id, reading_id):
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    tables = []
    blocks = deepcopy(article["blocks"])
    for i, table in enumerate(article["tables"]):
        table_id = f"t{i}"
        members = [
            b
            for b in blocks
            if b["regions"][0]["xpath"].startswith(table["xpath"] + "/")
        ]
        if not members:
            continue
        anchor = members[0]
        anchor["table_id"] = table_id
        cells = []
        for cell in table["cells"]:
            text = cell["text_raw"]
            if len(text) > 2000:
                raise ValueError("html_cell_size_limit")
            cells.append(
                dict(
                    **cell,
                    text_norm=normalize(text),
                    bbox=None,
                    bbox_norm=None,
                    row_path=[],
                    col_path=[],
                    value_kind="text" if text else "empty",
                    value_num=None,
                    unit=None,
                    scale=None,
                    unit_source="unknown",
                    symbol_raw=None,
                    missing_reason=None,
                    publisher_status=None,
                    locale=article["metadata"]["language"],
                    footnote_refs=[],
                    source="native",
                    strength="native_verified",
                    flags=[],
                )
            )
        tables.append(
            {
                "table_id": table_id,
                "block_id": anchor["block_id"],
                "title": anchor["text"] if anchor["kind"] == "caption" else None,
                "pages": [],
                "cells": cells,
                "checks": [
                    {
                        "code": "numeric_normalization",
                        "status": "not_run",
                        "detail": "DOM text only; Q owns table numeric normalization.",
                    }
                ],
                "unit_source": None,
            }
        )
    source = {
        key: handoff[key]
        for key in (
            "artifact_sha256",
            "media_type",
            "source_url",
            "captured_at",
            "rights_case",
        )
    }
    source.update(retention="original_bytes", display="excerpt")
    result = {
        "schema_version": "doc-model/1",
        "document_key": handoff["artifact_sha256"],
        "source": source,
        "parse": {
            "parse_run_id": reading_id,
            "job_id": run_id,
            "pipeline_version": VERSION,
            "started_at": now,
            "finished_at": now,
            "status": "text_ready" if blocks else "complete_with_flags",
            "reader_plan": [],
        },
        "languages": [{"lang": article["metadata"]["language"], "share": 1}],
        "pages": [],
        "blocks": blocks,
        "tables": tables,
        "figures": [],
    }
    return validate("doc-model", result)


class NewsPublisher:
    def __init__(self, connection, storage, *, read_connection=None):
        self.db, self.storage = connection, storage
        self.reader = read_connection or connection

    def publish(
        self,
        handoff,
        edition_id,
        run_id,
        *,
        input_manifest,
        family_update,
        reading_context=None,
        prepared=None,
    ):
        validate("handoff", handoff)
        require_inputs(input_manifest, [(handoff["artifact_sha256"], "data")])
        validate("publication", family_update, "FamilyUpdate")
        if handoff["media_type"] != "application/warc":
            raise ValueError("news_requires_warc")
        if handoff["retention"] != "original_bytes" or handoff["display"] != "excerpt":
            raise ValueError("F19_requires_full_retention_excerpt_display")
        sha = handoff["artifact_sha256"]
        if prepared is None:
            started = perf_counter()
            with self.storage.open(
                sha, {"purpose": "parse", "actor_context": handoff["context"]}
            ) as stream:
                data = stream.read(MAX_WARC + 1)
            article = read_warc(data, handoff["source_url"], expected_sha=sha)
            seconds = perf_counter() - started
        else:
            # Parsing happens before J's publication fence; do not decode twice.
            validate("doc-model", prepared.model)
            article, seconds = prepared.article, prepared.seconds
            if (article["artifact_sha"] != sha
                    or article["source_url"] != handoff["source_url"]
                    or prepared.model["source"] != {
                        key: handoff[key] for key in prepared.model["source"]
                    }
                    or prepared.model["parse"]["job_id"] != run_id):
                raise ValueError("prepared_news_handoff_mismatch")
        config = digest(
            {
                "pipeline": VERSION,
                "source": handoff["source_url"],
                "policy": "F19",
                "language": handoff["language_hint"],
            }
        )
        processor = "doc.parse@1"
        version = "1"
        role = "primary"
        if reading_context:
            processor = reading_context["processor_key"]
            version = reading_context["processor_version"]
            role = reading_context["role"]
            config = digest(
                {"html": config, "context": reading_context["config_digest"],
                 "job_result_adapter": "parse-result/1"}
            )
            if processor not in (
                "doc.parse@1",
                "doc.parse_on_request@1",
                "doc.parse_on_request@2",
            ) or role not in ("primary", "shadow"):
                raise ValueError("html_reading_context")
        _begin(self.db)
        with self.db.transaction():
            self.db.execute("SELECT raw.manifest_write_lock()")
            self.db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("news:" + edition_id,),
            )
            edition = _one(
                self.reader,
                "SELECT e.*,f.artifact_sha,f.source_id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE e.id=%s",
                (edition_id,),
            )
            if (
                not edition
                or edition["artifact_sha"] != sha
                or edition["captured_at"]
                != datetime.fromisoformat(handoff["captured_at"])
            ):
                raise ValueError("edition_capture_mismatch")
            input_sha = ManifestStore(self.db, self.storage).put(
                "input_manifest",
                input_manifest,
                source_id=edition["source_id"],
                run_id=run_id,
            )
            config = lineage_digest(config, input_sha)
            previous = _one(
                self.reader,
                "SELECT counters FROM core.reading WHERE edition_id=%s AND processor_key=%s AND config_digest=%s AND role=%s AND status='published'",
                (edition_id, processor, config, role),
            )
            if previous:
                return previous["counters"]["news_result"]
            writer = CanonicalWriter(self.db)
            reading = str(
                writer.start_reading(
                    edition_id, processor, version, config, run_id=run_id, role=role
                )
            )
            model = (deepcopy(prepared.model) if prepared is not None
                     else document_model(article, handoff, run_id, reading))
            model["parse"]["parse_run_id"] = reading
            artifact = _store(self.storage, model, edition["source_id"], sha, run_id)
            existing = _one(
                self.reader,
                "SELECT id,retention,display FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
                (edition_id, sha),
            )
            if existing and (existing["retention"], existing["display"]) != (
                "original_bytes",
                "excerpt",
            ):
                raise ValueError("document_policy_mismatch")
            document = (
                str(existing["id"])
                if existing
                else stable_id("document", edition_id, sha)
            )
            rows = {
                "evidence": [],
                "documents": [],
                "parse_runs": [],
                "passages": [],
                "tables": [],
            }
            metadata = article["metadata"]
            issued = None
            precision = None
            if metadata["published_raw"]:
                try:
                    parsed = parse_date(
                        metadata["published_raw"][:10], metadata["language"]
                    )
                    issued = f"[{parsed['start']},{parsed['end']})"
                    precision = parsed["precision"]
                except ValueError:
                    pass
            if not existing:
                rows["documents"] = [
                    {
                        "id": document,
                        "edition_id": edition_id,
                        "artifact_sha": sha,
                        "doc_type": "news_article",
                        "title": metadata["title"],
                        "issued_period": issued,
                        "date_precision": precision,
                        "languages": [metadata["language"]],
                        "retention": "original_bytes",
                        "display": "excerpt",
                        "rights_case": "keep_full_show_excerpt_link",
                    }
                ]
            rows["parse_runs"] = [
                {
                    "pipeline_version": VERSION,
                    "policy": {"news": "F19"},
                    "reader_plan": {"metadata": metadata},
                    "status": model["parse"]["status"],
                    "counts": {
                        "blocks": len(model["blocks"]),
                        "tables": len(model["tables"]),
                    },
                    "instruction_like_text": any(
                        "instruction_like" in b["flags"] for b in model["blocks"]
                    ),
                    "parse_output_sha": artifact["sha256"],
                }
            ]
            passage_ids = []
            for b in model["blocks"]:
                region = b["regions"][0]
                selector = {
                    "selector_type": "xpath",
                    "path": region["xpath"],
                    "namespaces": {},
                    "attribute": None,
                    "quote": region["quote"],
                }
                validate("locator", selector)
                key = digest(selector)
                existing_evidence = _one(
                    self.reader,
                    "SELECT id,retention,display,strength FROM raw.evidence WHERE artifact_sha=%s AND selector_digest=%s",
                    (sha, key),
                )
                eid = (
                    str(existing_evidence["id"])
                    if existing_evidence
                    else stable_id("evidence", sha, key)
                )
                if existing_evidence and tuple(
                    existing_evidence[k] for k in ("retention", "display", "strength")
                ) != ("original_bytes", "excerpt", "native_verified"):
                    raise ValueError("evidence_policy_mismatch")
                if not existing_evidence:
                    rows["evidence"].append(
                        {
                            "id": eid,
                            "artifact_sha": sha,
                            "selector_type": "xpath",
                            "selector": selector,
                            "selector_digest": key,
                            "quote_exact": b["text"],
                            "original_locator": {
                                "source_url": handoff["source_url"],
                                "regions": b["regions"],
                            },
                            "retention": "original_bytes",
                            "display": "excerpt",
                            "strength": "native_verified",
                            "created_by_run_id": run_id,
                        }
                    )
                pid = stable_id(reading, b["block_id"])
                passage_ids.append(pid)
                rows["passages"].append(
                    {
                        "id": pid,
                        "document_id": document,
                        "ordinal": b["order"],
                        "kind": b["kind"],
                        "text": b["text"],
                        "heading_path": b["heading_path"],
                        "char_start": b["char_span"]["start"],
                        "char_end": b["char_span"]["end"],
                        "language": b["lang"],
                        "strength": b["strength"],
                        "flags": b["flags"],
                        "retention": "original_bytes",
                        "display": "excerpt",
                        "evidence_id": eid,
                    }
                )
            for table in model["tables"]:
                rows["tables"].append(
                    {
                        "id": stable_id(reading, table["table_id"]),
                        "table_key": table["table_id"],
                        "document_id": document,
                        "passage_id": stable_id(reading, table["block_id"]),
                        "pages": [],
                        "title": table["title"],
                        "checks": {"checks": table["checks"]},
                    }
                )
            result = {
                "parse_run_id": reading,
                "doc_model_sha256": artifact["sha256"],
                "passage_ids": passage_ids,
                "source_url": handoff["source_url"],
                "status": "text_ready" if passage_ids else "complete_with_flags",
                "parse_result": parse_result(model, artifact["sha256"], seconds),
            }
            rows["counters"] = {"news_result": result}
            rows["input_manifest_sha"] = input_sha
            # T owns validation; ParseResult telemetry remains JSON numeric data.
            self.db.execute("SELECT core.publish_reading(%s,%s)", (reading, Jsonb(rows)))
            if role == "primary":
                publish_rows(
                    self.db,
                    self.storage,
                    document,
                    reading,
                    input_sha,
                    rows,
                    family_update,
                )
            return result


class ClaimPublisher:
    def __init__(self, connection, storage, *, read_connection=None):
        self.db, self.storage = connection, storage
        self.reader = read_connection or connection

    def publish(
        self, inputs, payload, report, run_id, *, input_manifest, family_update
    ):
        require_inputs(input_manifest, [(inputs["artifact_sha"], "data")])
        validate("publication", family_update, "FamilyUpdate")
        ensure_current_primary(self.reader, payload["reading_id"])
        edition = inputs["edition_id"]
        batch = digest(payload)
        _begin(self.db)
        with self.db.transaction():
            self.db.execute("SELECT raw.manifest_write_lock()")
            input_sha = ManifestStore(self.db, self.storage).put(
                "input_manifest",
                input_manifest,
                source_id=inputs["source_id"],
                run_id=run_id,
            )
            self.db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("news-claims:" + edition,),
            )
            prior = _one(
                self.reader,
                "SELECT counters,input_manifest_sha FROM core.reading WHERE edition_id=%s AND processor_key='doc.claim_extract@1' AND role='primary' AND status='published' ORDER BY published_at DESC,id DESC LIMIT 1",
                (edition,),
            )
            if prior and prior["input_manifest_sha"]:
                input_manifest = deepcopy(input_manifest)
                input_manifest["parent_manifests"] = sorted(
                    set(
                        input_manifest["parent_manifests"]
                        + [prior["input_manifest_sha"]]
                    )
                )
                input_sha = ManifestStore(self.db, self.storage).put(
                    "input_manifest",
                    input_manifest,
                    source_id=inputs["source_id"],
                    run_id=run_id,
                )
            counters = prior["counters"] if prior else {}
            if (
                counters.get("source_reading") != payload["reading_id"]
                or counters.get("model") != payload["model"]
                or counters.get("prompt_version") != payload["prompt_version"]
            ):
                counters = {}
            if batch in counters.get("batch_results", {}):
                return counters["batch_results"][batch]
            batches = deepcopy(counters.get("batches", {}))
            batches[batch] = report
            writer = CanonicalWriter(self.db)
            reading = str(
                writer.start_reading(
                    edition,
                    "doc.claim_extract@1",
                    "1",
                    lineage_digest(
                        digest(
                            {
                                "batches": sorted(batches),
                                "source": payload["reading_id"],
                                "version": "claims/1",
                            }
                        ),
                        input_sha,
                    ),
                    run_id=run_id,
                )
            )
            records = []
            ids = []
            seen = set()
            passages = {}
            with self.reader.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT p.*,d.artifact_sha FROM doc.passage p JOIN doc.document d ON d.id=p.document_id WHERE p.reading_id=%s",
                    (payload["reading_id"],),
                )
                for p in cur.fetchall():
                    passages[str(p["id"])] = p
            for item in batches.values():
                for checked in item["checks"]:
                    if checked["verification"] == "rejected":
                        continue
                    value = checked["extraction"]
                    pid = stable_id(payload["reading_id"], value["block_id"])
                    passage = passages.get(pid)
                    if (
                        not passage
                        or checked["quote_exact"] not in passage["text"]
                        or checked["strength"] != passage["strength"]
                    ):
                        raise ValueError("claim_source_mismatch")
                    key = digest(
                        {
                            "passage": pid,
                            "extraction": value,
                            "quote": checked["quote_exact"],
                        }
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    evidence = str(passage["evidence_id"])
                    sid = stable_id(reading, key, "statement")
                    cid = stable_id(reading, key, "claim")
                    good = checked["verification"] == "quote_verified"
                    qualifiers = {
                        "extraction": value,
                        "verification": checked["verification"],
                        "issues": checked["issues"],
                        "strength": passage["strength"],
                        "retention": passage["retention"],
                        "display": passage["display"],
                        "condition_text": checked["condition_text"],
                        "verdict_eligible": checked["verdict_eligible"],
                        "source_page": checked.get("source_page"),
                    }
                    statement = {
                        "subject_label": value["subject_text"],
                        "property_code": value["property"],
                        "statement_role": "promise"
                        if value["kind"] in ("plan", "promise")
                        else "outcome"
                        if value["determination"] == "actual"
                        else "forecast"
                        if value["kind"] == "forecast"
                        else "observation",
                        "qualifiers": qualifiers,
                        "unit": value["unit"],
                    }
                    if good and value["date_interval"]:
                        statement.update(
                            value_type="date",
                            value_date=value["date_interval"]["start"],
                        )
                        qualifiers["date_interval"] = value["date_interval"]
                    elif good and value["value"] is not None:
                        statement.update(value_type="number", value_num=value["value"])
                    else:
                        statement.update(
                            value_type="text", value_text=checked["quote_exact"]
                        )

                    def record(kind, rid, data, *, key=key, evidence=evidence):
                        records.append(
                            {
                                "id": rid,
                                "kind": kind,
                                "lineage_key": "claim:" + key + ":" + kind,
                                "evidence_id": evidence,
                                "data": data,
                            }
                        )
                        ids.append(rid)

                    # Money rows use only actual price-kind words, never infer a payment.
                    money_kind = {
                        "budget": "budget",
                        "contract_value": "contract_value",
                    }.get(value["property"])
                    if (
                        good
                        and money_kind
                        and value["currency"]
                        and value["value"] is not None
                    ):
                        mid = stable_id(reading, key, "money")
                        record(
                            "money_flow",
                            mid,
                            {
                                "context_label": value["subject_text"],
                                "kind": money_kind,
                                "amount": value["value"],
                                "amount_raw": value["value_raw"],
                                "currency": value["currency"],
                                "currency_source": "quoted",
                                "price_basis": "unknown",
                                "vat_basis": "unknown",
                                "determination": value["determination"],
                                "balance_role": "unspecified",
                                "qualifiers": qualifiers,
                            },
                        )
                        statement.pop("value_num", None)
                        statement.update(value_type="reference", value_ref=mid)
                    record("statement", sid, statement)
                    record(
                        "claim",
                        cid,
                        {
                            "passage_id": pid,
                            "speaker_label": value["speaker_text"],
                            "modality": {
                                "finding": "assertion",
                                "report_of_fact": "assertion",
                            }.get(value["kind"], value["kind"]),
                            "polarity": "positive"
                            if value["polarity"] == "affirm"
                            else "negative",
                            "quote_exact": checked["quote_exact"],
                            "quote_prefix": checked["quote_prefix"],
                            "quote_suffix": checked["quote_suffix"],
                            "condition_text": checked["condition_text"],
                            "statement_id": sid,
                            "quote_verified": good,
                        },
                    )
            artifact = _store(
                self.storage,
                report,
                inputs["source_id"],
                inputs["artifact_sha"],
                run_id,
            )
            result = {
                "artifact_sha": artifact["sha256"],
                "byte_count": artifact["byte_count"],
                "record_count": len(records),
                "upstream_version": payload["prompt_version"],
                "reading_id": reading,
                "output_ids": ids,
                "counters": report["counters"],
                "failures": report["failures"],
            }
            batch_results = deepcopy(counters.get("batch_results", {}))
            batch_results[batch] = result
            writer.publish_reading(
                reading,
                {
                    "records": records,
                    "input_manifest_sha": input_sha,
                    "counters": {
                        "source_reading": payload["reading_id"],
                        "model": payload["model"],
                        "prompt_version": payload["prompt_version"],
                        "batches": batches,
                        "batch_results": batch_results,
                    },
                },
            )
            # T now holds the dataset lock through commit. A concurrent parse
            # cannot publish between this freshness check and the atomic result.
            ensure_current_primary(self.reader, payload["reading_id"])
            document = _one(
                self.reader,
                "SELECT document_id FROM doc.passage WHERE reading_id=%s LIMIT 1",
                (payload["reading_id"],),
            )
            if not document:
                raise ValueError("Claim source document unavailable")
            publish_rows(
                self.db,
                self.storage,
                document["document_id"],
                reading,
                input_sha,
                {"records": records},
                family_update,
            )
            return result
