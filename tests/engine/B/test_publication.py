"""Real manifest migrations, T publication, R store and J processor registration."""

import io
import json
from pathlib import Path
from uuid import uuid4

import pytest
from .test_projects import csv_bytes

from railway_engine.acquisition.projects import publication, registry

ROOT = Path(__file__).resolve().parents[3]


def captured(db, data, key="projects"):
    source = publication.register_source(
        db, "test-" + uuid4().hex, "Synthetic B", "registry"
    )
    from railway_engine.storage import Storage

    root = Path.home() / "t9/<user>/data/RAILWAY/eng-b/tests" / uuid4().hex
    root.mkdir(parents=True)
    store = Storage(root, db)
    artifact = store.put(
        io.BytesIO(data),
        {
            "source_id": source,
            "artifact_class": "publisher_response",
            "durability": "original",
            "retention_class": "original",
            "run_id": None,
            "media_type": "text/csv",
        },
    )
    fetch = db.execute(
        "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES (%s,%s,'https://example.org/source','{}','manual','http','new_bytes',%s) RETURNING id",
        (source, key, artifact["sha256"]),
    ).fetchone()["id"]
    return source, artifact["sha256"], str(fetch), root


def test_real_acquisition_role_captures_and_publishes(db, tmp_path, monkeypatch):
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row
    from railway_engine.acquisition.gateway import FetchGateway
    from railway_engine.storage import Storage
    from db.tests.R.test_gateway import Transport

    monkeypatch.setenv(
        "RAIL_JOB_DATABASE_URL", make_conninfo(db.info.dsn, user="job_runner")
    )
    marker = tmp_path / "README.md"
    marker.touch()
    raw = tmp_path / "raw"
    raw.mkdir()
    data = csv_bytes("projects")
    with psycopg.connect(
        make_conninfo(db.info.dsn, user="acq_writer"),
        autocommit=True,
        row_factory=dict_row,
    ) as writer:
        assert (
            writer.execute("SELECT current_user").fetchone()["current_user"]
            == "acq_writer"
        )
        source = publication.register_source(
            writer, "role-" + uuid4().hex, "Synthetic B", "registry"
        )
        transport = Transport(
            [
                (
                    "https://public.example/robots.txt",
                    200,
                    {"content-type": "text/plain"},
                    b"User-agent: *\nAllow: /\n",
                ),
                (
                    "https://public.example/projects.csv",
                    200,
                    {"content-type": "text/csv"},
                    data,
                ),
            ]
        )
        gateway = FetchGateway(
            Storage(raw, writer, mount_marker=marker),
            transport=transport,
            resolver=lambda host, port: ["93.184.216.34"],
        )
        result = gateway.fetch(
            {
                "item_key": "projects",
                "url": "https://public.example/projects.csv",
                "method": "GET",
                "params": {},
            },
            source_id=source,
            trigger="manual",
        )
        fetch = writer.execute(
            "SELECT id FROM raw.fetch WHERE artifact_sha=%s", (result["artifact_sha"],)
        ).fetchone()["id"]
        published = publish_fixture_csv(
            writer,
            data,
            "projects",
            result["artifact_sha"],
            source,
            str(fetch),
            input_root=raw,
        )
        assert published["counters"]["source_rows"] == 1
    assert (
        db.execute("SELECT count(*) AS n FROM entity.funding_record").fetchone()["n"]
        == 1
    )


def test_cli_capture_uses_deployed_processors_without_registry_writes(
    db, tmp_path, monkeypatch
):
    from psycopg.conninfo import make_conninfo
    from railway_engine.acquisition.projects import cli

    from tempfile import TemporaryDirectory

    parent = Path.home() / "t9/<user>/data/RAILWAY/eng-int/tests"
    parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(
        "RAIL_DATABASE_URL", make_conninfo(db.info.dsn, user="acq_writer")
    )
    # Empty selection isolates startup authority; full real-role capture is above.
    monkeypatch.setattr(cli.seeds, "load", lambda path: [])
    with TemporaryDirectory(dir=parent) as raw:
        assert (
            cli.main(
                [
                    "--raw-root",
                    raw,
                    "--output",
                    str(tmp_path / "capture.json"),
                    "fetch",
                    "--seed",
                    "synthetic-empty-selection",
                ]
            )
            == 0
        )


def test_repeat_parse_no_new_reading(db):
    data = csv_bytes("projects")
    source, sha, fetch, root = captured(db, data)
    first = publish_fixture_csv(
        db, data, "projects", sha, source, fetch, input_root=root
    )
    second = publish_fixture_csv(
        db, data, "projects", sha, source, fetch, input_root=root
    )
    assert first["reading_id"] == second["reading_id"]
    assert second["duplicate"] is True
    row = db.execute(
        "SELECT amount::text,kind,qualifiers FROM fact.money_flow WHERE id IN (SELECT id FROM core.record WHERE reading_id=%s)",
        (first["reading_id"],),
    ).fetchone()
    assert row["amount"] == "57176627" and row["kind"] == "contribution_reported"
    assert row["qualifiers"]["grain"] == "project"
    assert (
        db.execute(
            "SELECT count(*) AS n FROM acq.link_ref WHERE found_in_artifact_sha=%s",
            (sha,),
        ).fetchone()["n"]
        == 1
    )


