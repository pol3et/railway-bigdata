"""Real C/P/DA/DB/DC/T/S/G/R/J/E/D publication; synthetic input only."""

import hashlib
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
import pytest

from .conftest import ROOT, synthetic_pdf

sys.path.insert(0, str(ROOT))


@pytest.fixture
def config():
    return {
        "publisher_family": "german_official",
        "locale": "de",
        "symbol_policy_version": "1",
        "ocr_config": None,
    }


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J", "H"},
        "postgresql://postgres@127.0.0.1:55450/postgres",
    ) as dsn:
        yield dsn


@pytest.fixture
def seeded(database, make_draft, config):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.images import PageImages, renderer_config
    from railway_engine.documents.parse import DocumentPublisher
    from railway_engine.documents.parse.jobs import (
        register_processors as register_parse,
    )
    from railway_engine.documents.tables import normalize_tables
    from railway_engine.documents.tables.jobs import config_digest, register_processors
    from railway_engine.jobs.runner import Jobs
    from railway_engine.storage import Storage

    marker = Path.home() / "t9/README.md"
    assert marker.is_file()
    parent = Path.home() / "t9/<user>/data/RAILWAY/eng-q/tests"
    parent.mkdir(parents=True, exist_ok=True)
    jobs = Jobs(database, backend="thin-ledger")
    register_parse(jobs)
    register_processors(jobs, config)
    with (
        TemporaryDirectory(dir=parent, prefix="q-") as root,
        psycopg.connect(database) as db,
    ):
        source = db.execute(
            "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic Q','document') RETURNING id",
            (uuid4().hex,),
        ).fetchone()[0]
        workspace = db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
        run = uuid4()
        db.execute(
            "INSERT INTO ops.run(id,processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts) VALUES (%s,'doc.parse@1',%s,'manual','system','doc','fixture',50,%s,'{}',2)",
            (run, workspace, uuid4().hex),
        )
        data = synthetic_pdf("12.50")
        sha = hashlib.sha256(data).hexdigest()
        store = Storage(root, db)
        store.put(
            io.BytesIO(data),
            {
                "source_id": str(source),
                "artifact_class": "document_original",
                "durability": "original",
                "retention_class": "original",
                "source_artifact_sha": None,
                "run_id": str(run),
                "media_type": "application/pdf",
            },
        )
        actor = {
            "workspace_id": str(workspace),
            "request_id": str(uuid4()),
            "user_id": None,
            "conversation_id": None,
            "agent_run_id": None,
            "turn_id": None,
            "root_run_id": None,
        }
        fetch = db.execute(
            "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,'q','https://example.invalid/q.pdf','{}','manual','http','new_bytes',%s,'2026-11-15T00:00:00Z') RETURNING id",
            (source, sha),
        ).fetchone()[0]
        dataset = db.execute(
            "INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'q','1','Synthetic Q','documents') RETURNING id",
            (source,),
        ).fetchone()[0]
        edition = CanonicalWriter(db).register_edition(
            {
                "dataset_id": str(dataset),
                "edition_key": sha,
                "first_fetch_id": str(fetch),
                "captured_basis": "captured",
                "completeness": "partial",
                "scope": {},
            }
        )
        draft = make_draft([["Item", "EUR"], ["A", "12.50"]])
        draft["blocks"][0].update(
            text="12.50", text_raw="12.50", char_span={"start": 0, "end": 5}
        )
        draft["document_key"] = sha
        draft["source"]["artifact_sha256"] = sha
        draft["parse"].update(
            job_id=str(run), status="text_ready", finished_at="2026-11-15T00:00:01Z"
        )
        images = PageImages(store, actor_context=actor, run_id=str(run)).render_pages(
            sha, renderer_config()
        )
        normalized = normalize_tables(
            draft,
            {
                "locale": "en",
                "publisher_family": "unknown",
                "symbol_policy_version": "1",
            },
        )
        context = {
            "edition_id": str(edition),
            "processor_key": "doc.parse@1",
            "processor_version": "1",
            "config_digest": "a" * 64,
            "role": "primary",
            "context": actor,
        }
        original = DocumentPublisher(db, store).publish_document(
            draft, images, normalized, context
        )
        db.commit()
        db.autocommit = True
        payload = {
            "artifact_sha": sha,
            "reading_id": original["parse_run_id"],
            "pages": [1],
            "reader": "tables/1",
            "config_digest": config_digest(config),
        }
        yield {
            "dsn": database,
            "db": db,
            "jobs": jobs,
            "store": store,
            "original": original,
            "payload": payload,
            "workspace": workspace,
            "config": config,
        }


