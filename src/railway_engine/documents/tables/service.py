"""Enrich an immutable source reading into a new E/T publication under J's fence."""

import hashlib
from . import quality
import json
import os
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import (
    DocumentPublisher,
    canonical_json,
    stable_id,
)
from railway_engine.documents.parse.service import publication_role
from railway_engine.storage import Storage

from .jobs import config_digest, processor_manifests
from .normalize import TableNormalizer
from .scan import ScanReader


def validate_config(config):
    if set(config) != {
        "publisher_family",
        "locale",
        "symbol_policy_version",
        "ocr_config",
    }:
        raise ValueError("invalid public tables configuration")
    for key in ("publisher_family", "locale", "symbol_policy_version"):
        if not isinstance(config[key], str) or not 0 < len(config[key]) <= 120:
            raise ValueError("invalid tables option")
    if config["symbol_policy_version"] != "1":
        raise ValueError("unsupported symbol policy version")
    if config["ocr_config"] is not None:
        validate(
            "internal-ports",
            {
                "artifact_sha": "a" * 64,
                "page_no": 1,
                "ocr_config": config["ocr_config"],
            },
            "ReadScanPageRequest",
        )
    return config


def normalize_pages(draft, options, selected_pages, normalizer):
    """Recompute selected grids, retaining every other published representation."""
    selected = deepcopy(draft)
    selected["tables"] = [
        t for t in selected["tables"] if set(t["pages"]) & set(selected_pages)
    ]
    result = normalizer.normalize_tables(selected, options)
    replacements = {t["table_id"]: t for t in result["tables"]}
    result["tables"] = [
        replacements.get(t["table_id"], deepcopy(t)) for t in draft["tables"]
    ]
    for table in result["tables"]:
        if table["table_id"] in replacements:
            continue
        if len(table["pages"]) != 1:
            raise ValueError(
                "multi-page source cell locations require a future contract"
            )
        for cell in table["cells"]:
            if cell["value_num"] is None and cell["missing_reason"] is None:
                continue
            result["evidence_selectors"].append(
                {
                    "selector_type": "table_cell",
                    "document_key": draft["document_key"],
                    "reading_id": draft["parse"]["parse_run_id"],
                    "table_id": stable_id(
                        draft["parse"]["parse_run_id"], "table", table["table_id"]
                    ),
                    "r": cell["r"],
                    "c": cell["c"],
                    "page": table["pages"][0],
                    "bbox": cell["bbox"],
                    "bbox_norm": cell["bbox_norm"],
                    "text_raw": cell["text_raw"],
                }
            )
    result["cells"] = [c for t in result["tables"] for c in t["cells"]]
    result["checks"] = [check for t in result["tables"] for check in t["checks"]]
    result["counts"] = {
        "tables": len(result["tables"]),
        "cells": len(result["cells"]),
        "flags": sum(len(c["flags"]) for c in result["cells"]),
    }
    return validate("internal-ports", result, "NormalizedTables")


