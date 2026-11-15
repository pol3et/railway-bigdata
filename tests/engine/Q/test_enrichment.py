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
        None,
        "postgresql://postgres@127.0.0.1:55450/postgres",
    ) as dsn:
        yield dsn


@pytest.fixture
def seeded(database, make_draft, config, request):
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
        is_scan = getattr(request, "param", None) == "scan"
        data = synthetic_pdf("" if is_scan else "12.50")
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
        if is_scan:
            draft["blocks"] = []
            draft["tables"] = []
            draft["pages"][0]["signals"]["text_chars"] = 0
            draft["pages"][0].update(
                text_available=False,
                status="needs_review",
                route={"reader": "ocr", "escalations": ["ocr_unavailable"]},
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
            draft,
            images,
            normalized,
            context,
            input_manifest=__import__(
                "railway_engine.documents.publication.lineage",
                fromlist=["parse_inputs"],
            ).parse_inputs(
                draft, images, context, settings={"fixture": "Q"}, code_path=__file__
            ),
            family_update=dict(
                families=["passages", "tables"], pages=None, expected_manifest_sha=None
            ),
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
            "actor": actor,
            "run_id": str(run),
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
        def publish_document(self, *args, **kwargs):
            result = super().publish_document(*args, **kwargs)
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
        db.execute(
            "UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE processor_key='doc.tables_ocr@1' AND status='running'"
        )
    assert seeded["jobs"].reap() == 1
    from railway_engine.jobs.worker import HandlerContext

    retry = seeded["jobs"].claim("q-retry", lanes=["doc"], queue_keys=["documents"])
    assert retry.run["attempt"] == 2
    result = service(seeded).run(
        HandlerContext(seeded["jobs"], retry), seeded["payload"]
    )
    assert result["reading_id"] != seeded["original"]["parse_run_id"]
    with psycopg.connect(seeded["dsn"]) as db:
        assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 2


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


def test_cli_queues_document_manifest(seeded, monkeypatch, tmp_path, capsys):
    from railway_engine.cli import main

    actor = {"workspace_id": str(seeded["workspace"]), "request_id": str(uuid4())}
    manifest = tmp_path / "documents.json"
    manifest.write_text(
        json.dumps({"documents": [{**seeded["payload"], "context": actor}]})
    )
    config = tmp_path / "tables-config.json"
    config.write_text(json.dumps(seeded["config"]))
    monkeypatch.setenv("RAIL_TABLES_CONFIG", str(config))
    monkeypatch.setenv("RAIL_JOB_DATABASE_URL", seeded["dsn"])
    assert main(["component", "documents.tables", "--manifest", str(manifest)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["documents"][0]["queued"]["run_id"]


@pytest.mark.parametrize("seeded", ["scan"], indirect=True)
def test_unavailable_scan_preserves_registered_page_images(seeded):
    _, result = run(seeded)
    assert result["failures"][0]["code"] == "scan_unavailable"
    with psycopg.connect(seeded["dsn"]) as db:
        pages = db.execute(
            "SELECT status,image_sha_thumb,image_sha_view FROM doc.page ORDER BY reading_id"
        ).fetchall()
    assert len(pages) == 2 and pages[0] == pages[1]
    assert pages[0][0] == "needs_review" and all(pages[0][1:])


@pytest.mark.parametrize("seeded", ["scan"], indirect=True)
def test_ocr_words_registered_with_real_storage(seeded, ocr_config):
    from railway_engine.documents.tables import ScanReader

    reader = ScanReader(
        seeded["store"],
        actor_context=seeded["actor"],
        run_id=seeded["run_id"],
        backend=lambda image, config: [
            {"text": "árvíztűrő", "bbox": [10, 10, 100, 50], "confidence": 50}
        ],
    )
    result = reader.read_scan_page(seeded["payload"]["artifact_sha"], 1, ocr_config)
    row = (
        seeded["db"]
        .execute(
            "SELECT artifact_class,source_artifact_sha FROM raw.artifact WHERE sha256=%s",
            (result["word_artifact_sha"],),
        )
        .fetchone()
    )
    assert row == ("ocr_words", seeded["payload"]["artifact_sha"])
    assert result["status"] == "needs_review"
