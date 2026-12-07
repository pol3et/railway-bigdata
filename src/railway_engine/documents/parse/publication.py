"""Atomic document publication through T's writer, with R's hash store.

The caller owns the transaction. Files may precede its commit; R reconciles
unreferenced files. No partial canonical reading or passage survives rollback.
"""

import hashlib
import io
import json
import unicodedata
from copy import deepcopy
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.db.time import CanonicalWriter

from .contracts import validate


def canonical_json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def stable_id(*parts):
    return str(uuid5(NAMESPACE_URL, ":".join(map(str, parts))))


def _duration(draft):
    value = draft["parse"]
    return max(
        0,
        (
            datetime.fromisoformat(value["finished_at"])
            - datetime.fromisoformat(value["started_at"])
        ).total_seconds(),
    )


class DocumentPublisher:
    def __init__(
        self,
        connection,
        storage,
        *,
        read_connection=None,
        policy=None,
        doc_type="report",
    ):
        self.connection, self.storage = connection, storage
        if doc_type not in {"report", "audit_report", "procurement_notice"}:
            raise ValueError("unsupported PDF document type")
        self.doc_type = doc_type
        # Deployments bind an explicit admin_ro metadata connection; no hidden
        # elevated login or permissive grants are created by this component.
        self.read_connection = read_connection or connection
        self.policy = policy or {
            "mode": "batch",
            "max_rung": "R3",
            "vision_token_budget": 0,
            "deadline_s": 120,
        }

    def _read(self, query, params=()):
        with self.read_connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()

    def _validate_publication(self, request):
        validate("internal-ports", request, "PublishDocumentRequest")

    def publish_document(
        self,
        draft,
        images,
        normalized_tables,
        reading_context,
        *,
        input_manifest,
        family_update,
    ):
        from railway_engine.documents.publication.lineage import (
            config_digest,
            require_inputs,
        )
        from railway_engine.documents.publication.families import publish_rows
        from railway_engine.storage.manifests import ManifestStore

        require_inputs(
            input_manifest,
            [(draft["document_key"], "data")]
            + [
                (p[k], "page_image")
                for p in images["pages"]
                for k in ("image_sha_thumb", "image_sha_view")
            ],
        )
        validate("publication", family_update, "FamilyUpdate")
        reading_context = deepcopy(reading_context)
        self._validate_publication(
            {
                "draft": draft,
                "images": images,
                "normalized_tables": normalized_tables,
                "reading_context": reading_context,
                "input_manifest": input_manifest,
                "family_update": family_update,
            },
        )
        sha = draft["document_key"]
        if images["artifact_sha"] != sha or draft["source"]["artifact_sha256"] != sha:
            raise ValueError("image/source artifact mismatch")
        if reading_context["role"] not in {"primary", "shadow"}:
            raise ValueError(
                "document representations require primary or shadow reading"
            )
        from psycopg.pq import TransactionStatus

        if self.connection.info.transaction_status == TransactionStatus.IDLE:
            self.connection.execute("BEGIN")
        with self.connection.transaction():
            self.connection.execute("SELECT raw.manifest_write_lock()")
            # Serializes evidence identities even across editions/processors.
            self.connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("doc-evidence:" + sha,),
            )
            edition = self._read(
                "SELECT e.*,f.artifact_sha,f.source_id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE e.id=%s",
                (reading_context["edition_id"],),
            )
            if not edition or edition["artifact_sha"] != sha:
                raise ValueError("edition artifact mismatch")
            if edition["captured_at"] != datetime.fromisoformat(
                draft["source"]["captured_at"]
            ):
                raise ValueError("capture time differs from stored edition")
            # A historical cached success without readable text is still a
            # refusal. Do not assign today's recipe or rewrite its terminal row.
            legacy = self._read(
                "SELECT r.counters FROM core.reading r WHERE edition_id=%s "
                "AND processor_key=%s AND processor_version=%s AND config_digest=%s AND role=%s "
                "AND input_manifest_sha IS NULL AND status='published' AND counters ? 'parse_result' "
                "AND NOT EXISTS(SELECT FROM doc.passage p WHERE p.reading_id=r.id AND p.text ~ '[^[:space:]]')",
                tuple(
                    reading_context[k]
                    for k in (
                        "edition_id",
                        "processor_key",
                        "processor_version",
                        "config_digest",
                        "role",
                    )
                ),
            )
            if legacy:
                cached = deepcopy(legacy["counters"]["parse_result"])
                cached["status"] = "failed"
                cached["flags"] = sorted(set(cached["flags"]) | {"NO_READABLE_TEXT"})
                return validate("doc-model", cached, "ParseResult")
            input_sha = ManifestStore(self.connection, self.storage).put(
                "input_manifest",
                input_manifest,
                source_id=edition["source_id"],
                run_id=draft["parse"]["job_id"],
            )
            reading_context["config_digest"] = config_digest(
                reading_context["config_digest"], input_sha
            )
            existing = self._read(
                "SELECT r.id,r.status,r.counters FROM core.reading r WHERE edition_id=%s AND processor_key=%s AND processor_version=%s AND config_digest=%s AND role=%s",
                tuple(
                    reading_context[k]
                    for k in (
                        "edition_id",
                        "processor_key",
                        "processor_version",
                        "config_digest",
                        "role",
                    )
                ),
            )
            if (
                existing
                and existing["status"] in ("published", "failed")
                and "parse_result" in existing["counters"]
            ):
                cached = deepcopy(existing["counters"]["parse_result"])
                if (
                    existing["status"] == "published"
                    and not self._read(
                        "SELECT EXISTS(SELECT FROM doc.passage WHERE reading_id=%s AND text ~ '[^[:space:]]') AS readable",
                        (existing["id"],),
                    )["readable"]
                ):
                    # Correct the response, preserving terminal historical rows.
                    cached["status"] = "failed"
                    cached["flags"] = sorted(
                        set(cached["flags"]) | {"NO_READABLE_TEXT"}
                    )
                return validate("doc-model", cached, "ParseResult")
            if existing and existing["status"] != "running":
                raise ValueError("terminal reading cannot be reopened")
            writer = CanonicalWriter(self.connection)
            reading = writer.start_reading(
                reading_context["edition_id"],
                reading_context["processor_key"],
                reading_context["processor_version"],
                reading_context["config_digest"],
                role=reading_context["role"],
                run_id=draft["parse"]["job_id"],
            )
            model = deepcopy(draft)
            model["parse"]["parse_run_id"] = str(reading)
            self._merge_images(model, images)
            self._merge_tables(model, normalized_tables)
            validate("doc-model", model)
            raw = canonical_json(model)
            artifact = self.storage.put(
                io.BytesIO(raw),
                {
                    "source_id": str(edition["source_id"]),
                    "artifact_class": "parse_output",
                    "durability": "regenerable",
                    "retention_class": "regenerable",
                    "source_artifact_sha": sha,
                    "run_id": draft["parse"]["job_id"],
                    "media_type": "application/json",
                },
            )
            if artifact["sha256"] != hashlib.sha256(raw).hexdigest():
                raise ValueError("stored model hash mismatch")
            result = {
                "parse_run_id": str(reading),
                "status": "text_ready"
                if any(p["text_available"] for p in model["pages"])
                else "complete_with_flags",
                "doc_model_sha256": artifact["sha256"],
                "page_status": [
                    {"page_no": p["page_no"], "status": p["status"]}
                    for p in model["pages"]
                ],
                "counts": {
                    name: len(model[name]) for name in ("blocks", "tables", "figures")
                },
                "text_unavailable_pages": [
                    p["page_no"] for p in model["pages"] if not p["text_available"]
                ],
                "instruction_like_text": sum(
                    "instruction_like" in b["flags"] for b in model["blocks"]
                ),
                "cost": {
                    "model_calls": 0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "est_usd": "0",
                    "seconds": _duration(model),
                    "ledger_call_ids": [],
                },
                "flags": sorted(
                    {e for p in model["pages"] for e in p["route"]["escalations"]}
                ),
            }
            validate("doc-model", result, "ParseResult")
            rows = self._rows(
                model,
                images,
                reading_context,
                result,
                normalized_tables["evidence_selectors"],
                draft["parse"]["parse_run_id"],
            )
            # Derive readiness from rows being published, never page-level hints.
            if not any(passage["text"].strip() for passage in rows["passages"]):
                result["status"] = "failed"
                result["flags"] = sorted(set(result["flags"]) | {"NO_READABLE_TEXT"})
                validate("doc-model", result, "ParseResult")
                self.connection.execute(
                    "SELECT core.finish_reading(%s,'failed',%s)",
                    (
                        reading,
                        Jsonb(
                            {
                                "parse_result": result,
                                "reason": "NO_READABLE_TEXT",
                                "parse_recovery": dict(
                                    version=1,
                                    input_manifest_sha=input_sha,
                                    images=images,
                                    doc_type=self.doc_type,
                                ),
                            }
                        ),
                    ),
                )
                return result
            result["status"] = "text_ready"
            rows["parse_runs"][0]["status"] = result["status"]
            validate("doc-model", result, "ParseResult")
            # Exact scalar numerics are decimal strings; JSON geometry/signals
            # remain JSON numbers. T's SQL validates canonical numeric columns.
            rows["input_manifest_sha"] = input_sha
            self.connection.execute(
                "SELECT core.publish_reading(%s,%s)", (reading, Jsonb(rows))
            )
            if reading_context["role"] == "primary":
                document_id = (
                    rows["documents"][0]["id"]
                    if rows["documents"]
                    else self._read(
                        "SELECT id FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
                        (reading_context["edition_id"], sha),
                    )["id"]
                )
                publish_rows(
                    self.connection,
                    self.storage,
                    document_id,
                    reading,
                    input_sha,
                    rows,
                    family_update,
                )
            return result

    @staticmethod
    def _merge_images(model, images):
        by_no = {p["page_no"]: p for p in images["pages"]}
        if len(by_no) != len(images["pages"]) or set(by_no) != {
            p["page_no"] for p in model["pages"]
        }:
            raise ValueError("image pages must match the whole document")
        for page in model["pages"]:
            image = by_no[page["page_no"]]
            if (
                any(abs(page[k] - image[k]) > 0.01 for k in ("width_pt", "height_pt"))
                or page["rotation"] != image["rotation"]
            ):
                raise ValueError("image geometry differs from document")
            page["images"] = {
                "thumb_sha256": image["image_sha_thumb"],
                "view_sha256": image["image_sha_view"],
            }

    @staticmethod
    def _merge_tables(model, normalized):
        expected = {t["table_id"] for t in model["tables"]}
        got = {t["table_id"] for t in normalized["tables"]}
        if got != expected:
            raise ValueError("Q normalization must cover exactly the structural tables")
        if normalized["counts"]["tables"] != len(got):
            raise ValueError("table count mismatch")
        cells = [cell for table in normalized["tables"] for cell in table["cells"]]
        if cells != normalized["cells"] or len(cells) != normalized["counts"]["cells"]:
            raise ValueError("Q flat cells/counts differ from table cells")
        model["tables"] = deepcopy(normalized["tables"])

    def _rows(self, model, images, context, result, selectors, draft_id):
        sha = model["document_key"]
        reading = result["parse_run_id"]
        source = model["source"]
        existing = self._read(
            "SELECT id FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
            (context["edition_id"], sha),
        )
        document = (
            str(existing["id"])
            if existing
            else stable_id("document", context["edition_id"], sha)
        )
        rows = {
            "documents": [],
            "parse_runs": [],
            "pages": [],
            "passages": [],
            "evidence": [],
            "tables": [],
            "table_cells": [],
            "counters": {"parse_result": result},
        }
        if not existing:
            rows["documents"] = [
                {
                    "id": document,
                    "edition_id": context["edition_id"],
                    "artifact_sha": sha,
                    "doc_type": self.doc_type,
                    "title": next(
                        (b["text"] for b in model["blocks"] if b["kind"] == "heading"),
                        None,
                    ),
                    "languages": [x["lang"] for x in model["languages"]],
                    "retention": source["retention"],
                    "display": source["display"],
                    "rights_case": source["rights_case"],
                }
            ]
        rows["parse_runs"] = [
            {
                "pipeline_version": model["parse"]["pipeline_version"],
                "policy": self.policy,
                "reader_plan": {"pages": model["parse"]["reader_plan"]},
                "status": result["status"],
                "page_status_summary": {"pages": result["page_status"]},
                "counts": dict(
                    result["counts"],
                    failed_pages=sum(p["status"] == "failed" for p in model["pages"]),
                    unreadable_pages=len(result["text_unavailable_pages"]),
                    instruction_like_text=result["instruction_like_text"],
                ),
                "instruction_like_text": result["instruction_like_text"] > 0,
                "seconds": str(result["cost"]["seconds"]),
                "parse_output_sha": result["doc_model_sha256"],
            }
        ]
        for page in model["pages"]:
            rows["pages"].append(
                {
                    "page_no": page["page_no"],
                    "page_label": page["page_label"],
                    "width_pt": str(page["width_pt"]),
                    "height_pt": str(page["height_pt"]),
                    "rotation": page["rotation"],
                    "signals": page["signals"],
                    "route": page["route"]["reader"],
                    "status": page["status"],
                    "text_available": page["text_available"],
                    "ocr_mean_conf": str(page["ocr"]["mean_word_conf"] / 100)
                    if page["ocr"]
                    else None,
                    "ocr_words_sha": page["ocr"]["words_artifact_sha256"]
                    if page["ocr"]
                    else None,
                    "image_sha_thumb": page["images"]["thumb_sha256"],
                    "image_sha_view": page["images"]["view_sha256"],
                    "renderer_version": images["renderer_version"],
                }
            )
        with self.storage.open(
            sha,
            {
                "purpose": "parse",
                "evidence_id": None,
                "actor_context": context["context"],
            },
        ) as stream:
            import pdfplumber

            with pdfplumber.open(stream) as pdf:
                needed = {
                    region["page_no"]
                    for b in model["blocks"]
                    for region in b["regions"]
                    if region["kind"] == "pdf"
                }
                texts = {
                    no: unicodedata.normalize(
                        "NFC", pdf.pages[no - 1].extract_text() or ""
                    )
                    for no in needed
                }
        evidence_cache = {}

        def evidence(selector, strength, quote=None, regions=None):
            validate("locator", selector)
            digest = hashlib.sha256(canonical_json(selector)).hexdigest()
            if digest in evidence_cache:
                return evidence_cache[digest]
            previous = self._read(
                "SELECT id,retention,display,strength FROM raw.evidence WHERE artifact_sha=%s AND selector_digest=%s",
                (sha, digest),
            )
            if previous:
                if any(
                    previous[k] != v
                    for k, v in [
                        ("retention", source["retention"]),
                        ("display", source["display"]),
                        ("strength", strength),
                    ]
                ):
                    raise ValueError("existing evidence policy or strength differs")
                eid = str(previous["id"])
            else:
                eid = stable_id("evidence", sha, digest)
                rows["evidence"].append(
                    {
                        "id": eid,
                        "artifact_sha": sha,
                        "selector_type": selector["selector_type"],
                        "selector": selector,
                        "selector_digest": digest,
                        "quote_exact": quote,
                        "retention": source["retention"],
                        "display": source["display"],
                        "strength": strength,
                        "created_by_run_id": model["parse"]["job_id"],
                        "original_locator": {"regions": regions} if regions else None,
                    }
                )
            evidence_cache[digest] = eid
            return eid

        for block in model["blocks"]:
            region = block["regions"][0]
            if region["kind"] != "pdf":
                raise ValueError("PDF publication requires PDF regions")
            page = region["page_no"]
            text = texts[page]
            quote = block["text"]
            start = text.find(quote) if quote else -1
            verified = (
                bool(quote)
                and " ".join(text.split()).count(" ".join(quote.split())) == 1
            )
            if block["strength"] == "text_layer_verified" and not verified:
                raise ValueError("verified quote no longer matches source")
            selector = {
                "selector_type": "pdf_region",
                "page": page,
                "bbox": region["bbox"],
                "bbox_norm": region["bbox_norm"],
            }
            # Only raw matches have offsets in the original page text layer.
            if verified and text.count(quote) == 1 and len(quote) <= 2000:
                selector.update(
                    selector_type="pdf_span",
                    char_start=start,
                    char_end=start + len(quote),
                    quote=quote,
                    prefix=text[max(0, start - 60) : start],
                    suffix=text[start + len(quote) : start + len(quote) + 60],
                    text_sha=hashlib.sha256(text.encode()).hexdigest(),
                )
            eid = evidence(selector, block["strength"], quote or None, block["regions"])
            rows["passages"].append(
                {
                    "id": stable_id(reading, block["block_id"]),
                    "document_id": document,
                    "ordinal": block["order"],
                    "kind": block["kind"],
                    "text": quote,
                    "page_no": page,
                    "bbox": region["bbox"],
                    "bbox_norm": region["bbox_norm"],
                    "heading_path": block["heading_path"],
                    "char_start": block["char_span"]["start"],
                    "char_end": block["char_span"]["end"],
                    "language": block["lang"],
                    "strength": block["strength"],
                    "ocr_conf": str(block["ocr_conf"])
                    if block["ocr_conf"] is not None
                    else None,
                    "flags": block["flags"],
                    "retention": source["retention"],
                    "display": source["display"],
                    "evidence_id": eid,
                }
            )
        for table in model["tables"]:
            table_id = stable_id(reading, "table", table["table_id"])
            rows["tables"].append(
                {
                    "id": table_id,
                    "table_key": table["table_id"],
                    "document_id": document,
                    "passage_id": stable_id(reading, table["block_id"]),
                    "pages": table["pages"],
                    "title": table["title"],
                    "unit_source": table["unit_source"],
                    "checks": {"items": table["checks"]},
                }
            )
            for cell in table["cells"]:
                # Headers and textual cells remain lossless in the JSON model.
                if cell["value_num"] is None and cell["missing_reason"] is None:
                    continue
                if cell["missing_reason"] not in {
                    None,
                    "not_observed",
                    "suppressed",
                    "not_applicable",
                    "not_yet_published",
                }:
                    raise ValueError("Q cell uses noncanonical missing reason")
                candidates = [
                    s
                    for s in selectors
                    if s["selector_type"] == "table_cell"
                    and s["table_id"]
                    in {
                        table["table_id"],
                        stable_id(draft_id, "table", table["table_id"]),
                    }
                    and (s["r"], s["c"]) == (cell["r"], cell["c"])
                ]
                if len(candidates) > 1:
                    raise ValueError("ambiguous Q cell selector")
                page = table["pages"][0] if len(table["pages"]) == 1 else None
                if candidates:
                    supplied = candidates[0]
                    if (
                        supplied["document_key"] != sha
                        or supplied["reading_id"] != draft_id
                        or supplied["text_raw"] != cell["text_raw"]
                    ):
                        raise ValueError("Q selector source differs from cell")
                    if (
                        supplied["bbox"] != cell["bbox"]
                        or supplied["bbox_norm"] != cell["bbox_norm"]
                    ):
                        raise ValueError("Q cell and selector boxes differ")
                    page = supplied["page"]
                    if page not in table["pages"]:
                        raise ValueError("Q cell page outside table")
                if page is None:
                    raise ValueError(
                        "multi-page cell requires an unambiguous Q selector"
                    )
                selector = {
                    "selector_type": "table_cell",
                    "document_key": sha,
                    "reading_id": reading,
                    "table_id": table_id,
                    "r": cell["r"],
                    "c": cell["c"],
                    "page": page,
                    "bbox": cell["bbox"],
                    "bbox_norm": cell["bbox_norm"],
                    "text_raw": cell["text_raw"],
                }
                eid = evidence(selector, cell["strength"], cell["text_raw"])
                rows["table_cells"].append(
                    {
                        "table_id": table_id,
                        "r": cell["r"],
                        "c": cell["c"],
                        "text_raw": cell["text_raw"],
                        "symbol_raw": cell["symbol_raw"],
                        "value_num": cell["value_num"],
                        "value_status": cell["publisher_status"],
                        "missing_reason": cell["missing_reason"],
                        "missing_detail": None,
                        "unit": cell["unit"],
                        "row_header": cell["row_path"],
                        "col_header": cell["col_path"],
                        "bbox": cell["bbox"],
                        "bbox_norm": cell["bbox_norm"],
                        "page_no": page,
                        "strength": cell["strength"],
                        "flags": cell["flags"],
                        "evidence_id": eid,
                    }
                )
        return rows