def test_changed_load_date_preserves_exact_byte_edition(db):
    data = csv_bytes("projects")
    source, sha, fetch, root = captured(db, data)
    first = publish_fixture_csv(
        db, data, "projects", sha, source, fetch, input_root=root
    )
    changed = csv_bytes("projects", LOAD_DATE="2026-11-14")
    from railway_engine.storage import Storage

    art = Storage(root, db).put(
        io.BytesIO(changed),
        {
            "source_id": source,
            "artifact_class": "publisher_response",
            "durability": "original",
            "retention_class": "original",
            "run_id": None,
            "media_type": "text/csv",
        },
    )
    f = db.execute(
        "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES (%s,'projects','https://example.org/source','{}','manual','http','new_bytes',%s) RETURNING id",
        (source, art["sha256"]),
    ).fetchone()["id"]
    second = publish_fixture_csv(
        db, changed, "projects", art["sha256"], source, str(f), input_root=root
    )
    assert first["reading_id"] != second["reading_id"]
    assert (
        db.execute(
            "SELECT count(*) AS n FROM core.edition WHERE dataset_id=%s",
            (first["dataset_id"],),
        ).fetchone()["n"]
        == 2
    )


def test_killed_publication_rolls_back(db):
    data = csv_bytes("projects")
    source, sha, fetch, root = captured(db, data)
    with pytest.raises(RuntimeError), db.transaction():
        publish_fixture_csv(db, data, "projects", sha, source, fetch, input_root=root)
        raise RuntimeError("Simulated death before transaction commit")
    assert (
        db.execute(
            "SELECT count(*) AS n FROM core.dataset WHERE source_id=%s", (source,)
        ).fetchone()["n"]
        == 0
    )
    assert (
        db.execute(
            "SELECT count(*) AS n FROM acq.link_ref WHERE found_in_artifact_sha=%s",
            (sha,),
        ).fetchone()["n"]
        == 0
    )
    result = publish_fixture_csv(
        db, data, "projects", sha, source, fetch, input_root=root
    )
    assert not result["duplicate"]


def test_processor_manifests_use_real_contracts():
    from railway_engine.jobs.registry import handler_for, validate_manifest

    manifests = registry.manifests()
    assert {m["processor_key"] for m in manifests} == {
        "acq.projects_parse@1",
        "acq.notice_parse@1",
        "acq.feed_poll@1",
    }
    for m in manifests:
        validate_manifest(m)
        assert callable(handler_for(m))
        assert m["cost_class"] == "none" and m["model_role_label"] is None
        name = m["processor_key"].split("@")[0]
        assert m["payload_schema"] == json.loads(
            (ROOT / f"contracts/jobs/{name}.payload.schema.json").read_text()
        )


def test_participant_publication_uses_real_writer(db):
    data = csv_bytes("beneficiaries")
    source, sha, fetch, root = captured(db, data, "beneficiaries")
    first = publish_fixture_csv(
        db, data, "beneficiaries", sha, source, fetch, input_root=root
    )
    second = publish_fixture_csv(
        db, data, "beneficiaries", sha, source, fetch, input_root=root
    )
    assert first["reading_id"] == second["reading_id"]
    assert (
        db.execute("SELECT count(*) AS n FROM entity.party_role").fetchone()["n"] == 1
    )


def test_participant_killed_publication_rolls_back(db):
    data = csv_bytes("beneficiaries")
    source, sha, fetch, root = captured(db, data, "beneficiaries")
    with pytest.raises(RuntimeError), db.transaction():
        publish_fixture_csv(
            db, data, "beneficiaries", sha, source, fetch, input_root=root
        )
        raise RuntimeError("Publication interrupted before commit")
    assert (
        db.execute("SELECT count(*) AS n FROM entity.party_role").fetchone()["n"] == 0
    )
    publish_fixture_csv(db, data, "beneficiaries", sha, source, fetch, input_root=root)
    assert (
        db.execute("SELECT count(*) AS n FROM entity.party_role").fetchone()["n"] == 1
    )


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


def publish_fixture_csv(
    db, data, kind, sha, source_id, fetch_id, *, input_root, **kwargs
):
    """This fixture's exact CSV is the complete input to its isolated parser."""
    from railway_engine.storage import Storage
    from railway_engine.documents.publication.lineage import register_capture_inputs
    from railway_engine.acquisition.projects.portfolio import PARSER_VERSION

    marker = Path(input_root).parent / "README.md"
    storage = Storage(input_root, db, mount_marker=marker if marker.is_file() else None)
    with db.transaction():
        pin = register_capture_inputs(
            db,
            storage,
            source_id=source_id,
            sha=sha,
            processor_key="acq.projects_parse@1",
            processor_version=kwargs.get("parser_version", PARSER_VERSION),
            settings={"kind": kind, "fixture": "B"},
            code_path=__file__,
        )
        return publication.publish_csv(
            db, data, kind, sha, source_id, fetch_id, input_manifest_sha=pin, **kwargs
        )
