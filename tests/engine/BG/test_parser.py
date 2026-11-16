"""The scoped production parser releases verification locks before computation."""

import pytest
from psycopg import errors
from psycopg.pq import TransactionStatus

from railway_engine.acquisition.stats import jobs as stats_jobs
from railway_engine.jobs.runner import LeaseLost
from railway_engine.jobs.worker import HandlerContext
from railway_engine.storage import Storage
from railway_engine.storage.store import IntegrityError

from .support import fixture_inputs, visible


@pytest.mark.parametrize("after_parse", ["publish", "cancel", "corrupt"])
def test_production_parse_releases_verification_transaction(
    chain, db, monkeypatch, after_parse
):
    chain.start("production-parser-" + after_parse)
    inputs = fixture_inputs()
    for role in ("data", "toc", "structure"):
        key = "eurostat:toc" if role == "toc" else "rail_pa_total:" + role
        chain.fetch(key, inputs[role])
    claim = chain.jobs.claim(
        "BG-production-parse", lanes=["cpu"], queue_keys=["acq.stats_parse", "cpu"]
    )
    assert claim is not None
    # Inheriting writer capabilities must not bypass the canonical-role guard.
    with chain.jobs.connection() as connection:
        with pytest.raises(
            errors.InsufficientPrivilege, match="Canonical writer role required"
        ):
            connection.execute("SELECT raw.manifest_write_lock()")

    opened = []
    original_store, original_parse = stats_jobs.open_store, stats_jobs.decode

    def observe_store(connection):
        opened.append(connection)
        return original_store(connection)

    def observe_parse(raw, bundle, profile):
        connection = opened[-1]
        assert connection.info.transaction_status == TransactionStatus.IDLE
        assert connection.execute("SELECT current_setting('role') AS role").fetchone()[
            "role"
        ] == "rail_worker_acq"
        assert db.execute(
            "SELECT count(*) AS n FROM pg_locks WHERE pid=%s AND relation='raw.manifest'::regclass AND mode='RowExclusiveLock'",
            (connection.info.backend_pid,),
        ).fetchone()["n"] == 0
        batch = original_parse(raw, bundle, profile)
        if after_parse == "cancel":
            chain.admin_jobs.cancel(chain.root, context=chain.context)
        elif after_parse == "corrupt":
            (chain.raw / Storage.key(chain.group()["input_manifest_sha"])).write_bytes(
                b"changed after verification"
            )
        return batch

    monkeypatch.setattr(stats_jobs, "open_store", observe_store)
    monkeypatch.setattr(stats_jobs, "decode", observe_parse)
    context = HandlerContext(chain.jobs, claim)
    if after_parse == "publish":
        stats_jobs.stats_parse(context, claim.run["payload"])
        assert [int(row["value_num"]) for row in visible(db)] == [10263, 7710]
        assert db.execute(
            "SELECT status FROM ops.run WHERE id=%s", (claim.run["id"],)
        ).fetchone()["status"] == "succeeded"
    else:
        with pytest.raises(LeaseLost if after_parse == "cancel" else IntegrityError):
            stats_jobs.stats_parse(context, claim.run["payload"])
        assert visible(db) == []
        assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 0
