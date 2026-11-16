"""Exercise a real applied prefix, old queued jobs, and transactional upgrade."""

import json
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from infra.containers import platform_ops
from infra.containers.test_support import migrated_test_database
from railway_engine.acquisition.projects.registry import manifests
from railway_engine.jobs import JobContext, Jobs

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = "0037a_producer_registry_v2.sql"
INPUTS_MIGRATION = "0029i_statistics_registry_inputs.sql"


def current():
    return [
        *json.loads(
            (
                ROOT / "src/railway_engine/acquisition/gateway/processors.json"
            ).read_text()
        ),
        json.loads(
            (ROOT / "src/railway_engine/acquisition/stats/processors.json").read_text()
        ),
        *manifests(),
    ]


@pytest.fixture
def upgrade(monkeypatch):
    files = platform_ops.migration_files(ROOT)
    prefix = files[
        : next((i for i, p in enumerate(files) if p.name == MIGRATION), len(files))
    ]
    with monkeypatch.context() as patch:
        patch.setattr(platform_ops, "migration_files", lambda *a, **kw: prefix)
        with migrated_test_database(
            None, "postgresql://postgres@127.0.0.1:55430/postgres"
        ) as url:
            patch.undo()
            with psycopg.connect(url, autocommit=True, row_factory=dict_row) as db:
                jobs = Jobs(url)
                jobs.install_transport()
                old = json.loads(
                    (ROOT / "tests/fixtures/PV/registry-v1.json").read_text()
                )
                for manifest in current():
                    jobs.register(manifest | old.get(manifest["processor_key"], {}))
                yield db, jobs


def apply(db):
    platform_ops.migrate(ROOT, db.info.dsn)


def test_registry_upgrade_retains_queued_v1(upgrade):
    db, jobs = upgrade
    context = JobContext(
        workspace_id=db.execute(
            "SELECT id FROM app.workspace WHERE slug='system'"
        ).fetchone()["id"],
        request_id=uuid4(),
    )
    payload = dict(
        artifact_sha="a" * 64,
        parser_id="cinea_csv:projects",
        parser_version="1",
        config_digest="b" * 64,
        source_id=str(uuid4()),
        captured_at="2026-01-01T00:00:00Z",
    )
    run = jobs.submit("acq.projects_parse@1", payload, "scheduled", context=context)
    before = db.execute(
        "SELECT * FROM ops.run WHERE id=%s", (run["run_id"],)
    ).fetchone()
    stats_payload = payload | dict(parser_id="sza0016")
    stats_run = jobs.submit(
        "acq.stats_parse@1", stats_payload, "scheduled", context=context
    )
    stats_before = db.execute(
        "SELECT * FROM ops.run WHERE id=%s", (stats_run["run_id"],)
    ).fetchone()
    apply(db)
    for _ in range(2):
        for manifest in current():
            jobs.register(manifest)
    assert (
        db.execute("SELECT * FROM ops.run WHERE id=%s", (run["run_id"],)).fetchone()
        == before
    )
    assert (
        jobs.submit("acq.projects_parse@1", payload, "scheduled", context=context)[
            "duplicate_of"
        ]
        == run["run_id"]
    )

    assert (
        db.execute(
            "SELECT * FROM ops.run WHERE id=%s", (stats_run["run_id"],)
        ).fetchone()
        == stats_before
    )
    assert (
        jobs.submit("acq.stats_parse@1", stats_payload, "scheduled", context=context)[
            "duplicate_of"
        ]
        == stats_run["run_id"]
    )
    proven = stats_payload | dict(fetch_id=str(uuid4()), input_manifest_sha="c" * 64)
    pinned = jobs.submit("acq.stats_parse@1", proven, "scheduled", context=context)
    assert (
        jobs.submit("acq.stats_parse@1", proven, "scheduled", context=context)[
            "duplicate_of"
        ]
        == pinned["run_id"]
    )


def test_original_registry_migration_noops_at_its_own_prefix(upgrade, monkeypatch):
    db, _ = upgrade
    files = platform_ops.migration_files(ROOT)
    prefix = files[: next(i for i, p in enumerate(files) if p.name == MIGRATION) + 1]
    with monkeypatch.context() as patch:
        patch.setattr(platform_ops, "migration_files", lambda *a, **kw: prefix)
        apply(db)
    before = db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
    with db.transaction():
        db.execute((ROOT / "db/migrations" / MIGRATION).read_text(), prepare=False)
    assert (
        db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
        == before
    )