def service(seed, **kwargs):
    from railway_engine.documents.tables.service import TablesService

    return TablesService(
        seed["store"], seed["db"], seed["config"], writer_role=None, **kwargs
    )


def run(seed, svc=None):
    from railway_engine.jobs.runner import JobContext
    from railway_engine.jobs.worker import HandlerContext

    queued = seed["jobs"].submit(
        "doc.tables_ocr@1",
        seed["payload"],
        "scheduled",
        context=JobContext(workspace_id=seed["workspace"], request_id=uuid4()),
    )
    claim = seed["jobs"].claim("q-test", lanes=["doc"], queue_keys=["documents"])
    return queued, (svc or service(seed)).run(
        HandlerContext(seed["jobs"], claim), seed["payload"]
    )


def test_enrichment_new_reading_and_duplicate_effect(seeded):
    original = seeded["original"]
    queued, result = run(seeded)
    assert result["reading_id"] != original["parse_run_id"]
    with psycopg.connect(seeded["dsn"]) as db:
        assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 2
        assert (
            db.execute(
                "SELECT parse_output_sha FROM doc.parse_run WHERE reading_id=%s",
                (original["parse_run_id"],),
            ).fetchone()[0]
            == original["doc_model_sha256"]
        )
        assert (
            db.execute(
                "SELECT status FROM ops.run WHERE id=%s", (queued["run_id"],)
            ).fetchone()[0]
            == "succeeded"
        )
    from railway_engine.jobs.runner import JobContext

    duplicate = seeded["jobs"].submit(
        "doc.tables_ocr@1",
        seeded["payload"],
        "scheduled",
        context=JobContext(workspace_id=seeded["workspace"], request_id=uuid4()),
    )
    assert duplicate["run_id"] == queued["run_id"]
    assert result["counters"]["flagged_cells"] >= 1


def test_killed_publication_rolls_back_reading_and_job(seeded):
    from railway_engine.documents.parse import DocumentPublisher
    from railway_engine.storage import Storage

    class KilledPublisher(DocumentPublisher):
        def publish_document(self, *args):
            result = super().publish_document(*args)
            with psycopg.connect(seeded["dsn"], autocommit=True) as killer:
                assert (
                    killer.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0]
                    == 1
                )
                killer.execute(
                    "SELECT pg_terminate_backend(%s)",
                    (self.connection.info.backend_pid,),
                )
            return result

    def factory(connection):
        return KilledPublisher(
            connection,
            Storage(seeded["store"].root, connection),
            read_connection=seeded["db"],
        )

    with pytest.raises(psycopg.Error):
        run(seeded, service(seeded, publisher_factory=factory))
    with psycopg.connect(seeded["dsn"]) as db:
        assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 1
        assert (
            db.execute(
                "SELECT count(*) FROM ops.run WHERE processor_key='doc.tables_ocr@1' AND status='succeeded'"
            ).fetchone()[0]
            == 0
        )


def test_rejects_artifact_substitution(seeded):
    seeded["payload"]["artifact_sha"] = "f" * 64
    with pytest.raises(ValueError, match="source reading"):
        run(seeded)


def test_processor_manifest_and_cli(config, capsys):
    from railway_engine.documents.tables import jobs
    from railway_engine.documents.tables.cli import main

    manifests = json.loads(Path(jobs.__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        # C's canonical schema (J receives its adapted in-memory encoding).
        from jsonschema import Draft202012Validator

        schema = json.loads((ROOT / "contracts/jobs/processor.schema.json").read_text())
        Draft202012Validator(schema).validate(manifest)
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0 and "--manifest" in capsys.readouterr().out
