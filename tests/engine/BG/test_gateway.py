"""Database guards first, then complete queued journeys."""

from copy import deepcopy
import pytest
from psycopg import errors
from railway_engine.jobs.worker import HandlerContext
from railway_engine.acquisition.stats.grouping import StatisticsGrouping
from .support import discovery


def test_u06_open_duplicate_is_same_receipt(setup, db):
    jobs, context, spec = setup
    claim, payload = discovery(setup)
    g = StatisticsGrouping(spec, spec["source_id"])
    with jobs.publication(claim) as connection:
        with HandlerContext(jobs, claim).writer(connection):
            args = (claim.run["id"], claim.worker, "rail_pa_total", g.spec_digest)
            a = connection.execute(
                "SELECT acq.open_stats_group(%s,%s,%s,%s) AS id", args
            ).fetchone()["id"]
            b = connection.execute(
                "SELECT acq.open_stats_group(%s,%s,%s,%s) AS id", args
            ).fetchone()["id"]
            assert a == b
        jobs.complete(claim, {"discovered": 0}, connection=connection)
    assert (
        db.execute("SELECT count(*) AS n FROM acq.stats_input_group").fetchone()["n"]
        == 1
    )


@pytest.mark.parametrize(
    "mode", ["digest", "worker", "expired", "cancelled", "dataset"]
)
def test_u09_u10_u11_u12_sql_guards(setup, db, mode):
    jobs, context, spec = setup
    claim, payload = discovery(setup)
    g = StatisticsGrouping(spec, spec["source_id"])
    with jobs.publication(claim) as connection:
        with HandlerContext(jobs, claim).writer(connection):
            args = [claim.run["id"], claim.worker, "rail_pa_total", g.spec_digest]
            connection.execute("SELECT acq.open_stats_group(%s,%s,%s,%s)", args)
            if mode == "digest":
                args[-1] = "a" * 64
            if mode == "worker":
                args[1] = "other-worker"
            if mode == "dataset":
                args[2] = "wrong"
            if mode in ("expired", "cancelled"):
                connection.execute("SET LOCAL ROLE job_runner")
                clause = (
                    "lease_expires_at=clock_timestamp()-interval '1 second'"
                    if mode == "expired"
                    else "cancel_requested=true"
                )
                with connection.transaction(force_rollback=True):
                    connection.execute(
                        "UPDATE ops.run SET " + clause + " WHERE id=%s",
                        (claim.run["id"],),
                    )
                    connection.execute("SET LOCAL ROLE acq_writer")
                    with (
                        pytest.raises(errors.CheckViolation, match="GROUP_LEASE_LOST"),
                        connection.transaction(),
                    ):
                        connection.execute(
                            "SELECT acq.open_stats_group(%s,%s,%s,%s)", args
                        )
                connection.execute("SET LOCAL ROLE acq_writer")
            else:
                with pytest.raises(errors.CheckViolation), connection.transaction():
                    connection.execute("SELECT acq.open_stats_group(%s,%s,%s,%s)", args)
        jobs.complete(claim, {"discovered": 0}, connection=connection)


def test_u16_no_direct_writes_or_reader_calls(db):
    with db.transaction(force_rollback=True):
        db.execute("SET LOCAL ROLE rail_stats_reader")
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute(
                "SELECT acq.open_stats_group(NULL,'worker','rail_pa_total',%s)",
                ("a" * 64,),
            )
    with db.transaction(force_rollback=True):
        db.execute("SET LOCAL ROLE acq_writer")
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute("DELETE FROM acq.stats_input_group")


def test_u25_manifest_prefix_and_repeat_migration(database_url, db):
    import json, subprocess
    from .support import ROOT
    from infra.containers.platform_ops import migrate

    old = json.loads((ROOT / "tests/fixtures/BG/base-migrations.json").read_text())[
        "migrations"
    ]
    current = json.loads((ROOT / "contracts/migrations.json").read_text())["migrations"]
    assert current[: len(old)] == old
    files = [r["file"] for r in current]
    start = files.index("0043a_stats_input_groups.sql")
    assert start >= len(old)
    assert files[start : start + 2] == [
        "0043a_stats_input_groups.sql",
        "0043b_stats_group_visibility.sql",
    ]
    migrate(ROOT, database_url)
    assert db.execute("SELECT to_regclass('acq.stats_input_group') AS name").fetchone()[
        "name"
    ]