def test_input_registry_migration_refuses_unknown_schema(db):
    jobs = Jobs(db.info.dsn)
    manifest = next(m for m in current() if m["processor_key"] == "acq.stats_parse@1")
    jobs.register(manifest)
    with db.transaction():
        db.execute("ALTER TABLE ops.processor DISABLE TRIGGER reject_change")
        db.execute(
            "UPDATE ops.processor SET payload_schema=%s WHERE processor_key='acq.stats_parse@1'",
            (Jsonb({"type": "string"}),),
        )
        db.execute("ALTER TABLE ops.processor ENABLE TRIGGER reject_change")
    before = db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
    with pytest.raises(psycopg.Error, match="REGISTRY_SCHEMA_DRIFT"), db.transaction():
        db.execute(
            (ROOT / "db/migrations" / INPUTS_MIGRATION).read_text(), prepare=False
        )
    assert (
        db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
        == before
    )


def test_registry_fresh_install(db):
    for _ in range(2):
        for manifest in current():
            Jobs(db.info.dsn).register(manifest)
    before = db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
    with db.transaction():
        db.execute(
            (ROOT / "db/migrations" / INPUTS_MIGRATION).read_text(), prepare=False
        )
    assert (
        db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
        == before
    )
    assert (
        db.execute(
            "SELECT count(*) AS n FROM information_schema.tables WHERE table_schema IN ('raw','acq','core','stats','entity','fact','doc','catalog','review','eval','app','conv','serve','ops') AND table_type='BASE TABLE'"
        ).fetchone()["n"]
        == json.loads((ROOT / "contracts/migrations.json").read_text())[
            "business_table_count"
        ]
    )


@pytest.mark.parametrize("field", ["payload_schema", "result_schema"])
def test_registry_unknown_schema_refused(upgrade, field):
    db, jobs = upgrade
    key = "acq.stats_parse@1" if field == "payload_schema" else "acq.fetch@1"
    with db.transaction():
        db.execute("ALTER TABLE ops.processor DISABLE TRIGGER reject_change")
        db.execute(
            f"UPDATE ops.processor SET {field}=%s WHERE processor_key=%s",
            (Jsonb({"type": "string"}), key),
        )
        db.execute("ALTER TABLE ops.processor ENABLE TRIGGER reject_change")
    before = db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
    with pytest.raises(psycopg.Error, match="REGISTRY_SCHEMA_DRIFT"):
        apply(db)
    assert (
        db.execute("SELECT * FROM ops.processor ORDER BY processor_key").fetchall()
        == before
    )


def test_registry_running_job_refused(upgrade):
    db, jobs = upgrade
    context = JobContext(
        workspace_id=db.execute(
            "SELECT id FROM app.workspace WHERE slug='system'"
        ).fetchone()["id"],
        request_id=uuid4(),
    )
    jobs.submit(
        "acq.fetch@1",
        dict(
            source_id=str(uuid4()),
            item=dict(
                item_key="x", url="https://example.org/x", method="GET", params={}
            ),
            window="x",
            artifact_class="publisher_response",
        ),
        "scheduled",
        context=context,
    )
    assert jobs.claim("PV", lanes=["net"], queue_keys=["net"])
    with pytest.raises(psycopg.Error, match="REGISTRY_JOBS_RUNNING"):
        apply(db)


def test_registry_upgrade_blocks_concurrent_admission(upgrade):
    db, jobs = upgrade
    context = JobContext(
        workspace_id=db.execute(
            "SELECT id FROM app.workspace WHERE slug='system'"
        ).fetchone()["id"],
        request_id=uuid4(),
    )
    from psycopg.conninfo import make_conninfo

    other = Jobs(make_conninfo(db.info.dsn, options="-c lock_timeout=100ms"))
    with db.transaction():
        db.execute((ROOT / "db/migrations" / MIGRATION).read_text(), prepare=False)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            other.submit(
                "acq.fetch@1",
                dict(
                    source_id=str(uuid4()),
                    item=dict(
                        item_key="x",
                        url="https://example.org/x",
                        method="GET",
                        params={},
                    ),
                    window="x",
                    artifact_class="publisher_response",
                ),
                "scheduled",
                context=context,
            )
    assert db.execute("SELECT count(*) AS n FROM ops.run").fetchone()["n"] == 0
