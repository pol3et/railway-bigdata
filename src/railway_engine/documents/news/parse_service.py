"""Saved news behind the existing parse job and J's atomic publication fence."""

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json, stable_id
from railway_engine.documents.parse.service import publication_role
from railway_engine.documents.tables import quality

from .ports import NewsParser
from .publication import NewsPublisher


class NewsParseService:
    def __init__(self, parser, publisher, reading_context, *, policy, embedding,
                 claims, writer_role=None, output_dir=None,
                 continuations=("doc.embed@1", "doc.claim_extract@1")):
        self.parser, self.publisher = parser, publisher
        self.reading_context, self.policy = reading_context, policy
        self.embedding, self.claims = embedding, claims
        self.writer_role = writer_role
        self.output_dir = Path(output_dir) if output_dir else None
        self.continuations = frozenset(continuations)

    def run(self, ctx, payload):
        validate("handoff", payload)
        hints = {
            "media_type": payload["media_type"],
            "language_hint": payload["language_hint"],
            "doc_type_hint": payload["doc_type_hint"],
            "page_range": payload["pages"],
        }
        draft = self.parser.parse_structure(payload["artifact_sha256"], hints, self.policy)
        with ctx.jobs.publication(ctx.claim) as connection:
            with publication_role(connection, self.writer_role):
                from railway_engine.documents.publication.lineage import parse_inputs

                body = parse_inputs(
                    draft,
                    {"artifact_sha": payload["artifact_sha256"], "renderer_version": "unpaginated/1", "pages": []},
                    self.reading_context,
                    settings={"policy": self.policy, "hints": hints}, code_path=__file__,
                )
                with connection.cursor(row_factory=psycopg.rows.tuple_row) as cursor:
                    parent = cursor.execute(
                        "SELECT generation_manifest_sha FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
                        (self.reading_context["edition_id"], payload["artifact_sha256"]),
                    ).fetchone()
                published = self.publisher(connection).publish(
                    payload, self.reading_context["edition_id"], str(ctx.claim.run["id"]),
                    input_manifest=body,
                    family_update=dict(families=["passages", "tables"], pages=None,
                                       expected_manifest_sha=parent[0] if parent else None),
                    reading_context=self.reading_context, prepared=self.parser.prepared,
                )
            result = validate("doc-model", published["parse_result"], "ParseResult")
            continuations = []
            if (result["status"] == "text_ready" and self.reading_context["role"] == "primary"
                and self.continuations):
                with connection.cursor(row_factory=psycopg.rows.tuple_row) as cursor:
                    document_id, families = cursor.execute(
                        "SELECT d.id,m.body->'families' FROM doc.document d "
                        "JOIN core.reading r ON r.edition_id=d.edition_id "
                        "JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha WHERE r.id=%s",
                        (result["parse_run_id"],),
                    ).fetchone()
                source_generations = {k:families[k] for k in ("passages", "tables")}
                if "doc.embed@1" in self.continuations:
                    continuations.append({
                        "processor_key": "doc.embed@1",
                        "payload": dict(document_id=str(document_id), passages_sha=families["passages"],
                                        tables_sha=families["tables"], **self.embedding),
                        "priority_class": payload["priority_class"],
                    })
                eligible = [b for b in draft["blocks"] if b["text"] and b["strength"] != "generated"]
                for start in range(0, len(eligible) if "doc.claim_extract@1" in self.continuations else 0, 10):
                    batch = eligible[start:start + 10]
                    continuations.append({
                        "processor_key": "doc.claim_extract@1",
                        "payload": dict(
                            reading_id=result["parse_run_id"],
                            passage_ids=[stable_id(result["parse_run_id"], b["block_id"]) for b in batch],
                            role="doc.claim_extract",
                            source_generations=source_generations,
                            input_digest=hashlib.sha256(canonical_json(
                                dict(blocks=batch, source_generations=source_generations))).hexdigest(),
                            **self.claims,
                        ),
                        "priority_class": payload["priority_class"],
                    })
            ctx.jobs.complete(ctx.claim, result, connection=connection, continuations=continuations)
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            target = self.output_dir / (str(ctx.claim.run["id"]) + ".json")
            value = {
                "schema_version": "parse-measurements/1",
                "artifact_sha": payload["artifact_sha256"], "source_url": payload["source_url"],
                "reader_versions": [draft["parse"]["pipeline_version"]],
                "result": result, "measurements": self.parser.measurements,
                "qualification": "Samples from this parse only; no all-document accuracy claim.",
            }
            temporary = target.with_suffix(".partial")
            temporary.write_bytes(canonical_json(value))
            temporary.replace(target)
        return result


