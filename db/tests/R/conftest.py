from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[3]
PREFIX = (
    "0001_extensions.sql",
    "0002_roles.sql",
    "0003_schemas.sql",
    "0004_app.sql",
    "0005_ops.sql",
    "0006_raw_acq.sql",
    "0007_core_tables.sql",
    "0008_stats.sql",
    "0009_entities_facts.sql",
    "0010_documents.sql",
    "0011_catalogue.sql",
    "0012_review.sql",
    "0013_evaluation.sql",
    "0014_conversation.sql",
    "0015_serving.sql",
    "0016_cross_keys.sql",
    "0018e_storage_register.sql",
    "0021d_job_reference.sql",
)


@pytest.fixture
def database():
    options = {
        "host": "127.0.0.1",
        "port": 55422,
        "user": "postgres",
        "autocommit": True,
    }
    name = "r_test_" + uuid4().hex
    with psycopg.connect(dbname="postgres", **options) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(dbname=name, **options) as conn:
                for filename in PREFIX:
                    path = ROOT / "db/migrations" / filename
                    assert path.is_file(), f"Missing R migration: {filename}"
                    conn.execute(path.read_text())
            yield dict(options, dbname=name)
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture
def db(database):
    with psycopg.connect(**database) as conn:
        yield conn


@pytest.fixture
def source(db):
    return str(
        db.execute(
            "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic R fixture','document') RETURNING id",
            ("r-" + uuid4().hex,),
        ).fetchone()[0]
    )


@pytest.fixture
def actor(db):
    return {
        "workspace_id": str(
            db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
        ),
        "user_id": None,
    }


@pytest.fixture
def store(db, source, tmp_path):
    from railway_engine.storage import Storage

    marker = tmp_path / "README.md"
    marker.write_text("Synthetic mounted drive")
    root = tmp_path / "raw"
    root.mkdir()
    return Storage(root, db, mount_marker=marker)


@pytest.fixture
def metadata(source):
    return {
        "source_id": source,
        "artifact_class": "page_image",
        "durability": "regenerable",
        "retention_class": "regenerable",
        "run_id": None,
        "media_type": "image/png",
    }


@pytest.fixture
def jobs(database):
    from psycopg.conninfo import make_conninfo

    from railway_engine.jobs import Jobs
    from railway_engine.jobs.registry import load_manifests

    service = Jobs(
        make_conninfo(**{k: v for k, v in database.items() if k != "autocommit"})
    )
    service.install_transport()
    load_manifests(
        service, [ROOT / "src/railway_engine/acquisition/gateway/processors.json"]
    )
    return service


@pytest.fixture
def context(db):
    from railway_engine.jobs import JobContext

    workspace = db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[
        0
    ]
    user = db.execute(
        "SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1"
    ).fetchone()[0]
    return JobContext(workspace_id=workspace, request_id=uuid4(), user_id=user)
