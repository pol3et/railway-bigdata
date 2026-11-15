from datetime import UTC, datetime, timedelta
import importlib.util
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from railway_engine.db.serving import ServingStore


def implementation():
    assert importlib.util.find_spec("railway_engine.tools.evidence"), "TE snapshot is missing"
    from railway_engine.tools.evidence.snapshot import freeze, load
    return freeze, load


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=30)).isoformat()


def test_freeze_values_identities_and_exact_capture_under_real_role(db, ctx):
    freeze, load = implementation()
    name = "te_" + uuid4().hex
    db.execute(sql.SQL("CREATE ROLE {} INHERIT").format(sql.Identifier(name)))
    try:
        db.execute(sql.SQL("GRANT rail_stats_reader, rail_catalog_reader, rail_record_reader, rail_result_reader, rail_result_writer TO {}").format(sql.Identifier(name)))
        db.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(name)))
        handle = freeze(db, ctx, expires_at=expiry())
        manifest = load(db, ctx, handle)
        assert manifest["version"] == 1
        assert len(manifest["observations"]) > 8
        assert all(isinstance(o["value_num"], str) for o in manifest["observations"] if o["value_num"] is not None)
        hu = next(o for o in manifest["observations"] if o["period_key"] == "2010" and o["value_num"] == "7653")
        capture = next(c for c in manifest["captures"] if c["record_id"] == hu["record_id"])
        assert capture["reading_id"] == hu["reading_id"]
        assert capture["selector"] and capture["fetch_id"] and capture["artifact_sha"]
        assert capture["requested_uri"] == "https://example.test/publisher-fixture"
        assert load(db, ctx, handle) == manifest
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT * FROM core.record")
    finally:
        db.execute("RESET ROLE")
        db.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))


def test_manifest_scope_denied(db, ctx):
    freeze, load = implementation()
    handle = freeze(db, ctx, expires_at=expiry())
    other = ServingStore(db).create_conversation(ctx | {"conversation_id": None, "agent_run_id": None, "tool_call_id": None}, "Other")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        load(db, ctx | {"conversation_id": str(other)}, handle)


def test_terminal_and_expired_turn_cannot_commit_snapshot(db, ctx):
    freeze, _ = implementation()
    with pytest.raises((psycopg.errors.QueryCanceled, psycopg.errors.ObjectNotInPrerequisiteState)):
        freeze(db, ctx, expires_at="2000-01-01T00:00:00Z")
    ServingStore(db).finish_run(ctx, ctx["agent_run_id"], {"status": "cancelled"})
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        freeze(db, ctx, expires_at=expiry())
