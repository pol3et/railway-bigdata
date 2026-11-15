from types import SimpleNamespace
from uuid import uuid4

import pytest


def test_configured_parse_binds_storage_aware_q_ports(publication, db, database, handoff, policy, tmp_path, monkeypatch):
    import json
    from psycopg.conninfo import make_conninfo
    from railway_engine.documents.parse.jobs import processor_manifests
    from railway_engine.documents.parse.service import configured_service
    from railway_engine.documents.tables import ScanReader
    from railway_engine.jobs import JobContext

    _publisher, draft, _images, _tables, _context, storage = publication
    db.commit()
    config = {
        'policy': policy, 'embedding': {'embedding_model':'synthetic','model_revision':'fixture/1','keyword_engine':'builtin'},
        'claims': {'model':'synthetic','prompt_version':'fixture/1'},
        'publisher_family':'generic', 'docling_artifacts_path':str(tmp_path),
        'output_dir':str(tmp_path),
        'ocr_config':{'engine':'tesseract','version':'5.3.0','languages':['hun','deu','eng'],'dpi':300},
    }
    path = tmp_path / 'parser.json'
    path.write_text(json.dumps(config))
    monkeypatch.setenv('RAIL_PARSE_CONFIG', str(path))
    monkeypatch.setenv('RAIL_RAW_ROOT', str(storage.root))
    monkeypatch.setenv('RAIL_ADMIN_RO_DATABASE_URL', make_conninfo(database, user='admin_ro'))
    monkeypatch.setenv('RAIL_DATABASE_URL', make_conninfo(database, user='doc_writer'))
    ctx = SimpleNamespace(request=JobContext(**handoff['context']), claim=SimpleNamespace(
        run={'id':draft['parse']['job_id']}, processor=processor_manifests(config)[0]))
    with configured_service(ctx, handoff) as service:
        scanner = getattr(service.parser.scan_reader, '__self__', None)
        assert isinstance(scanner, ScanReader)
        assert scanner.storage is service.parser.storage
        assert scanner.run_id == draft['parse']['job_id']
        opened = []
        original = service.parser.storage.open
        def traced(sha, options):
            opened.append((sha, options))
            return original(sha, options)
        monkeypatch.setattr(service.parser.storage, 'open', traced)
        service.tables(draft)
        assert opened and opened[0][0] == handoff['artifact_sha256']
        assert opened[0][1]['actor_context']['workspace_id'] == handoff['context']['workspace_id']


def test_parse_job_publishes_and_continues_under_same_fence(
    publication, parser, db, handoff, hints, policy, tmp_path
):
    from railway_engine.documents.parse.service import ParseService

    publisher, draft, images, tables, context, _storage = publication
    parser.run_id = draft["parse"]["job_id"]
    calls = []

    class Jobs:
        def publication(self, claim):
            return db.transaction()

        def complete(self, claim, result, *, connection, continuations):
            assert connection is db
            assert db.execute("SELECT count(*) FROM doc.passage").fetchone()[0] > 0
            calls.extend(continuations)

    # Context manager must yield the connection, as J's fence does.
    from contextlib import contextmanager

    @contextmanager
    def fence(claim):
        with db.transaction():
            yield db

    jobs = Jobs()
    jobs.publication = fence
    ctx = SimpleNamespace(
        jobs=jobs, claim=SimpleNamespace(run={"id": draft["parse"]["job_id"]})
    )
    service = ParseService(
        parser,
        lambda sha: images,
        lambda model: tables,
        lambda connection: publisher,
        context,
        policy=policy,
        embedding={
            "embedding_model": "synthetic",
            "model_revision": "fixture/1",
            "keyword_engine": "builtin",
        },
        claims={"model": "synthetic", "prompt_version": "fixture/1"},
        output_dir=tmp_path,
    )
    result = service.run(ctx, handoff)
    assert result["status"] == "text_ready"
    import json

    manifest = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert manifest["measurements"]["character_count"] > 200
    assert all(s["matched"] for s in manifest["measurements"]["quote_samples"])
    assert {x["processor_key"] for x in calls} == {"doc.embed@1", "doc.claim_extract@1"}
    assert all(x["priority_class"] == "scheduled" for x in calls)


