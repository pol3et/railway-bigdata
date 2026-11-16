import json

import psycopg
import pytest
from .test_gateway import gateway, robots


def payload(source):
    return {
        "source_id": source,
        "item": {
            "item_key": "doc",
            "url": "https://public.example/a.pdf",
            "method": "GET",
            "params": {},
        },
        "window": "2026-11-17",
        "artifact_class": "document_original",
    }


def test_duplicate_fetch_handler_no_second_effect(
    db, jobs, context, store, source, monkeypatch
):
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext

    store.db = psycopg.connect(db.info.dsn, autocommit=True)
    g = gateway(
        store,
        [
            robots(),
            (
                "https://public.example/a.pdf",
                200,
                {"content-type": "application/pdf"},
                b"%PDF job",
            ),
        ],
    )
    monkeypatch.setattr(handlers, "make_gateway", lambda ctx: g)
    from railway_engine.acquisition.gateway import handoff as handoff_port
    canonical_handoffs = []
    document_handoff = handoff_port.document_handoff

    def record_handoff(*args, **kwargs):
        value = document_handoff(*args, **kwargs)
        canonical_handoffs.append(value)
        return value

    monkeypatch.setattr(handoff_port, "document_handoff", record_handoff)
    first = jobs.submit("acq.fetch@1", payload(source), "interactive", context=context)
    claim = jobs.claim("r-test", lanes=["net"], queue_keys=["net"])
    result = handlers.fetch(HandlerContext(jobs, claim), payload(source))
    assert result["fetch_id"] == str(
        db.execute(
            "SELECT id FROM raw.fetch WHERE run_id=%s AND request_key=%s AND artifact_sha=%s",
            (claim.run["id"], payload(source)["item"]["item_key"], result["artifact_sha"]),
        ).fetchone()[0]
    )
    assert "fetch_id" not in result["handoff"]
    assert result["handoff"]["artifact_sha256"] == result["artifact_sha"]
    assert result["handoff"]["retention"] == "original_bytes"
    from railway_engine.documents.parse.contracts import validate
    assert len(canonical_handoffs) == 1
    canonical = canonical_handoffs[0]
    validate("handoff", canonical)
    assert canonical["trigger"] == "batch"
    assert canonical["context"]["workspace_id"] == str(context.workspace_id)
    assert canonical["pages"] is None
    assert jobs.wait(first["run_id"], 0, context=context)["status"] == "succeeded"
    second = jobs.submit("acq.fetch@1", payload(source), "interactive", context=context)
    assert second["duplicate_of"] == first["run_id"]
    assert jobs.claim("r-test", lanes=["net"], queue_keys=["net"]) is None
    assert (
        db.execute(
            "SELECT count(*) FROM raw.fetch WHERE requested_uri LIKE '%%/a.pdf'"
        ).fetchone()[0]
        == 1
    )
    events = jobs.events(context)
    assert "%PDF" not in json.dumps(events, default=str)


def test_killed_fetch_publication_no_half_publish(
    db, jobs, context, store, source, monkeypatch
):
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext

    store.db = psycopg.connect(db.info.dsn, autocommit=True)
    g = gateway(
        store,
        [
            robots(),
            (
                "https://public.example/a.pdf",
                200,
                {"content-type": "application/pdf"},
                b"%PDF killed",
            ),
        ],
    )
    monkeypatch.setattr(handlers, "make_gateway", lambda ctx: g)
    run = jobs.submit("acq.fetch@1", payload(source), "interactive", context=context)
    claim = jobs.claim("r-test", lanes=["net"], queue_keys=["net"])

    def killed(*args, **kwargs):
        raise KeyboardInterrupt("killed before success commit")

    monkeypatch.setattr(jobs, "complete", killed)
    with pytest.raises(KeyboardInterrupt):
        handlers.fetch(HandlerContext(jobs, claim), payload(source))
    assert (
        db.execute(
            "SELECT count(*) FROM raw.artifact WHERE artifact_class='document_original'"
        ).fetchone()[0]
        == 0
    )
    assert (
        db.execute(
            "SELECT count(*) FROM raw.fetch WHERE requested_uri LIKE '%%/a.pdf'"
        ).fetchone()[0]
        == 0
    )
    assert jobs.wait(run["run_id"], 0, context=context)["status"] == "running"


