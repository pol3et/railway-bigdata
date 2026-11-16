from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[3]
from infra.containers.test_support import migrated_test_database
from psycopg.conninfo import conninfo_to_dict

OWNERS = {'G', 'R', 'DB', 'S', 'DC', 'T', 'DA', 'J', 'TC', 'PV'}

@pytest.fixture
def database():
    with migrated_test_database(OWNERS | {"TC","EI","EP"}, 'postgresql://postgres@127.0.0.1:55422/postgres') as url:
        options = dict(conninfo_to_dict(url), autocommit=True)
        yield options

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