from itertools import permutations
from railway_engine.jobs.worker import JobError
from .support import fixture_inputs


@pytest.mark.parametrize("order", list(permutations(("data", "toc", "structure"))))
def test_u01_u02_arrival_order_exact_data_handoff(chain, db, order):
    chain.start("arrival")
    results = chain.finish(order=order)
    group = chain.group()
    child = db.execute(
        "SELECT payload FROM ops.run WHERE processor_key='acq.stats_parse@1'"
    ).fetchone()["payload"]
    assert child["fetch_id"] == results["data"]["fetch_id"]
    assert child["input_manifest_sha"] == group["input_manifest_sha"]
    assert group["sealed_at"]
    assert "fetch_id" not in results[order[-1]]["handoff"]
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 1


@pytest.mark.parametrize("mode", ["omit", "duplicate", "url", "window"])
def test_u27_discovery_graph_refused_atomically(chain, db, monkeypatch, mode):
    original = chain.adapter.discover

    def bad(*args):
        items = list(original(*args))
        if mode == "omit":
            items.pop()
        if mode == "duplicate":
            items.append(items[0])
        if mode == "url":
            items[0] = items[0] | {"url": "https://example.org/wrong"}
        if mode == "window":
            items[0] = items[0] | {"upstream_version": "different"}
        yield from items

    monkeypatch.setattr(chain.adapter, "discover", bad)
    with pytest.raises(JobError, match="GROUP_SPEC_INVALID"):
        chain.start("bad-discovery")
    assert (
        db.execute("SELECT count(*) AS n FROM acq.stats_input_group").fetchone()["n"]
        == 0
    )
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.fetch@1'"
        ).fetchone()["n"]
        == 0
    )


@pytest.mark.parametrize("status", [404, 410])
def test_u14_required_input_missing_fails(chain, db, status):
    chain.start("missing")
    with pytest.raises(JobError, match="GROUP_INPUT_MISSING"):
        chain.fetch("eurostat:toc", status=status)
    assert chain.group()["input_manifest_sha"] is None


def test_u26_shared_toc_last_pairs_all_configured_datasets(chain, db):
    from .support import Chain
    from railway_engine.acquisition.stats.service import source_specs

    chain = Chain(db, chain.raw, chain.marker, source_specs()[0])
    chain.start("shared-toc")
    inputs = {d: fixture_inputs(d) for d in chain.spec["datasets"]}
    data = {}
    for dataset, values in inputs.items():
        data[dataset] = chain.fetch(dataset + ":data", values["data"])["fetch_id"]
        chain.fetch(dataset + ":structure", values["structure"])
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.stats_parse@1'"
        ).fetchone()["n"]
        == 0
    )
    chain.fetch(
        "eurostat:toc",
        b"<root>" + b"".join(v["toc"] for v in inputs.values()) + b"</root>",
    )
    chain.settle()
    children = db.execute(
        "SELECT payload FROM ops.run WHERE processor_key='acq.stats_parse@1'"
    ).fetchall()
    assert {
        r["payload"]["parser_id"]: r["payload"]["fetch_id"] for r in children
    } == data
    assert db.execute(
        """SELECT count(*) AS n FROM acq.stats_input_group g
        JOIN core.reading r ON r.input_manifest_sha=g.input_manifest_sha
        WHERE r.status='published'"""
    ).fetchone()["n"] == len(inputs)


