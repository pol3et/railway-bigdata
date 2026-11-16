from datetime import UTC, datetime, timedelta
import importlib.util
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from railway_engine.db.serving import ServingStore


def implementation():
    assert importlib.util.find_spec("railway_engine.tools.evidence"), (
        "TE snapshot is missing"
    )
    from railway_engine.tools.evidence.snapshot import freeze, load

    return freeze, load


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=30)).isoformat()


def test_freeze_values_identities_and_exact_capture_under_real_role(db, ctx):
    freeze, load = implementation()
    name = "te_" + uuid4().hex
    db.execute(sql.SQL("CREATE ROLE {} INHERIT").format(sql.Identifier(name)))
    try:
        db.execute(
            sql.SQL(
                "GRANT rail_stats_reader, rail_catalog_reader, rail_record_reader, rail_document_reader, rail_result_reader, rail_result_writer TO {}"
            ).format(sql.Identifier(name))
        )
        db.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(name)))
        handle = freeze(db, ctx, expires_at=expiry())
        manifest = load(db, ctx, handle)
        assert manifest["version"] == 2
        assert len(manifest["observations"]) > 8
        assert all(
            isinstance(o["value_num"], str)
            for o in manifest["observations"]
            if o["value_num"] is not None
        )
        hu = next(
            o
            for o in manifest["observations"]
            if o["period_key"] == "2010" and o["value_num"] == "7653"
        )
        capture = next(
            c for c in manifest["captures"] if c["record_id"] == hu["record_id"]
        )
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
    from railway_engine.calculations import CalculationError

    freeze, load = implementation()
    handle = freeze(db, ctx, expires_at=expiry())
    other = ServingStore(db).create_conversation(
        ctx | {"conversation_id": None, "agent_run_id": None, "tool_call_id": None},
        "Other",
    )
    with pytest.raises(CalculationError) as denied:
        load(db, ctx | {"conversation_id": str(other)}, handle)
    assert denied.value.code == "SCOPE_MISMATCH"


def test_terminal_and_expired_turn_cannot_commit_snapshot(db, ctx):
    freeze, _ = implementation()
    with pytest.raises(
        (psycopg.errors.QueryCanceled, psycopg.errors.ObjectNotInPrerequisiteState)
    ):
        freeze(db, ctx, expires_at="2000-01-01T00:00:00Z")
    ServingStore(db).finish_run(ctx, ctx["agent_run_id"], {"status": "cancelled"})
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        freeze(db, ctx, expires_at=expiry())


def test_publication_after_freeze_cannot_change_the_manifest(db, ctx, tmp_path):
    from io import BytesIO
    from pathlib import Path
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    from railway_engine.storage import Storage

    freeze, load = implementation()
    handle = freeze(db, ctx, expires_at=expiry())
    before = load(db, ctx, handle)
    original = (
        Path(__file__).resolve().parents[2] / "fixtures/K/rail_pa_total.csv"
    ).read_bytes()
    assert b"7653" in original
    data = original.replace(
        b"7653", b"7654"
    )  # Explicit synthetic correction, immutable new capture.
    marker = tmp_path / "correction-marker" / "README.md"
    marker.parent.mkdir()
    marker.write_text("Synthetic test mount")
    raw = marker.parent / "raw"
    raw.mkdir()
    source = db.execute(
        "SELECT id FROM raw.source WHERE source_key='eurostat-statistics'"
    ).fetchone()[0]
    artifact = Storage(raw, db, mount_marker=marker).put(
        BytesIO(data),
        dict(
            source_id=str(source),
            artifact_class="publisher_response",
            durability="original",
            retention_class="original",
            run_id=None,
            media_type="text/csv",
        ),
    )
    fetch = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
        VALUES(%s,'rail_pa_total','https://example.test/correction','{}','manual','http','new_bytes',%s) RETURNING id""",
        (source, artifact["sha256"]),
    ).fetchone()[0]
    from railway_engine.documents.publication.lineage import register_capture_inputs
    from railway_engine.acquisition.stats.parser import VERSION

    pin = register_capture_inputs(
        db,
        Storage(raw, db, mount_marker=marker),
        source_id=source,
        sha=artifact["sha256"],
        processor_key="acq.stats_parse@1",
        processor_version=VERSION,
        settings={"fixture": "TE-correction", "dataset": "rail_pa_total"},
        code_path=__file__,
    )
    publish_batch(
        db,
        parse_bytes(data, "rail_pa_total"),
        source_id=source,
        fetch_id=fetch,
        input_manifest_sha=pin,
    )
    latest = db.execute(
        "SELECT value_num FROM agent_v.observations_at(clock_timestamp(),clock_timestamp()) WHERE value_num=7654"
    ).fetchall()
    assert latest, "The new publication must actually become visible to a new task"
    assert load(db, ctx, handle) == before
    assert all(c["fetch_id"] != str(fetch) for c in before["captures"])


def test_snapshot_limit_and_cancellation_rollback(db, ctx, monkeypatch):
    import asyncio
    from railway_engine.calculations import CalculationError
    from railway_engine.tools.evidence import snapshot

    baseline = db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0]
    with monkeypatch.context() as m:
        m.setattr(snapshot, "MAX_ROWS", 0)
        with pytest.raises(CalculationError) as error:
            snapshot.freeze(db, ctx, expires_at=expiry())
        assert error.value.code == "ROW_LIMIT_EXCEEDED"
    cancel = asyncio.Event()
    cancel.set()
    with pytest.raises(TimeoutError):
        snapshot.freeze(db, ctx, expires_at=expiry(), cancel=cancel)
    assert (
        db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0]
        == baseline
    )