def test_discovery_duplicate_and_killed_publication(
    db, jobs, context, source, monkeypatch
):
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext

    class Adapter:
        def discover(self, ctx, spec, watermark):
            yield payload(source)["item"]

    handlers.register_source(source, Adapter(), {"kind": "document"})
    data = {"source_id": source, "window": "2026-11-17"}
    first = jobs.submit("acq.discover@1", data, "scheduled", context=context)
    claim = jobs.claim("r-test", lanes=["net"], queue_keys=["net"])
    original = jobs.complete
    monkeypatch.setattr(
        jobs, "complete", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
    )
    with pytest.raises(KeyboardInterrupt):
        handlers.discover(HandlerContext(jobs, claim), data)
    assert (
        db.execute(
            "SELECT count(*) FROM ops.run WHERE processor_key='acq.fetch@1'"
        ).fetchone()[0]
        == 0
    )
    monkeypatch.setattr(jobs, "complete", original)
    result = handlers.discover(HandlerContext(jobs, claim), data)
    assert result == {"discovered": 1}
    assert (
        db.execute(
            "SELECT count(*) FROM ops.run WHERE processor_key='acq.fetch@1'"
        ).fetchone()[0]
        == 1
    )
    assert (
        jobs.submit("acq.discover@1", data, "scheduled", context=context)[
            "duplicate_of"
        ]
        == first["run_id"]
    )


def test_discovery_adapter_context_has_checkpoint_and_storage(
    db, jobs, context, source, store, monkeypatch
):
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext

    store.db = psycopg.connect(db.info.dsn, autocommit=True)
    g = gateway(store, [])
    monkeypatch.setattr(handlers, "make_gateway", lambda ctx: g)

    class Adapter:
        def discover(self, ctx, spec, watermark):
            assert ctx.http is g and ctx.store is store
            assert ctx.clock().tzinfo is not None
            ctx.checkpoint.save({"cursor": "next-page"})
            assert ctx.checkpoint.load() == {"cursor": "next-page"}
            return []

    handlers.register_source(source, Adapter(), {})
    data = {"source_id": source, "window": "2026-11-17"}
    run = jobs.submit("acq.discover@1", data, "scheduled", context=context)
    claim = jobs.claim("r-test", lanes=["net"], queue_keys=["net"])
    handlers.discover(HandlerContext(jobs, claim), data)
    assert db.execute(
        "SELECT checkpoint FROM ops.run WHERE id=%s", (run["run_id"],)
    ).fetchone()[0] == {"cursor": "next-page"}


def test_unchanged_handler_records_new_capture_time(
    db, jobs, context, source, store, monkeypatch
):
    from railway_engine.acquisition.gateway import FetchGateway, handlers
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage

    transport = gateway(
        store,
        [
            robots(),
            (
                "https://public.example/a.pdf",
                200,
                {"content-type": "application/pdf"},
                b"%PDF same",
            ),
            (
                "https://public.example/a.pdf",
                200,
                {"content-type": "application/pdf"},
                b"%PDF same",
            ),
        ],
    ).transport

    def factory(ctx):
        connection = psycopg.connect(db.info.dsn, autocommit=True)
        return FetchGateway(
            Storage(store.root, connection, mount_marker=store.marker),
            transport=transport,
            resolver=lambda h, p: ["93.184.216.34"],
        )

    monkeypatch.setattr(handlers, "make_gateway", factory)
    results = []
    for day in ("2026-11-17", "2026-11-18"):
        data = dict(payload(source), window=day)
        jobs.submit("acq.fetch@1", data, "scheduled", context=context)
        claim = jobs.claim("r-test", lanes=["net"], queue_keys=["net"])
        results.append(handlers.fetch(HandlerContext(jobs, claim), data))
    assert results[1]["kind"] == "unchanged_hash"
    assert results[1]["fetch_id"] != results[0]["fetch_id"]
    assert results[1]["handoff"]["captured_at"] > results[0]["handoff"]["captured_at"]


def test_native_continuation_gets_exact_capture_reference(
    db, jobs, context, store, source, monkeypatch
):
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext

    store.db = psycopg.connect(db.info.dsn, autocommit=True)
    g = gateway(
        store,
        [
            robots(),
            (
                "https://public.example/a.pdf",
                200,
                {"content-type": "application/pdf"},
                b"%PDF capture",
            ),
        ],
    )
    monkeypatch.setattr(handlers, "make_gateway", lambda ctx: g)
    seen = []

    def continuations(handoff):
        seen.append(handoff)
        return []

    handlers.register_source(source, object(), {}, continuations=continuations)
    jobs.submit("acq.fetch@1", payload(source), "interactive", context=context)
    claim = jobs.claim("r-reference", lanes=["net"], queue_keys=["net"])
    result = handlers.fetch(HandlerContext(jobs, claim), payload(source))
    captured = db.execute(
        "SELECT id,captured_at FROM raw.fetch WHERE source_id=%s AND artifact_sha=%s",
        (source, result["artifact_sha"]),
    ).fetchone()
    assert seen[0]["fetch_id"] == str(captured[0])
    assert seen[0]["captured_at"] == captured[1].isoformat()
    assert result["fetch_id"] == str(captured[0])
    assert "fetch_id" not in result["handoff"]