def test_u07_two_final_callbacks_seal_once(chain, db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from unittest.mock import patch
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.runner import LeaseLost

    inputs = fixture_inputs()
    chain.start("concurrent")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("eurostat:toc", inputs["toc"])
    claim = chain.claim("rail_pa_total:structure")
    chain.responses["rail_pa_total:structure"] = (200, inputs["structure"])
    barrier = Barrier(2)

    def run(_):
        barrier.wait(timeout=10)
        try:
            return handlers.fetch(
                HandlerContext(chain.jobs, claim), claim.run["payload"]
            )
        except LeaseLost:
            return "lease_lost"

    with (
        patch.object(handlers, "make_gateway", chain.gateway),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        results = list(pool.map(run, range(2)))
    assert results.count("lease_lost") == 1
    assert chain.group()["sealed_at"]
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.stats_parse@1'"
        ).fetchone()["n"]
        == 1
    )
    chain.settle()


def test_u08_prior_window_metadata_cannot_complete_new_data(chain, db):
    inputs = fixture_inputs()
    chain.start("old-window")
    chain.fetch("eurostat:toc", inputs["toc"])
    chain.start("new-window")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("rail_pa_total:structure", inputs["structure"])
    assert chain.group()["toc_fetch_id"] is None
    assert chain.group()["input_manifest_sha"] is None
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 0


@pytest.mark.parametrize("mode", ["cancel", "expiry", "final-expiry", "crash"])
def test_u11_u12_u13_publication_rolls_back_and_recovers(chain, db, monkeypatch, mode):
    from railway_engine.jobs.runner import LeaseLost
    import time

    inputs = fixture_inputs()
    chain.start("fence")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("eurostat:toc", inputs["toc"])
    claims = []
    original_validate = chain.grouping.validate_inputs
    original_complete = chain.jobs.complete

    def before(claim):
        claims.append(claim)
        if mode == "cancel":
            chain.admin_jobs.cancel(chain.root, context=chain.context)
        elif mode == "expiry":
            db.execute(
                "UPDATE ops.run SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
                (claim.run["id"],),
            )
        elif mode == "final-expiry":
            db.execute(
                "UPDATE ops.run SET lease_expires_at=clock_timestamp()+interval '0.3 seconds' WHERE id=%s",
                (claim.run["id"],),
            )
            original = chain.grouping.validate_inputs

            def slow(*args):
                result = original(*args)
                time.sleep(0.4)
                return result

            monkeypatch.setattr(chain.grouping, "validate_inputs", slow)
        else:

            def interrupted(*args, **kwargs):
                raise RuntimeError("simulated process interruption")

            monkeypatch.setattr(chain.jobs, "complete", interrupted)

    with pytest.raises((LeaseLost, JobError) if mode != "crash" else RuntimeError):
        chain.fetch("rail_pa_total:structure", inputs["structure"], before=before)
    assert chain.group()["structure_fetch_id"] is None
    assert chain.group()["sealed_at"] is None
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.stats_parse@1'"
        ).fetchone()["n"]
        == 0
    )
    if mode != "cancel":
        monkeypatch.setattr(chain.grouping, "validate_inputs", original_validate)
        monkeypatch.setattr(chain.jobs, "complete", original_complete)
        db.execute(
            "UPDATE ops.run SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
            (claims[0].run["id"],),
        )
        assert chain.jobs.reap() == 1
        chain.fetch("rail_pa_total:structure", inputs["structure"])
        chain.settle()
        assert chain.group()["sealed_at"]


@pytest.mark.parametrize("status", [429, 503])
def test_u14_provider_retry_then_success(chain, db, status):
    from unittest.mock import patch
    from railway_engine.acquisition.gateway import handlers

    inputs = fixture_inputs()
    chain.start("provider-error")
    key = "rail_pa_total:data"
    claim = chain.claim(key)
    chain.responses[key] = (status, b"")
    with (
        patch.object(handlers, "make_gateway", chain.gateway),
        pytest.raises(JobError) as exc,
    ):
        handlers.fetch(HandlerContext(chain.jobs, claim), claim.run["payload"])
    chain.jobs.fail(claim, exc.value.code, retry_after=0)
    chain.finish(inputs)
    assert chain.group()["sealed_at"]
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run_event WHERE kind='retry_scheduled'"
        ).fetchone()["n"]
        == 1
    )


