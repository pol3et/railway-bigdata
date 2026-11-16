from datetime import UTC, datetime, timedelta

import pytest
from psycopg.pq import TransactionStatus

from railway_engine.calculations import CalculationError
from railway_engine.tools.evidence.snapshot import freeze, load


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=30)).isoformat()


def test_U8_U12_v2_manifest_is_persisted_and_stable(db, ctx):
    handle = freeze(db, ctx, expires_at=expiry())
    result = load(db, ctx, handle)
    assert result["version"] == 2
    assert len(result["evidence_manifest_sha"]) == 64
    assert {"representations", "decisions", "selected_results"} <= result.keys()
    assert result == load(db, ctx, handle)
    assert db.info.transaction_status == TransactionStatus.IDLE


def test_U10_foreign_task_manifest_denied(db, ctx):
    handle = freeze(db, ctx, expires_at=expiry())
    with pytest.raises(CalculationError) as denied:
        load(db, ctx | {"task_id": "00000000-0000-0000-0000-000000000001"}, handle)
    assert denied.value.code == "SCOPE_MISMATCH"
    assert str(denied.value) == "Task manifest scope refused."
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert load(db, ctx, handle)["version"] == 2


def test_U13_cancelled_snapshot_leaves_no_result(db, ctx):
    from threading import Event
    cancel = Event()
    cancel.set()
    before = db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0]
    with pytest.raises(TimeoutError):
        freeze(db, ctx, expires_at=expiry(), cancel=cancel)
    assert db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0] == before
    assert db.info.transaction_status == TransactionStatus.IDLE