class TablesService:
    def __init__(
        self,
        storage,
        reader,
        config,
        *,
        writer_role="doc_writer",
        publisher_factory=None,
        scan_reader=None,
        embedding=None,
    ):
        self.storage, self.reader, self.config = (
            storage,
            reader,
            validate_config(deepcopy(config)),
        )
        self.embedding = embedding
        self.writer_role, self.publisher_factory, self.scan_reader = (
            writer_role,
            publisher_factory,
            scan_reader,
        )

    def _source(self, payload):
        """Read an exact publication or a retained, explicitly pinned failed parse."""
        from railway_engine.documents.publication.lineage import require_inputs
        from railway_engine.storage.manifests import ManifestStore

        with self.reader.cursor(row_factory=dict_row) as cursor:
            source = cursor.execute(
                "SELECT r.edition_id,r.role,r.status,r.counters,r.processor_key,r.processor_version,"
                "p.parse_output_sha,r.input_manifest_sha,d.generation_manifest_sha,d.doc_type,ds.source_id "
                "FROM core.reading r JOIN core.edition e ON e.id=r.edition_id "
                "JOIN core.dataset ds ON ds.id=e.dataset_id JOIN raw.fetch f ON f.id=e.first_fetch_id "
                "LEFT JOIN doc.parse_run p ON p.reading_id=r.id "
                "LEFT JOIN doc.document d ON d.edition_id=e.id AND d.artifact_sha=f.artifact_sha "
                "WHERE r.id=%s AND f.artifact_sha=%s",
                (payload["reading_id"], payload["artifact_sha"]),
            ).fetchone()
            if not source:
                raise ValueError("source reading is not a matching document")
            if (
                source["status"] == "failed"
                and source["counters"].get("reason") == "NO_READABLE_TEXT"
            ):
                recovery = source["counters"].get("parse_recovery")
                if (
                    not isinstance(recovery, dict)
                    or set(recovery)
                    != {"version", "input_manifest_sha", "images", "doc_type"}
                    or recovery["version"] != 1
                ):
                    raise ValueError("failed parse requires explicit recovery inputs")
                result = source["counters"]["parse_result"]
                validate("doc-model", result, "ParseResult")
                if (
                    result["status"] != "failed"
                    or result["parse_run_id"] != payload["reading_id"]
                ):
                    raise ValueError("failed parse recovery identity differs")
                source.update(
                    input_manifest_sha=recovery["input_manifest_sha"],
                    parse_output_sha=result["doc_model_sha256"],
                    doc_type=recovery["doc_type"],
                )
                images = deepcopy(recovery["images"])
            elif source["status"] == "published" and source["parse_output_sha"]:
                rows = cursor.execute(
                    "SELECT * FROM doc.page WHERE reading_id=%s ORDER BY page_no",
                    (payload["reading_id"],),
                ).fetchall()
                if not rows:
                    raise ValueError("source has no retained page images")
                images = dict(
                    artifact_sha=payload["artifact_sha"],
                    renderer_version=rows[0]["renderer_version"],
                    pages=[
                        dict(
                            page_no=p["page_no"],
                            width_pt=float(p["width_pt"]),
                            height_pt=float(p["height_pt"]),
                            rotation=p["rotation"],
                            image_sha_thumb=p["image_sha_thumb"],
                            image_sha_view=p["image_sha_view"],
                        )
                        for p in rows
                    ],
                )
            else:
                raise ValueError(
                    "source reading is not a published or recoverable document"
                )
            validate("internal-ports", images, "PageImageManifest")
            if (
                images["artifact_sha"] != payload["artifact_sha"]
                or not source["input_manifest_sha"]
            ):
                raise ValueError("source requires explicit recovery inputs")
            pin = cursor.execute(
                "SELECT m.body,a.source_id FROM raw.manifest m JOIN raw.artifact a ON a.sha256=m.sha256 "
                "WHERE m.sha256=%s AND m.kind='input_manifest'",
                (source["input_manifest_sha"],),
            ).fetchone()
            if (
                not pin
                or pin["source_id"] != source["source_id"]
                or any(
                    pin["body"]["recipe"][key] != source[key]
                    for key in ("processor_key", "processor_version")
                )
            ):
                raise ValueError("source recovery input identity differs")
        require_inputs(
            pin["body"],
            [(payload["artifact_sha"], "data")]
            + [
                (p[k], "page_image")
                for p in images["pages"]
                for k in ("image_sha_thumb", "image_sha_view")
            ],
        )
        # Repeated by ManifestStore.put inside the final publication fence. A
        # cleanup/corruption race after this read must still abort publication.
        ManifestStore(self.storage.db, self.storage).verify(
            source["input_manifest_sha"]
        )
        self.storage.verify_integrity(source["parse_output_sha"])
        return source, images

    def run(self, ctx, payload):
        from jsonschema import Draft202012Validator

        manifest = processor_manifests(self.config)[0]
        Draft202012Validator(manifest["payload_schema"]).validate(payload)
        if payload["reader"] != "tables/1" or payload["config_digest"] != config_digest(
            self.config
        ):
            raise ValueError("tables reader/configuration mismatch")
        if (
            manifest["idempotency_template"]
            != ctx.claim.processor["idempotency_template"]
        ):
            raise ValueError("registered tables configuration differs")
        source, images = self._source(payload)
        actor = {
            k: str(v) if v is not None else None for k, v in asdict(ctx.request).items()
        }
        with self.storage.open(
            source["parse_output_sha"],
            {"purpose": "replay", "evidence_id": None, "actor_context": actor},
        ) as stream:
            raw = stream.read(20_000_001)
        if len(raw) > 20_000_000:
            raise ValueError("document model byte limit")
        draft = json.loads(raw)
        validate("doc-model", draft)
        if (
            draft["document_key"] != payload["artifact_sha"]
            or draft["parse"]["parse_run_id"] != payload["reading_id"]
        ):
            raise ValueError("source reading model identity differs")
        pages = {p["page_no"]: p for p in draft["pages"]}
        if set(pages) != {p["page_no"] for p in images["pages"]} or any(
            pages[p["page_no"]]["images"]
            != dict(thumb_sha256=p["image_sha_thumb"], view_sha256=p["image_sha_view"])
            for p in images["pages"]
        ):
            raise ValueError("retained model/page image identity differs")
        if not set(payload["pages"]) <= pages.keys():
            raise ValueError("enrichment page outside source reading")
        now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        draft["parse"].update(
            parse_run_id=stable_id(
                "tables/1",
                payload["reading_id"],
                payload["config_digest"],
                str(sorted(payload["pages"])),
            ),
            job_id=str(ctx.claim.run["id"]),
            pipeline_version="tables/1",
            started_at=now,
            finished_at=now,
        )
        scanner = self.scan_reader or ScanReader(
            self.storage, actor_context=actor, run_id=str(ctx.claim.run["id"])
        )
        failures = []
        replaces_passages = False
        for no in payload["pages"]:
            page = pages[no]
            if page["signals"]["text_chars"] > 0 or page["route"]["reader"] in {
                "text_layer",
                "structural",
                "native",
            }:
                continue
            scan = (
                scanner.read_scan_page(
                    payload["artifact_sha"], no, self.config["ocr_config"]
                )
                if self.config["ocr_config"]
                else None
            )
            if scan is None or scan["status"] in {"unsupported_reader", "failed"}:
                page["status"] = "needs_review"
                failures.append(
                    {
                        "code": "scan_unavailable",
                        "subject": str(no),
                        "detail": "OCR engine/context unavailable; page images retained",
                    }
                )
                continue
            draft["blocks"] = [
                b
                for b in draft["blocks"]
                if not any(r.get("page_no") == no for r in b["regions"])
            ]
            draft["blocks"].extend(scan["blocks"])
            replaces_passages |= any(b["text"].strip() for b in scan["blocks"])
            page.update(
                status=scan["status"],
                text_available=bool(scan["blocks"]),
                route={"reader": "ocr", "escalations": []},
            )
            if scan["mean_conf"] is not None:
                page["ocr"] = {
                    "engine": "tesseract",
                    "langs": "+".join(self.config["ocr_config"]["languages"]),
                    "mean_word_conf": scan["mean_conf"],
                    "words_artifact_sha256": scan["word_artifact_sha"],
                }
            if page["status"] == "needs_review":
                page["route"]["escalations"] = ["ocr_needs_review"]
            draft["parse"]["reader_plan"] = [
                p for p in draft["parse"]["reader_plan"] if p["page_no"] != no
            ]
            draft["parse"]["reader_plan"].append(
                {
                    "page_no": no,
                    "reader": "ocr",
                    "reader_version": "tesseract/"
                    + self.config["ocr_config"]["version"],
                    "reason": "scan enrichment",
                    "escalated_from": "text_layer",
                }
            )
        draft["blocks"].sort(
            key=lambda b: (b["regions"][0].get("page_no", 0), b["order"])
        )
        offset = 0
        languages = Counter()
        for order, block in enumerate(draft["blocks"]):
            block.update(
                order=order,
                char_span={"start": offset, "end": offset + len(block["text"])},
            )
            offset += len(block["text"]) + 1
            languages[block["lang"]] += len(block["text"])
        if sum(languages.values()):
            draft["languages"] = [
                {"lang": k, "share": v / sum(languages.values())}
                for k, v in sorted(languages.items())
            ]
        normalized = normalize_pages(
            draft,
            {
                k: self.config[k]
                for k in ("publisher_family", "locale", "symbol_policy_version")
            },
            payload["pages"],
            TableNormalizer(self.storage, actor_context=actor),
        )
        for table in normalized["tables"]:
            if not set(table["pages"]) & set(payload["pages"]):
                continue
            if any(check["status"] == "flag" for check in table["checks"]):
                for no in table["pages"]:
                    if pages[no]["status"] == "accepted":
                        pages[no]["status"] = "accepted_with_flags"
        identity = hashlib.sha256(
            canonical_json(
                {
                    "payload": payload,
                    "config": self.config,
                    "numeric_policy": quality.policy_digest(),
                }
            )
        ).hexdigest()
        context = {
            "edition_id": str(source["edition_id"]),
            "processor_key": "doc.tables_ocr@1",
            "processor_version": "1",
            "config_digest": identity,
            "role": source["role"],
            "context": actor,
        }
        draft["parse"]["finished_at"] = (
            datetime.now(UTC).isoformat().replace("+00:00", "Z")
        )
        with ctx.jobs.publication(ctx.claim) as connection:
            with publication_role(connection, self.writer_role):
                publisher = (
                    self.publisher_factory(connection)
                    if self.publisher_factory
                    else DocumentPublisher(
                        connection,
                        Storage(self.storage.root, connection),
                        read_connection=self.reader,
                        doc_type=source["doc_type"],
                    )
                )
                from railway_engine.documents.publication.lineage import parse_inputs
                from psycopg.rows import tuple_row

                parent = source["generation_manifest_sha"]
                body = parse_inputs(
                    draft,
                    images,
                    context,
                    settings={"payload": payload, "config": self.config},
                    code_path=__file__,
                )
                from railway_engine.documents.publication.lineage import input_entry

                body["parent_manifests"] = [source["input_manifest_sha"]]
                body["inputs"].append(
                    input_entry(
                        source["parse_output_sha"], "attachment", "parse-output/1"
                    )
                )
                published = publisher.publish_document(
                    draft,
                    images,
                    normalized,
                    context,
                    input_manifest=body,
                    family_update=dict(
                        families=["passages", "tables"]
                        if replaces_passages
                        else ["tables"],
                        pages=payload["pages"],
                        expected_manifest_sha=parent,
                    ),
                )
                with connection.cursor() as cursor:
                    row = cursor.execute(
                        "SELECT byte_count FROM raw.artifact WHERE sha256=%s",
                        (published["doc_model_sha256"],),
                    ).fetchone()
                    size = row["byte_count"] if isinstance(row, dict) else row[0]
                result = {
                    "artifact_sha": published["doc_model_sha256"],
                    "byte_count": size,
                    "record_count": sum(
                        c["value_num"] is not None or c["missing_reason"] is not None
                        for c in normalized["cells"]
                    ),
                    "upstream_version": "tables/1",
                    "reading_id": published["parse_run_id"],
                    "output_ids": [published["parse_run_id"]],
                    "counters": {
                        "tables": len(normalized["tables"]),
                        "cells": len(normalized["cells"]),
                        "flagged_cells": sum(
                            bool(c["flags"]) for c in normalized["cells"]
                        ),
                        "needs_review_pages": sum(
                            p["status"] == "needs_review" for p in draft["pages"]
                        ),
                    },
                    "failures": failures,
                }
            with connection.cursor(row_factory=tuple_row) as cur:
                chosen = cur.execute(
                    "SELECT d.id,m.body->'families' FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha WHERE r.id=%s",
                    (published["parse_run_id"],),
                ).fetchone()
            continuations = []
            # The indexing recipe is an explicit service configuration, never guessed from stored vectors.
            if self.embedding and chosen and published["status"] == "text_ready":
                continuations = [
                    dict(
                        processor_key="doc.embed@1",
                        payload=dict(
                            document_id=str(chosen[0]),
                            passages_sha=chosen[1]["passages"],
                            tables_sha=chosen[1]["tables"],
                            **self.embedding,
                        ),
                        priority_class="scheduled",
                    )
                ]
            ctx.jobs.complete(
                ctx.claim, result, connection=connection, continuations=continuations
            )
        return result


@contextmanager
def configured_service(ctx):
    config = validate_config(
        json.loads(Path(os.environ["RAIL_TABLES_CONFIG"]).read_text())
    )
    with (
        psycopg.connect(
            os.environ["RAIL_ADMIN_RO_DATABASE_URL"], autocommit=True
        ) as reader,
        psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as storage_db,
    ):
        yield TablesService(
            Storage(os.environ["RAIL_RAW_ROOT"], storage_db),
            reader,
            config,
            embedding=json.loads(Path(os.environ["RAIL_PARSE_CONFIG"]).read_text())[
                "embedding"
            ]
            if os.environ.get("RAIL_PARSE_CONFIG")
            else None,
        )