@pytest.mark.parametrize("mode", ["valid", "invalid", "missing"])
def test_u15_conditional_capture(chain, db, mode):
    from railway_engine.storage import Storage

    inputs = fixture_inputs()
    if mode != "invalid":
        chain.start("prior")
        first = chain.finish(inputs)
        if mode == "missing":
            (chain.raw / Storage.key(first["data"]["artifact_sha"])).unlink()
    chain.start("conditional")
    if mode != "valid":
        with pytest.raises((JobError, FileNotFoundError, RuntimeError)):
            chain.fetch("rail_pa_total:data", status=304)
        assert chain.group()["data_fetch_id"] is None
    else:
        result = chain.fetch("rail_pa_total:data", status=304)
        assert result["fetch_id"] != first["data"]["fetch_id"]
        assert result["artifact_sha"] == first["data"]["artifact_sha"]
        chain.finish(inputs, order=("toc", "structure"))
        assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 1


@pytest.mark.parametrize(
    "mode", ["oversize", "missing", "corrupt", "async", "truncated", "schema"]
)
def test_u17_u18_u20_group_refuses_bad_retained_input(chain, db, mode):
    from railway_engine.storage import Storage

    inputs = fixture_inputs()
    chain.start("bad-input")
    if mode == "oversize":
        # Exercise the group cap independently of the gateway's tighter default.
        chain.byte_cap = 40 * 1024 * 1024
        inputs["data"] = b"x" * (32 * 1024 * 1024 + 1)
    if mode == "async":
        inputs["data"] = b"<AsyncResponse/>"
    if mode == "truncated":
        inputs["data"] = inputs["data"][:500]
    if mode == "schema":
        inputs["structure"] = b"<Structure/>"
    result = chain.fetch("rail_pa_total:data", inputs["data"])
    if mode == "missing":
        (chain.raw / Storage.key(result["artifact_sha"])).unlink()
    if mode == "corrupt":
        (chain.raw / Storage.key(result["artifact_sha"])).write_bytes(
            b"corrupted BG test bytes"
        )
    chain.fetch("eurostat:toc", inputs["toc"])
    expected = {
        "oversize": "GROUP_INPUT_TOO_LARGE",
        "missing": "GROUP_INPUT_UNAVAILABLE",
        "corrupt": "GROUP_INPUT_UNAVAILABLE",
        "async": "GROUP_DATA_NOT_READY",
        "truncated": "SOURCE_SCHEMA_CHANGED",
        "schema": "SOURCE_SCHEMA_CHANGED",
    }[mode]
    with pytest.raises(JobError, match=expected):
        chain.fetch("rail_pa_total:structure", inputs["structure"])
    assert chain.group()["sealed_at"] is None
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 0


def test_u28_all_group_inputs_protected(chain, db):
    from railway_engine.storage import Storage

    chain.start("protected")
    chain.finish()
    sha = chain.group()["input_manifest_sha"]
    body = db.execute(
        "SELECT body FROM raw.manifest WHERE sha256=%s", (sha,)
    ).fetchone()["body"]
    store = Storage(chain.raw, db, mount_marker=chain.marker)
    result = store.cleanup(
        {
            "retention_class": "original",
            "dry_run": True,
            "force": False,
            "actor_context": {
                "workspace_id": str(chain.context.workspace_id),
                "user_id": None,
            },
        }
    )
    assert {i["sha256"] for i in body["inputs"]} <= set(result["protected"])


def test_u03_queued_ksh(chain, db):
    from .support import Chain
    from railway_engine.acquisition.stats.service import source_specs

    chain = Chain(db, chain.raw, chain.marker, source_specs()[1])
    chain.start("ksh")
    chain.finish(fixture_inputs("sza0016"), order=("data",), dataset="sza0016")
    assert chain.group("sza0016")["input_manifest_sha"]


