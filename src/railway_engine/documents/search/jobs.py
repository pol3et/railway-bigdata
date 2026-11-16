"""Versioned embed queue and lease-fenced publication through real J/T ports."""

import json
import os
from pathlib import Path

import psycopg
from jsonschema import validate

from railway_engine.documents.parse.contracts import inline_schema

from .embeddings import LocalEmbedder
from .service import SearchService


def processor_manifests():
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for item in manifests:
        for key in ("payload_schema", "result_schema"):
            item[key] = inline_schema({"$ref": item[key]})
        item["backoff"] = {
            "base_s": item["backoff"]["initial_s"],
            "cap_s": item["backoff"]["maximum_s"],
        }
        item["test_ref"] = {
            "duplicate": item["test_ref"]["duplicate_effect"],
            "killed": item["test_ref"]["killed_at_publication"],
        }
    return manifests


def register_processors(jobs):
    for manifest in processor_manifests():
        jobs.register(manifest)


class IndexJob:
    def __init__(self, service, *, writer_role="doc_writer"):
        self.service, self.writer_role = service, writer_role

    def run(self, ctx, payload):
        manifest = processor_manifests()[0]
        validate(payload, manifest["payload_schema"])
        if "document_id" in payload:
            return self.run_generation(ctx, payload)
        config = {k: v for k, v in payload.items() if k != "reading_id"}
        prepared = self.service.prepare_index(payload["reading_id"], config)
        # One bounded local retry. A persistent failure publishes keyword-only
        # chunks and explicit failure counters; an admin may reindex after repair.
        if prepared["failures"]:
            retry = self.service.prepare_index(payload["reading_id"], config)
            recovered = {
                x["chunk_id"]: x for x in prepared["embeddings"] + retry["embeddings"]
            }
            prepared["embeddings"] = list(recovered.values())
            prepared["failures"] = [
                x for x in retry["failures"] if x["id"] not in recovered
            ]
        with ctx.jobs.publication(ctx.claim) as connection:
            indexed = self.service.publish_index(
                prepared, connection=connection, writer_role=self.writer_role
            )
            result = {
                "artifact_sha": None,
                "byte_count": 0,
                "record_count": 0,
                "upstream_version": config["model_revision"],
                "reading_id": payload["reading_id"],
                "output_ids": prepared["published_chunk_ids"],
                "counters": {
                    "chunks": indexed["chunks"],
                    "embeddings": indexed["embeddings"],
                    "failures": len(indexed["failures"]),
                },
                "failures": [
                    {"code": x["code"], "subject": x["id"], "detail": x["detail"]}
                    for x in indexed["failures"]
                ],
            }
            ctx.jobs.complete(ctx.claim, result, connection=connection)
        return result

    def run_generation(self, ctx, payload):
        from railway_engine.documents.publication.indexing import GenerationIndexer
        from railway_engine.documents.parse.service import publication_role
        from railway_engine.storage import Storage

        root = (
            self.service.storage.root
            if self.service.storage
            else os.environ["RAIL_RAW_ROOT"]
        )
        config = {
            k: payload[k]
            for k in ("embedding_model", "model_revision", "keyword_engine")
        }
        indexer = GenerationIndexer(
            self.service.connection,
            Storage(root, self.service.connection),
            embedder=self.service.embedder,
        )
        prepared = indexer.prepare_generation(
            payload["document_id"],
            payload["passages_sha"],
            payload["tables_sha"],
            config,
        )
        if prepared["failures"]:
            prepared = indexer.prepare_generation(
                payload["document_id"],
                payload["passages_sha"],
                payload["tables_sha"],
                config,
            )
        with ctx.jobs.publication(ctx.claim) as connection:
            with publication_role(connection, self.writer_role):
                publisher = GenerationIndexer(
                    connection,
                    Storage(root, connection),
                    embedder=self.service.embedder,
                )
                indexed = publisher.publish_generation(prepared)
                generation = publisher.publisher.load(indexed["generation_sha"])
                result = dict(
                    artifact_sha=None,
                    byte_count=0,
                    record_count=0,
                    upstream_version=config["model_revision"],
                    reading_id=None,
                    output_ids=[m["id"] for m in generation["members"]],
                    counters={
                        k: len(indexed[k]) if k == "failures" else indexed[k]
                        for k in ("chunks", "embeddings", "failures")
                    },
                    failures=[
                        dict(code=x["code"], subject=x["id"], detail=x["detail"])
                        for x in indexed["failures"]
                    ],
                )
            ctx.jobs.complete(ctx.claim, result, connection=connection)
        return result


def embed_job(ctx, payload):
    embedder = LocalEmbedder(os.environ["RAIL_MODEL_CACHE_ROOT"])
    with psycopg.connect(
        os.environ["RAIL_ADMIN_RO_DATABASE_URL"], autocommit=True
    ) as reader:
        return IndexJob(SearchService(reader, embedder=embedder)).run(ctx, payload)