@contextmanager
def configured_news_service(ctx, payload):
    """Use the same registered config and trusted attribution as the PDF job."""
    from railway_engine.documents.parse.jobs import processor_manifests
    from railway_engine.storage import Storage

    validate("handoff", payload)
    if payload["media_type"] != "application/warc":
        raise ValueError("news_requires_warc")
    raw_root = os.environ["RAIL_RAW_ROOT"]
    config_path = os.environ.get("RAIL_PARSE_CONFIG")
    if not config_path:
        raise ValueError("RAIL_PARSE_CONFIG public parser configuration is required")
    config = json.loads(Path(config_path).read_text())
    if set(config) - {"ocr_config"} != {
        "policy", "embedding", "claims", "publisher_family", "docling_artifacts_path", "output_dir",
    }:
        raise ValueError("invalid public parser configuration")
    expected = next(m for m in processor_manifests(config)
                    if m["processor_key"] == ctx.claim.processor["processor_key"])
    if expected["idempotency_template"] != ctx.claim.processor["idempotency_template"]:
        raise ValueError("parser configuration differs from registered job identity")
    from railway_engine.documents.parse.service import effective_policy
    policy = effective_policy(config["policy"],expected["processor_key"],payload["trigger"])
    validate("internal-ports", policy, "Policy")
    actor = dict(payload["context"])
    for key, value in asdict(ctx.request).items():
        expected_actor = str(value) if value is not None else None
        if key == "root_run_id" and actor[key] is None:
            actor[key] = expected_actor
        elif actor[key] != expected_actor:
            raise ValueError("handoff context differs from runner context")
    with (
        psycopg.connect(os.environ["RAIL_ADMIN_RO_DATABASE_URL"], autocommit=True,
                        row_factory=dict_row) as reader,
        psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as storage_db,
    ):
        editions = reader.execute(
            "SELECT e.id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id "
            "WHERE f.artifact_sha=%s AND e.captured_at=%s ORDER BY e.id",
            (payload["artifact_sha256"], payload["captured_at"]),
        ).fetchall()
        if len(editions) != 1:
            raise ValueError("handoff must resolve to exactly one stored edition")
        identity = {
            "numeric_policy": quality.policy_digest(), "config": config,
            "job_result_adapter": "parse-result/2;family-lineage",
            "hints": {k: payload[k] for k in (
                "pages", "language_hint", "doc_type_hint", "retention", "display", "rights_case",
            )},
        }
        if expected["processor_key"] == "doc.parse_on_request@2":
            identity.update(processor_key=expected["processor_key"],policy=policy)
        context = {
            "edition_id": str(editions[0]["id"]),
            "processor_key": ctx.claim.processor["processor_key"],
            "processor_version": "1",
            "config_digest": hashlib.sha256(canonical_json(identity)).hexdigest(),
            "role": "primary", "context": actor,
        }

        def publisher(connection):
            # Artifact registration must share the run's publication transaction.
            return NewsPublisher(connection, Storage(raw_root, connection), read_connection=reader)

        yield NewsParseService(
            NewsParser(Storage(raw_root, storage_db), payload, run_id=str(ctx.claim.run["id"])),
            publisher, context, policy=policy, embedding=config["embedding"],
            claims=config["claims"], writer_role="doc_writer", output_dir=config["output_dir"],
            continuations=expected["continuations"],
        )