def test_u17_manifest_bound():
    from railway_engine.storage.manifests import decode_manifest

    with pytest.raises(ValueError, match="bound"):
        decode_manifest(b" " * (8 * 1024 * 1024 + 1))


def test_system_driver_contract(chain, db):
    from .system import journey

    result = journey(chain, db)
    assert all(result["checks"].values())
    assert result["limitations"] == []


@pytest.mark.parametrize("mode", ["fetch", "hash", "run", "item", "source"])
def test_u09_exact_capture_identity_rejected(chain, db, monkeypatch, mode):
    from railway_engine.acquisition.gateway import FetchGateway
    from uuid import uuid4

    inputs = fixture_inputs()
    chain.start("identity")
    original = FetchGateway.fetch

    def corrupt(self, *args, **kw):
        publish = kw["_publish"]

        def wrapped(write):
            def changed(connection):
                result = write(connection)
                if mode == "fetch":
                    result["fetch_id"] = str(uuid4())
                elif mode == "hash":
                    result["artifact_sha"] = "a" * 64
                else:
                    foreign_source = __import__(
                        "railway_engine.acquisition.stats.service",
                        fromlist=["source_specs"],
                    ).source_specs()[1]["source_id"]
                    other = connection.execute(
                        """INSERT INTO raw.fetch(source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
                        SELECT CASE WHEN %s='source' THEN %s::uuid ELSE source_id END,
                        CASE WHEN %s='run' THEN NULL ELSE run_id END,
                        CASE WHEN %s='item' THEN 'wrong:data' ELSE request_key END,
                        requested_uri,request,trigger,capture_kind,outcome,artifact_sha
                        FROM raw.fetch WHERE id=%s RETURNING id""",
                        (mode, foreign_source, mode, mode, result["fetch_id"]),
                    ).fetchone()["id"]
                    result["fetch_id"] = str(other)
                return result

            return publish(changed)

        kw["_publish"] = wrapped
        return original(self, *args, **kw)

    monkeypatch.setattr(FetchGateway, "fetch", corrupt)
    with pytest.raises(JobError, match="CAPTURE_NOT_REGISTERED"):
        chain.fetch("rail_pa_total:data", inputs["data"])
    assert chain.group()["data_fetch_id"] is None


@pytest.mark.parametrize("sealed", [False, True])
def test_u06_u19_duplicate_accept_and_conflicting_slot(chain, db, monkeypatch, sealed):
    inputs = fixture_inputs()
    chain.start("conflict")
    if sealed:
        chain.fetch("rail_pa_total:data", inputs["data"])
        chain.fetch("eurostat:toc", inputs["toc"])
    original = chain.grouping.accept

    def twice(connection, storage, **kwargs):
        first = original(connection, storage, **kwargs)
        assert original(connection, storage, **kwargs) == []
        fetch_id = kwargs["handoff"]["fetch_id"]
        other = connection.execute(
            """INSERT INTO raw.fetch(source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
            SELECT source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha FROM raw.fetch WHERE id=%s RETURNING id""",
            (fetch_id,),
        ).fetchone()["id"]
        original(
            connection,
            storage,
            **(kwargs | {"handoff": kwargs["handoff"] | {"fetch_id": str(other)}}),
        )
        return first

    monkeypatch.setattr(chain.grouping, "accept", twice)
    with pytest.raises(JobError, match="GROUP_CAPTURE_CONFLICT"):
        chain.fetch(
            "rail_pa_total:structure" if sealed else "rail_pa_total:data",
            inputs["structure" if sealed else "data"],
        )
    assert chain.group()["sealed_at"] is None


