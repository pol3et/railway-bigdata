"""Compose the frozen ports under J's lease/publication fence."""

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from .contracts import validate
from .publication import DocumentPublisher, canonical_json, stable_id
from .structure import DocumentParser
from railway_engine.documents.tables import quality

DEFAULT_POLICY = {
    "mode": "batch",
    "max_rung": "R3",
    "vision_token_budget": 0,
    "deadline_s": 900,
}


def effective_policy(configured, processor_key, trigger):
    policy = dict(configured, mode=trigger)
    if processor_key == 'doc.parse_on_request@2':
        policy.update(max_rung='R3', vision_token_budget=0)
    return policy


class ParseService:
    def __init__(
        self,
        parser,
        images,
        tables,
        publisher,
        reading_context,
        *,
        policy,
        embedding,
        claims,
        output_dir=None,
        writer_role=None,
        continuations=("doc.embed@1", "doc.claim_extract@1"),
    ):
        self.parser, self.images, self.tables, self.publisher = (
            parser,
            images,
            tables,
            publisher,
        )
        self.reading_context, self.policy = reading_context, policy
        self.embedding, self.claims = embedding, claims
        self.output_dir = Path(output_dir) if output_dir else None
        self.writer_role = writer_role
        self.continuations = frozenset(continuations)

    def run(self, ctx, payload):
        validate("handoff", payload)
        hints = {
            "media_type": payload["media_type"],
            "language_hint": payload["language_hint"],
            "doc_type_hint": payload["doc_type_hint"],
            "page_range": payload["pages"],
        }
        draft = self.parser.parse_structure(
            payload["artifact_sha256"], hints, self.policy
        )
        images = self.images(payload["artifact_sha256"])
        normalized = self.tables(draft)
        # Canonical rows, succeeded result and children commit together, or none do.
        with ctx.jobs.publication(ctx.claim) as connection:
            with publication_role(connection, self.writer_role):
                from railway_engine.documents.publication.lineage import parse_inputs

                body = parse_inputs(
                    draft,
                    images,
                    self.reading_context,
                    settings={"policy": self.policy, "hints": hints,
                              **getattr(self.parser, "recipe_settings", {})},
                    code_path=__file__,
                )
                with connection.cursor(row_factory=psycopg.rows.tuple_row) as cur:
                    parent = cur.execute(
                        "SELECT generation_manifest_sha FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
                        (
                            self.reading_context["edition_id"],
                            payload["artifact_sha256"],
                        ),
                    ).fetchone()
                result = self.publisher(connection).publish_document(
                    draft,
                    images,
                    normalized,
                    self.reading_context,
                    input_manifest=body,
                    family_update=dict(
                        families=["passages", "tables"],
                        pages=payload["pages"],
                        expected_manifest_sha=parent[0] if parent else None,
                    ),
                )
            continuations = []
            if (
                result["status"] == "text_ready"
                and self.reading_context["role"] == "primary"
                and self.continuations
            ):
                with connection.cursor(row_factory=psycopg.rows.tuple_row) as cur:
                    selected = cur.execute(
                        "SELECT m.body->'families' FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha WHERE r.id=%s",
                        (result["parse_run_id"],),
                    ).fetchone()[0]
                source_generations = {k: selected[k] for k in ("passages", "tables")}
                if "doc.embed@1" in self.continuations:
                    continuations.append(
                        dict(
                            processor_key="doc.embed@1",
                            payload=dict(
                                document_id=str(
                                    cur_document_id(connection, result["parse_run_id"])
                                ),
                                passages_sha=selected["passages"],
                                tables_sha=selected["tables"],
                                **self.embedding,
                            ),
                            priority_class=payload["priority_class"],
                        )
                    )
                eligible = [
                    b
                    for b in draft["blocks"]
                    if b["text"] and b["strength"] != "generated"
                ]
                for start in range(0, len(eligible) if "doc.claim_extract@1" in self.continuations else 0, 10):
                    batch = eligible[start : start + 10]
                    continuations.append(
                        {
                            "processor_key": "doc.claim_extract@1",
                            "payload": dict(
                                reading_id=result["parse_run_id"],
                                passage_ids=[
                                    stable_id(result["parse_run_id"], b["block_id"])
                                    for b in batch
                                ],
                                role="doc.claim_extract",
                                source_generations=source_generations,
                                input_digest=hashlib.sha256(
                                    canonical_json(
                                        dict(
                                            blocks=batch,
                                            source_generations=source_generations,
                                        )
                                    )
                                ).hexdigest(),
                                **self.claims,
                            ),
                            "priority_class": payload["priority_class"],
                        }
                    )
            ctx.jobs.complete(
                ctx.claim, result, connection=connection, continuations=continuations
            )
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            target = self.output_dir / (str(ctx.claim.run["id"]) + ".json")
            value = {
                "schema_version": "parse-measurements/1",
                "artifact_sha": payload["artifact_sha256"],
                "source_url": payload["source_url"],
                "reader_versions": sorted(
                    {p["reader_version"] for p in draft["parse"]["reader_plan"]}
                ),
                "result": result,
                "measurements": self.parser.measurements,
                "qualification": "Samples from this parse only; no all-document accuracy claim.",
            }
            temporary = target.with_suffix(".partial")
            temporary.write_bytes(canonical_json(value))
            temporary.replace(target)
        return result


@contextmanager
def publication_role(connection, role):
    if role is None:
        yield
        return
    # A pre-provisioned worker login must hold both roles. Never grant privileges.
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('role')")
        row = cursor.fetchone()
        previous = next(iter(row.values())) if isinstance(row, dict) else row[0]
    connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    try:
        yield
    finally:
        connection.execute(
            sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(previous))
        )


