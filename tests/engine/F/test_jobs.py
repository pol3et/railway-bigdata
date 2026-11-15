import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest


def test_manifest_contract():
    from jsonschema import validate

    from railway_engine.documents.parse.contracts import inline_schema
    from railway_engine.documents.search.jobs import processor_manifests
    from railway_engine.jobs.registry import validate_manifest

    path = (
        Path(__file__).resolve().parents[3]
        / "src/railway_engine/documents/search/processors.json"
    )
    source = json.loads(path.read_text())[0]
    validate(
        source,
        inline_schema(
            {"$ref": "https://railway.invalid/contracts/jobs/processor.schema.json"}
        ),
    )
    manifest = processor_manifests()[0]
    validate_manifest(manifest)
    assert manifest["network"] == "none"
    assert manifest["queue_key"] == "embeddings"


def claimed(database, reading, config):
    from railway_engine.documents.search.jobs import register_processors
    from railway_engine.jobs.runner import JobContext, Jobs

    jobs = Jobs(database, backend="thin-ledger")
    register_processors(jobs)
    with jobs.connection() as connection:
        workspace = connection.execute(
            "SELECT id FROM app.workspace LIMIT 1"
        ).fetchone()["id"]
    context = JobContext(workspace_id=workspace, request_id=uuid4())
    payload = dict(reading_id=reading, **config)
    submitted = jobs.submit("doc.embed@1", payload, "scheduled", context=context)
    claim = jobs.claim("F-tests", lanes=["embed"], queue_keys=["embeddings"])
    assert claim
    return jobs, context, submitted, claim, payload


def test_job_publication_duplicate(published, database, db, embedder, config):
    from railway_engine.documents.search import SearchService
    from railway_engine.documents.search.jobs import IndexJob
    from railway_engine.jobs.worker import HandlerContext

    jobs, context, submitted, claim, payload = claimed(
        database, published[0]["parse_run_id"], config
    )
    job = IndexJob(SearchService(db, embedder=embedder), writer_role="doc_writer")
    result = job.run(HandlerContext(jobs, claim), payload)
    assert result["record_count"] == 0
    assert result["counters"]["chunks"] > 0
    assert jobs.wait(submitted["run_id"], 0, context=context)["status"] == "succeeded"
    duplicate = jobs.submit("doc.embed@1", payload, "scheduled", context=context)
    assert duplicate["duplicate_of"] is not None


def test_cancelled_job_has_no_index(published, database, db, embedder, config):
    from railway_engine.documents.search import SearchService
    from railway_engine.documents.search.jobs import IndexJob
    from railway_engine.jobs.runner import LeaseLost
    from railway_engine.jobs.worker import HandlerContext

    jobs, context, submitted, claim, payload = claimed(
        database, published[0]["parse_run_id"], config
    )
    jobs.cancel(submitted["run_id"], context=context)
    with pytest.raises(LeaseLost):
        IndexJob(SearchService(db, embedder=embedder), writer_role="doc_writer").run(
            HandlerContext(jobs, claim), payload
        )
    assert db.execute("SELECT count(*) FROM doc.chunk").fetchone()[0] == 0


def test_component_cli_queues_manifest(published, database, config, tmp_path):
    from railway_engine.documents.search.jobs import register_processors
    from railway_engine.jobs.runner import Jobs

    register_processors(Jobs(database, backend="thin-ledger"))
    manifest = tmp_path / "documents.json"
    manifest.write_text(
        json.dumps(
            {
                "documents": [dict(reading_id=published[0]["parse_run_id"], **config)],
                "context": published[2]["context"],
            }
        )
    )
    import os

    env = dict(os.environ, RAIL_JOB_DATABASE_URL=database)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "railway_engine",
            "component",
            "documents.search",
            "index",
            "--manifest",
            str(manifest),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["documents"][0]["queued"]["run_id"]


def test_killed_job_publication_retries(published, database, db, embedder, config):
    import psycopg

    from railway_engine.documents.search import SearchService
    from railway_engine.documents.search.jobs import IndexJob
    from railway_engine.jobs.worker import HandlerContext

    jobs, context, submitted, claim, payload = claimed(
        database, published[0]["parse_run_id"], config
    )
    service = SearchService(db, embedder=embedder)
    prepared = service.prepare_index(payload["reading_id"], config)
    with pytest.raises(psycopg.Error), jobs.publication(claim) as connection:
        service.publish_index(prepared, connection=connection, writer_role="doc_writer")
        db.execute("SELECT pg_terminate_backend(%s)", (connection.info.backend_pid,))
        db.commit()
        connection.execute("SELECT 1")
    assert db.execute("SELECT count(*) FROM doc.chunk").fetchone()[0] == 0
    db.execute(
        "UPDATE ops.run SET lease_expires_at=clock_timestamp()-interval '1 minute' WHERE id=%s",
        (submitted["run_id"],),
    )
    db.commit()
    jobs.reap()
    db.execute(
        "UPDATE ops.run SET run_after=clock_timestamp()-interval '1 minute' WHERE id=%s",
        (submitted["run_id"],),
    )
    db.commit()
    retried = jobs.claim("F-retry", lanes=["embed"], queue_keys=["embeddings"])
    assert retried
    result = IndexJob(service, writer_role="doc_writer").run(
        HandlerContext(jobs, retried), payload
    )
    assert result["counters"]["chunks"]
    assert jobs.wait(submitted["run_id"], 0, context=context)["status"] == "succeeded"
