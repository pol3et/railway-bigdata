"""Real provider APIs and manifest migrations; only model replies are synthetic."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        # G's completion ledger now depends on BR's reconciliation functions.
        # Use the integrated manifest, as G does, rather than a stale owner list.
        None,
        "postgresql://postgres@127.0.0.1:55451/postgres",
    ) as dsn:
        yield dsn


@pytest.fixture
def db(database):
    with psycopg.connect(database, autocommit=True) as conn:
        yield conn


@pytest.fixture
def raw_root():
    from railway_engine.data_root import data_root

    root = data_root()
    assert (root / "README.md").is_file(), "RAIL_DATA_ROOT must contain the drive marker README.md"
    parent = root / "eng-n/tests"
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="synthetic-", dir=parent) as path:
        yield Path(path)


@pytest.fixture
def harness(db, database, raw_root):
    from railway_engine.documents.news.jobs import register_processors
    from railway_engine.documents.parse.jobs import (
        register_processors as register_parse,
    )
    from railway_engine.jobs.runner import JobContext, Jobs
    from railway_engine.models import Gateway, PostgresLedger, Profile, load_settings
    from railway_engine.storage import Storage

    jobs = Jobs(database, backend="thin-ledger")
    register_processors(jobs)
    register_parse(jobs)
    source = db.execute(
        "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic N','news') RETURNING id",
        (uuid4().hex,),
    ).fetchone()[0]
    workspace = db.execute(
        "SELECT id FROM app.workspace WHERE slug='system'"
    ).fetchone()[0]
    run = db.execute(
        "INSERT INTO ops.run(processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts) VALUES ('doc.claim_extract@1',%s,'manual','system','model','synthetic-seed',50,%s,'{}',2) RETURNING id",
        (workspace, uuid4().hex),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from) VALUES ('hosted','synthetic','N',1000000,0,0,1000000,'SYNTHETIC prices only','2026-01-01')"
    )
    storage = Storage(raw_root, db)
    replies = []
    calls = []

    def remote(profile, payload):
        calls.append(payload)
        response = replies.pop(0)
        return {
            "output": response,
            "tool_call": None,
            "usage": {
                "input": 10,
                "cached": 0,
                "cache_write": 0,
                "output": 10,
                "reasoning": None,
            },
        }

    gateway = Gateway(
        PostgresLedger(database),
        storage,
        load_settings(ROOT / "config/roles.yaml"),
        Profile(
            "hosted",
            "synthetic",
            "synthetic",
            "synthetic",
            capabilities={
                "concurrency": 2,
                "input_token_upper_bound": 32768,
                "json_schema": True,
            },
        ),
        workspace_id=str(workspace),
        source_id=str(source),
        transport=remote,
    )
    jobs.budget = gateway.room_left
    return {
        "db": db,
        "database": database,
        "source": str(source),
        "workspace": str(workspace),
        "run_id": str(run),
        "storage": storage,
        "gateway": gateway,
        "replies": replies,
        "calls": calls,
        "jobs": jobs,
        "context": JobContext(workspace, uuid4()),
    }