def empty_or_normalize(draft, *, publisher_family, locale):
    if not draft["tables"]:
        return {
            "tables": [],
            "cells": [],
            "evidence_selectors": [],
            "checks": [],
            "counts": {"tables": 0, "cells": 0, "flags": 0},
        }
    # Q owns this reader, including all numeric/locale interpretation.
    from railway_engine.documents.tables import normalize_tables

    return normalize_tables(
        draft,
        {
            "publisher_family": publisher_family,
            "locale": locale,
            "symbol_policy_version": "1",
        },
    )


@contextmanager
def configured_service(ctx, payload):
    """Use only owner-provided connections/config; never read credential files.

    The runner's publication connection needs the doc_writer capability alongside
    its normal job_runner capability. Provisioning roles is outside this package.
    Metadata reads use the explicitly configured read-only connection.
    """
    if payload["media_type"] == "application/warc":
        from railway_engine.documents.news.parse_service import configured_news_service

        with configured_news_service(ctx, payload) as service:
            yield service
        return

    from railway_engine.documents.native.admission import FORMATS
    if payload["media_type"] in {f.media_type for f in FORMATS}:
        from railway_engine.documents.native.service import configured_native_service
        with configured_native_service(ctx, payload) as service:
            yield service
        return

    from railway_engine.documents.images import PageImages, renderer_config
    from railway_engine.documents.tables import ScanReader, TableNormalizer
    from railway_engine.storage import Storage

    raw_root = os.environ["RAIL_RAW_ROOT"]
    config_path = os.environ.get("RAIL_PARSE_CONFIG")
    if not config_path:
        raise ValueError("RAIL_PARSE_CONFIG public parser configuration is required")
    config = json.loads(Path(config_path).read_text())
    if set(config) - {"ocr_config"} != {
        "policy",
        "embedding",
        "claims",
        "publisher_family",
        "docling_artifacts_path",
        "output_dir",
    }:
        raise ValueError("invalid public parser configuration")
    from .jobs import processor_manifests

    manifest = next(
        m
        for m in processor_manifests(config)
        if m["processor_key"] == ctx.claim.processor["processor_key"]
    )
    if manifest["idempotency_template"] != ctx.claim.processor["idempotency_template"]:
        raise ValueError("parser configuration differs from registered job identity")
    policy = effective_policy(config["policy"], manifest["processor_key"], payload["trigger"])
    validate("internal-ports", policy, "Policy")
    with (
        psycopg.connect(
            os.environ["RAIL_ADMIN_RO_DATABASE_URL"],
            autocommit=True,
            row_factory=dict_row,
        ) as reader,
        psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as storage_db,
    ):
        store = Storage(raw_root, storage_db)
        editions = reader.execute(
            "SELECT e.id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE f.artifact_sha=%s AND e.captured_at=%s ORDER BY e.id",
            (payload["artifact_sha256"], payload["captured_at"]),
        ).fetchall()
        if len(editions) != 1:
            raise ValueError("handoff must resolve to exactly one stored edition")
        actor = dict(payload["context"])
        # Handoff attribution cannot contradict the runner's trusted context.
        for key, value in asdict(ctx.request).items():
            expected = str(value) if value is not None else None
            if key == "root_run_id" and actor[key] is None:
                actor[key] = expected
            elif actor[key] != expected:
                raise ValueError("handoff context differs from runner context")
        run_id = str(ctx.claim.run["id"])
        parser = DocumentParser(
            store,
            payload,
            run_id=run_id,
            artifacts_path=config["docling_artifacts_path"],
        )
        if config.get("ocr_config") is not None:
            parser.scan_reader = ScanReader(
                store, actor_context=actor, run_id=run_id
            ).read_scan_page
            parser.ocr_config = config["ocr_config"]
        normalizer = TableNormalizer(store, actor_context=actor)
        image_service = PageImages(store, actor_context=actor, run_id=run_id)
        identity = {
            "numeric_policy": quality.policy_digest(),
            "config": config,
            "hints": {
                k: payload[k]
                for k in (
                    "pages",
                    "language_hint",
                    "doc_type_hint",
                    "retention",
                    "display",
                    "rights_case",
                )
            },
        }
        if manifest["processor_key"] == 'doc.parse_on_request@2':
            identity.update(processor_key=manifest["processor_key"], policy=policy)
        context = {
            "edition_id": str(editions[0]["id"]),
            "processor_key": "doc.parse@1",
            "processor_version": "1",
            "config_digest": hashlib.sha256(canonical_json(identity)).hexdigest(),
            "role": "primary",
            "context": actor,
        }

        def publisher(connection):
            # J holds the run row FOR UPDATE. Registering a file from another
            # connection would wait on its stored_by_run_id FK forever.
            publication_store = Storage(raw_root, connection)
            return DocumentPublisher(
                connection,
                publication_store,
                read_connection=reader,
                policy=policy,
                doc_type=payload["doc_type_hint"]
                if payload["doc_type_hint"] in {"audit_report", "procurement_notice"}
                else "report",
            )

        yield ParseService(
            parser,
            lambda sha: image_service.render_pages(sha, renderer_config()),
            lambda draft: normalizer.normalize_tables(
                draft,
                {
                    "publisher_family": config["publisher_family"],
                    "locale": payload["language_hint"] or "und",
                    "symbol_policy_version": "1",
                },
            ),
            publisher,
            context,
            policy=policy,
            embedding=config["embedding"],
            claims=config["claims"],
            output_dir=config["output_dir"],
            writer_role="doc_writer",
            continuations=manifest["continuations"],
        )


def cur_document_id(connection, reading_id):
    with connection.cursor(row_factory=psycopg.rows.tuple_row) as cur:
        return cur.execute(
            "SELECT d.id FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id WHERE r.id=%s",
            (reading_id,),
        ).fetchone()[0]