def test_manifest_identity_changes_for_page_selection():
    from railway_engine.documents.parse.jobs import processor_manifests

    manifest = processor_manifests()[1]
    payload = {
        "artifact_sha256": "a" * 64,
        "pages": [1],
        "language_hint": "en",
        "doc_type_hint": "report",
        "retention": "original_bytes",
        "display": "full",
        "rights_case": "R0",
    }
    first = manifest["idempotency_template"].format_map(payload)
    payload["pages"] = [2]
    assert first != manifest["idempotency_template"].format_map(payload)


def test_cli_component_help(capsys):
    from railway_engine.documents.parse.cli import main

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "--manifest" in capsys.readouterr().out


def test_processor_configuration_changes_identity():
    from railway_engine.documents.parse.jobs import processor_manifests

    first = processor_manifests(config={"reader_revision": "v1"})[0]
    second = processor_manifests(config={"reader_revision": "v2"})[0]
    assert first["idempotency_template"] != second["idempotency_template"]


def test_real_runner_registration_and_duplicate(database, handoff):
    import psycopg

    from railway_engine.documents.parse.jobs import register_processors
    from railway_engine.jobs.runner import JobContext, Jobs

    jobs = Jobs(database, backend="thin-ledger")
    register_processors(jobs)
    with psycopg.connect(database) as db:
        workspace = db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
    context = JobContext(workspace_id=workspace, request_id=uuid4())
    first = jobs.submit("doc.parse@1", handoff, "scheduled", context=context)
    second = jobs.submit("doc.parse@1", handoff, "scheduled", context=context)
    assert first["run_id"] == second["run_id"]
    claim = jobs.claim("e-test", lanes=["doc"], queue_keys=["documents"])
    assert claim.run["id"] == first["run_id"]


def test_real_runner_fence_rolls_back_if_continuation_fails(
    publication, parser, db, database, handoff, policy
):
    from dataclasses import asdict

    import psycopg

    from railway_engine.documents.parse import DocumentPublisher
    from railway_engine.documents.parse.service import ParseService
    from railway_engine.jobs.runner import JobContext, Jobs
    from railway_engine.jobs.worker import HandlerContext

    _publisher, _draft, images, tables, context, storage = publication
    workspace = db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
    db.commit()
    jobs = Jobs(database, backend="thin-ledger")
    request = JobContext(workspace_id=workspace, request_id=uuid4())
    handoff["context"] = {
        k: str(v) if v is not None else None for k, v in asdict(request).items()
    }
    queued = jobs.submit("doc.parse@1", handoff, "scheduled", context=request)
    claim = jobs.claim("e-fenced", lanes=["doc"], queue_keys=["documents"])
    parser.run_id = str(claim.run["id"])
    with (
        psycopg.connect(database, autocommit=True) as metadata,
        psycopg.connect(database, autocommit=True) as registration,
    ):
        storage.db = registration

        def writer(connection):
            from railway_engine.storage import Storage

            return DocumentPublisher(
                connection, Storage(storage.root, connection), read_connection=metadata
            )

        service = ParseService(
            parser,
            lambda sha: images,
            lambda d: tables,
            writer,
            context,
            policy=policy,
            embedding={
                "embedding_model": "synthetic",
                "model_revision": "fixture/1",
                "keyword_engine": "builtin",
            },
            claims={"model": "synthetic", "prompt_version": "fixture/1"},
        )
        # F is not registered in this test: J must roll back success AND E's rows.
        with pytest.raises(ValueError, match="unregistered processor"):
            service.run(HandlerContext(jobs, claim), handoff)
        assert metadata.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
        assert (
            metadata.execute(
                "SELECT status FROM ops.run WHERE id=%s", (queued["run_id"],)
            ).fetchone()[0]
            == "running"
        )
