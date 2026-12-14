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

    from railway_engine.data_root import data_root, default_marker
    marker = Path(default_marker())
    assert marker.is_file()
    parent = data_root() / "fixtures/Q"
    parent.mkdir(parents=True, exist_ok=True)
    is_scan = getattr(request, "param", None) in {"scan", "scan_ocr"}
    if getattr(request, "param", None) == "scan_ocr":
        config["ocr_config"] = request.getfixturevalue("ocr_config")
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
    _, result = run(
        seeded,
        service(
            seeded,
            embedding=dict(
                embedding_model="synthetic",
                model_revision="1",
                keyword_engine="builtin",
            ),
        ),
    )
    assert result["failures"][0]["code"] == "scan_unavailable"
    models = []
    with psycopg.connect(seeded["dsn"]) as db:
        for reading in (seeded["original"]["parse_run_id"], result["reading_id"]):
            status, counters = db.execute(
                "SELECT status,counters FROM core.reading WHERE id=%s", (reading,)
            ).fetchone()
            assert status == "failed" and counters["parse_result"]["status"] == "failed"
            with seeded["store"].open(
                counters["parse_result"]["doc_model_sha256"],
                {"purpose": "test", "actor_context": seeded["actor"]},
            ) as stream:
                models.append(json.load(stream))
            for page in counters["parse_recovery"]["images"]["pages"]:
                for key in ("image_sha_thumb", "image_sha_view"):
                    seeded["store"].verify_integrity(page[key])
        assert db.execute("SELECT count(*) FROM doc.page").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 0
        assert (
            db.execute(
                "SELECT count(*) FROM ops.run WHERE processor_key='doc.embed@1'"
            ).fetchone()[0]
            == 0
        )
    assert models[0]["pages"] == models[1]["pages"]
    assert models[0]["pages"][0]["status"] == "needs_review"
    assert all(models[0]["pages"][0]["images"].values())
    assert models[0]["blocks"] == models[1]["blocks"] == []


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


@pytest.mark.parametrize("seeded", ["scan_ocr"], indirect=True)
def test_failed_scan_becomes_ready_only_after_ocr_publishes_passages(seeded):
    """Scripted OCR output, real retained blank PDF, storage and publication."""
    from railway_engine.documents.tables import ScanReader

    original = seeded["original"]["parse_run_id"]
    before = (
        seeded["db"]
        .execute("SELECT to_jsonb(r) FROM core.reading r WHERE id=%s", (original,))
        .fetchone()[0]
    )
    assert before["status"] == "failed"
    assert (
        seeded["db"].execute("SELECT count(*) FROM agent_v.passages").fetchone()[0] == 0
    )
    scanner = ScanReader(
        seeded["store"],
        actor_context=seeded["actor"],
        run_id=seeded["run_id"],
        backend=lambda image, config: [
            {"text": "árvíztűrő", "bbox": [10, 10, 100, 50], "confidence": 95}
        ],
    )
    _, result = run(seeded, service(seeded, scan_reader=scanner))
    db = seeded["db"]
    assert (
        db.execute(
            "SELECT status FROM core.reading WHERE id=%s", (result["reading_id"],)
        ).fetchone()[0]
        == "published"
    )
    doc = db.execute(
        "SELECT document_id FROM doc.passage WHERE reading_id=%s",
        (result["reading_id"],),
    ).fetchone()[0]
    assert db.execute(
        "SELECT doc.has_readable_passages(%s,%s)", (result["reading_id"], doc)
    ).fetchone()[0]
    assert db.execute(
        "SELECT text FROM agent_v.passages WHERE reading_id=%s", (result["reading_id"],)
    ).fetchall() == [("árvíztűrő",)]
    assert (
        db.execute(
            "SELECT to_jsonb(r) FROM core.reading r WHERE id=%s", (original,)
        ).fetchone()[0]
        == before
    )
    pin = db.execute(
        "SELECT input_manifest_sha FROM core.reading WHERE id=%s",
        (result["reading_id"],),
    ).fetchone()[0]
    body = db.execute(
        "SELECT body FROM raw.manifest WHERE sha256=%s", (pin,)
    ).fetchone()[0]
    assert body["parent_manifests"] == [
        before["counters"]["parse_recovery"]["input_manifest_sha"]
    ]
    assert (seeded["original"]["doc_model_sha256"], "attachment") in {
        (x["sha256"], x["role"]) for x in body["inputs"]
    }


@pytest.mark.parametrize("seeded", ["scan"], indirect=True)
def test_failed_scan_without_explicit_recovery_inputs_is_refused(seeded):
    from psycopg.types.json import Jsonb

    legacy = str(uuid4())
    seeded["db"].execute(
        "INSERT INTO core.reading SELECT (jsonb_populate_record(NULL::core.reading,to_jsonb(r)||%s)).* FROM core.reading r WHERE id=%s",
        (
            Jsonb(
                dict(
                    id=legacy,
                    config_digest=hashlib.sha256(legacy.encode()).hexdigest(),
                    counters={
                        "parse_result": seeded["original"],
                        "reason": "NO_READABLE_TEXT",
                    },
                )
            ),
            seeded["original"]["parse_run_id"],
        ),
    )
    seeded["payload"]["reading_id"] = legacy
    with pytest.raises(ValueError, match="explicit recovery inputs"):
        run(seeded)
    assert seeded["db"].execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0


@pytest.mark.parametrize("seeded", ["scan"], indirect=True)
def test_failed_scan_corrupt_page_image_is_refused(seeded):
    with seeded["store"].open(
        seeded["original"]["doc_model_sha256"],
        {"purpose": "test", "actor_context": seeded["actor"]},
    ) as stream:
        model = json.load(stream)
    sha = model["pages"][0]["images"]["view_sha256"]
    key = (
        seeded["db"]
        .execute("SELECT storage_key FROM raw.artifact WHERE sha256=%s", (sha,))
        .fetchone()[0]
    )
    (seeded["store"].root / key).write_bytes(b"corrupt retained page")
    from railway_engine.storage.store import IntegrityError

    with pytest.raises(IntegrityError, match="SHA-256"):
        run(seeded)
    assert seeded["db"].execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