def test_u24_audited_flow_retry_resumes_original_receipt(chain, db):
    from railway_engine.jobs import JobContext
    from uuid import uuid4

    inputs = fixture_inputs()
    original_root = chain.start("retry-root")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("rail_pa_total:structure", inputs["structure"])
    seen = []
    with pytest.raises(JobError, match="GROUP_INPUT_MISSING"):
        chain.fetch("eurostat:toc", status=404, before=seen.append)
    chain.jobs.fail(seen[0], "GROUP_INPUT_MISSING")
    assert (
        db.execute(
            "SELECT status FROM ops.run WHERE id=%s", (original_root,)
        ).fetchone()["status"]
        == "failed"
    )
    retry = chain.admin_jobs.retry(
        original_root, context=JobContext(chain.context.workspace_id, uuid4())
    )
    assert retry != original_root
    chain.fetch("eurostat:toc", inputs["toc"])
    chain.settle()
    assert chain.group()["root_run_id"] == original_root
    assert chain.group()["sealed_at"]


@pytest.mark.parametrize("other_workspace", [False, True])
def test_u09_u24_unrelated_scope_cannot_adopt_group(chain, db, other_workspace):
    from railway_engine.jobs import JobContext
    from uuid import uuid4
    from psycopg.types.json import Jsonb

    chain.start("unrelated")
    # A fresh root after a failed data job has no audited retry ancestry.
    old = chain.claim("rail_pa_total:data")
    chain.jobs.fail(old, "GROUP_INPUT_MISSING")
    payload = old.run["payload"]
    workspace = (
        db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()["id"]
        if other_workspace
        else chain.context.workspace_id
    )
    chain.jobs.submit(
        "acq.fetch@1",
        payload,
        "scheduled",
        context=JobContext(workspace, uuid4()),
    )
    db.execute(
        "UPDATE ops.run SET run_after=clock_timestamp()+interval '1 day' WHERE root_run_id=%s AND status='queued'",
        (chain.root,),
    )
    claim = chain.jobs.claim("foreign-root", lanes=["net"], queue_keys=["net"])
    assert claim.run["root_run_id"] != chain.root
    with (
        pytest.raises(errors.CheckViolation, match="GROUP_IDENTITY_MISMATCH"),
        chain.jobs.publication(claim) as connection,
    ):
        with HandlerContext(chain.jobs, claim).writer(connection):
            # Reuse a registered byte hash to test root ancestry independently.
            from railway_engine.storage import Storage
            import io

            store = Storage(chain.raw, connection, mount_marker=chain.marker)
            sha = store.put(
                io.BytesIO(b"BG foreign capture"),
                {
                    "source_id": chain.source,
                    "run_id": str(claim.run["id"]),
                    "artifact_class": "publisher_response",
                    "durability": "original",
                    "retention_class": "original",
                    "media_type": "text/csv",
                },
            )["sha256"]
            fetch = connection.execute(
                "INSERT INTO raw.fetch(source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES (%s,%s,%s,%s,%s,'scheduled','http','new_bytes',%s) RETURNING id",
                (
                    chain.source,
                    claim.run["id"],
                    payload["item"]["item_key"],
                    payload["item"]["url"],
                    Jsonb({"method": "GET", "params": payload["item"]["params"]}),
                    sha,
                ),
            ).fetchone()["id"]
            connection.execute(
                "SELECT acq.add_stats_group_capture(%s,%s,%s,%s)",
                (chain.group()["id"], claim.run["id"], claim.worker, fetch),
            )


def test_u20_no_storage_fallback(chain, db, monkeypatch):
    from railway_engine.storage import Storage
    from railway_engine.storage.store import MountUnavailable

    with pytest.raises(MountUnavailable):
        Storage(chain.raw, db, mount_marker=chain.raw / "missing-marker")


def test_u20_manifest_and_config_tampering_refused(chain, db):
    from railway_engine.acquisition.stats.jobs import stats_parse
    from railway_engine.jobs.worker import HandlerContext

    inputs = fixture_inputs()
    chain.start("tampered")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("eurostat:toc", inputs["toc"])
    chain.fetch("rail_pa_total:structure", inputs["structure"])
    claim = chain.jobs.claim(
        "tamper-parse", lanes=["cpu"], queue_keys=["acq.stats_parse", "cpu"]
    )
    with pytest.raises(JobError, match="PARSER_CONFIGURATION_MISMATCH"):
        stats_parse(
            HandlerContext(chain.jobs, claim),
            claim.run["payload"] | {"config_digest": "f" * 64},
        )
    from railway_engine.storage import Storage

    (chain.raw / Storage.key(chain.group()["input_manifest_sha"])).write_bytes(
        b"altered BG manifest"
    )
    from railway_engine.storage.store import IntegrityError

    with pytest.raises(IntegrityError):
        stats_parse(HandlerContext(chain.jobs, claim), claim.run["payload"])
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 0


@pytest.mark.parametrize(
    "mode", ["role", "source", "dataset", "policy", "spec", "processor"]
)
def test_u20_seal_checks_exact_manifest_recipe(chain, db, monkeypatch, mode):
    chain.start("wrong-manifest")
    original = chain.grouping.manifest

    def altered(*args):
        body = original(*args)
        if mode == "role":
            body["inputs"] = [v for v in body["inputs"] if v["role"] != "codes"]
        else:
            if mode == "processor":
                body["recipe"]["processor_key"] = "acq.projects_parse@1"
            else:
                key = {
                    "source": "source_id",
                    "dataset": "dataset",
                    "policy": "grouping_policy",
                    "spec": "spec_digest",
                }[mode]
                body["recipe"]["settings"][key] = "wrong"
        return body

    monkeypatch.setattr(chain.grouping, "manifest", altered)
    with pytest.raises(JobError, match="GROUP_MANIFEST_MISMATCH"):
        chain.finish()
    assert chain.group()["sealed_at"] is None


def test_u25_upgrade_from_published_tail():
    import json
    from .support import ROOT
    from infra.containers.test_support import migrated_test_database
    from infra.containers.platform_ops import migrate
    import psycopg

    prefix = json.loads((ROOT / "tests/fixtures/BG/base-migrations.json").read_text())[
        "migrations"
    ]
    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres",
        through=prefix[-1]["file"],
    ) as url:
        with psycopg.connect(url, autocommit=True) as connection:
            assert (
                connection.execute(
                    "SELECT to_regclass('acq.stats_input_group')"
                ).fetchone()[0]
                is None
            )
            migrate(ROOT, url)
            assert connection.execute(
                "SELECT to_regclass('acq.stats_input_group')"
            ).fetchone()[0]
            migrate(ROOT, url)


def test_u16_spawned_worker_registration(db):
    from railway_engine.jobs.components import register_sources
    from railway_engine.acquisition.stats.service import prepare_sources, source_specs
    from railway_engine.acquisition.gateway.handlers import source_for
    from psycopg.rows import tuple_row

    prepare_sources(db)
    previous = db.row_factory
    db.row_factory = tuple_row
    try:
        register_sources(db)
    finally:
        db.row_factory = previous
    assert all(
        isinstance(source_for(s["source_id"]).grouping, StatisticsGrouping)
        for s in source_specs()
    )


def test_u09_capture_url_must_match_registered_request(chain, monkeypatch):
    inputs = fixture_inputs()
    chain.start("foreign-url")
    original = chain.grouping.accept

    def foreign_url(connection, storage, **kwargs):
        other = connection.execute(
            """INSERT INTO raw.fetch(source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
            SELECT source_id,run_id,request_key,'https://example.org/foreign',request,trigger,capture_kind,outcome,artifact_sha
            FROM raw.fetch WHERE id=%s RETURNING id""",
            (kwargs["handoff"]["fetch_id"],),
        ).fetchone()["id"]
        return original(
            connection,
            storage,
            **(kwargs | {"handoff": kwargs["handoff"] | {"fetch_id": str(other)}}),
        )

    monkeypatch.setattr(chain.grouping, "accept", foreign_url)
    with pytest.raises(JobError, match="GROUP_IDENTITY_MISMATCH"):
        chain.fetch("rail_pa_total:data", inputs["data"])
    assert chain.group()["data_fetch_id"] is None
